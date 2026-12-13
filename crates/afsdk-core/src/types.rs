//! ラッパーのデータ型（AF SDK に依存しない値オブジェクト）。
//!
//! `src/afsdk_wrapper/core/types.py` と 1 対 1 に対応する。

use std::collections::BTreeMap;

use crate::errors::CoreError;

/// UNIX エポック（1970-01-01T00:00:00Z）からの経過マイクロ秒で表す UTC 時刻。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct UtcTimestamp(i64);

impl UtcTimestamp {
    /// UNIX エポックからのマイクロ秒から UTC 時刻を作る。
    #[must_use]
    pub const fn from_micros(micros_since_epoch: i64) -> Self {
        Self(micros_since_epoch)
    }

    /// UNIX エポックからの経過マイクロ秒を返す。
    #[must_use]
    pub const fn as_micros(self) -> i64 {
        self.0
    }

    /// UNIX エポックからの秒（AF SDK の `AFTime.UtcSeconds`）を、マイクロ秒に丸めて UTC 時刻を作る。
    ///
    /// 丸めは偶数丸め（Python の `round()` と同じ）。有限でない値と、マイクロ秒が `i64` に
    /// 収まらない値は `CoreError::InvalidArgument`。
    pub fn from_seconds(seconds: f64) -> Result<Self, CoreError> {
        let micros = (seconds * 1_000_000.0).round_ties_even();
        // i64::MAX は f64 で正確に表せないため、2^63 未満であることを確かめる
        const LIMIT: f64 = 9_223_372_036_854_775_808.0;
        if !micros.is_finite() || !(-LIMIT..LIMIT).contains(&micros) {
            return Err(CoreError::InvalidArgument(format!(
                "UTC seconds out of range: {seconds}"
            )));
        }
        #[allow(clippy::cast_possible_truncation)]
        Ok(Self(micros as i64))
    }

    /// UNIX エポックからの秒（`AFTime(Double)` に渡す値）を返す。
    ///
    /// Python の `timedelta.total_seconds()` と同じく、マイクロ秒を 10^6 で割った値を最も近い
    /// `f64`（偶数丸め）に丸める。
    #[must_use]
    pub fn as_seconds(self) -> f64 {
        micros_to_seconds(i128::from(self.0))
    }

    /// Python の `datetime` の範囲（1 年 1 月 1 日〜9999 年 12 月 31 日）に収まるか検査する。
    ///
    /// 暦の日時への分解を行わず範囲だけを確認する。範囲外は [`CoreError::InvalidArgument`]。
    pub fn check_civil_range(self) -> Result<(), CoreError> {
        if !(MIN_CIVIL_MICROS..=MAX_CIVIL_MICROS).contains(&self.0) {
            return Err(CoreError::InvalidArgument(format!(
                "time out of range: {} microseconds from the epoch",
                self.0
            )));
        }
        Ok(())
    }

    /// UTC の暦の日時（年・月・日・時・分・秒・マイクロ秒）に分解する。
    ///
    /// Python の `datetime` と同じく、年は 1〜9999 に限る（範囲外は `CoreError::InvalidArgument`）。
    pub fn to_civil(self) -> Result<CivilDateTime, CoreError> {
        const MICROS_PER_DAY: i64 = 86_400_000_000;
        self.check_civil_range()?;
        let days = self.0.div_euclid(MICROS_PER_DAY);
        let of_day = self.0.rem_euclid(MICROS_PER_DAY);
        let (year, month, day) = civil_from_days(days);
        let seconds = of_day / 1_000_000;
        // 範囲の検査の後なので、どの値も各型に収まる
        #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
        Ok(CivilDateTime {
            year: year as u16,
            month,
            day,
            hour: (seconds / 3600) as u8,
            minute: (seconds / 60 % 60) as u8,
            second: (seconds % 60) as u8,
            microsecond: (of_day % 1_000_000) as u32,
        })
    }
}

