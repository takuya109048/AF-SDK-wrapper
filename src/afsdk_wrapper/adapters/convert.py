"""AF SDK の型と core のデータ型の相互変換。

本物（pythonnet 経由）と疑似 AF SDK の型の差は、ここに閉じ込める
（adapters/README.md の「変換関数」）。
"""

from collections.abc import Iterable
from datetime import datetime, timedelta

from OSIsoft.AF.Asset import AFAttribute, AFElement, AFEnumerationValue, AFValue, AFValues
from OSIsoft.AF.Data import (
    AFBoundaryType,
    AFCalculationBasis,
    AFRetrievalMode,
    AFSummaryTypes,
    AFTimestampCalculation,
)
from OSIsoft.AF.PI import PIPoint, PIPointType
from OSIsoft.AF.Time import AFTime, AFTimeRange, AFTimeSpan
from System import Convert, String
from System import Exception as NetException
from System.Collections.Generic import List

from afsdk_wrapper.adapters.net_errors import translate_errors
from afsdk_wrapper.core import (
    AttributeInfo,
    AttributeValue,
    BoundaryType,
    CalculationBasis,
    DigitalState,
    ElementInfo,
    InvalidArgumentError,
    PIValue,
    PIValueData,
    PointError,
    PointErrorKind,
    PointInfo,
    PointType,
    RetrievalMode,
    SummaryType,
    TimestampCalculation,
    datetime_from_utc_seconds,
    interval_seconds,
    pi_value_from_parts,
    pi_values_from_parts,
    utc_seconds,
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


_POINT_TYPES: dict[int, PointType] = {
    enum_value(PIPointType.Null): PointType.NULL,
    enum_value(PIPointType.Int16): PointType.INT16,
    enum_value(PIPointType.Int32): PointType.INT32,
    enum_value(PIPointType.Float16): PointType.FLOAT16,
    enum_value(PIPointType.Float32): PointType.FLOAT32,
    enum_value(PIPointType.Float64): PointType.FLOAT64,
    enum_value(PIPointType.Digital): PointType.DIGITAL,
    enum_value(PIPointType.Blob): PointType.BLOB,
    enum_value(PIPointType.Timestamp): PointType.TIMESTAMP,
    enum_value(PIPointType.String): PointType.STRING,
}
"""PIPointType の値 → PointType。"""

_SUMMARY_TYPES: dict[SummaryType, AFSummaryTypes] = {
    SummaryType.TOTAL: AFSummaryTypes.Total,
    SummaryType.AVERAGE: AFSummaryTypes.Average,
    SummaryType.MINIMUM: AFSummaryTypes.Minimum,
    SummaryType.MAXIMUM: AFSummaryTypes.Maximum,
    SummaryType.RANGE: AFSummaryTypes.Range,
    SummaryType.STD_DEV: AFSummaryTypes.StdDev,
    SummaryType.POPULATION_STD_DEV: AFSummaryTypes.PopulationStdDev,
    SummaryType.COUNT: AFSummaryTypes.Count,
    SummaryType.PERCENT_GOOD: AFSummaryTypes.PercentGood,
}

_SUMMARY_TYPES_BY_VALUE: dict[int, SummaryType] = {
    enum_value(af_type): summary_type for summary_type, af_type in _SUMMARY_TYPES.items()
}

_CALCULATION_BASES: dict[CalculationBasis, AFCalculationBasis] = {
    CalculationBasis.TIME_WEIGHTED: AFCalculationBasis.TimeWeighted,
    CalculationBasis.EVENT_WEIGHTED: AFCalculationBasis.EventWeighted,
    CalculationBasis.TIME_WEIGHTED_CONTINUOUS: AFCalculationBasis.TimeWeightedContinuous,
    CalculationBasis.TIME_WEIGHTED_DISCRETE: AFCalculationBasis.TimeWeightedDiscrete,
    CalculationBasis.EVENT_WEIGHTED_EXCLUDE_MOST_RECENT_EVENT: (
        AFCalculationBasis.EventWeightedExcludeMostRecentEvent
    ),
    CalculationBasis.EVENT_WEIGHTED_EXCLUDE_EARLIEST_EVENT: (
        AFCalculationBasis.EventWeightedExcludeEarliestEvent
    ),
    CalculationBasis.EVENT_WEIGHTED_INCLUDE_BOTH_ENDS: (
        AFCalculationBasis.EventWeightedIncludeBothEnds
    ),
}

_TIMESTAMP_CALCULATIONS: dict[TimestampCalculation, AFTimestampCalculation] = {
    TimestampCalculation.AUTO: AFTimestampCalculation.Auto,
    TimestampCalculation.EARLIEST_TIME: AFTimestampCalculation.EarliestTime,
    TimestampCalculation.MOST_RECENT_TIME: AFTimestampCalculation.MostRecentTime,
}

_BOUNDARY_TYPES: dict[BoundaryType, AFBoundaryType] = {
    BoundaryType.INSIDE: AFBoundaryType.Inside,
    BoundaryType.OUTSIDE: AFBoundaryType.Outside,
    BoundaryType.INTERPOLATED: AFBoundaryType.Interpolated,
}

_RETRIEVAL_MODES: dict[RetrievalMode, AFRetrievalMode] = {
    RetrievalMode.AUTO: AFRetrievalMode.Auto,
    RetrievalMode.AT_OR_BEFORE: AFRetrievalMode.AtOrBefore,
    RetrievalMode.AT_OR_AFTER: AFRetrievalMode.AtOrAfter,
    RetrievalMode.EXACT: AFRetrievalMode.Exact,
    RetrievalMode.BEFORE: AFRetrievalMode.Before,
    RetrievalMode.AFTER: AFRetrievalMode.After,
}


def to_af_time(time: TimeInput) -> AFTime:
    """時刻を AFTime にする。datetime はタイムゾーン付きに限る。"""
    if isinstance(time, str):
        with translate_errors():
            return AFTime(time)
    return AFTime(utc_seconds(time))


def to_af_time_range(start: TimeInput, end: TimeInput) -> AFTimeRange:
    """時間範囲を AFTimeRange にする。両方が文字列なら相対指定の規則を AF SDK に適用させる。"""
    if isinstance(start, str) and isinstance(end, str):
        with translate_errors():
            return AFTimeRange(start, end)
    return AFTimeRange(to_af_time(start), to_af_time(end))


def to_af_time_span(interval: IntervalInput) -> AFTimeSpan:
    """間隔を AFTimeSpan にする。"""
    if isinstance(interval, str):
        with translate_errors():
            return AFTimeSpan.Parse(interval)
    return AFTimeSpan(0, 0, 0, 0.0, 0.0, interval_seconds(interval), 0.0)


def to_string_list(items: Iterable[str]) -> List[String]:
    """IEnumerable<String> / IList<String> の引数に渡す .NET の List<String>。"""
    result = List[String]()
    for item in items:
        result.Add(item)
    return result


def to_af_time_list(times: Iterable[TimeInput]) -> List[AFTime]:
    """IList<AFTime> の引数に渡す .NET の List<AFTime>。"""
    result = List[AFTime]()
    for time in times:
        result.Add(to_af_time(time))
    return result


def to_af_summary_types(summary_types: Iterable[SummaryType]) -> AFSummaryTypes:
    """SummaryType の集合を AFSummaryTypes のフラグに合成する。空集合は InvalidArgumentError。"""
    types = frozenset(summary_types)
    if not types:
        raise InvalidArgumentError("summary_types must not be empty")
    # フラグの合成は int のビット和で行い、列挙型のコンストラクタで AFSummaryTypes に戻す
    # （.NET の列挙型に対する | が pythonnet で使えるかは文書で確認できないため）。
    bits = 0
    for member in types:
        bits |= enum_value(_SUMMARY_TYPES[member])
    return AFSummaryTypes(bits)


def to_summary_type(summary_type: AFSummaryTypes) -> SummaryType:
    return _SUMMARY_TYPES_BY_VALUE[enum_value(summary_type)]


def to_af_calculation_basis(basis: CalculationBasis) -> AFCalculationBasis:
    return _CALCULATION_BASES[basis]


def to_af_timestamp_calculation(timestamp: TimestampCalculation) -> AFTimestampCalculation:
    return _TIMESTAMP_CALCULATIONS[timestamp]


def to_af_boundary_type(boundary: BoundaryType) -> AFBoundaryType:
    return _BOUNDARY_TYPES[boundary]


def to_af_retrieval_mode(mode: RetrievalMode) -> AFRetrievalMode:
    return _RETRIEVAL_MODES[mode]


def to_datetime(time: AFTime) -> datetime:
    """AFTime を UTC の datetime にする（UtcSeconds をマイクロ秒に丸める。実装は Rust）。"""
    return datetime_from_utc_seconds(time.UtcSeconds)


def to_point_info(point: PIPoint) -> PointInfo:
    return PointInfo(
        name=point.Name, point_type=_POINT_TYPES[enum_value(point.PointType)], step=point.Step
    )


def _to_value_data(value: object) -> PIValueData:
    if isinstance(value, AFEnumerationValue):
        return DigitalState(value.Name, value.Value)
    if isinstance(value, bool | int | float | str):
        return value
    return str(value)


def to_pi_value(value: AFValue) -> PIValue:
    """AFValue を PIValue にする。タイムスタンプのない値は InvalidArgumentError。"""
    if value.Timestamp is None:
        raise InvalidArgumentError("AFValue has no timestamp")
    return pi_value_from_parts(
        value.Timestamp.UtcSeconds, _to_value_data(value.Value), enum_value(value.Status)
    )


def to_pi_values(values: AFValues) -> tuple[PIValue, ...]:
    """AFValues を PIValue のタプルにする（.NET から取り出した値を Rust にまとめて渡す）。"""
    seconds: list[float] = []
    data: list[PIValueData] = []
    statuses: list[int] = []
    for value in values:
        if value.Timestamp is None:
            raise InvalidArgumentError("AFValue has no timestamp")
        seconds.append(value.Timestamp.UtcSeconds)
        data.append(_to_value_data(value.Value))
        statuses.append(enum_value(value.Status))
    return pi_values_from_parts(seconds, data, statuses)


def wrapped_value_error(value: AFValue, point: PIPoint | None = None) -> PointError | None:
    """一括取得でエラーを包んだ AFValue なら PointError にする。"""
    error = value.Value
    if not isinstance(error, NetException) or value.IsGood:
        return None
    owner = point if point is not None else value.PIPoint
    name = "" if owner is None else owner.Name
    return PointError(point_name=name, kind=PointErrorKind.DATA_ERROR, message=str(error))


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
