"""AF SDK の値と core のデータ型の間の、.NET に触れない変換（core/README.md の「純粋関数」）。

実装は Rust（afsdk_wrapper._rust）。adapters は .NET のオブジェクトから数値・文字列などを
取り出して渡し、AF SDK に渡す列挙型は返された数値から作る。
"""

from afsdk_wrapper._rust import (
    boundary_type_af_value,
    calculation_basis_af_value,
    datetime_from_utc_seconds,
    interval_seconds,
    page_type_af_value,
    pi_value_from_parts,
    pi_values_from_parts,
    point_columns_batch_from_buffers,
    point_columns_from_buffers,
    point_columns_from_parts,
    point_summaries_from_parts,
    point_summary_columns_batch_from_buffers,
    point_summary_columns_from_parts,
    point_summary_columns_from_value_parts,
    point_type_from_af_value,
    point_values_from_parts,
    retrieval_mode_af_value,
    summary_type_from_af_value,
    summary_types_af_value,
    timestamp_calculation_af_value,
    utc_seconds,
)

__all__ = [
    "boundary_type_af_value",
    "calculation_basis_af_value",
    "datetime_from_utc_seconds",
    "interval_seconds",
    "page_type_af_value",
    "pi_value_from_parts",
    "pi_values_from_parts",
    "point_columns_batch_from_buffers",
    "point_columns_from_buffers",
    "point_columns_from_parts",
    "point_summaries_from_parts",
    "point_summary_columns_batch_from_buffers",
    "point_summary_columns_from_parts",
    "point_summary_columns_from_value_parts",
    "point_type_from_af_value",
    "point_values_from_parts",
    "retrieval_mode_af_value",
    "summary_type_from_af_value",
    "summary_types_af_value",
    "timestamp_calculation_af_value",
    "utc_seconds",
]
