"""疑似 OSIsoft.AF.PI 名前空間（PIServers, PIServer, PIPoint, PIPointList, PIPointType,
PIPagingConfiguration, PIPageType, PIException）。

疑似 PI Server のデータは afsdk_fake.server で登録する。
afsdk_fake の各モジュールは本モジュールを import するため、循環を避けて関数内で import する。
"""

import re
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta
from enum import IntEnum
from typing import TYPE_CHECKING, overload

from afsdk_fake.exceptions import NetException
from afsdk_fake.net import (
    Dictionary,
    List,
    OneShotEnumerable,
    TimeSpan,
    check_index,
    require_net_enumerable,
)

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
    from afsdk_fake.server import FakeServer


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
        if isinstance(key, bool):
            raise TypeError(f"key must be str or int, not {type(key).__name__}")
        if isinstance(key, int):
            return self._servers[check_index(key, len(self._servers))]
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
        from afsdk_fake.server import find_server

        if attributeNames is not None:
            require_net_enumerable(attributeNames, "attributeNames")
        registered = find_server(piServer.Name)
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
        selected = filtered[:maxCount] if maxCount > 0 else filtered
        self._check_arc_max_collect(len(selected))
        return self._to_values(selected)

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
        selected = filtered[:count]
        self._check_arc_max_collect(len(selected))
        return self._to_values(selected)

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
        filtered = self._filtered(events, filterExpression, includeFilteredValues)
        self._check_arc_max_collect(len(filtered))
        return self._to_values(filtered)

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
        filtered = self._filtered(events, filterExpression, includeFilteredValues)
        self._check_arc_max_collect(len(filtered))
        return self._to_values(filtered)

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
        filtered = self._filtered(events, filterExpression, includeFilteredValues)
        self._check_arc_max_collect(len(filtered))
        return self._to_values(filtered)

    def PlotValues(self, timeRange: AFTimeRange, intervals: int) -> AFValues:
        """描画向けに区間ごとの代表点（最大 5 点）を返す。"""
        _validate_plot_intervals(intervals)
        events = self._archive().plot_values(
            timeRange.StartTime.UtcTime, timeRange.EndTime.UtcTime, intervals
        )
        self._check_arc_max_collect(len(events))
        return self._to_values(events)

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

    def _server_definition(self) -> "FakeServer | None":
        from afsdk_fake.server import find_server

        return find_server(self._server.Name)

    def _check_arc_max_collect(self, count: int) -> None:
        server_def = self._server_definition()
        if (
            server_def is not None
            and server_def.arc_max_collect is not None
            and count > server_def.arc_max_collect
        ):
            raise PIException("[-11091] Event collection exceeded the maximum allowed.")

    def _archive(self) -> "Archive":
        """記録値の読み取り。PI Point 単位のエラーが設定されていれば PIException。"""
        from afsdk_fake.archive import Archive

        server_def = self._server_definition()
        if server_def is not None and server_def.on_point_read is not None:
            server_def.on_point_read(self.Name)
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


_DEFAULT_MAXIMUM_RETRIES = 5


def _validate_page_type(value: object) -> PIPageType:
    from afsdk_fake.exceptions import ArgumentOutOfRangeException

    if not isinstance(value, PIPageType):
        raise ArgumentOutOfRangeException(f"invalid PIPageType: {value!r}")
    return value


def _validate_page_size(value: object) -> int:
    from afsdk_fake.exceptions import ArgumentOutOfRangeException

    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"PageSize must be int, not {type(value).__name__}")
    if value <= 0:
        raise ArgumentOutOfRangeException("PageSize must be greater than zero.")
    return value


def _validate_maximum_retries(value: object) -> int:
    from afsdk_fake.exceptions import ArgumentOutOfRangeException

    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"MaximumRetries must be int, not {type(value).__name__}")
    if value < 0:
        raise ArgumentOutOfRangeException("MaximumRetries cannot be negative.")
    return value


