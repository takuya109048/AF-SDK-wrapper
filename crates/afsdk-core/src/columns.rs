//! 列指向の時系列データ表現（連続配列への変換・パック処理）。
//!
//! Python 側では Buffer Protocol（読み取り専用 1D `memoryview`）としてゼロコピー公開し、
//! 将来の .NET / C# ブリッジからの一括転送の受け皿とも同一のメモリレイアウトにする。

use crate::af_codes::summary_types_from_af_values;
use crate::errors::CoreError;
use crate::ordering::HasPointName;
use crate::status::quality_from_status;
use crate::types::{PointError, Quality, SummaryType, UtcTimestamp};

/// `PointColumns.qualities` の品質コード: `Quality::Bad`。
pub const COLUMN_QUALITY_BAD: u8 = 0;
/// `PointColumns.qualities` の品質コード: `Quality::Questionable`。
pub const COLUMN_QUALITY_QUESTIONABLE: u8 = 1;
/// `PointColumns.qualities` の品質コード: `Quality::Good`。
pub const COLUMN_QUALITY_GOOD: u8 = 2;

/// `PointColumns.flags` のビット: 置換値（`substituted`）。
pub const COLUMN_FLAG_SUBSTITUTED: u8 = 1 << 0;
/// `PointColumns.flags` のビット: 注釈あり（`annotated`）。
pub const COLUMN_FLAG_ANNOTATED: u8 = 1 << 1;
/// `PointColumns.flags` のビット: `values` に数値が格納されている（非数値なら 0 かつ `NaN`）。
pub const COLUMN_FLAG_NUMERIC: u8 = 1 << 2;
/// `PointColumns.flags` で定義されている全ビットのマスク。
const COLUMN_FLAG_VALID_MASK: u8 =
    COLUMN_FLAG_SUBSTITUTED | COLUMN_FLAG_ANNOTATED | COLUMN_FLAG_NUMERIC;

/// 1 つの PI Point の時系列値を列指向の連続配列で保持する構造体。
#[derive(Debug, Clone)]
pub struct PointColumns {
    pub point_name: String,
    pub timestamps_us: Vec<i64>,
    pub values: Vec<f64>,
    pub qualities: Vec<u8>,
    pub flags: Vec<u8>,
}

impl PointColumns {
    /// 格納されている値の件数。
    #[must_use]
    pub fn len(&self) -> usize {
        self.timestamps_us.len()
    }

    /// 値が 0 件かどうか。
    #[must_use]
    pub fn is_empty(&self) -> bool {
        self.timestamps_us.is_empty()
    }
}

impl PartialEq for PointColumns {
    fn eq(&self, other: &Self) -> bool {
        if self.point_name != other.point_name
            || self.timestamps_us != other.timestamps_us
            || self.qualities != other.qualities
            || self.flags != other.flags
            || self.values.len() != other.values.len()
        {
            return false;
        }
        // 非数値要素（FLAG_NUMERIC == 0）同士は NaN のまま等しいとみなし、
        // 数値要素同士は IEEE 754 の ==（NaN != NaN, -0.0 == 0.0）で比べる
        self.values
            .iter()
            .zip(&other.values)
            .zip(&self.flags)
            .all(|((&a, &b), &flag)| {
                if (flag & COLUMN_FLAG_NUMERIC) == 0 {
                    true
                } else {
                    a == b
                }
            })
    }
}

impl HasPointName for PointColumns {
    fn point_name(&self) -> &str {
        &self.point_name
    }
}

/// 列指向の一括取得結果（Python 版の `PointColumns | PointError` に対応）。
pub type ColumnsResult = Result<PointColumns, PointError>;

/// 1 件の時刻・数値有無・状態ビットを列指向の要素（`micros`, `value`, `quality`, `flags`）に変換する。
///
/// # Errors
///
/// 時刻が有限でないか `datetime` の範囲外、または `status` が負の場合に [`CoreError::InvalidArgument`] を返す。
pub fn pack_column_entry(
    seconds: f64,
    numeric_value: Option<f64>,
    status: i64,
) -> Result<(i64, f64, u8, u8), CoreError> {
    let ts = UtcTimestamp::from_seconds(seconds)?;
    ts.check_civil_range()?;
    let status_flags = quality_from_status(status)?;
    let quality_code = match status_flags.quality {
        Quality::Bad => COLUMN_QUALITY_BAD,
        Quality::Questionable => COLUMN_QUALITY_QUESTIONABLE,
        Quality::Good => COLUMN_QUALITY_GOOD,
    };
    let mut flags: u8 = 0;
    if status_flags.substituted {
        flags |= COLUMN_FLAG_SUBSTITUTED;
    }
    if status_flags.annotated {
        flags |= COLUMN_FLAG_ANNOTATED;
    }
    let value = match numeric_value {
        Some(v) => {
            flags |= COLUMN_FLAG_NUMERIC;
            v
        }
        None => f64::NAN,
    };
    Ok((ts.as_micros(), value, quality_code, flags))
}

/// 時刻・数値（非数値は `None`）・状態の列から [`PointColumns`] を組み立てる。
///
/// # Errors
///
/// 3 つの列の長さが異なる場合、またはいずれかの要素の時刻・状態が不正な場合に
/// [`CoreError::InvalidArgument`] を返す。
pub fn point_columns_from_parts(
    point_name: impl Into<String>,
    utc_seconds: &[f64],
    numeric_values: &[Option<f64>],
    statuses: &[i64],
) -> Result<PointColumns, CoreError> {
    let len = utc_seconds.len();
    if len != numeric_values.len() || len != statuses.len() {
        return Err(CoreError::InvalidArgument(
            "utc_seconds, values and statuses must have the same length".to_owned(),
        ));
    }
    let mut timestamps_us = Vec::with_capacity(len);
    let mut values = Vec::with_capacity(len);
    let mut qualities = Vec::with_capacity(len);
    let mut flags = Vec::with_capacity(len);
    for i in 0..len {
        let (ts, val, q, f) = pack_column_entry(utc_seconds[i], numeric_values[i], statuses[i])?;
        timestamps_us.push(ts);
        values.push(val);
        qualities.push(q);
        flags.push(f);
    }
    Ok(PointColumns {
        point_name: point_name.into(),
        timestamps_us,
        values,
        qualities,
        flags,
    })
}

