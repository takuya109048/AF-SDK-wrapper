"""本物の AF SDK（.NET）が送出する例外に対応する疑似例外。

クラス名は .NET の例外名と同じにする。
"""


class NetException(Exception):
    """System.Exception に相当する（.NET の例外の基底クラス）。

    Python の組み込みの Exception と名前が重なるため別名で定義し、疑似の System 名前空間では
    Exception として公開する。
    """


class FormatException(NetException):
    """System.FormatException に相当する。"""


class ArgumentException(NetException):
    """System.ArgumentException に相当する。"""


class ArgumentOutOfRangeException(ArgumentException):
    """System.ArgumentOutOfRangeException に相当する。"""


class ArgumentNullException(ArgumentException):
    """System.ArgumentNullException に相当する。"""


class KeyNotFoundException(NetException):
    """System.Collections.Generic.KeyNotFoundException に相当する。"""


class FakeNotSupportedError(NotImplementedError):
    """疑似 AF SDK の対応範囲外の引数・機能が指定された。本物の AF SDK には存在しない。"""
