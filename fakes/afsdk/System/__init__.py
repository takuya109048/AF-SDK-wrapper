"""疑似 System 名前空間（.NET の例外クラスのみ）。

本物の pythonnet と同じ `from System import ArgumentException` で例外を捕捉できるようにする。
クラスの実体は afsdk_fake.exceptions に定義する。
"""

from afsdk_fake.exceptions import (
    ArgumentException,
    ArgumentNullException,
    ArgumentOutOfRangeException,
    FormatException,
)

__all__ = [
    "ArgumentException",
    "ArgumentNullException",
    "ArgumentOutOfRangeException",
    "FormatException",
]
