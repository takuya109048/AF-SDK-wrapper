//! AF SDK に依存しない純粋なドメインロジック・データ型の Rust 実装。
//!
//! 仕様の正は `src/afsdk_wrapper/core/README.md`、本クレートの構成は
//! `crates/afsdk-core/README.md` を参照。

pub mod af;
pub mod errors;
pub mod ordering;
pub mod status;
pub mod types;

pub use af::{check_element_path, check_positive, split_attribute_path, summary_types_af_flags};
pub use errors::CoreError;
pub use ordering::{HasPointName, order_results};
pub use status::quality_from_status;
pub use types::{
    AttributeInfo, AttributeValue, BoundaryType, CalculationBasis, DigitalState, ElementInfo,
    PIValue, PIValueData, PointError, PointErrorKind, PointInfo, PointSummaries, PointType,
    PointValue, PointValues, Quality, RetrievalMode, StatusFlags, SummariesResult, SummaryType,
    TimestampCalculation, UtcTimestamp, ValueResult, ValuesResult,
};
