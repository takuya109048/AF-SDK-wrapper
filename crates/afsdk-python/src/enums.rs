//! `afsdk_core` の列挙型を Python に公開する PyO3 クラス。
//!
//! Python の `enum.Enum` と互換の使い方ができるようにする（`crates/afsdk-python/README.md`）。
//! - メンバーはクラス属性（`Quality.GOOD`）で、Rust から返した値も同じオブジェクトになる（`is` で比べられる）
//! - `name` / `value` 属性、`Quality("good")` のような値からの生成、`<Quality.GOOD: 'good'>` 形式の repr
//! - 不変・ハッシュ可能（`dict` のキーや `frozenset` に使える）

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// `afsdk_core` の列挙型と、それを公開する PyO3 クラスを対応づけて定義する。
macro_rules! py_enum {
    (
        $(#[$doc:meta])*
        $name:ident => $core:ident {
            $($variant:ident => $core_variant:ident = $value:literal),+ $(,)?
        }
    ) => {
        $(#[$doc])*
        #[pyclass(frozen, eq, hash, from_py_object, module = "afsdk_wrapper.core")]
        #[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
        #[allow(non_camel_case_types, clippy::upper_case_acronyms)]
        pub enum $name {
            $($variant),+
        }

        impl $name {
            /// すべてのメンバー（定義順）。
            pub const MEMBERS: &'static [$name] = &[$($name::$variant),+];

            /// Python の `Enum` の `name` に当たるメンバー名。
            pub fn member_name(self) -> &'static str {
                match self {
                    $($name::$variant => stringify!($variant)),+
                }
            }

            /// Python の `Enum` の `value` に当たる文字列。
            pub fn member_value(self) -> &'static str {
                match self {
                    $($name::$variant => $value),+
                }
            }
        }

        impl From<$name> for afsdk_core::$core {
            fn from(member: $name) -> Self {
                match member {
                    $($name::$variant => afsdk_core::$core::$core_variant),+
                }
            }
        }

        impl From<afsdk_core::$core> for $name {
            fn from(member: afsdk_core::$core) -> Self {
                match member {
                    $(afsdk_core::$core::$core_variant => $name::$variant),+
                }
            }
        }

        #[pymethods]
        impl $name {
            /// 値（`value`）からメンバーを得る。該当しなければ `ValueError`。
            #[new]
            fn py_new(value: &str) -> PyResult<Self> {
                $name::MEMBERS
                    .iter()
                    .copied()
                    .find(|member| member.member_value() == value)
                    .ok_or_else(|| {
                        PyValueError::new_err(format!(
                            "'{value}' is not a valid {}",
                            stringify!($name)
                        ))
                    })
            }

            #[getter]
            fn name(&self) -> &'static str {
                self.member_name()
            }

            #[getter]
            fn value(&self) -> &'static str {
                self.member_value()
            }

            fn __repr__(&self) -> String {
                format!(
                    "<{}.{}: '{}'>",
                    stringify!($name),
                    self.member_name(),
                    self.member_value()
                )
            }

            fn __str__(&self) -> String {
                format!("{}.{}", stringify!($name), self.member_name())
            }
        }
    };
}

py_enum! {
    /// 値の品質。
    Quality => Quality {
        GOOD => Good = "good",
        QUESTIONABLE => Questionable = "questionable",
        BAD => Bad = "bad",
    }
}

py_enum! {
    /// PI Point のデータ型（AF SDK の PIPointType に対応）。
    PointType => PointType {
        NULL => Null = "null",
        INT16 => Int16 = "int16",
        INT32 => Int32 = "int32",
        FLOAT16 => Float16 = "float16",
        FLOAT32 => Float32 = "float32",
        FLOAT64 => Float64 = "float64",
        DIGITAL => Digital = "digital",
        TIMESTAMP => Timestamp = "timestamp",
        STRING => String = "string",
        BLOB => Blob = "blob",
    }
}

py_enum! {
    /// サマリーの種別。複数指定は `frozenset[SummaryType]` で表す。
    SummaryType => SummaryType {
        TOTAL => Total = "total",
        AVERAGE => Average = "average",
        MINIMUM => Minimum = "minimum",
        MAXIMUM => Maximum = "maximum",
        RANGE => Range = "range",
        STD_DEV => StdDev = "std_dev",
        POPULATION_STD_DEV => PopulationStdDev = "population_std_dev",
        COUNT => Count = "count",
        PERCENT_GOOD => PercentGood = "percent_good",
    }
}

