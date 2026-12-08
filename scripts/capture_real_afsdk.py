"""本物の AF SDK で pythonnet の型変換を確認し、疑似 AF SDK と比べるための結果を記録する。

使い方は scripts/README.md を参照。疑似 AF SDK に対しても実行でき、テストで構造を確認する。
"""

import argparse
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from afsdk_wrapper.core import (
    BoundaryType,
    CalculationBasis,
    DigitalState,
    PIValue,
    PointError,
    PointSummaries,
    PointValues,
    SummaryType,
)

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]

_MISSING_TAG = "__afsdk_wrapper_missing_tag__"
_ALL_SUMMARY_TYPES = frozenset(SummaryType)


class _Names:
    """出力に含めるタグ名・サーバー名の置き換え。"""

    def __init__(
        self, tag: str, tag_alias: str | None, server: str, server_alias: str | None
    ) -> None:
        self._replacements = {
            tag.lower(): tag_alias or tag,
            server.lower(): server_alias or server,
        }

    def __call__(self, name: str) -> str:
        return self._replacements.get(name.lower(), name)


def _iso(time: datetime) -> str:
    return time.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _value_json(value: PIValue) -> JsonValue:
    data: JsonValue
    if isinstance(value.value, DigitalState):
        data = {"digital_state": value.value.name, "code": value.value.code}
    else:
        data = value.value
    return {
        "timestamp": _iso(value.timestamp),
        "value": data,
        "quality": value.quality.value,
        "substituted": value.substituted,
        "annotated": value.annotated,
    }


def _result_json(
    result: PointValues | PointSummaries | PointError, names: _Names
) -> dict[str, JsonValue]:
    if isinstance(result, PointError):
        return {
            "point_name": names(result.point_name),
            "error": result.kind.value,
            "message": result.message,
        }
    if isinstance(result, PointValues):
        values: JsonValue = [_value_json(value) for value in result.values]
        return {"point_name": names(result.point_name), "values": values}
    summaries: dict[str, JsonValue] = {
        summary_type.value: [_value_json(value) for value in values]
        for summary_type, values in result.summaries.items()
    }
    return {"point_name": names(result.point_name), "summaries": summaries}


def _pythonnet_checks(server_name: str, tag: str) -> list[JsonValue]:
    """pythonnet の型変換の確認。失敗した時点で例外で止まる。"""
    from OSIsoft.AF.Asset import AFValueStatus
    from OSIsoft.AF.Data import AFSummaryTypes
    from OSIsoft.AF.PI import PIPoint, PIServers

    from afsdk_wrapper.adapters import convert

    checks: list[JsonValue] = []
    server = PIServers()[server_name]
    if server is None:
        raise SystemExit(f"PI Data Archive not found: {server_name}")

    points = PIPoint.FindPIPoints(server, convert.to_net_list([tag]), None)
    checks.append({"name": "list to IList<String>", "found": len(points)})

    checks.append(
        {
            "name": "int() of enum values",
            "point_type": int(points[0].PointType) if points else None,
            "status_good": int(AFValueStatus.Good),
        }
    )
    combined = convert.to_af_summary_types({SummaryType.AVERAGE, SummaryType.COUNT})
    checks.append(
        {
            "name": "AFSummaryTypes flags",
            "combined": int(combined),
            "expected": int(AFSummaryTypes.Average) + int(AFSummaryTypes.Count),
        }
    )
    sample = datetime(2026, 1, 1, 12, 34, 56, 789000, tzinfo=UTC)
    checks.append(
        {
            "name": "datetime round trip via AFTime(Double)",
            "input": _iso(sample),
            "output": _iso(convert.to_datetime(convert.to_af_time(sample))),
        }
    )
    checks.append(
        {
            "name": "missing server lookup",
            "is_none": PIServers()[_MISSING_TAG] is None,
        }
    )
    return checks


def _midpoints(values: Sequence[PIValue]) -> list[datetime]:
    """記録値の間の中点と、最初の記録値の 1 秒前（内挿の比較用）。"""
    times = sorted({value.timestamp for value in values})
    result = [times[0] - timedelta(seconds=1)] if times else []
    result.extend(a + (b - a) / 2 for a, b in zip(times, times[1:], strict=False))
    return result


def capture(
    server_name: str,
    tag: str,
    start: str,
    end: str,
    interval: str,
    tag_alias: str | None = None,
    server_alias: str | None = None,
) -> dict[str, JsonValue]:
    """AF SDK を読み込んだ後に呼ぶ。結果を JSON に書ける形で返す。"""
    from afsdk_wrapper.adapters import convert
    from afsdk_wrapper.adapters.client import PIClient

    names = _Names(tag, tag_alias, server_name, server_alias)
    client = PIClient.connect(server_name)
    time_range = convert.to_af_time_range(start, end)
    range_start = convert.to_datetime(time_range.StartTime)
    range_end = convert.to_datetime(time_range.EndTime)

    def values(result: PointValues | PointError) -> JsonValue:
        return _result_json(result, names)

    raw = client.recorded_values(tag, range_start, range_end, BoundaryType.OUTSIDE)
    captures: dict[str, JsonValue] = {
        "raw_outside": values(raw),
        "recorded": {
            boundary.value: values(client.recorded_values(tag, range_start, range_end, boundary))
            for boundary in BoundaryType
        },
        "interpolated_values": values(
            client.interpolated_values(tag, range_start, range_end, interval)
        ),
        "interpolated_at_midpoints": values(
            client.interpolated_values_at_times(tag, _midpoints(raw.values))
        ),
        "summary": {
            basis.value: _result_json(
                client.summary(tag, range_start, range_end, _ALL_SUMMARY_TYPES, basis), names
            )
            for basis in CalculationBasis
        },
        "summaries": {
            basis.value: _result_json(
                client.summaries(tag, range_start, range_end, interval, _ALL_SUMMARY_TYPES, basis),
                names,
            )
            for basis in (CalculationBasis.TIME_WEIGHTED, CalculationBasis.EVENT_WEIGHTED)
        },
        "find_points_lowercase": [names(p.name) for p in client.find_points(tag.lower())],
        "bulk_with_missing_name": [
            _result_json(result, names)
            for result in client.recorded_values([tag, _MISSING_TAG], range_start, range_end)
        ],
    }
    return {
        "server": names(server_name),
        "tag": names(tag),
        "start": _iso(range_start),
        "end": _iso(range_end),
        "interval": interval,
        "captured_at": _iso(datetime.now(UTC)),
        "pythonnet_checks": _pythonnet_checks(server_name, tag),
        "captures": captures,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, help="PI Data Archive の名前")
    parser.add_argument("--tag", required=True, help="数値型のタグ名")
    parser.add_argument("--start", required=True, help="開始時刻（PI 時刻文字列）")
    parser.add_argument("--end", required=True, help="終了時刻（PI 時刻文字列）")
    parser.add_argument("--interval", default="1h", help="内挿値・サマリーの間隔")
    parser.add_argument("--tag-alias", help="出力でタグ名を置き換える名前")
    parser.add_argument("--server-alias", help="出力でサーバー名を置き換える名前")
    parser.add_argument("--output", required=True, type=Path, help="出力する JSON のパス")
    args = parser.parse_args(argv)

    from afsdk_wrapper.adapters import load_afsdk

    load_afsdk()
    result = capture(
        args.server,
        args.tag,
        args.start,
        args.end,
        args.interval,
        args.tag_alias,
        args.server_alias,
    )
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
