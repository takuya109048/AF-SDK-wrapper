"""疑似 OSIsoft.AF.PI 名前空間（PIServers, PIServer, PIPoint, PIPointType, PIException）。

疑似 PI Server のデータは afsdk_fake.server で登録する。
afsdk_fake の各モジュールは本モジュールを import するため、循環を避けて関数内で import する。
"""

import re
from collections.abc import Iterable, Iterator
from datetime import datetime
from enum import IntEnum
from typing import TYPE_CHECKING

from OSIsoft.AF.Asset import AFValue, AFValues
from OSIsoft.AF.Data import AFBoundaryType
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan

if TYPE_CHECKING:
    from afsdk_fake.model import FakeEvent, FakePoint


class PIPointType(IntEnum):
    """PI Point のデータ型。値はリファレンスに記載の値と同じ。"""

    Null = 0
    Int16 = 6
    Int32 = 8
    Float16 = 11
    Float32 = 12
    Float64 = 13
    Digital = 101
    Timestamp = 104
    String = 105
    Blob = 102


class PIException(Exception):
    """PI Data Archive から返されたエラー。"""


class PIServer:
    """PI Data Archive サーバー。"""

    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        self._name = name

    @property
    def Name(self) -> str:
        return self._name

    def Connect(self, *args: object) -> None:
        """疑似では接続処理は不要のため何もしない。"""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PIServer) and self._name.lower() == other._name.lower()

    def __hash__(self) -> int:
        return hash(self._name.lower())

    def __repr__(self) -> str:
        return f"PIServer({self._name!r})"


class PIServers:
    """クライアントに登録された PI Data Archive サーバーの一覧。"""

    __slots__ = ("_servers", "_default")

    def __init__(self) -> None:
        from afsdk_fake import server

        self._servers: list[PIServer] = [
            PIServer(registered.name) for registered in server.registered_servers()
        ]
        default_name = server.default_server_name()
        self._default: PIServer | None = None if default_name is None else PIServer(default_name)

    @property
    def DefaultPIServer(self) -> PIServer | None:
        return self._default

    @property
    def Count(self) -> int:
        return len(self._servers)

    def __getitem__(self, key: str | int) -> PIServer | None:
        if isinstance(key, int):
            return self._servers[key]
        for candidate in self._servers:
            if candidate.Name.lower() == key.lower():
                return candidate
        return None

    def __iter__(self) -> Iterator[PIServer]:
        return iter(self._servers)

    def __len__(self) -> int:
        return len(self._servers)


def _wildcard(pattern: str) -> re.Pattern[str]:
    """PI のワイルドカード（* と ?）を正規表現に変換する。大文字・小文字は区別しない。"""
    escaped = re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".")
    return re.compile(escaped, re.IGNORECASE)


