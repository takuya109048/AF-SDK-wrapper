"""AF SDK・.NET の例外をラッパーの例外に変換する境界。"""

from collections.abc import Iterator
from contextlib import contextmanager

from OSIsoft.AF.PI import PIException
from System import ArgumentException, FormatException

from afsdk_wrapper.adapters.errors import PointDataError
from afsdk_wrapper.core import InvalidArgumentError


@contextmanager
def translate_errors() -> Iterator[None]:
    """AF SDK・.NET の例外をラッパーの例外に変換する。

    ArgumentException 系・FormatException は InvalidArgumentError、PIException は PointDataError。
    """
    try:
        yield
    except (ArgumentException, FormatException) as error:
        raise InvalidArgumentError(str(error)) from error
    except PIException as error:
        raise PointDataError(str(error)) from error
