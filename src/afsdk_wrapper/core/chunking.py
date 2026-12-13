"""大規模データ取得向けの時間窓分割・カーソル境界重複除去・列結合（core/README.md）。

実装は Rust（afsdk_wrapper._rust）。
"""

from afsdk_wrapper._rust import (
    advance_chunk_cursor,
    check_interpolated_window,
    check_summary_window,
    concat_point_columns,
    concat_point_summary_columns,
    plan_time_windows,
    reverse_point_columns,
    slice_point_columns,
)

__all__ = [
    "advance_chunk_cursor",
    "check_interpolated_window",
    "check_summary_window",
    "concat_point_columns",
    "concat_point_summary_columns",
    "plan_time_windows",
    "reverse_point_columns",
    "slice_point_columns",
]
