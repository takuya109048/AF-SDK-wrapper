"""本物の AF SDK（.NET）が送出する例外に対応する疑似例外。

クラス名は .NET の例外名と同じにする。
"""


class FormatException(ValueError):
    """System.FormatException に相当する。"""


class ArgumentException(ValueError):
    """System.ArgumentException に相当する。"""


class ArgumentOutOfRangeException(ArgumentException):
    """System.ArgumentOutOfRangeException に相当する。"""


class ArgumentNullException(ArgumentException):
    """System.ArgumentNullException に相当する。"""
