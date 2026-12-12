"""疑似 OSIsoft.AF 名前空間（AFListResults, PISystems, PISystem, AFDatabases, AFDatabase）。

OSIsoft.AF.Asset と afsdk_fake.assets は本モジュールに依存しうるため、関数内で import する。
"""

from collections.abc import Iterator
from typing import TYPE_CHECKING

from afsdk_fake.exceptions import NetException
from afsdk_fake.net import Dictionary, List, check_index

if TYPE_CHECKING:
    from afsdk_fake.assets import FakeDatabase, FakePISystem

    from OSIsoft.AF.Asset import AFElements


class AFListResults[TKey, TResult]:
    """一括単一値取得の結果（OSIsoft.AF.AFListResults<TKey, TResult> に対応）。

    IList<TResult> / IEnumerable<TResult> を実装するため、
    反復・添字アクセスは Results に対して行う。
    """

    __slots__ = ("_results", "_errors")

    def __init__(self) -> None:
        self._results: List[TResult] = List()
        self._errors: Dictionary[TKey, NetException] = Dictionary()

    @property
    def Results(self) -> List[TResult]:
        return self._results

    @property
    def Errors(self) -> Dictionary[TKey, NetException]:
        return self._errors

    @property
    def HasErrors(self) -> bool:
        return self._errors.Count > 0

    @property
    def Count(self) -> int:
        return self._results.Count

    def AddResult(self, item: TResult) -> None:
        self._results.Add(item)

    def AddError(self, key: TKey, error: NetException) -> None:
        if not self._errors.ContainsKey(key):
            self._errors.Add(key, error)

    def __getitem__(self, index: int) -> TResult:
        return self._results[check_index(index, len(self._results))]

    def __iter__(self) -> Iterator[TResult]:
        return iter(self._results)

    def __len__(self) -> int:
        return len(self._results)


class PISystems:
    """クライアントに登録された PI System（AF サーバー）の一覧。"""

    __slots__ = ("_systems", "_default")

    def __init__(self) -> None:
        from afsdk_fake import assets

        self._systems: list[PISystem] = [
            PISystem(registered) for registered in assets.registered_pi_systems()
        ]
        default_name = assets.default_pi_system_name()
        self._default = None if default_name is None else self[default_name]

    @property
    def DefaultPISystem(self) -> "PISystem | None":
        return self._default

    @property
    def Count(self) -> int:
        return len(self._systems)

    def __getitem__(self, key: str | int) -> "PISystem | None":
        """名前で検索し、見つからなければ None。int は位置。"""
        if isinstance(key, bool):
            raise TypeError(f"key must be str or int, not {type(key).__name__}")
        if isinstance(key, int):
            return _at(self._systems, key)
        folded = key.lower()
        return next((system for system in self._systems if system.Name.lower() == folded), None)

    def __iter__(self) -> "Iterator[PISystem]":
        return iter(self._systems)

    def __len__(self) -> int:
        return len(self._systems)


class PISystem:
    """PI System（AF サーバー）。"""

    __slots__ = ("_definition",)

    def __init__(self, definition: "FakePISystem") -> None:
        self._definition = definition

    @property
    def Name(self) -> str:
        return self._definition.name

    @property
    def Databases(self) -> "AFDatabases":
        return AFDatabases(self, self._definition.databases)

    def Connect(self, *args: object) -> None:
        """疑似では接続処理は不要のため何もしない。"""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PISystem) and self.Name.lower() == other.Name.lower()

    def __hash__(self) -> int:
        return hash(self.Name.lower())

    def __repr__(self) -> str:
        return f"PISystem({self.Name!r})"


class AFDatabases:
    """PI System の AF データベースの一覧。"""

    __slots__ = ("_system", "_databases", "_default")

    def __init__(self, system: PISystem, definitions: "tuple[FakeDatabase, ...]") -> None:
        self._system = system
        self._databases = [AFDatabase(system, definition) for definition in definitions]
        defaults = [
            db
            for db, definition in zip(self._databases, definitions, strict=True)
            if definition.default
        ]
        self._default = (
            defaults[0] if defaults else (self._databases[0] if self._databases else None)
        )

    @property
    def PISystem(self) -> PISystem:
        return self._system

    @property
    def DefaultDatabase(self) -> "AFDatabase | None":
        return self._default

    @property
    def Count(self) -> int:
        return len(self._databases)

    def __getitem__(self, key: str | int) -> "AFDatabase | None":
        """名前で検索し、見つからなければ None。int は位置。"""
        if isinstance(key, bool):
            raise TypeError(f"key must be str or int, not {type(key).__name__}")
        if isinstance(key, int):
            return _at(self._databases, key)
        folded = key.lower()
        return next((db for db in self._databases if db.Name.lower() == folded), None)

    def __iter__(self) -> "Iterator[AFDatabase]":
        return iter(self._databases)

    def __len__(self) -> int:
        return len(self._databases)


class AFDatabase:
    """AF データベース。"""

    __slots__ = ("_system", "_definition")

    def __init__(self, system: PISystem, definition: "FakeDatabase") -> None:
        self._system = system
        self._definition = definition

    @property
    def Name(self) -> str:
        return self._definition.name

    @property
    def Description(self) -> str:
        return self._definition.description

    @property
    def PISystem(self) -> PISystem:
        return self._system

    @property
    def Elements(self) -> "AFElements":
        from OSIsoft.AF.Asset import AFElement, AFElements

        return AFElements([AFElement(self, None, child) for child in self._definition.elements])

    def GetPath(self) -> str:
        """パス（先頭に \\\\、PI System とデータベースの名前を \\ で区切る）。"""
        return f"\\\\{self._system.Name}\\{self.Name}"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, AFDatabase) and self.GetPath().lower() == other.GetPath().lower()

    def __hash__(self) -> int:
        return hash(self.GetPath().lower())

    def __repr__(self) -> str:
        return f"AFDatabase({self.GetPath()!r})"


def _at[T: (PISystem, AFDatabase)](items: list[T], index: int) -> T:
    return items[check_index(index, len(items))]


__all__ = ["AFDatabase", "AFDatabases", "AFListResults", "PISystem", "PISystems"]