/// 任意のマイクロ秒（`i128`）を単一丸めの IEEE 754 `f64` 秒（偶数丸め）に変換する。
///
/// Python の `timedelta.total_seconds()`（`int / 1_000_000` の単一丸め）と `timedelta.min`〜`timedelta.max`
/// 全域でビット単位で一致する。
#[must_use]
pub fn micros_to_seconds(micros: i128) -> f64 {
    const MICROS_PER_SEC: u128 = 1_000_000;
    const EXACT_F64_MAX: u128 = 1_u128 << 53;

    if micros == 0 {
        return 0.0;
    }
    let negative = micros < 0;
    let abs = micros.unsigned_abs();
    if abs <= EXACT_F64_MAX {
        #[allow(clippy::cast_precision_loss)]
        return micros as f64 / 1_000_000.0;
    }

    // `abs > 2^53` のため `int_part = abs / 10^6 >= 2^33`。`exp = floor(log2(abs / 10^6))` を正確に得る。
    let int_part = abs / MICROS_PER_SEC;
    let mut exp = 127_u32 - int_part.leading_zeros();
    let (mut q, rem, denom) = if exp <= 52 {
        let shift = 52 - exp;
        let num = abs << shift;
        (num / MICROS_PER_SEC, num % MICROS_PER_SEC, MICROS_PER_SEC)
    } else {
        let shift = exp - 52;
        let d = MICROS_PER_SEC << shift;
        (abs / d, abs % d, d)
    };

    // 偶数丸め（round-to-nearest-even）
    let twice_rem = rem << 1;
    if twice_rem > denom || (twice_rem == denom && (q & 1) != 0) {
        q += 1;
    }
    if q == EXACT_F64_MAX {
        q >>= 1;
        exp += 1;
    }

    let sign_bit = u64::from(negative) << 63;
    let exp_bits = u64::from(exp + 1023) << 52;
    #[allow(clippy::cast_possible_truncation)]
    let frac_bits = (q as u64) & ((1_u64 << 52) - 1);
    f64::from_bits(sign_bit | exp_bits | frac_bits)
}

/// `0001-01-01T00:00:00Z` の UNIX エポックからのマイクロ秒（Python の `datetime.min`）。
const MIN_CIVIL_MICROS: i64 = -62_135_596_800_000_000;
/// `9999-12-31T23:59:59.999999Z` の UNIX エポックからのマイクロ秒（Python の `datetime.max`）。
const MAX_CIVIL_MICROS: i64 = 253_402_300_799_999_999;

/// UTC の暦の日時（`UtcTimestamp::to_civil` の結果）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CivilDateTime {
    pub year: u16,
    pub month: u8,
    pub day: u8,
    pub hour: u8,
    pub minute: u8,
    pub second: u8,
    pub microsecond: u32,
}

/// 1970-01-01 からの日数を先発グレゴリオ暦の年月日にする（H. Hinnant の civil_from_days）。
#[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
fn civil_from_days(days: i64) -> (i64, u8, u8) {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = (doy - (153 * mp + 2) / 5 + 1) as u8;
    let month = if mp < 10 { mp + 3 } else { mp - 9 } as u8;
    let year = yoe + era * 400 + i64::from(month <= 2);
    (year, month, day)
}

/// 値の品質。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Quality {
    Good,
    Questionable,
    Bad,
}

/// 値の状態から求めた品質とフラグ。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct StatusFlags {
    pub quality: Quality,
    pub substituted: bool,
    pub annotated: bool,
}

/// デジタルステート（SYSTEM デジタルステートを含む）。
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct DigitalState {
    pub name: String,
    pub code: i64,
}

/// `PIValue.value` が取りうる値の型。
#[derive(Debug, Clone, PartialEq)]
pub enum PIValueData {
    Float(f64),
    Int(i64),
    String(String),
    Bool(bool),
    DigitalState(DigitalState),
}

/// 時系列の 1 値。
#[derive(Debug, Clone, PartialEq)]
pub struct PIValue {
    pub timestamp: UtcTimestamp,
    pub value: PIValueData,
    pub quality: Quality,
    pub substituted: bool,
    pub annotated: bool,
}

