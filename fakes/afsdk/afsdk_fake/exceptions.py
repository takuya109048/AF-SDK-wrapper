"""本物の AF SDK（.NET）が送出する例外に対応する疑似例外。

クラス名は .NET の例外名と同じにする。
"""

from collections.abc import Iterable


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


class OverflowException(NetException):
    """System.OverflowException に相当する。"""


class InvalidOperationException(NetException):
    """System.InvalidOperationException に相当する。"""


class OperationCanceledException(NetException):
    """System.OperationCanceledException に相当する。"""


class ReadOnlyExceptionCollection(tuple[NetException, ...]):
    """System.Collections.ObjectModel.ReadOnlyCollection<Exception> に相当する。"""

    @property
    def Count(self) -> int:
        return len(self)


class AggregateException(NetException):
    """System.AggregateException に相当する。"""

    def __init__(
        self,
        message: str | Iterable[NetException] = "One or more errors occurred.",
        inner_exceptions: Iterable[NetException] | None = None,
    ) -> None:
        if isinstance(message, str):
            base_message = message
            raw_inners: tuple[NetException, ...] = (
                () if inner_exceptions is None else tuple(inner_exceptions)
            )
        else:
            if inner_exceptions is not None:
                raise TypeError(
                    "inner_exceptions cannot be specified when first argument is iterable"
                )
            base_message = "One or more errors occurred."
            raw_inners = tuple(message)
        for err in raw_inners:
            if not isinstance(err, NetException):
                raise TypeError(
                    f"AggregateException inner exceptions must be System.Exception, "
                    f"not {type(err).__name__}"
                )
        inners = ReadOnlyExceptionCollection(raw_inners)
        if inners:
            detail = " ".join(f"({err})" for err in inners)
            full_message = f"{base_message} {detail}" if base_message else detail
        else:
            full_message = base_message
        super().__init__(full_message)
        self._inner_exceptions = inners

    @property
    def InnerExceptions(self) -> ReadOnlyExceptionCollection:
        return self._inner_exceptions

    @property
    def InnerException(self) -> NetException | None:
        return self._inner_exceptions[0] if self._inner_exceptions else None


class KeyNotFoundException(NetException):
    """System.Collections.Generic.KeyNotFoundException に相当する。"""


class FakeNotSupportedError(NotImplementedError):
    """疑似 AF SDK の対応範囲外の引数・機能が指定された。本物の AF SDK には存在しない。"""