/// リトルエンディアンの列スライスを検証・デコードした 4 本の配列（タグ名をまだ付与しない内部表現）。
#[derive(Debug, Clone)]
pub struct DecodedColumns {
    pub timestamps_us: Vec<i64>,
    pub values: Vec<f64>,
    pub qualities: Vec<u8>,
    pub flags: Vec<u8>,
}

fn decode_le_column_slice(
    ts_chunks: &[[u8; 8]],
    val_chunks: &[[u8; 8]],
    qualities_bytes: &[u8],
    flags_bytes: &[u8],
) -> Result<DecodedColumns, CoreError> {
    let count = ts_chunks.len();
    let mut timestamps_us = Vec::with_capacity(count);
    for &chunk in ts_chunks {
        let ts = i64::from_le_bytes(chunk);
        UtcTimestamp::from_micros(ts).check_civil_range()?;
        timestamps_us.push(ts);
    }

    for &q in qualities_bytes {
        if q > COLUMN_QUALITY_GOOD {
            return Err(CoreError::InvalidArgument(format!(
                "invalid quality code: {q}"
            )));
        }
    }

    for &f in flags_bytes {
        if (f & !COLUMN_FLAG_VALID_MASK) != 0 {
            return Err(CoreError::InvalidArgument(format!(
                "invalid column flags: {f}"
            )));
        }
    }

    let mut values = Vec::with_capacity(count);
    for (&chunk, &flag) in val_chunks.iter().zip(flags_bytes) {
        if (flag & COLUMN_FLAG_NUMERIC) == 0 {
            values.push(f64::NAN);
        } else {
            values.push(f64::from_le_bytes(chunk));
        }
    }

    Ok(DecodedColumns {
        timestamps_us,
        values,
        qualities: qualities_bytes.to_vec(),
        flags: flags_bytes.to_vec(),
    })
}

/// リトルエンディアンの連続バイト列（`i64` / `f64` / `u8` / `u8`）を検証して [`PointColumns`] を組み立てる。
///
/// C# ブリッジ DLL 等から O(1) で一括転送されたバッファを安全に受け取るための純粋関数。
///
/// # Errors
///
/// - `timestamps_us_bytes` / `values_bytes` の長さが 8 の倍数でない場合
/// - 4 列の要素数が一致しない場合
/// - タイムスタンプが `datetime` の範囲外、品質コードが `0..=2` 以外、または未定義のフラグビットが立っている場合
pub fn point_columns_from_le_bytes(
    point_name: impl Into<String>,
    timestamps_us_bytes: &[u8],
    values_bytes: &[u8],
    qualities_bytes: &[u8],
    flags_bytes: &[u8],
) -> Result<PointColumns, CoreError> {
    let (ts_chunks, ts_rem) = timestamps_us_bytes.as_chunks::<8>();
    if !ts_rem.is_empty() {
        return Err(CoreError::InvalidArgument(format!(
            "timestamps_us buffer length must be a multiple of 8, got {}",
            timestamps_us_bytes.len()
        )));
    }
    let (val_chunks, val_rem) = values_bytes.as_chunks::<8>();
    if !val_rem.is_empty() {
        return Err(CoreError::InvalidArgument(format!(
            "values buffer length must be a multiple of 8, got {}",
            values_bytes.len()
        )));
    }
    let count = ts_chunks.len();
    if count != val_chunks.len() || count != qualities_bytes.len() || count != flags_bytes.len() {
        return Err(CoreError::InvalidArgument(
            "timestamps_us, values, qualities and flags must have the same number of elements"
                .to_owned(),
        ));
    }

    let decoded = decode_le_column_slice(ts_chunks, val_chunks, qualities_bytes, flags_bytes)?;
    Ok(PointColumns {
        point_name: point_name.into(),
        timestamps_us: decoded.timestamps_us,
        values: decoded.values,
        qualities: decoded.qualities,
        flags: decoded.flags,
    })
}

