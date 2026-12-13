"""AF SDK の型と core のデータ型の相互変換。

本物（pythonnet 経由）と疑似 AF SDK の型の差は、ここに閉じ込める
（adapters/README.md の「変換関数」）。
"""

from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import Decimal as PyDecimal

import System
from OSIsoft.AF.Asset import AFAttribute, AFElement, AFEnumerationValue, AFValue, AFValues
from OSIsoft.AF.Data import (
    AFBoundaryType,
    AFCalculationBasis,
    AFRetrievalMode,
    AFSummaryTypes,
    AFTimestampCalculation,
)
from OSIsoft.AF.PI import PIPageType, PIPoint, PIPointType
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan
from System import Convert, String, TimeSpan
from System import Exception as NetException
from System.Collections.Generic import Dictionary, List

from afsdk_wrapper.adapters import bridge
from afsdk_wrapper.adapters.net_errors import translate_errors
from afsdk_wrapper.core import (
    AttributeInfo,
    AttributeValue,
    BoundaryType,
    CalculationBasis,
    DigitalState,
    ElementInfo,
    InvalidArgumentError,
    PageType,
    PIValue,
    PIValueData,
    PointColumns,
    PointError,
    PointErrorKind,
    PointInfo,
    PointSummaryColumns,
    PointType,
    PointValues,
    RetrievalMode,
    SummaryType,
    TimestampCalculation,
    boundary_type_af_value,
    calculation_basis_af_value,
    datetime_from_utc_seconds,
    interval_seconds,
    page_type_af_value,
    pi_value_from_parts,
    pi_values_from_parts,
    point_columns_from_parts,
    point_summary_columns_from_parts,
    point_summary_columns_from_value_parts,
    point_type_from_af_value,
    point_values_from_parts,
    retrieval_mode_af_value,
    summary_type_from_af_value,
    summary_types_af_value,
    timestamp_calculation_af_value,
    utc_seconds,
)

_NET_DECIMAL: type[object] | None = (
    raw_dec if isinstance(raw_dec := getattr(System, "Decimal", None), type) else None
)

TimeInput = datetime | str
"""時刻の指定: タイムゾーン付きの datetime、または PI 時刻文字列。"""

IntervalInput = timedelta | str
"""間隔の指定: timedelta（UTC で等間隔）、または AF SDK の間隔文字列。"""


def enum_value(member: object) -> int:
    """.NET の列挙型の値を int にする。

    pythonnet 3 は列挙型と int の暗黙の変換を廃止しており、int() が使えるかは文書で
    確認できないため、.NET の Convert.ToInt32(Object) を使う。
    """
    return Convert.ToInt32(member)


def to_af_time(time: TimeInput) -> AFTime:
    """時刻を AFTime にする。datetime はタイムゾーン付きに限る。"""
    if isinstance(time, str):
        with translate_errors():
            return AFTime(time)
    seconds = utc_seconds(time)
    with translate_errors():
        return AFTime(seconds)


def to_af_time_range(start: TimeInput, end: TimeInput) -> AFTimeRange:
    """時間範囲を AFTimeRange にする。両方が文字列なら相対指定の規則を AF SDK に適用させる。"""
    if isinstance(start, str) and isinstance(end, str):
        with translate_errors():
            return AFTimeRange(start, end)
    af_start = to_af_time(start)
    af_end = to_af_time(end)
    with translate_errors():
        return AFTimeRange(af_start, af_end)


def to_af_time_span(interval: IntervalInput) -> AFTimeSpan:
    """間隔を AFTimeSpan にする。"""
    if isinstance(interval, str):
        with translate_errors():
            return AFTimeSpan.Parse(interval)
    seconds = interval_seconds(interval)
    with translate_errors():
        return AFTimeSpan(0, 0, 0, 0.0, 0.0, seconds, 0.0)


def to_net_time_span(duration: timedelta) -> TimeSpan:
    """timedelta を .NET の System.TimeSpan にする。"""
    seconds = interval_seconds(duration)
    with translate_errors():
        return TimeSpan.FromSeconds(seconds)


def to_string_list(items: Iterable[str]) -> List[String]:
    """IEnumerable<String> / IList<String> の引数に渡す .NET の List<String>。"""
    result = List[String]()
    for item in items:
        result.Add(item)
    return result


def to_af_time_list(times: Iterable[TimeInput]) -> List[AFTime]:
    """IList<AFTime> の引数に渡す .NET の List<AFTime>。"""
    return af_time_list(to_af_time(time) for time in times)


def af_time_list(times: Iterable[AFTime]) -> List[AFTime]:
    """AFTime の列を、IList<AFTime> の引数に渡す .NET の List<AFTime> にする。"""
    result = List[AFTime]()
    for time in times:
        result.Add(time)
    return result