impl PIValue {
    /// 既定の状態（`Quality::Good`, `substituted: false`, `annotated: false`）で `PIValue` を作る。
    #[must_use]
    pub const fn new(timestamp: UtcTimestamp, value: PIValueData) -> Self {
        Self {
            timestamp,
            value,
            quality: Quality::Good,
            substituted: false,
            annotated: false,
        }
    }
}

/// PI Point のデータ型（AF SDK の `PIPointType` に対応）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum PointType {
    Null,
    Int16,
    Int32,
    Float16,
    Float32,
    Float64,
    Digital,
    Timestamp,
    String,
    Blob,
}

/// PI Point の情報。
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PointInfo {
    pub name: String,
    pub point_type: PointType,
    pub step: bool,
}

/// 1 つの PI Point の単一値。
#[derive(Debug, Clone, PartialEq)]
pub struct PointValue {
    pub point_name: String,
    pub value: PIValue,
}

/// AF の要素の情報（`path` は完全なパス）。
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct ElementInfo {
    pub name: String,
    pub path: String,
    pub description: String,
    pub has_children: bool,
}

/// AF の属性の情報（`pi_point` は PI Point データ参照のタグ名）。
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct AttributeInfo {
    pub name: String,
    pub path: String,
    pub description: String,
    pub has_children: bool,
    pub pi_point: Option<String>,
}

/// AF の属性の値（値が null の属性では `value` が `None`）。
#[derive(Debug, Clone, PartialEq)]
pub struct AttributeValue {
    pub attribute_path: String,
    pub value: Option<PIValue>,
}

/// 1 つの PI Point の値の列。
#[derive(Debug, Clone, PartialEq)]
pub struct PointValues {
    pub point_name: String,
    pub values: Vec<PIValue>,
}

/// サマリーの種別。複数指定は `BTreeSet<SummaryType>` で表す。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum SummaryType {
    Total,
    Average,
    Minimum,
    Maximum,
    Range,
    StdDev,
    PopulationStdDev,
    Count,
    PercentGood,
}

/// 1 つの PI Point のサマリー。`summaries` は種別ごとの値の列。
#[derive(Debug, Clone, PartialEq)]
pub struct PointSummaries {
    pub point_name: String,
    pub summaries: BTreeMap<SummaryType, Vec<PIValue>>,
}

/// PI Point 単位の失敗の種類。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum PointErrorKind {
    NotFound,
    DataError,
}

/// PI Point 単位の失敗。
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PointError {
    pub point_name: String,
    pub kind: PointErrorKind,
    pub message: String,
}

/// 単一値の取得結果（Python 版の `PointValue | PointError` に対応）。
pub type ValueResult = Result<PointValue, PointError>;

/// 値の取得結果（Python 版の `PointValues | PointError` に対応）。
pub type ValuesResult = Result<PointValues, PointError>;

/// サマリーの取得結果（Python 版の `PointSummaries | PointError` に対応）。
pub type SummariesResult = Result<PointSummaries, PointError>;

/// サマリーの計算方法（AF SDK の `AFCalculationBasis` に対応）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum CalculationBasis {
    TimeWeighted,
    EventWeighted,
    TimeWeightedContinuous,
    TimeWeightedDiscrete,
    EventWeightedExcludeMostRecentEvent,
    EventWeightedExcludeEarliestEvent,
    EventWeightedIncludeBothEnds,
}

impl CalculationBasis {
    /// イベント重み付けの計算方法か（区間が 1 つだけの呼び出しで両端のイベントの扱いが変わる）。
    #[must_use]
    pub const fn is_event_weighted(self) -> bool {
        matches!(
            self,
            Self::EventWeighted
                | Self::EventWeightedExcludeMostRecentEvent
                | Self::EventWeightedExcludeEarliestEvent
                | Self::EventWeightedIncludeBothEnds
        )
    }
}