/// CSR 形式の複数タグ結合リトルエンディアンバイト列を検証し、タグごとの [`DecodedColumns`] へデコードする。
///
/// `offsets_bytes` は `tag_count + 1` 個の `i64`（先頭 `0`・単調非減少・末尾が総イベント数）を表す。
/// 各タグ `i` は区間 `[offsets[i]..offsets[i + 1])` のイベントを持つ。
///
/// # Errors
///
/// - `offsets_bytes`・`timestamps_us_bytes`・`values_bytes` の長さが 8 の倍数でない場合
/// - `offsets` の要素数が `tag_count + 1` と一致しない場合
/// - 4 つの列バッファの総要素数が一致しない場合
/// - `offsets[0] != 0`、負のオフセット、`offsets[i] > offsets[i + 1]`、または末尾オフセットが総要素数と一致しない場合
/// - いずれかの要素のタイムスタンプ・品質コード・フラグが不正な場合
pub fn decode_le_batch_columns(
    tag_count: usize,
    offsets_bytes: &[u8],
    timestamps_us_bytes: &[u8],
    values_bytes: &[u8],
    qualities_bytes: &[u8],
    flags_bytes: &[u8],
) -> Result<Vec<DecodedColumns>, CoreError> {
    let (offset_chunks, offset_rem) = offsets_bytes.as_chunks::<8>();
    if !offset_rem.is_empty() {
        return Err(CoreError::InvalidArgument(format!(
            "offsets buffer length must be a multiple of 8, got {}",
            offsets_bytes.len()
        )));
    }
    let expected_offsets = tag_count
        .checked_add(1)
        .ok_or_else(|| CoreError::InvalidArgument("too many point names".to_owned()))?;
    if offset_chunks.len() != expected_offsets {
        return Err(CoreError::InvalidArgument(format!(
            "offsets must have len(point_names) + 1 ({expected_offsets}) elements, got {}",
            offset_chunks.len()
        )));
    }

    let (ts_chunks, ts_rem) = timestamps_us_bytes.as_chunks::<8>();
    if !ts_rem.is_empty() {
        return Err(CoreError::InvalidArgument(format!(
            "timestamps_us buffer length must be a multiple of 8, got {}",
            timestamps_us_bytes.len()
        )));
    }
    let (val_chunks, val_rem) = values_bytes.as_chunks::<8>();
    if !val_rem.is_empty() {
        return Err(CoreError::InvalidArgument(format!(
            "values buffer length must be a multiple of 8, got {}",
            values_bytes.len()
        )));
    }
    let total_count = ts_chunks.len();
    if total_count != val_chunks.len()
        || total_count != qualities_bytes.len()
        || total_count != flags_bytes.len()
    {
        return Err(CoreError::InvalidArgument(
            "timestamps_us, values, qualities and flags must have the same number of elements"
                .to_owned(),
        ));
    }

    let mut offsets = Vec::with_capacity(expected_offsets);
    let mut prev: usize = 0;
    for (idx, &chunk) in offset_chunks.iter().enumerate() {
        let raw = i64::from_le_bytes(chunk);
        let pos = usize::try_from(raw).map_err(|_| {
            CoreError::InvalidArgument(format!(
                "offset at index {idx} must be non-negative, got {raw}"
            ))
        })?;
        if idx == 0 {
            if pos != 0 {
                return Err(CoreError::InvalidArgument(format!(
                    "first offset must be 0, got {pos}"
                )));
            }
        } else if pos < prev {
            return Err(CoreError::InvalidArgument(format!(
                "offsets must be non-decreasing: offsets[{}]={} > offsets[{idx}]={pos}",
                idx - 1,
                prev
            )));
        }
        prev = pos;
        offsets.push(pos);
    }
    if prev != total_count {
        return Err(CoreError::InvalidArgument(format!(
            "last offset ({prev}) must equal total event count ({total_count})"
        )));
    }

    let mut results = Vec::with_capacity(tag_count);
    for idx in 0..tag_count {
        let start = offsets[idx];
        let end = offsets[idx + 1];
        results.push(decode_le_column_slice(
            &ts_chunks[start..end],
            &val_chunks[start..end],
            &qualities_bytes[start..end],
            &flags_bytes[start..end],
        )?);
    }
    Ok(results)
}

/// CSR 形式の複数タグ結合リトルエンディアンバイト列を検証し、タグごとの [`PointColumns`] 列へデコードする。
///
/// # Errors
///
/// [`decode_le_batch_columns`] と同じ条件で [`CoreError::InvalidArgument`] を返す。
pub fn point_columns_batch_from_le_bytes<S: AsRef<str>>(
    point_names: &[S],
    offsets_bytes: &[u8],
    timestamps_us_bytes: &[u8],
    values_bytes: &[u8],
    qualities_bytes: &[u8],
    flags_bytes: &[u8],
) -> Result<Vec<PointColumns>, CoreError> {
    let decoded = decode_le_batch_columns(
        point_names.len(),
        offsets_bytes,
        timestamps_us_bytes,
        values_bytes,
        qualities_bytes,
        flags_bytes,
    )?;
    Ok(point_names
        .iter()
        .zip(decoded)
        .map(|(name, col)| PointColumns {
            point_name: name.as_ref().to_owned(),
            timestamps_us: col.timestamps_us,
            values: col.values,
            qualities: col.qualities,
            flags: col.flags,
        })
        .collect())
}

/// 結合元 1 チャンク分の検証済み列スライス参照（中間コピーを避けるためのビュー）。
#[derive(Debug, Clone, Copy)]
pub struct ColumnSlices<'a> {
    pub timestamps_us: &'a [i64],
    pub values: &'a [f64],
    pub qualities: &'a [u8],
    pub flags: &'a [u8],
}

impl<'a> ColumnSlices<'a> {
    /// 格納されている値の件数。
    #[must_use]
    pub const fn len(&self) -> usize {
        self.timestamps_us.len()
    }

    /// 値が 0 件かどうか。
    #[must_use]
    pub const fn is_empty(&self) -> bool {
        self.timestamps_us.is_empty()
    }
}

/// 既存の [`PointColumns`] から `[start, end)` の部分列を再検証なしで切り出す。
///
/// # Errors
///
/// `start > end` または `end > columns.len()` の場合に [`CoreError::InvalidArgument`] を返す。
pub fn slice_point_columns(
    columns: &PointColumns,
    start: usize,
    end: usize,
) -> Result<PointColumns, CoreError> {
    let len = columns.len();
    if start > end || end > len {
        return Err(CoreError::InvalidArgument(format!(
            "invalid slice range [{start}, {end}) for PointColumns of length {len}"
        )));
    }
    Ok(PointColumns {
        point_name: columns.point_name.clone(),
        timestamps_us: columns.timestamps_us[start..end].to_vec(),
        values: columns.values[start..end].to_vec(),
        qualities: columns.qualities[start..end].to_vec(),
        flags: columns.flags[start..end].to_vec(),
    })
}