def to_af_time_range_list(ranges: Iterable[AFTimeRange]) -> List[AFTimeRange]:
    """IList<AFTimeRange> の引数に渡す .NET の List<AFTimeRange>。"""
    result = List[AFTimeRange]()
    for time_range in ranges:
        result.Add(time_range)
    return result


def to_af_summary_types(summary_types: Iterable[SummaryType]) -> AFSummaryTypes:
    """SummaryType の集合を AFSummaryTypes のフラグにする。空集合は InvalidArgumentError。

    ビット和は core（Rust）で求め、列挙型のコンストラクタで AFSummaryTypes に戻す
    （.NET の列挙型に対する | が pythonnet で使えるかは文書で確認できないため）。
    """
    return AFSummaryTypes(summary_types_af_value(summary_types))


def to_summary_type(summary_type: AFSummaryTypes) -> SummaryType:
    return summary_type_from_af_value(enum_value(summary_type))


def to_af_calculation_basis(basis: CalculationBasis) -> AFCalculationBasis:
    return AFCalculationBasis(calculation_basis_af_value(basis))


def to_af_timestamp_calculation(timestamp: TimestampCalculation) -> AFTimestampCalculation:
    return AFTimestampCalculation(timestamp_calculation_af_value(timestamp))


def to_af_boundary_type(boundary: BoundaryType) -> AFBoundaryType:
    return AFBoundaryType(boundary_type_af_value(boundary))


def to_af_retrieval_mode(mode: RetrievalMode) -> AFRetrievalMode:
    return AFRetrievalMode(retrieval_mode_af_value(mode))


def to_af_page_type(page_type: PageType) -> PIPageType:
    return PIPageType(page_type_af_value(page_type))


def to_datetime(time: AFTime) -> datetime:
    """AFTime を UTC の datetime にする（UtcSeconds をマイクロ秒に丸める。実装は Rust）。"""
    return datetime_from_utc_seconds(time.UtcSeconds)


def to_point_type(point_type: PIPointType) -> PointType:
    """PIPointType を PointType にする。対応しない値は InvalidArgumentError。"""
    return point_type_from_af_value(enum_value(point_type))


def to_point_info(point: PIPoint) -> PointInfo:
    return PointInfo(name=point.Name, point_type=to_point_type(point.PointType), step=point.Step)


def _to_value_data(value: object) -> PIValueData:
    # 多くの値は float などの組み込みの型のため、先に型そのもので判定する
    if type(value) is float or type(value) is int or type(value) is str:
        return value
    if isinstance(value, AFEnumerationValue):
        return DigitalState(value.Name, value.Value)
    if isinstance(value, bool | int | float | str):
        return value
    return str(value)


def _utc_seconds(value: AFValue) -> float:
    """AFValue の時刻（UtcSeconds）。.NET のプロパティの参照は 1 回にする。"""
    timestamp = value.Timestamp
    if timestamp is None:
        raise InvalidArgumentError("AFValue has no timestamp")
    return timestamp.UtcSeconds


def to_pi_value(value: AFValue) -> PIValue:
    """AFValue を PIValue にする。タイムスタンプのない値は InvalidArgumentError。"""
    return pi_value_from_parts(
        _utc_seconds(value), _to_value_data(value.Value), enum_value(value.Status)
    )


_UNSET = object()


def _extract_value_parts(
    values: AFValues,
) -> tuple[list[float], list[PIValueData], list[int]]:
    """AFValues から時刻・値・状態の列を取り出す。

    値の数だけ回るため、.NET のプロパティの参照は 1 値につき 1 回ずつにし、
    最頻出の組み込み型はインラインで判定する。直前と同じ Status オブジェクト（is で同一）
    の場合は Convert.ToInt32 の再呼び出しを省く。
    """
    seconds: list[float] = []
    data: list[PIValueData] = []
    statuses: list[int] = []
    add_seconds, add_data, add_status = seconds.append, data.append, statuses.append
    to_int = Convert.ToInt32
    to_data = _to_value_data
    last_status: object = _UNSET
    last_status_int = 0
    for value in values:
        timestamp = value.Timestamp
        if timestamp is None:
            raise InvalidArgumentError("AFValue has no timestamp")
        add_seconds(timestamp.UtcSeconds)
        raw = value.Value
        if type(raw) is float or type(raw) is int or type(raw) is str:
            add_data(raw)
        else:
            add_data(to_data(raw))
        status = value.Status
        if status is not last_status:
            last_status = status
            last_status_int = to_int(status)
        add_status(last_status_int)
    return seconds, data, statuses


def to_pi_values(values: AFValues) -> tuple[PIValue, ...]:
    """AFValues を PIValue のタプルにする（.NET から取り出した値を Rust にまとめて渡す）。"""
    seconds, data, statuses = _extract_value_parts(values)
    return pi_values_from_parts(seconds, data, statuses)


