"""疑似 OSIsoft.AF.PI 名前空間（PIServers, PIServer, PIPoint, PIPointList, PIPointType,
PIPagingConfiguration, PIPageType, PIException）。

疑似 PI Server のデータは afsdk_fake.server で登録する。
afsdk_fake の各モジュールは本モジュールを import するため、循環を避けて関数内で import する。
"""

import re
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from enum import IntEnum
from typing import TYPE_CHECKING

from afsdk_fake.exceptions import NetException
from afsdk_fake.net import Dictionary, List, require_net_enumerable

from OSIsoft.AF import AFListResults
from OSIsoft.AF.Asset import AFValue, AFValues, AFValueStatus
from OSIsoft.AF.Data import (
    AFBoundaryType,
    AFCalculationBasis,
    AFRetrievalMode,
    AFSummaryTypes,
    AFTimestampCalculation,
)
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan

if TYPE_CHECKING:
    from afsdk_fake.archive import Archive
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


class PIException(NetException):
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
    ) -> List["PIPoint"]:
        """PI Point を検索する。

        - query が str の場合: 名前フィルター（* と ?）と Point Source フィルターによる検索
          （リファレンスの FindPIPoints(PIServer, String, String, IEnumerable<String>)）
        - query が str の列の場合: 名前リストによる取得
          （リファレンスの FindPIPoints(PIServer, IEnumerable<String>, IEnumerable<String>)）。
          この場合 sourceFilter は指定できない
        attributeNames は属性の事前読み込みの指定であり、疑似では結果に影響しない。
        名前リストと attributeNames は .NET のコレクション（List[String] など）に限る。
        """
        from afsdk_fake.server import registered_servers

        if attributeNames is not None:
            require_net_enumerable(attributeNames, "attributeNames")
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
            return List(
                point
                for point in points
                if name_pattern.fullmatch(point.Name)
                and (
                    source_pattern is None
                    or source_pattern.fullmatch(point._definition.point_source)
                )
            )
        if sourceFilter is not None:
            raise TypeError("sourceFilter cannot be used with a list of names")
        by_name = {point.Name.lower(): point for point in points}
        found: List[PIPoint] = List()
        for name in require_net_enumerable(query, "names"):
            if not isinstance(name, str):
                raise TypeError("names must be str; searching by ID is not supported")
            if "*" in name or "?" in name:
                continue  # ワイルドカードを含む名前は無視する（リファレンスの記載）
            point = by_name.get(name.lower())
            if point is not None:
                found.append(point)
        return found

    def CurrentValue(self) -> AFValue:
        """現在時刻における PI Point の値。"""
        from afsdk_fake.environment import current_environment

        return self._to_value(self._archive().current_value(current_environment().now))

    def RecordedValue(self, time: AFTime, mode: AFRetrievalMode = AFRetrievalMode.Auto) -> AFValue:
        """指定時刻と取得モードに基づく 1 件の記録値。"""
        return self._to_value(self._archive().recorded_value(time.UtcTime, mode))

    def RecordedValues(
        self,
        timeRange: AFTimeRange,
        boundaryType: AFBoundaryType,
        filterExpression: str | None,
        includeFilteredValues: bool,
        maxCount: int = 0,
    ) -> AFValues:
        """期間内の記録値。"""
        from afsdk_fake.environment import current_environment
        from afsdk_fake.exceptions import ArgumentOutOfRangeException

        if maxCount < 0:
            # 引数の不正は PI Point 単位のエラーより先に検出する（一括取得で包まないため）
            raise ArgumentOutOfRangeException("maxCount cannot be less than zero")
        events = self._archive().recorded(
            timeRange.StartTime.UtcTime,
            timeRange.EndTime.UtcTime,
            boundaryType,
            0,
            current_environment().now,
        )
        filtered = self._filtered(events, filterExpression, includeFilteredValues)
        return self._to_values(filtered[:maxCount] if maxCount > 0 else filtered)

    def RecordedValuesByCount(
        self,
        startTime: AFTime,
        count: int,
        forward: bool,
        boundaryType: AFBoundaryType,
        filterExpression: str | None,
        includeFilteredValues: bool,
    ) -> AFValues:
        """開始時刻から指定件数の記録値。"""
        from afsdk_fake.exceptions import ArgumentException

        if count <= 0:
            raise ArgumentException("count must be greater than zero")
        archive = self._archive()
        # フィルターを適用した後の件数で数えるため、開始時刻から先の記録値をすべて取り出す
        events = archive.recorded_by_count(
            startTime.UtcTime, len(archive.events) + 1, forward, boundaryType
        )
        filtered = self._filtered(events, filterExpression, includeFilteredValues)
        return self._to_values(filtered[:count])

    def InterpolatedValue(self, time: AFTime) -> AFValue:
        """指定時刻の内挿値。タイムスタンプは指定した時刻。"""

        return self._to_value(self._archive().interpolate(time.UtcTime))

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

        times = _step_times(timeRange, interval)
        if timeRange.StartTime > timeRange.EndTime:
            times.reverse()
        archive = self._archive()
        events = [archive.interpolate(time) for time in times]
        return self._to_values(self._filtered(events, filterExpression, includeFilteredValues))

    def InterpolatedValuesByCount(
        self,
        timeRange: AFTimeRange,
        numberOfValues: int,
        filterExpression: str | None,
        includeFilteredValues: bool,
    ) -> AFValues:
        """期間内を等間隔に指定件数で内挿した値。"""
        times = _count_times(timeRange, numberOfValues)
        archive = self._archive()
        events = [archive.interpolate(time) for time in times]
        return self._to_values(self._filtered(events, filterExpression, includeFilteredValues))

    def InterpolatedValuesAtTimes(
        self,
        times: "Iterable[AFTime] | None",
        filterExpression: str | None,
        includeFilteredValues: bool,
    ) -> AFValues:
        """指定した各時刻の内挿値。times の順に返す。"""
        from afsdk_fake.exceptions import ArgumentException, ArgumentNullException

        if times is None:
            raise ArgumentNullException("times")
        utc_times = [time.UtcTime for time in require_net_enumerable(times, "times")]
        pairs = list(zip(utc_times, utc_times[1:], strict=False))
        if not (all(a <= b for a, b in pairs) or all(a >= b for a, b in pairs)):
            raise ArgumentException("The times list must be monotonic.")
        archive = self._archive()
        events = [archive.interpolate(time) for time in utc_times]
        return self._to_values(self._filtered(events, filterExpression, includeFilteredValues))

    def Summary(
        self,
        timeRange: AFTimeRange,
        summaryType: AFSummaryTypes,
        calcBasis: AFCalculationBasis,
        timeType: AFTimestampCalculation,
    ) -> Dictionary[AFSummaryTypes, AFValue]:
        """期間全体のサマリー。計算できなかった種別は Bad 値を返す。"""
        from afsdk_fake.summary import Interval, requested_types, summarize

        types = requested_types(summaryType)
        start, end = timeRange.StartTime.UtcTime, timeRange.EndTime.UtcTime
        events = summarize(
            self._archive(),
            Interval(min(start, end), max(start, end)),
            types,
            calcBasis,
            timeType,
            single_interval=True,
            descending=start > end,
        )
        result: Dictionary[AFSummaryTypes, AFValue] = Dictionary()
        for summary_type, event in events.items():
            result.Add(summary_type, self._to_value(event))
        return result

    def Summaries(
        self,
        timeRange: AFTimeRange,
        summaryDuration: AFTimeSpan,
        summaryType: AFSummaryTypes,
        calcBasis: AFCalculationBasis,
        timeType: AFTimestampCalculation,
    ) -> Dictionary[AFSummaryTypes, AFValues]:
        """一定間隔の区間ごとのサマリー。

        正の間隔は早い方の端から、負の間隔は遅い方の端から区切り、範囲に収まらない端数の区間は
        返さない。返す順序は timeRange の向きに従う。
        """
        from afsdk_fake.summary import Interval, requested_types, summarize

        types = requested_types(summaryType)
        times = _step_times(timeRange, summaryDuration)
        intervals = [
            Interval(begin, finish) for begin, finish in zip(times, times[1:], strict=False)
        ]
        descending = timeRange.StartTime > timeRange.EndTime
        if descending:
            intervals.reverse()
        archive = self._archive()
        per_interval = [
            summarize(
                archive,
                interval,
                types,
                calcBasis,
                timeType,
                single_interval=len(intervals) == 1,
                descending=descending,
            )
            for interval in intervals
        ]
        result: Dictionary[AFSummaryTypes, AFValues] = Dictionary()
        for summary_type in types:
            result.Add(
                summary_type, self._to_values(events[summary_type] for events in per_interval)
            )
        return result

    def _archive(self) -> "Archive":
        """記録値の読み取り。PI Point 単位のエラーが設定されていれば PIException。"""
        from afsdk_fake.archive import Archive

        if self._definition.error is not None:
            raise PIException(self._definition.error)
        return Archive(self._definition)

    def _to_value(self, event: "FakeEvent") -> AFValue:
        value = AFValue(event.value, AFTime(event.timestamp), None, event.status)
        value.PIPoint = self
        return value

    def _filtered(
        self, events: "list[FakeEvent]", expression: str | None, include_filtered: bool
    ) -> "list[FakeEvent]":
        """フィルター式を適用する（README の「フィルター式」）。構文の誤りは PIException。"""
        from afsdk_fake import filter as fake_filter

        try:
            return fake_filter.apply(events, expression, self.Name, include_filtered)
        except fake_filter.FilterSyntaxError as error:
            raise PIException(str(error)) from error

    def _to_values(self, events: "Iterable[FakeEvent]") -> AFValues:
        values = AFValues()
        values.PIPoint = self
        for event in events:
            values.Add(self._to_value(event))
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


