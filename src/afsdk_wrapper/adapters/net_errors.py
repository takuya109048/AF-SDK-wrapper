"""AF SDK・.NET の例外をラッパーの例外に変換する境界。"""

from collections.abc import Iterator
from contextlib import contextmanager

from OSIsoft.AF.PI import PIException, PIPagingConfiguration
from System import (
    AggregateException,
    ArgumentException,
    FormatException,
    OperationCanceledException,
    OverflowException,
)
from System import Exception as NetException

from afsdk_wrapper.adapters.errors import PointDataError
from afsdk_wrapper.core import InvalidArgumentError


def _flatten_net_exceptions(error: NetException) -> list[NetException]:
    """AggregateException の InnerExceptions を再帰的に平坦化する。"""
    if not isinstance(error, AggregateException):
        return [error]
    causes: list[NetException] = []
    for inner in error.InnerExceptions:
        causes.extend(_flatten_net_exceptions(inner))
    return causes


def _translate_paging_error(
    paging_error: NetException,
) -> InvalidArgumentError | PointDataError:
    """PIPagingConfiguration.Error に格納された例外をドメイン例外に変換する。"""
    causes = _flatten_net_exceptions(paging_error)
    if not causes:
        return PointDataError(str(paging_error))
    message = str(causes[0]) if len(causes) == 1 else "; ".join(str(cause) for cause in causes)
    if all(
        isinstance(cause, ArgumentException | FormatException | OverflowException)
        for cause in causes
    ):
        return InvalidArgumentError(message)
    return PointDataError(message)


@contextmanager
def translate_errors(paging_config: PIPagingConfiguration | None = None) -> Iterator[None]:
    """AF SDK・.NET の例外をラッパーの例外に変換する。

    - ArgumentException 系・FormatException・OverflowException → InvalidArgumentError
    - PIException → PointDataError
    - AggregateException → InnerExceptions を平坦化して InvalidArgumentError / PointDataError
    - OperationCanceledException → paging_config.Error があれば内部例外（AggregateException を含む）
      を取り出して InvalidArgumentError / PointDataError、なければ PointDataError
    """
    try:
        yield
    except (ArgumentException, FormatException, OverflowException) as error:
        raise InvalidArgumentError(str(error)) from error
    except PIException as error:
        raise PointDataError(str(error)) from error
    except AggregateException as error:
        raise _translate_paging_error(error) from error
    except OperationCanceledException as error:
        paging_error = None if paging_config is None else paging_config.Error
        if paging_error is not None:
            raise _translate_paging_error(paging_error) from error
        raise PointDataError(str(error)) from error
