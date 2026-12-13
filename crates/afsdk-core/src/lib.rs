//! AF SDK に依存しない純粋なドメインロジック・データ型の Rust 実装。
//!
//! 仕様の正は `src/afsdk_wrapper/core/README.md`、本クレートの構成は
//! `crates/afsdk-core/README.md` を参照。

pub mod af_codes;
pub mod chunking;
pub mod columns;
pub mod errors;
pub mod ordering;
pub mod status;
pub mod types;
pub mod validation;

pub use af_codes::{summary_types_af_value, summary_types_from_af_values};
pub use chunking::{
    ChunkCursorStep, CursorBoundary, MAX_TIME_WINDOWS, advance_chunk_cursor,
    check_interpolated_window, check_summary_window, plan_time_window_count,
    plan_time_window_count_with_min_last, plan_time_windows, plan_time_windows_with_min_last,
};
pub use columns::{
    COLUMN_FLAG_ANNOTATED, COLUMN_FLAG_NUMERIC, COLUMN_FLAG_SUBSTITUTED, COLUMN_QUALITY_BAD,
    COLUMN_QUALITY_GOOD, COLUMN_QUALITY_QUESTIONABLE, ColumnSlices, ColumnsResult, DecodedColumns,
    PointColumns, PointSummaryColumns, SummaryColumnsResult, SummaryEntryGroup,
    check_summary_column_name, concat_column_slices, concat_point_columns,
    concat_point_summary_columns, decode_le_batch_columns, pack_column_entry,
    plan_summary_columns_concat, plan_summary_entry_groups, plan_summary_value_parts,
    point_columns_batch_from_le_bytes, point_columns_from_le_bytes, point_columns_from_parts,
    point_summary_columns_batch_from_le_bytes, point_summary_columns_from_parts,
    point_summary_columns_from_value_parts, reverse_point_columns, slice_point_columns,
};
pub use errors::CoreError;
pub use ordering::{HasPointName, order_result_indices, order_results};
pub use status::quality_from_status;
pub use types::{
    AttributeInfo, AttributeValue, BoundaryType, CalculationBasis, CivilDateTime, DigitalState,
    ElementInfo, PIValue, PIValueData, PageType, PointError, PointErrorKind, PointInfo,
    PointSummaries, PointType, PointValue, PointValues, Quality, RetrievalMode, StatusFlags,
    SummariesResult, SummaryType, TimestampCalculation, UtcTimestamp, ValueResult, ValuesResult,
    micros_to_seconds,
};
pub use validation::{
    AssetPath, asset_path, attribute_path, check_monotonic_times, check_positive, element_path,
};
