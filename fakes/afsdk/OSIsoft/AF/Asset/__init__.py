"""疑似 OSIsoft.AF.Asset 名前空間（AFValue, AFValues, AFValueStatus, AFEnumerationValue,
AFElements, AFElement, AFAttributes, AFAttribute）。

afsdk_fake の各モジュールは本モジュールを import するため、循環を避けて関数内で import する。
"""

from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from enum import IntFlag
from typing import TYPE_CHECKING

from OSIsoft.AF.Time import AFTime

if TYPE_CHECKING:
    from afsdk_fake.assets import FakeAttribute, FakeElement

    from OSIsoft.AF import AFDatabase
    from OSIsoft.AF.PI import PIPoint


class AFValueStatus(IntFlag):
    """値の状態。値はリファレンスに記載の値と同じ（QualityMask は Good と同値の別名）。"""

    Bad = 0
    Questionable = 64
    Good = 192
    QualityMask = 192
    SubstatusMask = 60
    BadSubstituteValue = 60
    UncertainSubstituteValue = 8
    Substituted = 24
    Constant = 3
    Annotated = 32768


class AFEnumerationValue:
    """デジタルステートの値（SYSTEM デジタルステートを含む）。"""

    __slots__ = ("_name", "_value")

    def __init__(self, name: str, value: int) -> None:
        self._name = name
        self._value = value

    @property
    def Name(self) -> str:
        return self._name

    @property
    def Value(self) -> int:
        return self._value

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, AFEnumerationValue)
            and self._name == other._name
            and self._value == other._value
        )

    def __hash__(self) -> int:
        return hash((self._name, self._value))

    def __repr__(self) -> str:
        return f"AFEnumerationValue({self._name!r}, {self._value})"

    def ToString(self) -> str:
        return self._name


_AFValueData = float | int | str | bool | AFEnumerationValue | Exception | None
"""AFValue.Value が取りうる値の型。Exception は一括取得などでエラーを包んだ値。"""


class AFValue:
    """時刻付きの値と状態。

    コンストラクタはリファレンスの AFValue(Object, AFTime, UOM, AFValueStatus) の並びに対応する。
    UOM（単位）は対象外のため常に None。
    """

    __slots__ = ("_value", "_timestamp", "_status", "_pi_point")

    def __init__(
        self,
        value: _AFValueData = None,
        timestamp: AFTime | None = None,
        uom: None = None,
        status: AFValueStatus = AFValueStatus.Good,
    ) -> None:
        self._value = value
        self._timestamp = timestamp
        self._status = status
        self._pi_point: PIPoint | None = None

    @property
    def Value(self) -> _AFValueData:
        return self._value

    @property
    def Timestamp(self) -> AFTime | None:
        return self._timestamp

    @property
    def UOM(self) -> None:
        return None

    @property
    def PIPoint(self) -> "PIPoint | None":
        return self._pi_point

    @PIPoint.setter
    def PIPoint(self, value: "PIPoint | None") -> None:
        self._pi_point = value

    @property
    def Status(self) -> AFValueStatus:
        return self._status

    @property
    def IsGood(self) -> bool:
        return (self._status & AFValueStatus.QualityMask) != AFValueStatus.Bad

    @property
    def Questionable(self) -> bool:
        return (self._status & AFValueStatus.QualityMask) == AFValueStatus.Questionable

    @property
    def Substituted(self) -> bool:
        return (self._status & AFValueStatus.SubstatusMask) != 0

    @property
    def Annotated(self) -> bool:
        return (self._status & AFValueStatus.Annotated) != 0

    def __repr__(self) -> str:
        return f"AFValue({self._value!r}, {self._timestamp!r}, status={self._status!r})"


class AFValues:
    """AFValue のリスト。"""

    __slots__ = ("_items", "_pi_point")

    def __init__(self, values: Iterable[AFValue] = ()) -> None:
        self._items: list[AFValue] = list(values)
        self._pi_point: PIPoint | None = None

    @property
    def PIPoint(self) -> "PIPoint | None":
        return self._pi_point

    @PIPoint.setter
    def PIPoint(self, value: "PIPoint | None") -> None:
        self._pi_point = value

    @property
    def Count(self) -> int:
        return len(self._items)

    def Add(self, value: AFValue) -> None:
        self._items.append(value)

    def __getitem__(self, index: int) -> AFValue:
        from afsdk_fake.net import check_index

        return self._items[check_index(index, len(self._items))]

    def __iter__(self) -> Iterator[AFValue]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __repr__(self) -> str:
        return f"AFValues({self._items!r})"


class AFElements:
    """要素のコレクション（AF データベース直下、または要素の子要素）。"""

    __slots__ = ("_items",)

    def __init__(self, items: "list[AFElement]") -> None:
        self._items = items

    @property
    def Count(self) -> int:
        return len(self._items)

    def __getitem__(self, key: str | int) -> "AFElement | None":
        """名前・相対パス（子\\孫）で検索し、見つからなければ None。int は位置。"""
        if isinstance(key, bool):
            raise TypeError(f"key must be str or int, not {type(key).__name__}")
        if isinstance(key, int):
            return _at(self._items, key)
        first, separator, rest = _split_path(key, "\\")
        found = _by_name(self._items, first)
        if found is None or not separator:
            return found
        return found.Elements[rest]

    def __iter__(self) -> "Iterator[AFElement]":
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)


