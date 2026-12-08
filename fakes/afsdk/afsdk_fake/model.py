"""疑似 PI Server に投入するデータの定義。"""

from dataclasses import dataclass, field
from datetime import datetime

from OSIsoft.AF.Asset import AFEnumerationValue, AFValueStatus
from OSIsoft.AF.PI import PIPointType

SYSTEM_STATES: dict[str, int] = {
    "Filtered": 244,
    "I/O Timeout": 246,
    "No Data": 248,
    "Calc Failed": 249,
    "Pt Created": 253,
    "Shutdown": 254,
    "Bad Input": 255,
}
"""SYSTEM デジタルステートの名前と番号（PI Server の文書に記載のもの）。"""

NUMERIC_POINT_TYPES: frozenset[PIPointType] = frozenset(
    {
        PIPointType.Int16,
        PIPointType.Int32,
        PIPointType.Float16,
        PIPointType.Float32,
        PIPointType.Float64,
    }
)

EventValue = float | int | str | bool | AFEnumerationValue


@dataclass(frozen=True)
class FakeEvent:
    """記録値。"""

    timestamp: datetime
    value: EventValue
    status: AFValueStatus = AFValueStatus.Good

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None:
            raise ValueError("timestamp must be timezone-aware")

    @staticmethod
    def system_state(timestamp: datetime, name: str) -> "FakeEvent":
        """SYSTEM デジタルステートの記録値（状態は Bad）。"""
        return FakeEvent(
            timestamp, AFEnumerationValue(name, SYSTEM_STATES[name]), AFValueStatus.Bad
        )

    @property
    def is_good(self) -> bool:
        return (self.status & AFValueStatus.QualityMask) != AFValueStatus.Bad


@dataclass(frozen=True)
class FakePoint:
    """PI Point の定義。"""

    name: str
    point_type: PIPointType = PIPointType.Float32
    step: bool = False
    point_source: str = ""
    events: tuple[FakeEvent, ...] = field(default=())
    error: str | None = None
    """指定すると、この PI Point のデータ取得は PIException を送出する（PI Point 単位のエラー）。"""

    @property
    def is_numeric(self) -> bool:
        return self.point_type in NUMERIC_POINT_TYPES

    @property
    def effective_step(self) -> bool:
        """非数値型は常に Step ON。"""
        return self.step or not self.is_numeric

    def sorted_events(self) -> tuple[FakeEvent, ...]:
        return tuple(sorted(self.events, key=lambda event: event.timestamp))