def to_point_values(point_name: str, values: AFValues) -> PointValues:
    """AFValues を PointValues にする（生成済みタプルの再検証を省く）。"""
    seconds, data, statuses = _extract_value_parts(values)
    return point_values_from_parts(point_name, seconds, data, statuses)


ColumnData = float | int | bool | None
"""列指向変換に渡す値（数値以外は None）。"""


def _extract_column_parts(
    values: AFValues,
) -> tuple[list[float], list[ColumnData], list[int]]:
    """AFValues から列指向変換用の時刻・数値（非数値は None）・状態を取り出す。"""
    seconds: list[float] = []
    data: list[ColumnData] = []
    statuses: list[int] = []
    _append_column_parts(values, seconds, data, statuses)
    return seconds, data, statuses


def _append_column_parts(
    values: Iterable[AFValue],
    seconds: list[float],
    data: list[ColumnData],
    statuses: list[int],
) -> None:
    """AFValue の列から時刻・数値（非数値は None）・状態を取り出し、各リストの末尾に加える。"""
    add_seconds, add_data, add_status = seconds.append, data.append, statuses.append
    to_int = Convert.ToInt32
    net_decimal = _NET_DECIMAL
    last_status: object = _UNSET
    last_status_int = 0
    for value in values:
        timestamp = value.Timestamp
        if timestamp is None:
            raise InvalidArgumentError("AFValue has no timestamp")
        add_seconds(timestamp.UtcSeconds)
        raw = value.Value
        if (
            type(raw) is float
            or type(raw) is int
            or type(raw) is bool
            or isinstance(raw, bool | int | float)
        ):
            add_data(raw)
        elif isinstance(raw, PyDecimal):
            add_data(float(raw))
        elif net_decimal is not None and isinstance(raw, net_decimal):
            add_data(Convert.ToDouble(raw))
        else:
            add_data(None)
        status = value.Status
        if status is not last_status:
            last_status = status
            last_status_int = to_int(status)
        add_status(last_status_int)


def _to_point_columns_python(point_name: str, values: AFValues) -> PointColumns:
    """Python ループで AFValues から列指向の PointColumns を作る（フォールバック経路）。"""
    seconds, data, statuses = _extract_column_parts(values)
    return point_columns_from_parts(point_name, seconds, data, statuses)


def to_point_columns(point_name: str, values: AFValues) -> PointColumns:
    """AFValues を列指向の PointColumns にする。

    オプションの C# ブリッジ DLL が有効なら 1 回の呼び出しで抽出し、
    未導入時は Python ループで取り出して Rust へ渡す。
    """
    bridged = bridge.extract_point_columns(point_name, values)
    if bridged is not None:
        return bridged
    return _to_point_columns_python(point_name, values)


def to_point_summary_columns(
    point_name: str, result: Dictionary[AFSummaryTypes, AFValues]
) -> PointSummaryColumns:
    """Summaries の 1 タグ分の結果（種別ごとの AFValues）を PointSummaryColumns にする。

    C# ブリッジ DLL が有効なら種別ごとに 1 回の呼び出しで抽出し、未導入時は全種別の値を
    Python ループで 1 本の列に取り出して Rust を 1 回だけ呼ぶ（種別ごとの件数で区切る）。
    IDictionary の反復は .NET と同じく KeyValuePair（pythonnet は Python の dict に変換しない）。
    """
    keys: list[int] = []
    if bridge.is_bridge_loaded():
        columns: list[PointColumns] = []
        for pair in result:
            keys.append(enum_value(pair.Key))
            columns.append(to_point_columns(point_name, pair.Value))
        return point_summary_columns_from_parts(point_name, keys, columns)
    counts: list[int] = []
    seconds: list[float] = []
    data: list[ColumnData] = []
    statuses: list[int] = []
    for pair in result:
        keys.append(enum_value(pair.Key))
        before = len(seconds)
        _append_column_parts(pair.Value, seconds, data, statuses)
        counts.append(len(seconds) - before)
    return point_summary_columns_from_value_parts(point_name, keys, counts, seconds, data, statuses)


def summary_to_point_summary_columns(
    point_name: str, result: Dictionary[AFSummaryTypes, AFValue]
) -> PointSummaryColumns:
    """Summary の 1 タグ分の結果（種別ごとの AFValue）を PointSummaryColumns にする。"""
    keys: list[int] = []
    seconds: list[float] = []
    data: list[ColumnData] = []
    statuses: list[int] = []
    for pair in result:
        keys.append(enum_value(pair.Key))
        _append_column_parts((pair.Value,), seconds, data, statuses)
    return point_summary_columns_from_value_parts(
        point_name, keys, [1] * len(keys), seconds, data, statuses
    )