def _validate_optional_timespan(value: object, parameter: str) -> TimeSpan | None:
    from afsdk_fake.exceptions import ArgumentOutOfRangeException, FakeNotSupportedError

    if value is None:
        return None
    if isinstance(value, timedelta):
        raise FakeNotSupportedError(
            f"{parameter}: pass System.TimeSpan (e.g. System.TimeSpan.FromSeconds), "
            "not datetime.timedelta"
        )
    if not isinstance(value, TimeSpan):
        raise TypeError(f"{parameter} must be System.TimeSpan or None, not {type(value).__name__}")
    if value.TotalSeconds <= 0:
        raise ArgumentOutOfRangeException(f"{parameter} must be greater than zero.")
    return value


def _validate_bulk_payload_percent_threshold(value: object) -> int | None:
    from afsdk_fake.exceptions import ArgumentOutOfRangeException

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            f"BulkPayloadPercentThreshold must be int or None, not {type(value).__name__}"
        )
    if not 1 <= value <= 100:
        raise ArgumentOutOfRangeException("BulkPayloadPercentThreshold must be between 1 and 100.")
    return value


class PIPagingConfiguration:
    """一括取得のページング設定（OSIsoft.AF.PI.PIPagingConfiguration）。

    リファレンスの 3 つのコンストラクターを再現する:
    - PIPagingConfiguration(pageType, pageSize)
    - PIPagingConfiguration(pageType, pageSize, operationTimeoutOverride=None,
                            keepAliveTimeout=None, bulkPayloadPercentThreshold=None)
    - PIPagingConfiguration(pageType, pageSize, maximumRetries,
                            operationTimeoutOverride=None, keepAliveTimeout=None,
                            bulkPayloadPercentThreshold=None)
    """

    __slots__ = (
        "_page_type",
        "_page_size",
        "_maximum_retries",
        "_operation_timeout_override",
        "_keep_alive_timeout",
        "_bulk_payload_percent_threshold",
        "_error",
    )

    @overload
    def __init__(
        self,
        pageType: PIPageType,
        pageSize: int,
        operationTimeoutOverride: TimeSpan | None = None,
        keepAliveTimeout: TimeSpan | None = None,
        bulkPayloadPercentThreshold: int | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        pageType: PIPageType,
        pageSize: int,
        maximumRetries: int,
        operationTimeoutOverride: TimeSpan | None = None,
        keepAliveTimeout: TimeSpan | None = None,
        bulkPayloadPercentThreshold: int | None = None,
    ) -> None: ...

    def __init__(
        self,
        pageType: PIPageType,
        pageSize: int,
        *args: object,
        maximumRetries: int | None = None,
        operationTimeoutOverride: TimeSpan | None = None,
        keepAliveTimeout: TimeSpan | None = None,
        bulkPayloadPercentThreshold: int | None = None,
    ) -> None:
        max_retries: object = _DEFAULT_MAXIMUM_RETRIES if maximumRetries is None else maximumRetries
        op_timeout: object = operationTimeoutOverride
        keep_alive: object = keepAliveTimeout
        payload_pct: object = bulkPayloadPercentThreshold

        if args:
            if isinstance(args[0], int) and not isinstance(args[0], bool):
                if len(args) > 4:
                    raise TypeError(
                        f"PIPagingConfiguration expected at most 6 arguments, got {2 + len(args)}"
                    )
                if maximumRetries is not None:
                    raise TypeError("got multiple values for argument 'maximumRetries'")
                max_retries = args[0]
                rest = args[1:]
            else:
                if len(args) > 3:
                    raise TypeError(
                        f"PIPagingConfiguration expected at most 5 arguments, got {2 + len(args)}"
                    )
                rest = args
            if len(rest) >= 1:
                if operationTimeoutOverride is not None:
                    raise TypeError("got multiple values for argument 'operationTimeoutOverride'")
                op_timeout = rest[0]
            if len(rest) >= 2:
                if keepAliveTimeout is not None:
                    raise TypeError("got multiple values for argument 'keepAliveTimeout'")
                keep_alive = rest[1]
            if len(rest) >= 3:
                if bulkPayloadPercentThreshold is not None:
                    raise TypeError(
                        "got multiple values for argument 'bulkPayloadPercentThreshold'"
                    )
                payload_pct = rest[2]

        self._page_type: PIPageType = _validate_page_type(pageType)
        self._page_size: int = _validate_page_size(pageSize)
        self._maximum_retries: int = _validate_maximum_retries(max_retries)
        self._operation_timeout_override: TimeSpan | None = _validate_optional_timespan(
            op_timeout, "OperationTimeoutOverride"
        )
        self._keep_alive_timeout: TimeSpan | None = _validate_optional_timespan(
            keep_alive, "KeepAliveTimeout"
        )
        self._bulk_payload_percent_threshold: int | None = _validate_bulk_payload_percent_threshold(
            payload_pct
        )
        self._error: NetException | None = None

    @property
    def PageType(self) -> PIPageType:
        return self._page_type

    @PageType.setter
    def PageType(self, value: PIPageType) -> None:
        self._page_type = _validate_page_type(value)

    @property
    def PageSize(self) -> int:
        return self._page_size

    @PageSize.setter
    def PageSize(self, value: int) -> None:
        self._page_size = _validate_page_size(value)

    @property
    def MaximumRetries(self) -> int:
        return self._maximum_retries

    @MaximumRetries.setter
    def MaximumRetries(self, value: int) -> None:
        self._maximum_retries = _validate_maximum_retries(value)

    @property
    def OperationTimeoutOverride(self) -> TimeSpan | None:
        return self._operation_timeout_override

    @OperationTimeoutOverride.setter
    def OperationTimeoutOverride(self, value: TimeSpan | None) -> None:
        self._operation_timeout_override = _validate_optional_timespan(
            value, "OperationTimeoutOverride"
        )

    @property
    def KeepAliveTimeout(self) -> TimeSpan | None:
        return self._keep_alive_timeout

    @KeepAliveTimeout.setter
    def KeepAliveTimeout(self, value: TimeSpan | None) -> None:
        self._keep_alive_timeout = _validate_optional_timespan(value, "KeepAliveTimeout")

    @property
    def BulkPayloadPercentThreshold(self) -> int | None:
        return self._bulk_payload_percent_threshold

    @BulkPayloadPercentThreshold.setter
    def BulkPayloadPercentThreshold(self, value: int | None) -> None:
        self._bulk_payload_percent_threshold = _validate_bulk_payload_percent_threshold(value)

    @property
    def Error(self) -> NetException | None:
        return self._error

    def _set_error(self, error: NetException | None) -> None:
        self._error = error


