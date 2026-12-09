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

/// リトルエンディアンの連続バイト列（`i64` / `f64` / `u8` / `u8`）を検証して [`PointColumns`] を組み立てる。
///
/// 将来の C# ブリッジ DLL 等から O(1) で一括転送されたバッファを安全に受け取るための純粋関数。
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

    Ok(PointColumns {
        point_name: point_name.into(),
        timestamps_us,
        values,
        qualities: qualities_bytes.to_vec(),
        flags: flags_bytes.to_vec(),
    })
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
}