class PIPoint:
    """PI Point。

    本物にはない公開コンストラクタを持つが、疑似内部でのみ使用する（取得は FindPIPoints で行う）。
    """

    __slots__ = ("_server", "_id", "_definition")

    def __init__(self, server: PIServer, point_id: int, definition: "FakePoint") -> None:
        self._server = server
        self._id = point_id
        self._definition = definition

    @property
    def Name(self) -> str:
        return self._definition.name

    @property
    def ID(self) -> int:
        return self._id

    @property
    def Server(self) -> PIServer:
        return self._server

    @property
    def PointType(self) -> PIPointType:
        return self._definition.point_type

    @property
    def Step(self) -> bool:
        return self._definition.effective_step

    @staticmethod
    def FindPIPoints(
        piServer: PIServer,
        query: str | Iterable[str],
        sourceFilter: str | None = None,
        attributeNames: Iterable[str] | None = None,
    ) -> list["PIPoint"]:
        """PI Point を検索する。

        - query が str の場合: 名前フィルター（* と ?）と Point Source フィルターによる検索
          （リファレンスの FindPIPoints(PIServer, String, String, IEnumerable<String>)）
        - query が str の列の場合: 名前リストによる取得
          （リファレンスの FindPIPoints(PIServer, IEnumerable<String>, IEnumerable<String>)）。
          この場合 sourceFilter は指定できない
        attributeNames は属性の事前読み込みの指定であり、疑似では結果に影響しない。
        """
        from afsdk_fake.server import registered_servers

        registered = next(
            (s for s in registered_servers() if s.name.lower() == piServer.Name.lower()), None
        )
        if registered is None:
            raise PIException(f"PI Server not found: {piServer.Name}")
        points = [
            PIPoint(piServer, index + 1, definition)
            for index, definition in enumerate(registered.points)
        ]
        if isinstance(query, str):
            name_pattern = _wildcard(query)
            source_pattern = None if sourceFilter is None else _wildcard(sourceFilter)
            return [
                point
                for point in points
                if name_pattern.fullmatch(point.Name)
                and (
                    source_pattern is None
                    or source_pattern.fullmatch(point._definition.point_source)
                )
            ]
        if sourceFilter is not None:
            raise TypeError("sourceFilter cannot be used with a list of names")
        by_name = {point.Name.lower(): point for point in points}
        found: list[PIPoint] = []
        for name in query:
            if not isinstance(name, str):
                raise TypeError("names must be str; searching by ID is not supported")
            point = by_name.get(name.lower())
            if point is not None:
                found.append(point)
        return found

    def RecordedValues(
        self,
        timeRange: AFTimeRange,
        boundaryType: AFBoundaryType,
        filterExpression: str | None,
        includeFilteredValues: bool,
        maxCount: int = 0,
    ) -> AFValues:
        """期間内の記録値。"""
        from afsdk_fake.archive import Archive
        from afsdk_fake.environment import current_environment

        _check_filter(filterExpression)
        events = Archive(self._definition).recorded(
            timeRange.StartTime.UtcTime,
            timeRange.EndTime.UtcTime,
            boundaryType,
            maxCount,
            current_environment().now,
        )
        return self._to_values(events)

    def InterpolatedValue(self, time: AFTime) -> AFValue:
        """指定時刻の内挿値。タイムスタンプは指定した時刻。"""
        from afsdk_fake.archive import Archive

        event = Archive(self._definition).interpolate(time.UtcTime)
        value = AFValue(event.value, AFTime(event.timestamp), None, event.status)
        value.PIPoint = self
        return value

    def InterpolatedValues(
        self,
        timeRange: AFTimeRange,
        interval: AFTimeSpan,
        filterExpression: str | None,
        includeFilteredValues: bool,
    ) -> AFValues:
        """期間内を一定間隔で内挿した値。

        正の間隔は早い方の端から、負の間隔は遅い方の端から刻み、
        返す順序は timeRange の向きに従う。
        """
        from afsdk_fake.archive import Archive

        _check_filter(filterExpression)
        times = _interval_times(timeRange, interval)
        archive = Archive(self._definition)
        return self._to_values(archive.interpolate(time) for time in times)

    def InterpolatedValuesAtTimes(
        self,
        times: "Iterable[AFTime] | None",
        filterExpression: str | None,
        includeFilteredValues: bool,
    ) -> AFValues:
        """指定した各時刻の内挿値。times の順に返す。"""
        from afsdk_fake.archive import Archive
        from afsdk_fake.exceptions import ArgumentException, ArgumentNullException

        if times is None:
            raise ArgumentNullException("times")
        _check_filter(filterExpression)
        utc_times = [time.UtcTime for time in times]
        pairs = list(zip(utc_times, utc_times[1:], strict=False))
        if not (all(a <= b for a, b in pairs) or all(a >= b for a, b in pairs)):
            raise ArgumentException("The times list must be monotonic.")
        archive = Archive(self._definition)
        return self._to_values(archive.interpolate(time) for time in utc_times)

    def _to_values(self, events: "Iterable[FakeEvent]") -> AFValues:
        values = AFValues()
        values.PIPoint = self
        for event in events:
            value = AFValue(event.value, AFTime(event.timestamp), None, event.status)
            value.PIPoint = self
            values.Add(value)
        return values

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PIPoint) and (self._server, self._id) == (
            other._server,
            other._id,
        )

    def __hash__(self) -> int:
        return hash((self._server, self._id))

    def __repr__(self) -> str:
        return f"PIPoint({self._server.Name!r}, {self.Name!r})"


def _check_filter(filterExpression: str | None) -> None:
    """filterExpression は None と空文字のみ受け付ける。"""
    from afsdk_fake.exceptions import FakeNotSupportedError

    if filterExpression not in (None, ""):
        raise FakeNotSupportedError("filterExpression is not supported by the fake AF SDK")


def _interval_times(timeRange: AFTimeRange, interval: AFTimeSpan) -> list[datetime]:
    """InterpolatedValues の時刻の列（timeRange の向きの順）。

    直前の時刻に間隔を繰り返し加える。時刻が進まない間隔は ArgumentException（暫定仕様）。
    """
    from afsdk_fake.exceptions import ArgumentException

    start, end = timeRange.StartTime, timeRange.EndTime
    low, high = min(start, end), max(start, end)
    forward = not interval.IsNegative
    current = low if forward else high
    times: list[datetime] = []
    while low <= current <= high:
        times.append(current.UtcTime)
        following = interval.Add(current)
        if (following <= current) if forward else (following >= current):
            raise ArgumentException("interval must move time forward or backward")
        current = following
    times.sort()
    if start > end:
        times.reverse()
    return times


__all__ = ["PIException", "PIPoint", "PIPointType", "PIServer", "PIServers"]