/// サマリーのタイムスタンプの決め方（AF SDK の `AFTimestampCalculation` に対応）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum TimestampCalculation {
    Auto,
    EarliestTime,
    MostRecentTime,
}

/// 記録値の範囲の端の扱い（AF SDK の `AFBoundaryType` に対応）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum BoundaryType {
    Inside,
    Outside,
    Interpolated,
}

/// 単一記録値の取得モード（AF SDK の `AFRetrievalMode` に対応）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum RetrievalMode {
    Auto,
    AtOrBefore,
    AtOrAfter,
    Exact,
    Before,
    After,
}

/// 一括取得のページング方法（AF SDK の `PIPageType` に対応）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum PageType {
    TagCount,
    EventCount,
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;

    use super::*;

    #[test]
    fn pi_value_new_sets_defaults() {
        let ts = UtcTimestamp::from_micros(1_767_225_600_000_000);
        let value = PIValue::new(ts, PIValueData::Float(1.5));
        assert_eq!(value.timestamp.as_micros(), 1_767_225_600_000_000);
        assert_eq!(value.quality, Quality::Good);
        assert!(!value.substituted);
        assert!(!value.annotated);
    }

    #[test]
    fn digital_state_value_equality() {
        let ts = UtcTimestamp::from_micros(0);
        let a = PIValue {
            timestamp: ts,
            value: PIValueData::DigitalState(DigitalState {
                name: "No Data".to_owned(),
                code: 248,
            }),
            quality: Quality::Bad,
            substituted: false,
            annotated: false,
        };
        let b = PIValue {
            timestamp: ts,
            value: PIValueData::DigitalState(DigitalState {
                name: "No Data".to_owned(),
                code: 248,
            }),
            quality: Quality::Bad,
            substituted: false,
            annotated: false,
        };
        assert_eq!(a, b);
    }

    #[test]
    fn summary_type_works_in_btreeset_and_btreemap() {
        let mut set = BTreeSet::new();
        set.insert(SummaryType::Maximum);
        set.insert(SummaryType::Average);
        set.insert(SummaryType::Average);
        assert_eq!(set.len(), 2);

        let mut map = BTreeMap::new();
        map.insert(SummaryType::Total, vec![]);
        let summaries = PointSummaries {
            point_name: "Plant.Flow".to_owned(),
            summaries: map,
        };
        assert!(summaries.summaries.contains_key(&SummaryType::Total));
    }

    #[test]
    fn attribute_value_may_be_null() {
        let info = AttributeInfo {
            name: "Flow".to_owned(),
            path: "\\\\AF01\\Plant\\Pump01|Flow".to_owned(),
            description: String::new(),
            has_children: false,
            pi_point: Some("Plant.Flow".to_owned()),
        };
        let empty = AttributeValue {
            attribute_path: info.path.clone(),
            value: None,
        };
        assert!(empty.value.is_none());
        assert_eq!(info.pi_point.as_deref(), Some("Plant.Flow"));
    }

    #[test]
    fn micros_to_seconds_matches_python_total_seconds_at_extremes() {
        assert_eq!(micros_to_seconds(0).to_bits(), 0.0_f64.to_bits());
        assert_eq!(micros_to_seconds(1), 1e-6);
        assert_eq!(micros_to_seconds(-1), -1e-6);
        // Python timedelta.max = 999_999_999 days, 86399 s, 999_999 us
        assert_eq!(
            micros_to_seconds(86_399_999_999_999_999_999).to_bits(),
            86_400_000_000_000.0_f64.to_bits()
        );
        // Python timedelta.min = -999_999_999 days (二段階丸めだと .98 にずれる)
        assert_eq!(
            micros_to_seconds(-86_399_999_913_600_000_000).to_bits(),
            (-86_399_999_913_600.0_f64).to_bits()
        );
        // exp > 52 の領域（i128 の極値でもパニックせず有限値を返す）
        assert!(micros_to_seconds(i128::MAX).is_finite());
        assert!(micros_to_seconds(i128::MIN).is_finite());
    }
}
