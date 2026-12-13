"""疑似の .NET 基本型（System 名前空間・System.Collections.Generic 名前空間の一部）。

adapters が pythonnet の暗黙の型変換（未確認の挙動）に依存しないよう、本物と同じ書き方で
.NET の型を明示的に作れるようにする。疑似 AF SDK の .NET コレクションを受け取る引数は、
Python の list などを拒否する（`require_net_enumerable`）。
"""

import math
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from typing import ClassVar

from afsdk_fake.exceptions import (
    ArgumentException,
    ArgumentOutOfRangeException,
    FakeNotSupportedError,
    InvalidOperationException,
    KeyNotFoundException,
    OverflowException,
)

String = str
"""System.String。疑似では Python の str をそのまま使う。"""

# .NET TimeSpan.MinValue / MaxValue（±922,337,203,685.4775807 秒）をマイクロ秒精度で再現する
_MAX_TIMESPAN_US = 922_337_203_685_477_580
_MIN_TIMESPAN_US = -_MAX_TIMESPAN_US


def _delta_from_us(
    microseconds: int, *, overflow_exc: type[ArgumentOutOfRangeException | OverflowException]
) -> timedelta:
    if microseconds < _MIN_TIMESPAN_US or microseconds > _MAX_TIMESPAN_US:
        raise overflow_exc("TimeSpan overflowed because the duration is too long.")
    return timedelta(microseconds=microseconds)


class TimeSpan:
    """System.TimeSpan（FromSeconds / FromMilliseconds / (hours, minutes, seconds)）。

    adapters が pythonnet の暗黙の timedelta 変換に依存しないよう、
    `System.TimeSpan.FromSeconds(...)` で明示的に構築できるようにする。
    """

    __slots__ = ("_delta",)

    Zero: ClassVar["TimeSpan"]

    def __init__(self, hours: int = 0, minutes: int = 0, seconds: int = 0) -> None:
        if (
            isinstance(hours, bool)
            or isinstance(minutes, bool)
            or isinstance(seconds, bool)
            or not isinstance(hours, int)
            or not isinstance(minutes, int)
            or not isinstance(seconds, int)
        ):
            raise TypeError("TimeSpan(hours, minutes, seconds) requires int arguments")
        total_us = (hours * 3600 + minutes * 60 + seconds) * 1_000_000
        self._delta = _delta_from_us(total_us, overflow_exc=ArgumentOutOfRangeException)

    @classmethod
    def _from_delta(cls, delta: timedelta) -> "TimeSpan":
        instance = cls.__new__(cls)
        instance._delta = delta
        return instance

    @classmethod
    def FromSeconds(cls, value: float) -> "TimeSpan":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise TypeError(f"seconds must be a real number, not {type(value).__name__}")
        if math.isnan(value):
            raise ArgumentException("TimeSpan does not accept floating point Not-a-Number values.")
        if not math.isfinite(value):
            raise OverflowException("TimeSpan overflowed because the duration is too long.")
        scaled = float(value) * 1_000_000.0
        if not math.isfinite(scaled) or scaled < _MIN_TIMESPAN_US or scaled > _MAX_TIMESPAN_US:
            raise OverflowException("TimeSpan overflowed because the duration is too long.")
        return cls._from_delta(_delta_from_us(round(scaled), overflow_exc=OverflowException))

    @classmethod
    def FromMilliseconds(cls, value: float) -> "TimeSpan":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise TypeError(f"milliseconds must be a real number, not {type(value).__name__}")
        if math.isnan(value):
            raise ArgumentException("TimeSpan does not accept floating point Not-a-Number values.")
        if not math.isfinite(value):
            raise OverflowException("TimeSpan overflowed because the duration is too long.")
        scaled = float(value) * 1_000.0
        if not math.isfinite(scaled) or scaled < _MIN_TIMESPAN_US or scaled > _MAX_TIMESPAN_US:
            raise OverflowException("TimeSpan overflowed because the duration is too long.")
        return cls._from_delta(_delta_from_us(round(scaled), overflow_exc=OverflowException))

    @property
    def TotalSeconds(self) -> float:
        return self._delta.total_seconds()

    @property
    def TotalMilliseconds(self) -> float:
        return self._delta.total_seconds() * 1000.0

    def __eq__(self, other: object) -> bool:
        return isinstance(other, TimeSpan) and self._delta == other._delta

    def __hash__(self) -> int:
        return hash(self._delta)

    def __lt__(self, other: "TimeSpan") -> bool:
        if not isinstance(other, TimeSpan):
            return NotImplemented
        return self._delta < other._delta

    def __le__(self, other: "TimeSpan") -> bool:
        if not isinstance(other, TimeSpan):
            return NotImplemented
        return self._delta <= other._delta

    def __gt__(self, other: "TimeSpan") -> bool:
        if not isinstance(other, TimeSpan):
            return NotImplemented
        return self._delta > other._delta

    def __ge__(self, other: "TimeSpan") -> bool:
        if not isinstance(other, TimeSpan):
            return NotImplemented
        return self._delta >= other._delta

    def __repr__(self) -> str:
        return f"TimeSpan.FromSeconds({self.TotalSeconds!r})"


