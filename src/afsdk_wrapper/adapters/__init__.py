"""AF SDK との連携などの薄い I/O 層。

PIClient は afsdk_wrapper.adapters.client、AFClient は afsdk_wrapper.adapters.af_client から
import する（import 時に OSIsoft.AF を読み込むため、本番では先に load_afsdk() を呼ぶ）。
仕様は adapters/README.md を参照。
"""

from afsdk_wrapper.adapters.errors import (
    AfsdkNotAvailableError,
    AfsdkWrapperError,
    AssetNotFoundError,
    DatabaseNotFoundError,
    InvalidArgumentError,
    PointDataError,
    PointNotFoundError,
    ServerNotFoundError,
)
from afsdk_wrapper.adapters.loader import load_afsdk

__all__ = [
    "AfsdkNotAvailableError",
    "AfsdkWrapperError",
    "AssetNotFoundError",
    "DatabaseNotFoundError",
    "InvalidArgumentError",
    "PointDataError",
    "PointNotFoundError",
    "ServerNotFoundError",
    "load_afsdk",
]
