"""値の状態（AFValueStatus のビット値）の解釈。"""

from afsdk_wrapper import _rust
from afsdk_wrapper.core.errors import InvalidArgumentError
from afsdk_wrapper.core.types import Quality, StatusFlags


def quality_from_status(status: int) -> StatusFlags:
    """AFValueStatus のビット値から品質とフラグを求める。

    品質ビットが 0 なら BAD、64 なら QUESTIONABLE、それ以外（192 と未定義の 128）は GOOD。
    実装は Rust クレート `afsdk-core` に委譲する。
    """
    try:
        quality_value, substituted, annotated = _rust.quality_from_status(status)
    except (ValueError, OverflowError) as exc:
        raise InvalidArgumentError(str(exc)) from None
    return StatusFlags(
        quality=Quality(quality_value),
        substituted=substituted,
        annotated=annotated,
    )