class AFElement:
    """要素。"""

    __slots__ = ("_database", "_parent", "_definition")

    def __init__(
        self, database: "AFDatabase", parent: "AFElement | None", definition: "FakeElement"
    ) -> None:
        self._database = database
        self._parent = parent
        self._definition = definition

    @property
    def Name(self) -> str:
        return self._definition.name

    @property
    def Description(self) -> str:
        return self._definition.description

    @property
    def Database(self) -> "AFDatabase":
        return self._database

    @property
    def Parent(self) -> "AFElement | None":
        """親要素。AF データベース直下の要素では None。"""
        return self._parent

    @property
    def HasChildren(self) -> bool:
        return bool(self._definition.elements)

    @property
    def Elements(self) -> AFElements:
        return AFElements(
            [AFElement(self._database, self, child) for child in self._definition.elements]
        )

    @property
    def Attributes(self) -> "AFAttributes":
        return AFAttributes(
            [AFAttribute(self, None, child) for child in self._definition.attributes]
        )

    def GetPath(self) -> str:
        """パス（PI System・データベース・要素の名前を \\ で区切る）。"""
        base = self._database.GetPath() if self._parent is None else self._parent.GetPath()
        return f"{base}\\{self.Name}"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, AFElement) and _same_path(self.GetPath(), other.GetPath())

    def __hash__(self) -> int:
        return hash(self.GetPath().lower())

    def __repr__(self) -> str:
        return f"AFElement({self.GetPath()!r})"


class AFAttributes:
    """属性のコレクション（要素の属性、または属性の子属性）。"""

    __slots__ = ("_items",)

    def __init__(self, items: "list[AFAttribute]") -> None:
        self._items = items

    @property
    def Count(self) -> int:
        return len(self._items)

    def __getitem__(self, key: str | int) -> "AFAttribute | None":
        """名前・相対パス（子|孫）で検索し、見つからなければ None。int は位置。"""
        if isinstance(key, bool):
            raise TypeError(f"key must be str or int, not {type(key).__name__}")
        if isinstance(key, int):
            return _at(self._items, key)
        first, separator, rest = _split_path(key, "|")
        found = _by_name(self._items, first)
        if found is None or not separator:
            return found
        return found.Attributes[rest]

    def __iter__(self) -> "Iterator[AFAttribute]":
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)


class AFAttribute:
    """属性。データ参照は PI Point データ参照のみ対象（それ以外は静的な値）。"""

    __slots__ = ("_element", "_parent", "_definition")

    def __init__(
        self, element: AFElement, parent: "AFAttribute | None", definition: "FakeAttribute"
    ) -> None:
        self._element = element
        self._parent = parent
        self._definition = definition

    @property
    def Name(self) -> str:
        return self._definition.name

    @property
    def Description(self) -> str:
        return self._definition.description

    @property
    def Element(self) -> AFElement:
        return self._element

    @property
    def Parent(self) -> "AFAttribute | None":
        """親属性。要素直下の属性では None。"""
        return self._parent

    @property
    def HasChildren(self) -> bool:
        return bool(self._definition.attributes)

    @property
    def Attributes(self) -> AFAttributes:
        return AFAttributes(
            [AFAttribute(self._element, self, child) for child in self._definition.attributes]
        )

    @property
    def PIPoint(self) -> "PIPoint | None":
        """PI Point データ参照の PI Point（未設定なら None、解決できなければ PIException）。"""
        from System.Collections.Generic import List

        from OSIsoft.AF.PI import PIException, PIServers
        from OSIsoft.AF.PI import PIPoint as PIPointClass

        reference = self._definition.pi_point
        if reference is None:
            return None
        server = PIServers()[reference.server]
        if server is None:
            raise PIException(f"PI Server not found: {reference.server}")
        found = PIPointClass.FindPIPoints(server, List([reference.point]))
        if not found:
            raise PIException(f"PI Point not found: {reference.point}")
        return found[0]

    def GetPath(self) -> str:
        """要素のパスに |属性|子属性 を続けたパス。"""
        base = self._element.GetPath() if self._parent is None else self._parent.GetPath()
        return f"{base}|{self.Name}"

    def GetValue(self) -> AFValue:
        """PI Point データ参照はスナップショット、それ以外は静的な値。"""
        point = self.PIPoint
        if point is not None:
            return point.CurrentValue()
        return AFValue(self._definition.value, AFTime(_STATIC_TIMESTAMP), None, AFValueStatus.Good)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, AFAttribute) and _same_path(self.GetPath(), other.GetPath())

    def __hash__(self) -> int:
        return hash(self.GetPath().lower())

    def __repr__(self) -> str:
        return f"AFAttribute({self.GetPath()!r})"


_STATIC_TIMESTAMP = datetime(1970, 1, 1, tzinfo=UTC)
"""静的な属性の値のタイムスタンプ（AFTime.MinValue と同じ時刻。未確定の事項）。"""


def _split_path(key: str, separator: str) -> tuple[str, str, str]:
    """コレクションの親からの相対パスを、最初の名前と残りに分ける。"""
    from afsdk_fake.exceptions import FakeNotSupportedError

    if key.startswith(("\\", ".", "|")):
        raise FakeNotSupportedError(f"only names and relative child paths are supported: {key!r}")
    return key.partition(separator)


def _by_name[T: (AFElement, AFAttribute)](items: list[T], name: str) -> T | None:
    folded = name.lower()
    return next((item for item in items if item.Name.lower() == folded), None)


def _at[T: (AFElement, AFAttribute)](items: list[T], index: int) -> T:
    from afsdk_fake.exceptions import ArgumentOutOfRangeException

    if not 0 <= index < len(items):
        raise ArgumentOutOfRangeException(f"index out of range: {index}")
    return items[index]


def _same_path(a: str, b: str) -> bool:
    return a.lower() == b.lower()


__all__ = [
    "AFAttribute",
    "AFAttributes",
    "AFElement",
    "AFElements",
    "AFEnumerationValue",
    "AFValue",
    "AFValueStatus",
    "AFValues",
]
