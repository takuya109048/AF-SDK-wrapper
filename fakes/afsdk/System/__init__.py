"""疑似 System 名前空間（.NET の例外クラス、String、Convert のみ）。

本物の pythonnet と同じ `from System import ArgumentException` などで参照できるようにする。
クラスの実体は afsdk_fake.exceptions・afsdk_fake.net に定義する。
"""

from afsdk_fake.exceptions import (
    ArgumentException,
    ArgumentNullException,
    ArgumentOutOfRangeException,
    FormatException,
)
from afsdk_fake.exceptions import NetException as Exception
from afsdk_fake.net import Convert, String

__all__ = [
    "ArgumentException",
    "ArgumentNullException",
    "ArgumentOutOfRangeException",
    "Convert",
    "Exception",
    "FormatException",
    "String",
]
