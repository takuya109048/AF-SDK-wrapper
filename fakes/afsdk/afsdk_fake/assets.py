"""疑似 AF の階層（PI System・AF データベース・要素・属性）の登録（データ投入 API）。"""

from dataclasses import dataclass, field

from afsdk_fake.model import EventValue


@dataclass(frozen=True)
class PIPointReference:
    """PI Point データ参照の参照先（疑似 PI Server の名前とタグ名）。"""

    server: str
    point: str


@dataclass(frozen=True)
class FakeAttribute:
    """属性の定義。value（静的な値）と pi_point（PI Point データ参照）は同時に指定できない。"""

    name: str
    value: EventValue | None = None
    pi_point: PIPointReference | None = None
    attributes: tuple["FakeAttribute", ...] = field(default=())
    description: str = ""

    def __post_init__(self) -> None:
        if self.value is not None and self.pi_point is not None:
            raise ValueError("an attribute cannot have both a static value and a PI Point")
        _check_unique(self.attributes)


@dataclass(frozen=True)
class FakeElement:
    """要素の定義。"""

    name: str
    attributes: tuple[FakeAttribute, ...] = field(default=())
    elements: tuple["FakeElement", ...] = field(default=())
    description: str = ""

    def __post_init__(self) -> None:
        _check_unique(self.attributes)
        _check_unique(self.elements)


@dataclass(frozen=True)
class FakeDatabase:
    """AF データベースの定義。default=True のデータベースが DefaultDatabase になる。"""

    name: str
    elements: tuple[FakeElement, ...] = field(default=())
    description: str = ""
    default: bool = False

    def __post_init__(self) -> None:
        _check_unique(self.elements)


@dataclass(frozen=True)
class FakePISystem:
    """登録済みの疑似 PI System（AF サーバー）。"""

    name: str
    databases: tuple[FakeDatabase, ...]


_systems: list[FakePISystem] = []
_default_name: str | None = None


def register_pi_system(
    name: str, databases: tuple[FakeDatabase, ...] = (), default: bool = False
) -> None:
    """疑似 PI System を登録する。同名の PI System は置き換える。"""
    global _default_name
    _check_unique(databases)
    if sum(database.default for database in databases) > 1:
        raise ValueError("only one database can be the default")
    _systems[:] = [system for system in _systems if system.name.lower() != name.lower()]
    _systems.append(FakePISystem(name=name, databases=tuple(databases)))
    if default:
        _default_name = name


def registered_pi_systems() -> tuple[FakePISystem, ...]:
    return tuple(_systems)


def default_pi_system_name() -> str | None:
    if _default_name is not None:
        return _default_name
    return _systems[0].name if _systems else None


def reset_pi_systems() -> None:
    """登録をすべて消す。"""
    global _default_name
    _systems.clear()
    _default_name = None


_PATH_SEPARATORS = frozenset("\\|")
"""パスの区切りに使う文字（名前には使えない）。"""

_Named = FakeAttribute | FakeElement | FakeDatabase


def _check_unique(items: tuple[_Named, ...]) -> None:
    for item in items:
        if not item.name or _PATH_SEPARATORS.intersection(item.name):
            raise ValueError(f"invalid name (empty or contains a path separator): {item.name!r}")
    names = [item.name.lower() for item in items]
    if len(names) != len(set(names)):
        raise ValueError("names must be unique within a collection (case-insensitive)")