class PIPointList:
    """PI Point のリスト。一括取得のメソッドを持つ。

    一括取得の結果は PIPointList で最初に現れた順で、重複した PI Point は 1 回分だけ返す。
    複数値の一括取得は遅延評価で 1 回限り反復できる OneShotEnumerable を返す。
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
        return self._points[check_index(index, len(self._points))]

    def __setitem__(self, index: int, item: PIPoint) -> None:
        self._points[check_index(index, len(self._points))] = item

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
    ) -> OneShotEnumerable[AFValues]:
        """各 PI Point の記録値（遅延評価・1 回限り反復可能）。"""
        from afsdk_fake.exceptions import ArgumentOutOfRangeException

        unique, config = self._prepare_bulk(pagingConfig)
        if maxCount < 0:
            raise ArgumentOutOfRangeException("maxCount cannot be less than zero")
        return self._bulk_stream(
            unique,
            config,
            lambda point: _values_or_error(
                point,
                lambda p: p.RecordedValues(
                    timeRange, boundaryType, filterExpression, includeFilteredValues, maxCount
                ),
            ),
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
    ) -> OneShotEnumerable[AFValues]:
        """各 PI Point の件数指定の記録値（遅延評価・1 回限り反復可能）。"""
        from afsdk_fake.exceptions import ArgumentException

        unique, config = self._prepare_bulk(pagingConfig)
        if count <= 0:
            raise ArgumentException("count must be greater than zero")
        return self._bulk_stream(
            unique,
            config,
            lambda point: _values_or_error(
                point,
                lambda p: p.RecordedValuesByCount(
                    startTime, count, forward, boundaryType, filterExpression, includeFilteredValues
                ),
            ),
        )

    def InterpolatedValues(
        self,
        timeRange: AFTimeRange,
        interval: AFTimeSpan,
        filterExpression: str | None,
        includeFilteredValues: bool,
        pagingConfig: PIPagingConfiguration | None,
    ) -> OneShotEnumerable[AFValues]:
        """各 PI Point の一定間隔の内挿値（遅延評価・1 回限り反復可能）。"""
        unique, config = self._prepare_bulk(pagingConfig)
        _step_times(timeRange, interval)
        return self._bulk_stream(
            unique,
            config,
            lambda point: _values_or_error(
                point,
                lambda p: p.InterpolatedValues(
                    timeRange, interval, filterExpression, includeFilteredValues
                ),
            ),
        )

    def InterpolatedValuesByCount(
        self,
        timeRange: AFTimeRange,
        numberOfValues: int,
        filterExpression: str | None,
        includeFilteredValues: bool,
        pagingConfig: PIPagingConfiguration | None,
    ) -> OneShotEnumerable[AFValues]:
        """各 PI Point の件数指定の内挿値（遅延評価・1 回限り反復可能）。"""
        unique, config = self._prepare_bulk(pagingConfig)
        _count_times(timeRange, numberOfValues)
        return self._bulk_stream(
            unique,
            config,
            lambda point: _values_or_error(
                point,
                lambda p: p.InterpolatedValuesByCount(
                    timeRange, numberOfValues, filterExpression, includeFilteredValues
                ),
            ),
        )

    def InterpolatedValuesAtTimes(
        self,
        times: Iterable[AFTime] | None,
        filterExpression: str | None,
        includeFilteredValues: bool,
        pagingConfig: PIPagingConfiguration | None,
    ) -> OneShotEnumerable[AFValues]:
        """各 PI Point の指定時刻の内挿値（遅延評価・1 回限り反復可能）。"""
        from afsdk_fake.exceptions import ArgumentException, ArgumentNullException

        unique, config = self._prepare_bulk(pagingConfig)
        if times is None:
            raise ArgumentNullException("times")
        time_list = List(require_net_enumerable(times, "times"))
        utc_times = [time.UtcTime for time in time_list]
        pairs = list(zip(utc_times, utc_times[1:], strict=False))
        if not (all(a <= b for a, b in pairs) or all(a >= b for a, b in pairs)):
            raise ArgumentException("The times list must be monotonic.")
        return self._bulk_stream(
            unique,
            config,
            lambda point: _values_or_error(
                point,
                lambda p: p.InterpolatedValuesAtTimes(
                    time_list, filterExpression, includeFilteredValues
                ),
            ),
        )

    def PlotValues(
        self,
        timeRange: AFTimeRange,
        intervals: int,
        pagingConfig: PIPagingConfiguration | None,
    ) -> OneShotEnumerable[AFValues]:
        """各 PI Point のプロット値（遅延評価・1 回限り反復可能）。"""
        unique, config = self._prepare_bulk(pagingConfig)
        _validate_plot_intervals(intervals)
        return self._bulk_stream(
            unique,
            config,
            lambda point: _values_or_error(point, lambda p: p.PlotValues(timeRange, intervals)),
        )

    def Summaries(
        self,
        timeRange: AFTimeRange,
        summaryDuration: AFTimeSpan,
        summaryTypes: AFSummaryTypes,
        calculationBasis: AFCalculationBasis,
        timeType: AFTimestampCalculation,
        pagingConfig: PIPagingConfiguration | None,
    ) -> OneShotEnumerable[Dictionary[AFSummaryTypes, AFValues]]:
        """各 PI Point の一定間隔のサマリー（遅延評価・1 回限り反復可能）。"""
        from afsdk_fake.summary import requested_types

        unique, config = self._prepare_bulk(pagingConfig)
        types = requested_types(summaryTypes)
        _step_times(timeRange, summaryDuration)

        def summarize_point(point: PIPoint) -> Dictionary[AFSummaryTypes, AFValues]:
            try:
                return point.Summaries(
                    timeRange, summaryDuration, summaryTypes, calculationBasis, timeType
                )
            except PIException as error:
                errors: Dictionary[AFSummaryTypes, AFValues] = Dictionary()
                for summary_type in types:
                    errors.Add(summary_type, _error_values(point, error))
                return errors

        return self._bulk_stream(unique, config, summarize_point)

    def Summary(
        self,
        timeRange: AFTimeRange,
        summaryTypes: AFSummaryTypes,
        calculationBasis: AFCalculationBasis,
        timeType: AFTimestampCalculation,
        pagingConfig: PIPagingConfiguration | None,
    ) -> OneShotEnumerable[Dictionary[AFSummaryTypes, AFValue]]:
        """各 PI Point の期間全体のサマリー（遅延評価・1 回限り反復可能）。

        PI Point 単位のエラーは、要求した各サマリー種別の結果をエラーの AFValue にして返す
        （Data Call Error Handling の Summary の規則）。
        """
        from afsdk_fake.summary import requested_types

        unique, config = self._prepare_bulk(pagingConfig)
        types = requested_types(summaryTypes)

        def summarize_point(point: PIPoint) -> Dictionary[AFSummaryTypes, AFValue]:
            try:
                return point.Summary(timeRange, summaryTypes, calculationBasis, timeType)
            except PIException as error:
                errors: Dictionary[AFSummaryTypes, AFValue] = Dictionary()
                for summary_type in types:
                    errors.Add(summary_type, _error_value(point, error))
                return errors

        return self._bulk_stream(unique, config, summarize_point)

    def _prepare_bulk(
        self, pagingConfig: PIPagingConfiguration | None
    ) -> tuple[list[PIPoint], PIPagingConfiguration]:
        """一括取得の共通事前検査（pagingConfig 非 None・単一サーバー・重複除去）。"""
        from afsdk_fake.exceptions import ArgumentNullException, FakeNotSupportedError

        if pagingConfig is None:
            raise ArgumentNullException("pagingConfig")
        unique = list(dict.fromkeys(self._points))
        if len({point.Server for point in unique}) > 1:
            raise FakeNotSupportedError("bulk calls across multiple PI Servers are not supported")
        return unique, pagingConfig

    def _bulk_stream[T](
        self,
        unique: list[PIPoint],
        pagingConfig: PIPagingConfiguration,
        per_point: Callable[[PIPoint], T],
    ) -> OneShotEnumerable[T]:
        """一括取得の 1 回限り遅延評価ストリームを組み立てる。"""
        pagingConfig._set_error(None)

        def generate() -> Iterator[T]:
            if not unique:
                return
            from afsdk_fake.exceptions import OperationCanceledException
            from afsdk_fake.server import find_server

            server_def = find_server(unique[0].Server.Name)
            if server_def is not None and server_def.bulk_error is not None:
                bulk_err = (
                    PIException(server_def.bulk_error)
                    if isinstance(server_def.bulk_error, str)
                    else server_def.bulk_error
                )
                pagingConfig._set_error(bulk_err)
                raise OperationCanceledException("The operation was canceled.")
            for point in unique:
                yield per_point(point)

        return OneShotEnumerable(generate)


def _validate_plot_intervals(intervals: object) -> int:
    from afsdk_fake.exceptions import ArgumentOutOfRangeException

    if isinstance(intervals, bool) or not isinstance(intervals, int):
        raise TypeError(f"intervals must be int, not {type(intervals).__name__}")
    if intervals <= 0:
        raise ArgumentOutOfRangeException("The intervals must be greater than zero.")
    return intervals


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