/// 複数の検証済み列スライスを 1 本の連続した [`PointColumns`] へ結合する。
///
/// # Errors
///
/// 各チャンク内の 4 列の長さが一致しない場合、または合計件数が `usize` を超える場合に
/// [`CoreError::InvalidArgument`] を返す。
pub fn concat_column_slices(
    point_name: impl Into<String>,
    chunks: &[ColumnSlices<'_>],
) -> Result<PointColumns, CoreError> {
    let mut total_len: usize = 0;
    for chunk in chunks {
        let len = chunk.timestamps_us.len();
        if len != chunk.values.len() || len != chunk.qualities.len() || len != chunk.flags.len() {
            return Err(CoreError::InvalidArgument(
                "timestamps_us, values, qualities and flags must have the same length".to_owned(),
            ));
        }
        total_len = total_len
            .checked_add(len)
            .ok_or_else(|| CoreError::InvalidArgument("concatenated length overflow".to_owned()))?;
    }

    let mut timestamps_us = Vec::with_capacity(total_len);
    let mut values = Vec::with_capacity(total_len);
    let mut qualities = Vec::with_capacity(total_len);
    let mut flags = Vec::with_capacity(total_len);

    for chunk in chunks {
        timestamps_us.extend_from_slice(chunk.timestamps_us);
        values.extend_from_slice(chunk.values);
        qualities.extend_from_slice(chunk.qualities);
        flags.extend_from_slice(chunk.flags);
    }

    Ok(PointColumns {
        point_name: point_name.into(),
        timestamps_us,
        values,
        qualities,
        flags,
    })
}

/// 同一 `point_name` を持つ複数の [`PointColumns`] チャンクを 1 本の連続配列へ結合する。
///
/// # Errors
///
/// - `chunks` が空の場合
/// - いずれかのチャンクの `point_name` が先頭チャンクと異なる場合
pub fn concat_point_columns(chunks: &[PointColumns]) -> Result<PointColumns, CoreError> {
    let Some(first) = chunks.first() else {
        return Err(CoreError::InvalidArgument(
            "chunks must not be empty".to_owned(),
        ));
    };
    for chunk in &chunks[1..] {
        if chunk.point_name != first.point_name {
            return Err(CoreError::InvalidArgument(format!(
                "point_name mismatch in concat_point_columns: expected '{}', got '{}'",
                first.point_name, chunk.point_name
            )));
        }
    }
    let slices: Vec<ColumnSlices<'_>> = chunks
        .iter()
        .map(|chunk| ColumnSlices {
            timestamps_us: &chunk.timestamps_us,
            values: &chunk.values,
            qualities: &chunk.qualities,
            flags: &chunk.flags,
        })
        .collect();
    concat_column_slices(first.point_name.clone(), &slices)
}

/// [`PointColumns`] の全列を逆順にした新しい [`PointColumns`] を返す。
///
/// 降順取得で終端の単一時刻ページを `RecordedValues(AFTimeRange(end, end))` で取得した後に、
/// 降順チャンクと向きをそろえるために使う。
#[must_use]
pub fn reverse_point_columns(columns: &PointColumns) -> PointColumns {
    PointColumns {
        point_name: columns.point_name.clone(),
        timestamps_us: columns.timestamps_us.iter().rev().copied().collect(),
        values: columns.values.iter().rev().copied().collect(),
        qualities: columns.qualities.iter().rev().copied().collect(),
        flags: columns.flags.iter().rev().copied().collect(),
    }
}

/// 1 つの PI Point のサマリーを、サマリー種別ごとの [`PointColumns`] で保持する列指向表現。
///
/// `summaries` は AF SDK の結果の順を保つ（Python 側の対応表の順と一致させる）。
/// [`PartialEq`] は Python 版と同じく種別の順に依らず比較する。
#[derive(Debug, Clone)]
pub struct PointSummaryColumns {
    pub point_name: String,
    pub summaries: Vec<(SummaryType, PointColumns)>,
}

impl PartialEq for PointSummaryColumns {
    fn eq(&self, other: &Self) -> bool {
        if self.point_name != other.point_name || self.summaries.len() != other.summaries.len() {
            return false;
        }
        let mut matched = vec![false; other.summaries.len()];
        for (summary_type, columns) in &self.summaries {
            let Some(pos) =
                other
                    .summaries
                    .iter()
                    .enumerate()
                    .position(|(idx, (other_type, other_cols))| {
                        !matched[idx] && other_type == summary_type && other_cols == columns
                    })
            else {
                return false;
            };
            matched[pos] = true;
        }
        true
    }
}

impl HasPointName for PointSummaryColumns {
    fn point_name(&self) -> &str {
        &self.point_name
    }
}

/// 列指向のサマリーの取得結果（Python 版の `PointSummaryColumns | PointError` に対応）。
pub type SummaryColumnsResult = Result<PointSummaryColumns, PointError>;

/// サマリーの結果のキー（`AFSummaryTypes` の 1 つのフラグの値）と種別ごとの列から
/// [`PointSummaryColumns`] を作る。
///
/// # Errors
///
/// - 2 つの列の長さが異なる場合
/// - 対応しないキーの値、または重複したキーがある場合
/// - いずれかの列の `point_name` が `point_name` と異なる場合
pub fn point_summary_columns_from_parts(
    point_name: impl Into<String>,
    summary_types: &[i64],
    columns: Vec<PointColumns>,
) -> Result<PointSummaryColumns, CoreError> {
    let point_name = point_name.into();
    if summary_types.len() != columns.len() {
        return Err(CoreError::InvalidArgument(
            "summary_types and columns must have the same length".to_owned(),
        ));
    }
    let members = summary_types_from_af_values(summary_types)?;
    for column in &columns {
        check_summary_column_name(&point_name, &column.point_name)?;
    }
    Ok(PointSummaryColumns {
        point_name,
        summaries: members.into_iter().zip(columns).collect(),
    })
}

/// サマリーの 1 タグ分の平らな列（時刻・数値・状態）を種別ごとの件数 `counts` で区切る計画を立てる。
///
/// [`point_summary_columns_from_value_parts`] と、境界で値を 1 回だけ走査する PyO3 の受け口が
/// 共有する検査。各種別とその件数を結果の順に返す。
///
/// # Errors
///
/// - `summary_types` と `counts` の長さが異なる場合、`counts` の合計が桁あふれする場合
/// - 時刻・値・状態の列の長さが異なる場合、`counts` の合計が値の数と異なる場合
/// - 対応しない種別の値・重複した種別
pub fn plan_summary_value_parts(
    summary_types: &[i64],
    counts: &[usize],
    seconds_len: usize,
    values_len: usize,
    statuses_len: usize,
) -> Result<Vec<(SummaryType, usize)>, CoreError> {
    if summary_types.len() != counts.len() {
        return Err(CoreError::InvalidArgument(
            "summary_types and counts must have the same length".to_owned(),
        ));
    }
    let total = counts
        .iter()
        .try_fold(0_usize, |acc, &count| acc.checked_add(count))
        .ok_or_else(|| CoreError::InvalidArgument("counts overflow".to_owned()))?;
    if seconds_len != values_len || seconds_len != statuses_len {
        return Err(CoreError::InvalidArgument(
            "utc_seconds, values and statuses must have the same length".to_owned(),
        ));
    }
    if total != seconds_len {
        return Err(CoreError::InvalidArgument(format!(
            "counts must sum to the number of values ({seconds_len}), got {total}"
        )));
    }
    let members = summary_types_from_af_values(summary_types)?;
    Ok(members.into_iter().zip(counts.iter().copied()).collect())
}

/// サマリーの 1 タグ分の結果を、種別ごとの件数 `counts` で区切った平らな列（時刻・数値・状態）から
/// [`PointSummaryColumns`] にする（列の変換規則は [`point_columns_from_parts`] と同じ）。
///
/// AF SDK の結果の辞書を種別ごとに変換すると境界の呼び出しが種別の数だけ増えるため、
/// 1 タグ分をまとめて 1 回で渡せるようにする。
///
/// # Errors
///
/// - [`plan_summary_value_parts`] の検査に失敗した場合
/// - 時刻や状態が不正な場合
pub fn point_summary_columns_from_value_parts(
    point_name: impl Into<String>,
    summary_types: &[i64],
    counts: &[usize],
    utc_seconds: &[f64],
    numeric_values: &[Option<f64>],
    statuses: &[i64],
) -> Result<PointSummaryColumns, CoreError> {
    let point_name = point_name.into();
    let plan = plan_summary_value_parts(
        summary_types,
        counts,
        utc_seconds.len(),
        numeric_values.len(),
        statuses.len(),
    )?;
    let mut start = 0;
    let mut summaries = Vec::with_capacity(plan.len());
    for (member, count) in plan {
        let end = start + count;
        let column = point_columns_from_parts(
            point_name.clone(),
            &utc_seconds[start..end],
            &numeric_values[start..end],
            &statuses[start..end],
        )?;
        summaries.push((member, column));
        start = end;
    }
    Ok(PointSummaryColumns {
        point_name,
        summaries,
    })
}

/// サマリーの CSR バッチの 1 タグ分のエントリーの範囲（`start..end`）と種別。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SummaryEntryGroup {
    pub start: usize,
    pub end: usize,
    pub summary_types: Vec<SummaryType>,
}

