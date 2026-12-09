"""AF SDK の値・規則に関わる、.NET に触れない処理（core/README.md の「純粋関数」）。

AF SDK の列挙型の数値、サマリー種別のフラグ、AF のパス、引数の検査。実装は Rust
（afsdk_wrapper._rust）。adapters は .NET の列挙型から数値を取り出して渡し、数値から .NET の
列挙型を作る。
"""

from afsdk_wrapper._rust import (
    af_code,
    check_element_path,
    check_positive,
    point_type_from_af_code,
    split_attribute_path,
    summary_type_from_af_flag,
    summary_types_af_flags,
)

__all__ = [
    "af_code",
    "check_element_path",
    "check_positive",
    "point_type_from_af_code",
    "split_attribute_path",
    "summary_type_from_af_flag",
    "summary_types_af_flags",
]
