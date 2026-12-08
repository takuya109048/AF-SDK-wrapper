"""疑似 PI Server の登録（データ投入 API）。"""

from dataclasses import dataclass

from afsdk_fake.model import SYSTEM_STATES, FakeEvent, FakePoint


@dataclass(frozen=True)
class FakeServer:
    """登録済みの疑似 PI Server。"""

    name: str
    points: tuple[FakePoint, ...]


_FORBIDDEN_NAME_CHARACTERS = frozenset("*?;{}[]|\\`'\"")
"""PI Point 名に使えない文字（PI Server の Case sensitivity の記載）。"""

_servers: list[FakeServer] = []
_default_name: str | None = None


def register_server(name: str, points: tuple[FakePoint, ...] = (), default: bool = False) -> None:
    """疑似 PI Server を登録する。同名のサーバーは置き換える。"""
    global _default_name
    for point in points:
        if _FORBIDDEN_NAME_CHARACTERS.intersection(point.name):
            raise ValueError(f"point name contains a character not allowed in PI: {point.name!r}")
    names = [point.name.lower() for point in points]
    if len(names) != len(set(names)):
        raise ValueError("point names must be unique (case-insensitive)")
    _servers[:] = [server for server in _servers if server.name.lower() != name.lower()]
    _servers.append(FakeServer(name=name, points=tuple(points)))
    if default:
        _default_name = name


def registered_servers() -> tuple[FakeServer, ...]:
    return tuple(_servers)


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
