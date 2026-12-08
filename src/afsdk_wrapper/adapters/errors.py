"""adapters の例外。core の AfsdkWrapperError を継承する（adapters/README.md の「例外」）。"""

from afsdk_wrapper.core.errors import AfsdkWrapperError, InvalidArgumentError


class AfsdkNotAvailableError(AfsdkWrapperError):
    """AF SDK を読み込めない。"""


class ServerNotFoundError(AfsdkWrapperError):
    """指定した PI Data Archive がない、または既定のサーバーがない。"""


class PointNotFoundError(AfsdkWrapperError):
    """単一のタグ名の呼び出しで PI Point が存在しない。"""


class PointDataError(AfsdkWrapperError):
    """PI Data Archive がエラーを返した。"""


class DatabaseNotFoundError(AfsdkWrapperError):
    """指定した AF データベースがない、または既定の AF データベースがない。"""


class AssetNotFoundError(AfsdkWrapperError):
    """AFClient で指定したパスの要素・属性がない。"""


__all__ = [
    "AfsdkNotAvailableError",
    "AfsdkWrapperError",
    "AssetNotFoundError",
    "DatabaseNotFoundError",
    "InvalidArgumentError",
    "PointDataError",
    "PointNotFoundError",
    "ServerNotFoundError",
]
