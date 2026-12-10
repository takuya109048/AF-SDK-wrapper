//! core の列挙型と AF SDK の列挙型の値（リファレンスに記載の数値）の対応。
//!
//! adapters は .NET の列挙型から取り出した数値を渡し、AF SDK に渡す列挙型は
//! ここで求めた数値から作る（`src/afsdk_wrapper/core/README.md` の「純粋関数」）。
//! 値の出典は AF SDK のリファレンスの各列挙型のページ（`PIPointType`・`AFSummaryTypes`・
//! `AFCalculationBasis`・`AFTimestampCalculation`・`AFBoundaryType`・`AFRetrievalMode`）。

use crate::errors::CoreError;
use crate::types::{
    BoundaryType, CalculationBasis, PageType, PointType, RetrievalMode, SummaryType,
    TimestampCalculation,
};

impl PointType {
    /// すべてのメンバー。
    pub const ALL: [Self; 10] = [
        Self::Null,
        Self::Int16,
        Self::Int32,
        Self::Float16,
        Self::Float32,
        Self::Float64,
        Self::Digital,
        Self::Timestamp,
        Self::String,
        Self::Blob,
    ];

    /// AF SDK の `PIPointType` の値。
    #[must_use]
    pub const fn af_value(self) -> i64 {
        match self {
            Self::Null => 0,
            Self::Int16 => 6,
            Self::Int32 => 8,
            Self::Float16 => 11,
            Self::Float32 => 12,
            Self::Float64 => 13,
            Self::Digital => 101,
            Self::Blob => 102,
            Self::Timestamp => 104,
            Self::String => 105,
        }
    }

    /// AF SDK の `PIPointType` の値からメンバーを求める。
    ///
    /// # Errors
    ///
    /// 対応するメンバーがない値は `CoreError::InvalidArgument`。
    pub fn from_af_value(value: i64) -> Result<Self, CoreError> {
        Self::ALL
            .into_iter()
            .find(|member| member.af_value() == value)
            .ok_or_else(|| {
                CoreError::InvalidArgument(format!("unknown PIPointType value: {value}"))
            })
    }
}

impl SummaryType {
    /// すべてのメンバー。
    pub const ALL: [Self; 9] = [
        Self::Total,
        Self::Average,
        Self::Minimum,
        Self::Maximum,
        Self::Range,
        Self::StdDev,
        Self::PopulationStdDev,
        Self::Count,
        Self::PercentGood,
    ];

    /// AF SDK の `AFSummaryTypes` のフラグの値（1 ビット）。
    #[must_use]
    pub const fn af_value(self) -> i64 {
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

    /// AF SDK の `AFSummaryTypes` の 1 つのフラグの値からメンバーを求める。
    ///
    /// # Errors
    ///
    /// 対応するメンバーがない値（複数のフラグの合成、`None`、`TotalWithUOM` など）は
    /// `CoreError::InvalidArgument`。
    pub fn from_af_value(value: i64) -> Result<Self, CoreError> {
        Self::ALL
            .into_iter()
            .find(|member| member.af_value() == value)
            .ok_or_else(|| {
                CoreError::InvalidArgument(format!("unknown AFSummaryTypes value: {value}"))
            })
    }
}

/// サマリーの種別の集合を `AFSummaryTypes` のフラグの値（ビット和）に合成する。重複は 1 つとみなす。
///
/// # Errors
///
/// 空の集合は `CoreError::InvalidArgument`。
pub fn summary_types_af_value<I>(types: I) -> Result<i64, CoreError>
where
    I: IntoIterator<Item = SummaryType>,
{
    let mut iter = types.into_iter().peekable();
    if iter.peek().is_none() {
        return Err(CoreError::InvalidArgument(
            "summary_types must not be empty".to_owned(),
        ));
    }
    Ok(iter.fold(0, |bits, member| bits | member.af_value()))
}

/// サマリーの結果のキー（`AFSummaryTypes` の 1 つのフラグの値）の列を `SummaryType` の列にする。
///
/// # Errors
///
/// 対応するメンバーがない値、または同じ種別の重複は `CoreError::InvalidArgument`。
pub fn summary_types_from_af_values(values: &[i64]) -> Result<Vec<SummaryType>, CoreError> {
    let mut members: Vec<SummaryType> = Vec::with_capacity(values.len());
    for &value in values {
        let member = SummaryType::from_af_value(value)?;
        if members.contains(&member) {
            return Err(CoreError::InvalidArgument(format!(
                "duplicate AFSummaryTypes value: {value}"
            )));
        }
        members.push(member);
    }
    Ok(members)
}

impl CalculationBasis {
    /// AF SDK の `AFCalculationBasis` の値。
    #[must_use]
    pub const fn af_value(self) -> i64 {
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
    /// AF SDK の `AFTimestampCalculation` の値。
    #[must_use]
    pub const fn af_value(self) -> i64 {
        match self {
            Self::Auto => 0,
            Self::EarliestTime => 1,
            Self::MostRecentTime => 2,
        }
    }
}

impl BoundaryType {
    /// AF SDK の `AFBoundaryType` の値。
    #[must_use]
    pub const fn af_value(self) -> i64 {
        match self {
            Self::Inside => 0,
            Self::Outside => 1,
            Self::Interpolated => 2,
        }
    }
}

impl RetrievalMode {
    /// AF SDK の `AFRetrievalMode` の値。
    #[must_use]
    pub const fn af_value(self) -> i64 {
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

impl PageType {
    /// AF SDK の `PIPageType` の値。
    #[must_use]
    pub const fn af_value(self) -> i64 {
        match self {
            Self::TagCount => 0,
            Self::EventCount => 2,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn point_type_round_trips_through_af_value() {
        for member in PointType::ALL {
            assert_eq!(PointType::from_af_value(member.af_value()), Ok(member));
        }
    }

    #[test]
    fn unknown_point_type_value_is_invalid_argument() {
        assert_eq!(
            PointType::from_af_value(7),
            Err(CoreError::InvalidArgument(
                "unknown PIPointType value: 7".to_owned()
            ))
        );
    }

    #[test]
    fn summary_type_values_are_distinct_bits() {
        let mut seen = 0;
        for member in SummaryType::ALL {
            let bit = member.af_value();
            assert_eq!(bit.count_ones(), 1);
            assert_eq!(seen & bit, 0);
            seen |= bit;
            assert_eq!(SummaryType::from_af_value(bit), Ok(member));
        }
    }

    #[test]
    fn summary_types_are_combined_and_empty_is_rejected() {
        assert_eq!(
            summary_types_af_value([SummaryType::Total, SummaryType::Average, SummaryType::Total]),
            Ok(3)
        );
        assert!(summary_types_af_value([]).is_err());
        assert!(SummaryType::from_af_value(3).is_err());
    }

    #[test]
    fn summary_result_keys_are_converted_and_duplicates_rejected() {
        assert_eq!(
            summary_types_from_af_values(&[8192, 1]),
            Ok(vec![SummaryType::PercentGood, SummaryType::Total])
        );
        assert_eq!(summary_types_from_af_values(&[]), Ok(vec![]));
        assert!(summary_types_from_af_values(&[1, 1]).is_err());
        assert!(summary_types_from_af_values(&[3]).is_err());
    }
}
