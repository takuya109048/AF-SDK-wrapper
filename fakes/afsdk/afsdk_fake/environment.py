"""疑似 AF SDK の実行環境（現在時刻・タイムゾーン）。

本物の AF SDK はクライアントのシステム時計とタイムゾーンで `*` や `Today` を解釈する。
疑似では結果を決定的にするため、これらをプロセス全体で共有する実行環境として注入する。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo

DEFAULT_NOW: datetime = datetime(2026, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class FakeEnvironment:
    """疑似 AF SDK の実行環境。"""

    now: datetime
    timezone: tzinfo

    def __post_init__(self) -> None:
        if self.now.tzinfo is None:
            raise ValueError("now must be timezone-aware")


_DEFAULT: FakeEnvironment = FakeEnvironment(now=DEFAULT_NOW, timezone=UTC)
_current: FakeEnvironment = _DEFAULT


def current_environment() -> FakeEnvironment:
    """現在の実行環境を返す。"""
    return _current


@contextmanager
def set_environment(
    now: datetime = DEFAULT_NOW, timezone: tzinfo = UTC
) -> Iterator[FakeEnvironment]:
    """実行環境を一時的に設定し、終了時に元へ戻す。"""
    global _current
    previous = _current
    _current = FakeEnvironment(now=now, timezone=timezone)
    try:
        yield _current
    finally:
        _current = previous


def reset_environment() -> None:
    """実行環境を既定値（固定の現在時刻、UTC）へ戻す。"""
    global _current
    _current = _DEFAULT
