"""AF SDK の値と core のデータ型の間の、.NET に触れない変換（core/README.md の「純粋関数」）。

実装は Rust（afsdk_wrapper._rust）。adapters は .NET のオブジェクトから数値・文字列などを
取り出して渡す。
"""

from afsdk_wrapper._rust import (
    datetime_from_utc_seconds,
    interval_seconds,
    pi_value_from_parts,
    pi_values_from_parts,
    utc_seconds,
)

__all__ = [
    "datetime_from_utc_seconds",
    "interval_seconds",
    "pi_value_from_parts",
    "pi_values_from_parts",
    "utc_seconds",
]