class PIPageType(IntEnum):
    """一括取得のページング方法。値はリファレンスに記載の値と同じ。"""

    TagCount = 0
    EventCount = 2


class PIPagingConfiguration:
    """一括取得のページング設定。

    リファレンスの PIPagingConfiguration(PIPageType, Int32) に対応する。
    性能のための設定であり、疑似では結果に影響しない。
    """

    __slots__ = ("_page_type", "_page_size")

    def __init__(self, pageType: PIPageType, pageSize: int) -> None:
        self._page_type = pageType
        self._page_size = pageSize

    @property
    def PageType(self) -> PIPageType:
        return self._page_type

    @property
    def PageSize(self) -> int:
        return self._page_size


class PIPointList:
    """PI Point のリスト。一括取得のメソッドを持つ。

    一括取得の結果は PIPointList で最初に現れた順で、重複した PI Point は 1 回分だけ返す。
    PI Point 単位のエラー（PIException）は、その PI Point の結果として Bad 値に包む。
    """

    __slots__ = ("_points",)

    def __init__(self, points: Iterable[PIPoint] | None = None) -> None:
        self._points: list[PIPoint] = (
            [] if points is None else list(require_net_enumerable(points, "points"))
        )

    @property
    def Count(self) -> int:
        return len(self._points)

    def Add(self, item: PIPoint) -> int:
        """PI Point を追加し、追加した位置を返す。"""
        self._points.append(item)
        return len(self._points) - 1

    def AddRange(self, items: Iterable[PIPoint]) -> None:
        self._points.extend(require_net_enumerable(items, "items"))

    def Clear(self) -> None:
        self._points.clear()

    def Contains(self, item: PIPoint) -> bool:
        return item in self._points

    def __getitem__(self, index: int) -> PIPoint:
        return self._points[index]

    def __setitem__(self, index: int, item: PIPoint) -> None:
        self._points[index] = item

    def __iter__(self) -> Iterator[PIPoint]:
        return iter(self._points)

    def __len__(self) -> int:
        return len(self._points)

    def CurrentValue(self) -> AFListResults[PIPoint, AFValue]:
        """各 PI Point の現在値（PIPointList と同じ順）。"""
        return self._single_value_results(lambda p: p.CurrentValue())

    def RecordedValue(
        self, requestedTime: AFTime, mode: AFRetrievalMode = AFRetrievalMode.Auto
    ) -> AFListResults[PIPoint, AFValue]:
        """各 PI Point の単一記録値（PIPointList と同じ順）。"""
        return self._single_value_results(lambda p: p.RecordedValue(requestedTime, mode))

    def InterpolatedValue(self, requestedTime: AFTime) -> AFListResults[PIPoint, AFValue]:
        """各 PI Point の指定時刻の内挿値（PIPointList と同じ順）。"""
        return self._single_value_results(lambda p: p.InterpolatedValue(requestedTime))

    def _single_value_results(
        self, call: Callable[[PIPoint], AFValue]
    ) -> AFListResults[PIPoint, AFValue]:
        from afsdk_fake.exceptions import FakeNotSupportedError

        if len({point.Server for point in self._points}) > 1:
            raise FakeNotSupportedError("bulk calls across multiple PI Servers are not supported")
        list_results: AFListResults[PIPoint, AFValue] = AFListResults()
        for point in self._points:
            try:
                list_results.AddResult(call(point))
            except PIException as error:
                list_results.AddError(point, error)
                list_results.AddResult(_error_value(point, error))
        return list_results

    def RecordedValues(
        self,
        timeRange: AFTimeRange,
        boundaryType: AFBoundaryType,
        filterExpression: str | None,
        includeFilteredValues: bool,
        pagingConfig: PIPagingConfiguration | None,
        maxCount: int = 0,
    ) -> List[AFValues]:
        """各 PI Point の記録値。"""
        return List(
            _values_or_error(
                point,
                lambda p: p.RecordedValues(
                    timeRange, boundaryType, filterExpression, includeFilteredValues, maxCount
                ),
            )
            for point in self._unique_points(pagingConfig)
        )

    def RecordedValuesByCount(
        self,
        startTime: AFTime,
        count: int,
        forward: bool,
        boundaryType: AFBoundaryType,
        filterExpression: str | None,
        includeFilteredValues: bool,
        pagingConfig: PIPagingConfiguration | None,
    ) -> List[AFValues]:
        """各 PI Point の件数指定の記録値。"""
        from afsdk_fake.exceptions import ArgumentException

        unique = self._unique_points(pagingConfig)
        if count <= 0:
            raise ArgumentException("count must be greater than zero")
        return List(
            _values_or_error(
                point,
                lambda p: p.RecordedValuesByCount(
                    startTime, count, forward, boundaryType, filterExpression, includeFilteredValues
                ),
            )
            for point in unique
        )

    def InterpolatedValues(
        self,
        timeRange: AFTimeRange,
        interval: AFTimeSpan,
        filterExpression: str | None,
        includeFilteredValues: bool,
        pagingConfig: PIPagingConfiguration | None,
    ) -> List[AFValues]:
        """各 PI Point の一定間隔の内挿値。"""
        return List(
            _values_or_error(
                point,
                lambda p: p.InterpolatedValues(
                    timeRange, interval, filterExpression, includeFilteredValues
                ),
            )
            for point in self._unique_points(pagingConfig)
        )

    def InterpolatedValuesByCount(
        self,
        timeRange: AFTimeRange,
        numberOfValues: int,
        filterExpression: str | None,
        includeFilteredValues: bool,
        pagingConfig: PIPagingConfiguration | None,
    ) -> List[AFValues]:
        """各 PI Point の件数指定の内挿値。"""
        unique = self._unique_points(pagingConfig)
        _count_times(timeRange, numberOfValues)
        return List(
            _values_or_error(
                point,
                lambda p: p.InterpolatedValuesByCount(
                    timeRange, numberOfValues, filterExpression, includeFilteredValues
                ),
            )
            for point in unique
        )

    def InterpolatedValuesAtTimes(
        self,
        times: Iterable[AFTime] | None,
        filterExpression: str | None,
        includeFilteredValues: bool,
        pagingConfig: PIPagingConfiguration | None,
    ) -> List[AFValues]:
        """各 PI Point の指定時刻の内挿値。"""
        time_list = None if times is None else List(require_net_enumerable(times, "times"))
        return List(
            _values_or_error(
                point,
                lambda p: p.InterpolatedValuesAtTimes(
                    time_list, filterExpression, includeFilteredValues
                ),
            )
            for point in self._unique_points(pagingConfig)
        )

    def Summaries(
        self,
        timeRange: AFTimeRange,
        summaryDuration: AFTimeSpan,
        summaryTypes: AFSummaryTypes,
        calculationBasis: AFCalculationBasis,
        timeType: AFTimestampCalculation,
        pagingConfig: PIPagingConfiguration | None,
    ) -> List[Dictionary[AFSummaryTypes, AFValues]]:
        """各 PI Point の一定間隔のサマリー。"""
        from afsdk_fake.summary import requested_types

        types = requested_types(summaryTypes)
        results: List[Dictionary[AFSummaryTypes, AFValues]] = List()
        for point in self._unique_points(pagingConfig):
            try:
                results.append(
                    point.Summaries(
                        timeRange, summaryDuration, summaryTypes, calculationBasis, timeType
                    )
                )
            except PIException as error:
                errors: Dictionary[AFSummaryTypes, AFValues] = Dictionary()
                for summary_type in types:
                    errors.Add(summary_type, _error_values(point, error))
                results.append(errors)
        return results

    def _unique_points(self, pagingConfig: PIPagingConfiguration | None) -> list[PIPoint]:
        """一括取得の対象（最初に現れた順、重複なし）。"""
        from afsdk_fake.exceptions import ArgumentNullException, FakeNotSupportedError

        if pagingConfig is None:
            raise ArgumentNullException("pagingConfig")
        unique = list(dict.fromkeys(self._points))
        if len({point.Server for point in unique}) > 1:
            raise FakeNotSupportedError("bulk calls across multiple PI Servers are not supported")
        return unique


