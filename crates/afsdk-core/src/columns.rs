//! 列指向の時系列データ表現（連続配列への変換・パック処理）。
//!
//! Python 側では Buffer Protocol（読み取り専用 1D `memoryview`）としてゼロコピー公開し、
//! 将来の .NET / C# ブリッジからの一括転送の受け皿とも同一のメモリレイアウトにする。

use crate::errors::CoreError;
use crate::ordering::HasPointName;
use crate::status::quality_from_status;
use crate::types::{PointError, Quality, UtcTimestamp};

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

#[cfg(test)]
mod tests {
    use super::*;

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
    fn slices_and_concatenates_columns() {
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
