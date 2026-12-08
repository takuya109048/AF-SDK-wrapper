"""疑似の .NET 基本型（System 名前空間・System.Collections.Generic 名前空間の一部）。

adapters が pythonnet の暗黙の型変換（未確認の挙動）に依存しないよう、本物と同じ書き方で
.NET の型を明示的に作れるようにする。疑似 AF SDK の .NET コレクションを受け取る引数は、
Python の list などを拒否する（`require_net_enumerable`）。
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import Enum

from afsdk_fake.exceptions import ArgumentException, FakeNotSupportedError, KeyNotFoundException

String = str
"""System.String。疑似では Python の str をそのまま使う。"""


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
    """System.Convert（ToInt32 のみ）。"""

    @staticmethod
    def ToInt32(value: object) -> int:
        """列挙型・整数を int にする。疑似の列挙型は IntEnum / IntFlag で定義している。"""
        if isinstance(value, Enum | int):
            return int(value)  # type: ignore[arg-type]
        raise FakeNotSupportedError(f"Convert.ToInt32 is not supported for {type(value)!r}")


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