/// サマリーの CSR バッチのエントリー（PI Point 名とサマリー種別の値の組）を 1 タグ分ずつに分ける。
///
/// C# ブリッジは 1 タグの結果を種別の数だけの連続したエントリーとして送る。PI Point 名が
/// 変わるか、同じ種別が現在のグループに既にあれば、新しいタグの結果が始まったとみなす
/// （同じ PI Point が続けて現れても、種別の重複で区切れる）。
///
/// # グルーピング規約
///
/// 連続して現れる同一 PI Point 名の複数グループは、同じ種別集合（少なくとも 1 つ重複する種別）
/// を持つ前提（AF SDK の `PIPointList.Summaries` / `Summary` は要求した同一種別集合を
/// 全タグに対して返す）。互いに素な種別集合を持つ同一タグの結果を連続して渡した場合は
/// 1 グループに結合されるため、呼び出し側は同一種別集合のバッチを渡すこと。
///
/// # Errors
///
/// - `point_names` と `summary_types` の長さが異なる場合
/// - 対応するサマリー種別がない値がある場合
pub fn plan_summary_entry_groups<S: AsRef<str>>(
    point_names: &[S],
    summary_types: &[i64],
) -> Result<Vec<SummaryEntryGroup>, CoreError> {
    if point_names.len() != summary_types.len() {
        return Err(CoreError::InvalidArgument(
            "point_names and summary_types must have the same length".to_owned(),
        ));
    }
    let mut groups = Vec::new();
    let mut start = 0;
    let mut members: Vec<SummaryType> = Vec::new();
    for (index, (name, &raw)) in point_names.iter().zip(summary_types).enumerate() {
        let member = SummaryType::from_af_value(raw)?;
        if index > start
            && (name.as_ref() != point_names[start].as_ref() || members.contains(&member))
        {
            groups.push(SummaryEntryGroup {
                start,
                end: index,
                summary_types: std::mem::take(&mut members),
            });
            start = index;
        }
        members.push(member);
    }
    if start < point_names.len() {
        groups.push(SummaryEntryGroup {
            start,
            end: point_names.len(),
            summary_types: members,
        });
    }
    Ok(groups)
}

