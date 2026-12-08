"""疑似 AF SDK 専用の API（本物の AF SDK には存在しない）。"""

from afsdk_fake.environment import (
    DEFAULT_NOW,
    FakeEnvironment,
    current_environment,
    reset_environment,
    set_environment,
)

__all__ = [
    "DEFAULT_NOW",
    "FakeEnvironment",
    "current_environment",
    "reset_environment",
    "set_environment",
]
