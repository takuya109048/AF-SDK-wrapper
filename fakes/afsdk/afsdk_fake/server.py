"""疑似 PI Server の登録（データ投入 API）。"""

from collections.abc import Callable
from dataclasses import dataclass

from afsdk_fake.exceptions import NetException
from afsdk_fake.model import SYSTEM_STATES, FakeEvent, FakePoint


@dataclass(frozen=True)
class FakeServer:
    """登録済みの疑似 PI Server。"""

    name: str
    points: tuple[FakePoint, ...]
    arc_max_collect: int | None = None
    bulk_error: str | NetException | None = None
    on_point_read: Callable[[str], None] | None = None


_FORBIDDEN_NAME_CHARACTERS = frozenset("*?;{}[]|\\`'\"")
"""PI Point 名に使えない文字（PI Server の Case sensitivity の記載）。"""

_servers: list[FakeServer] = []
_default_name: str | None = None


def register_server(
    name: str,
    points: tuple[FakePoint, ...] = (),
    default: bool = False,
    *,
    arc_max_collect: int | None = None,
    bulk_error: str | NetException | None = None,
    on_point_read: Callable[[str], None] | None = None,
) -> None:
    """疑似 PI Server を登録する。同名のサーバーは置き換える。"""
    global _default_name
    if arc_max_collect is not None and (
        isinstance(arc_max_collect, bool)
        or not isinstance(arc_max_collect, int)
        or arc_max_collect <= 0
    ):
        raise ValueError("arc_max_collect must be a positive integer")
    if bulk_error is not None and not isinstance(bulk_error, str | NetException):
        raise TypeError("bulk_error must be str, System.Exception, or None")
    for point in points:
        if _FORBIDDEN_NAME_CHARACTERS.intersection(point.name):
            raise ValueError(f"point name contains a character not allowed in PI: {point.name!r}")
    names = [point.name.lower() for point in points]
    if len(names) != len(set(names)):
        raise ValueError("point names must be unique (case-insensitive)")
    _servers[:] = [server for server in _servers if server.name.lower() != name.lower()]
    _servers.append(
        FakeServer(
            name=name,
            points=tuple(points),
            arc_max_collect=arc_max_collect,
            bulk_error=bulk_error,
            on_point_read=on_point_read,
        )
    )
    if default:
        _default_name = name


def registered_servers() -> tuple[FakeServer, ...]:
    return tuple(_servers)


def find_server(name: str) -> FakeServer | None:
    """登録済みの疑似 PI Server を大文字・小文字を区別せず検索する。"""
    folded = name.lower()
    return next((server for server in _servers if server.name.lower() == folded), None)


def default_server_name() -> str | None:
    if _default_name is not None:
        return _default_name
    return _servers[0].name if _servers else None


def reset_servers() -> None:
    """登録をすべて消す。"""
    global _default_name
    _servers.clear()
    _default_name = None


__all__ = [
    "SYSTEM_STATES",
    "FakeEvent",
    "FakePoint",
    "FakeServer",
    "register_server",
    "reset_servers",
]