def _values_or_error(point: PIPoint, call: Callable[[PIPoint], AFValues]) -> AFValues:
    """PI Point 単位のエラーを、エラーの値 1 件だけの AFValues に包む。"""
    try:
        return call(point)
    except PIException as error:
        return _error_values(point, error)


def _error_value(point: PIPoint, error: PIException) -> AFValue:
    value = AFValue(error, None, None, AFValueStatus.Bad)
    value.PIPoint = point
    return value


def _error_values(point: PIPoint, error: PIException) -> AFValues:
    values = AFValues([_error_value(point, error)])
    values.PIPoint = point
    return values


def _step_times(timeRange: AFTimeRange, interval: AFTimeSpan) -> list[datetime]:
    """範囲内で間隔を刻んだ時刻の列（昇順）。

    正の間隔は早い方の端から、負の間隔は遅い方の端から、直前の時刻に間隔を繰り返し加える。
    InterpolatedValues の時刻と Summaries の区間の境界に使う。
    時刻が進まない間隔は ArgumentException（暫定仕様）。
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
    return times


def _count_times(timeRange: AFTimeRange, numberOfValues: int) -> list[datetime]:
    """InterpolatedValuesByCount の等間隔な時刻の列（timeRange の向きに従う）。"""
    from afsdk_fake.exceptions import ArgumentException

    if numberOfValues <= 0:
        raise ArgumentException("numberOfValues must be greater than zero")
    start, end = timeRange.StartTime.UtcTime, timeRange.EndTime.UtcTime
    if numberOfValues == 1:
        return [start]
    span = end - start
    return [start + (span * index) / (numberOfValues - 1) for index in range(numberOfValues)]


__all__ = [
    "PIException",
    "PIPageType",
    "PIPagingConfiguration",
    "PIPoint",
    "PIPointList",
    "PIPointType",
    "PIServer",
    "PIServers",
]
