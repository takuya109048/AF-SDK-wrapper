//! AF SDK の値・規則に関わる純粋な処理（列挙型の数値、サマリー種別のフラグ、AF のパス、引数の検査）。
//!
//! 数値は AF SDK のリファレンスに記載の値（`fakes/afsdk/README.md` の「列挙型（リファレンス記載の値）」）。

use crate::errors::CoreError;
use crate::types::{
    BoundaryType, CalculationBasis, PointType, RetrievalMode, SummaryType, TimestampCalculation,
};

impl PointType {
    /// `PIPointType` の数値から `PointType` を求める。未知の数値は `CoreError::InvalidArgument`。
    pub fn from_af_code(code: i64) -> Result<Self, CoreError> {
        Ok(match code {
            0 => Self::Null,
            6 => Self::Int16,
            8 => Self::Int32,
            11 => Self::Float16,
            12 => Self::Float32,
            13 => Self::Float64,
            101 => Self::Digital,
            102 => Self::Blob,
            104 => Self::Timestamp,
            105 => Self::String,
            other => {
                return Err(CoreError::InvalidArgument(format!(
                    "unknown PIPointType value: {other}"
                )));
            }
        })
    }
}

impl SummaryType {
    /// `AFSummaryTypes` のフラグの値。
    #[must_use]
    pub const fn af_flag(self) -> i64 {
        match self {
            Self::Total => 1,
            Self::Average => 2,
            Self::Minimum => 4,
            Self::Maximum => 8,
            Self::Range => 16,
            Self::StdDev => 32,
            Self::PopulationStdDev => 64,
            Self::Count => 128,
            Self::PercentGood => 8192,
        }
    }

    /// `AFSummaryTypes` の 1 つのフラグの値から `SummaryType` を求める。それ以外は `CoreError::InvalidArgument`。
    pub fn from_af_flag(flag: i64) -> Result<Self, CoreError> {
        const ALL: [SummaryType; 9] = [
            SummaryType::Total,
            SummaryType::Average,
            SummaryType::Minimum,
            SummaryType::Maximum,
            SummaryType::Range,
            SummaryType::StdDev,
            SummaryType::PopulationStdDev,
            SummaryType::Count,
            SummaryType::PercentGood,
        ];
        ALL.into_iter()
            .find(|member| member.af_flag() == flag)
            .ok_or_else(|| {
                CoreError::InvalidArgument(format!("unknown AFSummaryTypes flag: {flag}"))
            })
    }
}

/// サマリー種別の集合を `AFSummaryTypes` のフラグに合成する（ビット和）。空なら `CoreError::InvalidArgument`。
pub fn summary_types_af_flags(types: &[SummaryType]) -> Result<i64, CoreError> {
    if types.is_empty() {
        return Err(CoreError::InvalidArgument(
            "summary_types must not be empty".to_owned(),
        ));
    }
    Ok(types
        .iter()
        .fold(0, |flags, member| flags | member.af_flag()))
}

impl CalculationBasis {
    /// `AFCalculationBasis` の数値。
    #[must_use]
    pub const fn af_code(self) -> i64 {
        match self {
            Self::TimeWeighted => 0,
            Self::EventWeighted => 1,
            Self::TimeWeightedContinuous => 2,
            Self::TimeWeightedDiscrete => 3,
            Self::EventWeightedExcludeMostRecentEvent => 4,
            Self::EventWeightedExcludeEarliestEvent => 5,
            Self::EventWeightedIncludeBothEnds => 6,
        }
    }
}

impl TimestampCalculation {
    /// `AFTimestampCalculation` の数値。
    #[must_use]
    pub const fn af_code(self) -> i64 {
        match self {
            Self::Auto => 0,
            Self::EarliestTime => 1,
            Self::MostRecentTime => 2,
        }
    }
}

impl BoundaryType {
    /// `AFBoundaryType` の数値。
    #[must_use]
    pub const fn af_code(self) -> i64 {
        match self {
            Self::Inside => 0,
            Self::Outside => 1,
            Self::Interpolated => 2,
        }
    }
}

