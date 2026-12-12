"""疑似 System 名前空間（.NET の例外クラス、String、TimeSpan、Convert のみ）。

本物の pythonnet と同じ `from System import ArgumentException` などで参照できるようにする。
クラスの実体は afsdk_fake.exceptions・afsdk_fake.net に定義する。
"""

from afsdk_fake.exceptions import (
    AggregateException,
    ArgumentException,
    ArgumentNullException,
    ArgumentOutOfRangeException,
    FormatException,
    InvalidOperationException,
    OperationCanceledException,
    OverflowException,
)
from afsdk_fake.exceptions import NetException as Exception
from afsdk_fake.net import Convert, String, TimeSpan

__all__ = [
    "AggregateException",
    "ArgumentException",
    "ArgumentNullException",
    "ArgumentOutOfRangeException",
    "Convert",
    "Exception",
    "FormatException",
    "InvalidOperationException",
    "OperationCanceledException",
    "OverflowException",
    "String",
    "TimeSpan",
]