py_enum! {
    /// PI Point 単位の失敗の種類。
    PointErrorKind => PointErrorKind {
        NOT_FOUND => NotFound = "not_found",
        DATA_ERROR => DataError = "data_error",
    }
}

py_enum! {
    /// サマリーの計算方法（AF SDK の AFCalculationBasis に対応）。
    CalculationBasis => CalculationBasis {
        TIME_WEIGHTED => TimeWeighted = "time_weighted",
        EVENT_WEIGHTED => EventWeighted = "event_weighted",
        TIME_WEIGHTED_CONTINUOUS => TimeWeightedContinuous = "time_weighted_continuous",
        TIME_WEIGHTED_DISCRETE => TimeWeightedDiscrete = "time_weighted_discrete",
        EVENT_WEIGHTED_EXCLUDE_MOST_RECENT_EVENT => EventWeightedExcludeMostRecentEvent
            = "event_weighted_exclude_most_recent_event",
        EVENT_WEIGHTED_EXCLUDE_EARLIEST_EVENT => EventWeightedExcludeEarliestEvent
            = "event_weighted_exclude_earliest_event",
        EVENT_WEIGHTED_INCLUDE_BOTH_ENDS => EventWeightedIncludeBothEnds
            = "event_weighted_include_both_ends",
    }
}

py_enum! {
    /// サマリーのタイムスタンプの決め方（AF SDK の AFTimestampCalculation に対応）。
    TimestampCalculation => TimestampCalculation {
        AUTO => Auto = "auto",
        EARLIEST_TIME => EarliestTime = "earliest_time",
        MOST_RECENT_TIME => MostRecentTime = "most_recent_time",
    }
}

py_enum! {
    /// 記録値の範囲の端の扱い（AF SDK の AFBoundaryType に対応）。
    BoundaryType => BoundaryType {
        INSIDE => Inside = "inside",
        OUTSIDE => Outside = "outside",
        INTERPOLATED => Interpolated = "interpolated",
    }
}

py_enum! {
    /// 単一記録値の取得モード（AF SDK の AFRetrievalMode に対応）。
    RetrievalMode => RetrievalMode {
        AUTO => Auto = "auto",
        AT_OR_BEFORE => AtOrBefore = "at_or_before",
        AT_OR_AFTER => AtOrAfter = "at_or_after",
        EXACT => Exact = "exact",
        BEFORE => Before = "before",
        AFTER => After = "after",
    }
}

py_enum! {
    /// 一括取得のページング方法（AF SDK の PIPageType に対応）。
    PageType => PageType {
        TAG_COUNT => TagCount = "tag_count",
        EVENT_COUNT => EventCount = "event_count",
    }
}

/// 列挙型のクラスをモジュールに登録する。
pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Quality>()?;
    module.add_class::<PointType>()?;
    module.add_class::<SummaryType>()?;
    module.add_class::<PointErrorKind>()?;
    module.add_class::<CalculationBasis>()?;
    module.add_class::<TimestampCalculation>()?;
    module.add_class::<BoundaryType>()?;
    module.add_class::<RetrievalMode>()?;
    module.add_class::<PageType>()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn members_round_trip_through_core_enums() {
        for &member in SummaryType::MEMBERS {
            let core: afsdk_core::SummaryType = member.into();
            assert_eq!(SummaryType::from(core), member);
        }
        for &member in RetrievalMode::MEMBERS {
            let core: afsdk_core::RetrievalMode = member.into();
            assert_eq!(RetrievalMode::from(core), member);
        }
        for &member in PageType::MEMBERS {
            let core: afsdk_core::PageType = member.into();
            assert_eq!(PageType::from(core), member);
        }
    }

    #[test]
    fn names_and_values_match_python_enum_conventions() {
        assert_eq!(Quality::GOOD.member_name(), "GOOD");
        assert_eq!(Quality::GOOD.member_value(), "good");
        assert_eq!(
            CalculationBasis::EVENT_WEIGHTED_INCLUDE_BOTH_ENDS.member_value(),
            "event_weighted_include_both_ends"
        );
        assert_eq!(PointErrorKind::NOT_FOUND.member_value(), "not_found");
    }
}