/// サマリーの CSR バッチ（[`decode_le_batch_columns`] と同じレイアウトにエントリーごとの
/// サマリー種別の値を加えたもの）を検証し、1 タグ分ずつの [`PointSummaryColumns`] へデコードする。
///
/// # Errors
///
/// [`plan_summary_entry_groups`] と [`decode_le_batch_columns`] のエラー。
pub fn point_summary_columns_batch_from_le_bytes<S: AsRef<str>>(
    point_names: &[S],
    summary_types: &[i64],
    offsets_bytes: &[u8],
    timestamps_us_bytes: &[u8],
    values_bytes: &[u8],
    qualities_bytes: &[u8],
    flags_bytes: &[u8],
) -> Result<Vec<PointSummaryColumns>, CoreError> {
    let groups = plan_summary_entry_groups(point_names, summary_types)?;
    let mut decoded = decode_le_batch_columns(
        point_names.len(),
        offsets_bytes,
        timestamps_us_bytes,
        values_bytes,
        qualities_bytes,
        flags_bytes,
    )?
    .into_iter();
    Ok(groups
        .into_iter()
        .map(|group| {
            let point_name = point_names[group.start].as_ref().to_owned();
            let summaries = group
                .summary_types
                .into_iter()
                .zip(decoded.by_ref())
                .map(|(member, col)| {
                    (
                        member,
                        PointColumns {
                            point_name: point_name.clone(),
                            timestamps_us: col.timestamps_us,
                            values: col.values,
                            qualities: col.qualities,
                            flags: col.flags,
                        },
                    )
                })
                .collect();
            PointSummaryColumns {
                point_name,
                summaries,
            }
        })
        .collect())
}

/// サマリー種別ごとの列の `point_name` が結果の `point_name` と一致するか検査する。
///
/// # Errors
///
/// 一致しない場合に [`CoreError::InvalidArgument`] を返す。
pub fn check_summary_column_name(point_name: &str, column_name: &str) -> Result<(), CoreError> {
    if point_name == column_name {
        Ok(())
    } else {
        Err(CoreError::InvalidArgument(format!(
            "point_name mismatch in summary columns: expected '{point_name}', got '{column_name}'"
        )))
    }
}

/// 複数チャンクの [`PointSummaryColumns`] のサマリー種別の並びを検査し、先頭チャンクの順で返す。
///
/// 各チャンクは同じ `point_name` と同じサマリー種別の集合（重複なし）を持たなければならない（順は問わない）。
/// 戻り値の `i` 番目の要素は、先頭チャンクの `i` 番目の種別が各チャンクで何番目にあるかの列。
///
/// # Errors
///
/// - `chunks` が空の場合
/// - 先頭チャンクに重複するサマリー種別がある場合
/// - `point_name` またはサマリー種別の集合が先頭チャンクと異なるチャンクがある場合
pub fn plan_summary_columns_concat<'a, I>(
    chunks: I,
) -> Result<(Vec<SummaryType>, Vec<Vec<usize>>), CoreError>
where
    I: IntoIterator<Item = (&'a str, &'a [SummaryType])>,
{
    let mut iter = chunks.into_iter();
    let Some((first_name, first_types)) = iter.next() else {
        return Err(CoreError::InvalidArgument(
            "chunks must not be empty".to_owned(),
        ));
    };
    for (idx, summary_type) in first_types.iter().enumerate() {
        if first_types[..idx].contains(summary_type) {
            return Err(CoreError::InvalidArgument(format!(
                "duplicate summary type in concat_point_summary_columns: {summary_type:?}"
            )));
        }
    }
    let mut positions: Vec<Vec<usize>> = (0..first_types.len()).map(|i| vec![i]).collect();
    for (name, types) in iter {
        if name != first_name {
            return Err(CoreError::InvalidArgument(format!(
                "point_name mismatch in concat_point_summary_columns: expected '{first_name}', got '{name}'"
            )));
        }
        if types.len() != first_types.len() {
            return Err(CoreError::InvalidArgument(
                "summary types mismatch in concat_point_summary_columns".to_owned(),
            ));
        }
        for (slot, summary_type) in first_types.iter().enumerate() {
            let Some(index) = types.iter().position(|t| t == summary_type) else {
                return Err(CoreError::InvalidArgument(
                    "summary types mismatch in concat_point_summary_columns".to_owned(),
                ));
            };
            positions[slot].push(index);
        }
    }
    Ok((first_types.to_vec(), positions))
}