impl RetrievalMode {
    /// `AFRetrievalMode` の数値。
    #[must_use]
    pub const fn af_code(self) -> i64 {
        match self {
            Self::Auto => 0,
            Self::AtOrBefore => 1,
            Self::AtOrAfter => 2,
            Self::Exact => 4,
            Self::Before => 6,
            Self::After => 7,
        }
    }
}

/// AF データベースからの相対パスの区切り（要素は `\`、属性は `|`）で分けた各部分が、空でなく、
/// 先頭が `\`・`.`・`|` でないかを検査する。
fn check_relative(path: &str, separator: char, kind: &str) -> Result<(), CoreError> {
    if path.starts_with(['\\', '.', '|']) || path.split(separator).any(str::is_empty) {
        return Err(CoreError::InvalidArgument(format!(
            "invalid {kind} path: '{path}'"
        )));
    }
    Ok(())
}

/// 要素のパス（`Area1\Pump01`）を検査する。
pub fn check_element_path(path: &str) -> Result<(), CoreError> {
    check_relative(path, '\\', "element")?;
    if path.contains('|') {
        return Err(CoreError::InvalidArgument(format!(
            "element path must not contain '|': '{path}'"
        )));
    }
    Ok(())
}

/// 属性のパス（`Area1\Pump01|Flow|High Limit`）を、要素のパスと属性のパスに分けて検査する。
pub fn split_attribute_path(path: &str) -> Result<(&str, &str), CoreError> {
    let Some((element, attribute)) = path
        .split_once('|')
        .filter(|(_, attribute)| !attribute.is_empty())
    else {
        return Err(CoreError::InvalidArgument(format!(
            "attribute path must be 'element|attribute': '{path}'"
        )));
    };
    check_relative(attribute, '|', "attribute")?;
    check_element_path(element)?;
    Ok((element, attribute))
}

/// 正の値であることを検査する（`count`・`page_size` など）。
pub fn check_positive(name: &str, value: i64) -> Result<(), CoreError> {
    if value <= 0 {
        return Err(CoreError::InvalidArgument(format!(
            "{name} must be positive"
        )));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn point_type_codes_round_trip() {
        assert_eq!(PointType::from_af_code(12), Ok(PointType::Float32));
        assert_eq!(PointType::from_af_code(105), Ok(PointType::String));
        assert!(PointType::from_af_code(7).is_err());
    }

    #[test]
    fn summary_flags_combine_and_split() {
        let flags = summary_types_af_flags(&[SummaryType::Total, SummaryType::PercentGood]);
        assert_eq!(flags, Ok(8193));
        assert_eq!(SummaryType::from_af_flag(128), Ok(SummaryType::Count));
        assert!(SummaryType::from_af_flag(3).is_err());
        assert!(summary_types_af_flags(&[]).is_err());
    }

    #[test]
    fn enum_codes_match_reference() {
        assert_eq!(CalculationBasis::EventWeightedIncludeBothEnds.af_code(), 6);
        assert_eq!(TimestampCalculation::MostRecentTime.af_code(), 2);
        assert_eq!(BoundaryType::Interpolated.af_code(), 2);
        assert_eq!(RetrievalMode::Exact.af_code(), 4);
        assert_eq!(RetrievalMode::After.af_code(), 7);
    }

    #[test]
    fn paths_are_checked() {
        assert_eq!(check_element_path("Area1\\Pump01"), Ok(()));
        assert!(check_element_path("..\\Area1").is_err());
        assert!(check_element_path("Area1\\").is_err());
        assert!(check_element_path("Area1|Flow").is_err());
        assert_eq!(
            split_attribute_path("Area1\\Pump01|Flow|High Limit"),
            Ok(("Area1\\Pump01", "Flow|High Limit"))
        );
        assert!(split_attribute_path("Area1\\Pump01").is_err());
        assert!(split_attribute_path("Area1\\Pump01|").is_err());
        assert!(split_attribute_path("Area1\\Pump01|Flow|").is_err());
    }

    #[test]
    fn positive_values_are_checked() {
        assert_eq!(check_positive("count", 1), Ok(()));
        assert_eq!(
            check_positive("count", 0),
            Err(CoreError::InvalidArgument(
                "count must be positive".to_owned()
            ))
        );
    }
}
