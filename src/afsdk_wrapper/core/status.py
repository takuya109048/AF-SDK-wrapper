"""値の状態（AFValueStatus のビット値）の解釈。"""

from afsdk_wrapper.core.errors import InvalidArgumentError
from afsdk_wrapper.core.types import Quality, StatusFlags

_QUALITY_MASK = 192
_QUESTIONABLE = 64
_SUBSTATUS_MASK = 60
_ANNOTATED = 32768


def quality_from_status(status: int) -> StatusFlags:
    """AFValueStatus のビット値から品質とフラグを求める。

    品質ビットが 0 なら BAD、64 なら QUESTIONABLE、それ以外（192 と未定義の 128）は GOOD。
    """
    if status < 0:
        raise InvalidArgumentError(f"status must not be negative: {status}")
    quality_bits = status & _QUALITY_MASK
    if quality_bits == 0:
        quality = Quality.BAD
    elif quality_bits == _QUESTIONABLE:
        quality = Quality.QUESTIONABLE
    else:
        quality = Quality.GOOD
    return StatusFlags(
        quality=quality,
        substituted=(status & _SUBSTATUS_MASK) != 0,
        annotated=(status & _ANNOTATED) != 0,
    )
