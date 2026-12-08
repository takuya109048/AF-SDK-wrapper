"""疑似 OSIsoft.AF.Asset 名前空間（AFValue, AFValues, AFValueStatus, AFEnumerationValue）。"""

from collections.abc import Iterable, Iterator
from enum import IntFlag
from typing import TYPE_CHECKING

from OSIsoft.AF.Time import AFTime

if TYPE_CHECKING:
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
        return self._items[index]

    def __iter__(self) -> Iterator[AFValue]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __repr__(self) -> str:
        return f"AFValues({self._items!r})"


__all__ = ["AFEnumerationValue", "AFValue", "AFValueStatus", "AFValues"]