/// 同一 PI Point・同一サマリー種別の集合を持つ複数の [`PointSummaryColumns`] を、
/// 種別ごとに 1 本の連続配列へ結合する（種別の順は先頭チャンクの順）。
///
/// # Errors
///
/// - `chunks` が空の場合
/// - いずれかのチャンクに重複した種別、または内側列の `point_name` 不一致がある場合
/// - `point_name` またはサマリー種別の集合が先頭チャンクと異なるチャンクがある場合
pub fn concat_point_summary_columns(
    chunks: &[PointSummaryColumns],
) -> Result<PointSummaryColumns, CoreError> {
    for chunk in chunks {
        for (_, column) in &chunk.summaries {
            check_summary_column_name(&chunk.point_name, &column.point_name)?;
        }
    }
    let type_lists: Vec<Vec<SummaryType>> = chunks
        .iter()
        .map(|chunk| chunk.summaries.iter().map(|(t, _)| *t).collect())
        .collect();
    let (types, positions) = plan_summary_columns_concat(
        chunks
            .iter()
            .zip(&type_lists)
            .map(|(chunk, list)| (chunk.point_name.as_str(), list.as_slice())),
    )?;
    let point_name = chunks[0].point_name.clone();
    let mut summaries = Vec::with_capacity(types.len());
    for (summary_type, slot_positions) in types.into_iter().zip(positions) {
        let slices: Vec<ColumnSlices<'_>> = chunks
            .iter()
            .zip(slot_positions)
            .map(|(chunk, index)| {
                let column = &chunk.summaries[index].1;
                ColumnSlices {
                    timestamps_us: &column.timestamps_us,
                    values: &column.values,
                    qualities: &column.qualities,
                    flags: &column.flags,
                }
            })
            .collect();
        summaries.push((
            summary_type,
            concat_column_slices(point_name.clone(), &slices)?,
        ));
    }
    Ok(PointSummaryColumns {
        point_name,
        summaries,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn column(name: &str, timestamps: &[i64], values: &[f64]) -> PointColumns {
        PointColumns {
            point_name: name.to_owned(),
            timestamps_us: timestamps.to_vec(),
            values: values.to_vec(),
            qualities: vec![COLUMN_QUALITY_GOOD; timestamps.len()],
            flags: vec![COLUMN_FLAG_NUMERIC; timestamps.len()],
        }
    }

    #[test]
    fn builds_and_concatenates_summary_columns() {
        let first = point_summary_columns_from_parts(
            "A",
            &[2, 128],
            vec![
                column("A", &[0, 10], &[1.0, 2.0]),
                column("A", &[0, 10], &[5.0, 6.0]),
            ],
        )
        .expect("valid summary columns");
        assert_eq!(
            first.summaries.iter().map(|(t, _)| *t).collect::<Vec<_>>(),
            vec![SummaryType::Average, SummaryType::Count]
        );
        // 種別の順が異なる PointSummaryColumns でも等価とみなす（Python 版と一致）
        let reordered = point_summary_columns_from_parts(
            "A",
            &[128, 2],
            vec![
                column("A", &[0, 10], &[5.0, 6.0]),
                column("A", &[0, 10], &[1.0, 2.0]),
            ],
        )
        .expect("valid summary columns");
        assert_eq!(first, reordered);
        // 2 番目のチャンクは種別の順が異なってもよい
        let second = point_summary_columns_from_parts(
            "A",
            &[128, 2],
            vec![column("A", &[20], &[7.0]), column("A", &[20], &[3.0])],
        )
        .expect("valid summary columns");
        let combined = concat_point_summary_columns(&[first, second]).expect("concat");
        assert_eq!(combined.point_name, "A");
        assert_eq!(combined.summaries[0].0, SummaryType::Average);
        assert_eq!(combined.summaries[0].1.timestamps_us, vec![0, 10, 20]);
        assert_eq!(combined.summaries[0].1.values, vec![1.0, 2.0, 3.0]);
        assert_eq!(combined.summaries[1].0, SummaryType::Count);
        assert_eq!(combined.summaries[1].1.values, vec![5.0, 6.0, 7.0]);
    }

    #[test]
    fn groups_summary_batch_entries() {
        let names = ["A", "A", "B", "B", "B", "B"];
        let keys = [2, 8, 2, 8, 2, 8];
        let groups = plan_summary_entry_groups(&names, &keys).expect("valid entries");
        assert_eq!(
            groups
                .iter()
                .map(|group| (group.start, group.end))
                .collect::<Vec<_>>(),
            vec![(0, 2), (2, 4), (4, 6)]
        );
        assert_eq!(
            groups[0].summary_types,
            vec![SummaryType::Average, SummaryType::Maximum]
        );
        assert!(plan_summary_entry_groups(&names, &keys[..5]).is_err());
        assert!(plan_summary_entry_groups(&["A"], &[3]).is_err());
        assert!(
            plan_summary_entry_groups::<&str>(&[], &[])
                .expect("empty")
                .is_empty()
        );

        let mut offsets = Vec::new();
        for offset in [0_i64, 1, 3, 3] {
            offsets.extend_from_slice(&offset.to_le_bytes());
        }
        let mut timestamps = Vec::new();
        let mut values = Vec::new();
        for (ts, value) in [(0_i64, 1.0_f64), (10, 2.0), (20, 3.0)] {
            timestamps.extend_from_slice(&ts.to_le_bytes());
            values.extend_from_slice(&value.to_le_bytes());
        }
        let decoded = point_summary_columns_batch_from_le_bytes(
            &["A", "A", "B"],
            &[2, 128, 2],
            &offsets,
            &timestamps,
            &values,
            &[COLUMN_QUALITY_GOOD; 3],
            &[COLUMN_FLAG_NUMERIC; 3],
        )
        .expect("valid batch");
        assert_eq!(decoded.len(), 2);
        assert_eq!(decoded[0].point_name, "A");
        assert_eq!(decoded[0].summaries[1].0, SummaryType::Count);
        assert_eq!(decoded[0].summaries[1].1.timestamps_us, vec![10, 20]);
        assert_eq!(decoded[1].summaries[0].1.point_name, "B");
        assert!(decoded[1].summaries[0].1.timestamps_us.is_empty());
    }

    #[test]
    fn rejects_invalid_summary_columns() {
        assert!(point_summary_columns_from_parts("A", &[2], vec![]).is_err());
        assert!(point_summary_columns_from_parts("A", &[3], vec![column("A", &[], &[])]).is_err());
        assert!(
            point_summary_columns_from_parts(
                "A",
                &[2, 2],
                vec![column("A", &[], &[]), column("A", &[], &[])]
            )
            .is_err()
        );
        assert!(point_summary_columns_from_parts("A", &[2], vec![column("B", &[], &[])]).is_err());
        assert!(concat_point_summary_columns(&[]).is_err());
        let a = point_summary_columns_from_parts("A", &[2], vec![column("A", &[0], &[1.0])])
            .expect("valid");
        let b = point_summary_columns_from_parts("B", &[2], vec![column("B", &[0], &[1.0])])
            .expect("valid");
        let a_count =
            point_summary_columns_from_parts("A", &[128], vec![column("A", &[0], &[1.0])])
                .expect("valid");
        assert!(concat_point_summary_columns(&[a.clone(), b]).is_err());
        assert!(concat_point_summary_columns(&[a, a_count]).is_err());

        // 先頭チャンクの重複種別は拒否する
        assert!(
            plan_summary_columns_concat([
                ("A", &[SummaryType::Average, SummaryType::Average][..]),
                ("A", &[SummaryType::Average, SummaryType::Count][..]),
            ])
            .is_err()
        );
        // 内側列の point_name 不一致も concat で拒否する
        let bad_inner = PointSummaryColumns {
            point_name: "A".to_owned(),
            summaries: vec![(SummaryType::Average, column("OTHER", &[0], &[1.0]))],
        };
        assert!(concat_point_summary_columns(&[bad_inner]).is_err());
    }

    #[test]
    fn packs_numeric_and_non_numeric_entries() {
        let cols = point_columns_from_parts(
            "Plant.Flow",
            &[0.0, 1.5, 2.0],
            &[Some(10.5), None, Some(20.0)],
            &[192, 0, 64 | 24 | 32_768],
        )
        .expect("valid entries");
        assert_eq!(cols.len(), 3);
        assert_eq!(cols.timestamps_us, vec![0, 1_500_000, 2_000_000]);
        assert_eq!(cols.values[0], 10.5);
        assert!(cols.values[1].is_nan());
        assert_eq!(cols.values[2], 20.0);
        assert_eq!(
            cols.qualities,
            vec![
                COLUMN_QUALITY_GOOD,
                COLUMN_QUALITY_BAD,
                COLUMN_QUALITY_QUESTIONABLE
            ]
        );
        assert_eq!(
            cols.flags,
            vec![
                COLUMN_FLAG_NUMERIC,
                0,
                COLUMN_FLAG_NUMERIC | COLUMN_FLAG_SUBSTITUTED | COLUMN_FLAG_ANNOTATED
            ]
        );
        assert_eq!(cols, cols.clone());
    }

    #[test]
    fn rejects_mismatched_lengths() {
        assert!(point_columns_from_parts("A", &[0.0], &[], &[192]).is_err());
    }

    #[test]
    fn slices_reverses_and_concatenates_columns() {
        let a = point_columns_from_parts("Plant.Flow", &[0.0, 1.0], &[Some(1.0), None], &[192, 0])
            .expect("chunk a");
        let b = point_columns_from_parts("Plant.Flow", &[2.0], &[Some(3.0)], &[192]).expect("b");
        let combined = concat_point_columns(&[a.clone(), b]).expect("concat");
        assert_eq!(combined.len(), 3);
        assert_eq!(combined.timestamps_us, vec![0, 1_000_000, 2_000_000]);
        assert_eq!(slice_point_columns(&combined, 0, 2), Ok(a));
        assert!(slice_point_columns(&combined, 2, 1).is_err());
        assert!(slice_point_columns(&combined, 0, 4).is_err());
        assert!(concat_point_columns(&[]).is_err());

        let rev = reverse_point_columns(&combined);
        assert_eq!(rev.point_name, "Plant.Flow");
        assert_eq!(rev.timestamps_us, vec![2_000_000, 1_000_000, 0]);
        assert_eq!(rev.values[0], 3.0);
        assert!(rev.values[1].is_nan());
        assert_eq!(rev.values[2], 1.0);
        assert_eq!(
            rev.qualities,
            vec![COLUMN_QUALITY_GOOD, COLUMN_QUALITY_BAD, COLUMN_QUALITY_GOOD]
        );
        assert_eq!(rev.flags, vec![COLUMN_FLAG_NUMERIC, 0, COLUMN_FLAG_NUMERIC]);
        assert_eq!(reverse_point_columns(&rev), combined);

        let other = point_columns_from_parts("Other", &[0.0], &[Some(1.0)], &[192]).expect("other");
        assert!(concat_point_columns(&[combined, other]).is_err());
    }

    #[test]
    fn decodes_csr_batch_and_rejects_invalid_offsets() {
        let offsets: Vec<u8> = [0_i64, 0, 2, 2, 3]
            .into_iter()
            .flat_map(i64::to_le_bytes)
            .collect();
        let ts: Vec<u8> = [0_i64, 1_500_000, -500_000]
            .into_iter()
            .flat_map(i64::to_le_bytes)
            .collect();
        let vals: Vec<u8> = [10.5_f64, 999.0, -3.25]
            .into_iter()
            .flat_map(f64::to_le_bytes)
            .collect();
        let qs = [
            COLUMN_QUALITY_GOOD,
            COLUMN_QUALITY_BAD,
            COLUMN_QUALITY_QUESTIONABLE,
        ];
        let fs = [
            COLUMN_FLAG_NUMERIC,
            0,
            COLUMN_FLAG_NUMERIC | COLUMN_FLAG_SUBSTITUTED,
        ];
        let batch = point_columns_batch_from_le_bytes(
            &["Empty1", "Flow", "Empty2", "Temp"],
            &offsets,
            &ts,
            &vals,
            &qs,
            &fs,
        )
        .expect("valid batch");
        assert_eq!(batch.len(), 4);
        assert!(batch[0].is_empty());
        assert_eq!(batch[1].point_name, "Flow");
        assert_eq!(batch[1].timestamps_us, vec![0, 1_500_000]);
        assert_eq!(batch[1].values[0], 10.5);
        assert!(batch[1].values[1].is_nan());
        assert!(batch[2].is_empty());
        assert_eq!(batch[3].point_name, "Temp");
        assert_eq!(batch[3].values, vec![-3.25]);

        // 不正オフセット系
        assert!(point_columns_batch_from_le_bytes(&["A"], &[0, 1, 2], &[], &[], &[], &[]).is_err());
        let bad_first: Vec<u8> = [1_i64, 1].into_iter().flat_map(i64::to_le_bytes).collect();
        assert!(point_columns_batch_from_le_bytes(&["A"], &bad_first, &[], &[], &[], &[]).is_err());
        let decreasing: Vec<u8> = [0_i64, 2, 1]
            .into_iter()
            .flat_map(i64::to_le_bytes)
            .collect();
        assert!(
            point_columns_batch_from_le_bytes(
                &["A", "B"],
                &decreasing,
                &ts[..8],
                &vals[..8],
                &qs[..1],
                &fs[..1]
            )
            .is_err()
        );
    }
}