TimeSpan.Zero = TimeSpan(0, 0, 0)


class OneShotEnumerable[T]:
    """1 回限り反復できる遅延評価の疑似 IEnumerable<T>。

    PIPointList の複数値一括取得が返す IEnumerable<T> の挙動（1 回だけ反復でき、
    2 回目の反復で例外を送出する）を再現する。
    """

    __slots__ = ("_factory", "_enumerated")

    def __init__(self, factory: Callable[[], Iterator[T]]) -> None:
        self._factory = factory
        self._enumerated = False

    def __iter__(self) -> Iterator[T]:
        if self._enumerated:
            raise InvalidOperationException("Bulk data results can only be enumerated once.")
        self._enumerated = True
        return self._factory()


class List[T](list[T]):
    """System.Collections.Generic.List<T>。`List[String]()` のように型を指定して作る。"""

    @property
    def Count(self) -> int:
        return len(self)

    def Add(self, item: T) -> None:
        self.append(item)


@dataclass(frozen=True, slots=True)
class KeyValuePair[K, V]:
    """System.Collections.Generic.KeyValuePair<K, V>。"""

    Key: K
    Value: V


class Dictionary[K, V]:
    """System.Collections.Generic.Dictionary<K, V>。

    反復すると .NET と同じく KeyValuePair を返す（Python の dict のようにキーは返さない）。
    """

    __slots__ = ("_items",)

    def __init__(self) -> None:
        self._items: dict[K, V] = {}

    @property
    def Count(self) -> int:
        return len(self._items)

    @property
    def Keys(self) -> List[K]:
        return List(self._items)

    @property
    def Values(self) -> List[V]:
        return List(self._items.values())

    def Add(self, key: K, value: V) -> None:
        if key in self._items:
            raise ArgumentException(f"An item with the same key has already been added: {key}")
        self._items[key] = value

    def ContainsKey(self, key: K) -> bool:
        return key in self._items

    def __getitem__(self, key: K) -> V:
        if key not in self._items:
            raise KeyNotFoundException(f"The given key was not present in the dictionary: {key}")
        return self._items[key]

    def __iter__(self) -> Iterator[KeyValuePair[K, V]]:
        return (KeyValuePair(key, value) for key, value in self._items.items())

    def __len__(self) -> int:
        return len(self._items)


class Convert:
    """System.Convert（ToInt32 / ToDouble）。"""

    @staticmethod
    def ToInt32(value: object) -> int:
        """列挙型・整数を int にする。疑似の列挙型は IntEnum / IntFlag で定義している。"""
        if isinstance(value, Enum | int):
            return int(value)  # type: ignore[arg-type]
        raise FakeNotSupportedError(f"Convert.ToInt32 is not supported for {type(value)!r}")

    @staticmethod
    def ToDouble(value: object) -> float:
        """数値・Decimal を float にする。"""
        from decimal import Decimal

        if isinstance(value, bool):
            return 1.0 if value else 0.0
        if isinstance(value, int | float | Decimal):
            return float(value)
        raise FakeNotSupportedError(f"Convert.ToDouble is not supported for {type(value)!r}")


def check_index(index: int, length: int) -> int:
    """0 <= index < length を検査し、bool は TypeError、範囲外は ArgumentOutOfRangeException。"""
    if isinstance(index, bool) or not isinstance(index, int):
        raise TypeError(f"index must be int, not {type(index).__name__}")
    if not 0 <= index < length:
        raise ArgumentOutOfRangeException(f"index out of range: {index}")
    return index


def require_net_enumerable[T](value: Iterable[T], parameter: str) -> Iterable[T]:
    """.NET のコレクション（IEnumerable<T> / IList<T>）を受け取る引数の検査。

    pythonnet が Python の list などを .NET のコレクションに変換するかは未確認のため、
    疑似では .NET の型（List、AFValues、PIPointList など）以外を拒否する。
    """
    if isinstance(value, tuple | set | frozenset | dict | Iterator) or (
        isinstance(value, list) and not isinstance(value, List)
    ):
        raise FakeNotSupportedError(
            f"{parameter}: pass a .NET collection (e.g. System.Collections.Generic.List[T]), "
            f"not {type(value).__name__}"
        )
    return value