def summaries_error(result: Dictionary[AFSummaryTypes, AFValues]) -> PointError | None:
    """一括取得のサマリーの結果で、いずれかの種別がエラーを包んだ AFValues なら PointError にする。

    PI Point 単位のエラーは要求した各種別の結果になる（C# ブリッジの CSR 一括パックと同じ規則）。
    エラー種別の PIPoint が None の場合は他の種別のエントリーからタグ名を補完する。
    """
    fallback_name = ""
    found_error: PointError | None = None
    for pair in result:
        values = pair.Value
        if not fallback_name:
            owner = values.PIPoint
            if owner is not None:
                fallback_name = owner.Name
        if found_error is None:
            error = wrapped_error(values)
            if error is not None:
                if error.point_name:
                    return error
                found_error = error
        elif fallback_name:
            break
    if found_error is None:
        return None
    if fallback_name:
        return PointError(fallback_name, found_error.kind, found_error.message)
    return found_error


def summary_error(result: Dictionary[AFSummaryTypes, AFValue]) -> PointError | None:
    """一括取得の Summary の結果で、いずれかの種別がエラーの AFValue なら PointError にする。

    エラー種別の PIPoint が None の場合は他の種別のエントリーからタグ名を補完する。
    """
    fallback_name = ""
    found_error: PointError | None = None
    for pair in result:
        value = pair.Value
        if not fallback_name:
            owner = value.PIPoint
            if owner is not None:
                fallback_name = owner.Name
        if found_error is None:
            error = wrapped_value_error(value)
            if error is not None:
                if error.point_name:
                    return error
                found_error = error
        elif fallback_name:
            break
    if found_error is None:
        return None
    if fallback_name:
        return PointError(fallback_name, found_error.kind, found_error.message)
    return found_error


def summaries_point_name(result: Dictionary[AFSummaryTypes, AFValues]) -> str:
    """一括取得のサマリーの結果に対応する PI Point の名前。結果が空なら InvalidArgumentError。"""
    for pair in result:
        return point_name(pair.Value)
    raise InvalidArgumentError("empty summaries result")


def summary_point_name(result: Dictionary[AFSummaryTypes, AFValue]) -> str:
    """一括取得の Summary の結果に対応する PI Point の名前。結果が空なら InvalidArgumentError。"""
    for pair in result:
        return value_point_name(pair.Value)
    raise InvalidArgumentError("empty summary result")


def wrapped_value_error(value: AFValue, point: PIPoint | None = None) -> PointError | None:
    """一括取得でエラーを包んだ AFValue なら PointError にする。

    本物 pythonnet の .NET 例外では str(error) が ToString()（型名・スタックトレース込み）を
    返すため、C# ブリッジとそろえて Message プロパティを優先する。
    """
    error = value.Value
    if not isinstance(error, NetException) or value.IsGood:
        return None
    owner = point if point is not None else value.PIPoint
    name = "" if owner is None else owner.Name
    raw_message = getattr(error, "Message", None)
    message = raw_message if isinstance(raw_message, str) and raw_message else str(error)
    return PointError(point_name=name, kind=PointErrorKind.DATA_ERROR, message=message)


def wrapped_error(values: AFValues) -> PointError | None:
    """一括取得でエラーを包んだ AFValues（例外の値 1 件だけ）なら PointError にする。"""
    if values.Count != 1:
        return None
    (value,) = values
    return wrapped_value_error(value, values.PIPoint)


def value_point_name(value: AFValue) -> str:
    """AFValue に対応する PI Point の名前。"""
    if value.PIPoint is None:
        raise InvalidArgumentError("AFValue is not linked to a PI Point")
    return value.PIPoint.Name


def point_name(values: AFValues) -> str:
    """AFValues に対応する PI Point の名前。"""
    if values.PIPoint is None:
        raise InvalidArgumentError("AFValues is not linked to a PI Point")
    return values.PIPoint.Name


def to_element_info(element: AFElement) -> ElementInfo:
    return ElementInfo(
        name=element.Name,
        path=element.GetPath(),
        description=element.Description,
        has_children=element.HasChildren,
    )


def to_attribute_info(attribute: AFAttribute) -> AttributeInfo:
    """AFAttribute を AttributeInfo にする。PI Point を解決できなければ AF SDK の例外が伝わる。"""
    point = attribute.PIPoint
    return AttributeInfo(
        name=attribute.Name,
        path=attribute.GetPath(),
        description=attribute.Description,
        has_children=attribute.HasChildren,
        pi_point=None if point is None else point.Name,
    )


def to_attribute_value(attribute: AFAttribute, value: AFValue) -> AttributeValue:
    """属性の値を AttributeValue にする。値が null なら value は None。"""
    return AttributeValue(
        attribute_path=attribute.GetPath(),
        value=None if value.Value is None else to_pi_value(value),
    )
