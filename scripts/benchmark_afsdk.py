"""本物 / 疑似 AF SDK 上で recorded_values のボトルネック内訳を計測するスクリプト。

使い方は scripts/README.md を参照。
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
import statistics
import sys
import timeit
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

_UNSET = object()


@dataclass(frozen=True)
class TimingStats:
    """1 計測項目の統計値（ミリ秒）。"""

    min_ms: float
    median_ms: float


@dataclass(frozen=True)
class BenchmarkConfig:
    """計測の実行条件。"""

    mode: Literal["real", "fake"]
    server: str | None
    tag: str
    start: str
    end: str
    max_count: int = 0
    repeat: int = 5
    fake_count: int = 10_000


@dataclass(frozen=True)
class BenchmarkReport:
    """ボトルネック計測の結果全体。"""

    mode: str
    server_name: str
    tag: str
    start: str
    end: str
    max_count: int
    repeat: int
    event_count: int
    status_cache_hit_rate: float
    bridge_loaded: bool
    python_version: str
    platform: str
    package_version: str
    timings: dict[str, TimingStats]
    io_share_pct: float
    net_extract_share_pct: float
    rust_build_share_pct: float


def _measure(fn: Callable[[], object], repeat: int) -> TimingStats:
    samples = [elapsed * 1000.0 for elapsed in timeit.repeat(fn, number=1, repeat=repeat)]
    return TimingStats(min_ms=min(samples), median_ms=statistics.median(samples))


def _ensure_fake_afsdk_on_path() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    fake_dir = repo_root / "fakes" / "afsdk"
    if fake_dir.is_dir():
        fake_str = str(fake_dir)
        if fake_str not in sys.path:
            sys.path.insert(0, fake_str)


def _setup_fake_server(server_name: str, tag: str, count: int) -> tuple[str, str]:
    _ensure_fake_afsdk_on_path()
    from afsdk_fake.server import FakeEvent, FakePoint, register_server, reset_servers
    from OSIsoft.AF.PI import PIPointType

    reset_servers()
    base = datetime(2025, 1, 1, tzinfo=UTC)
    events = tuple(FakeEvent(base + timedelta(seconds=i), float(i) * 0.5) for i in range(count))
    point = FakePoint(tag, PIPointType.Float64, events=events)
    register_server(server_name, (point,), default=True)
    start_iso = base.isoformat().replace("+00:00", "Z")
    end_iso = (base + timedelta(seconds=max(count, 1))).isoformat().replace("+00:00", "Z")
    return start_iso, end_iso


def _package_version() -> str:
    try:
        return importlib.metadata.version("afsdk-wrapper")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def run_benchmark(config: BenchmarkConfig) -> BenchmarkReport:
    """指定条件で recorded_values の内訳を計測する。"""
    if config.repeat <= 0:
        raise ValueError("repeat must be positive")
    if config.max_count < 0:
        raise ValueError("max_count must not be negative")
    if config.mode == "fake" and config.fake_count <= 0:
        raise ValueError("fake_count must be positive")

    start = config.start
    end = config.end
    server_arg = config.server

    if config.mode == "real":
        from afsdk_wrapper.adapters import load_afsdk

        load_afsdk()
    else:
        server_arg = config.server or "PIDA01"
        start, end = _setup_fake_server(server_arg, config.tag, config.fake_count)

    from OSIsoft.AF.Data import AFBoundaryType
    from OSIsoft.AF.PI import PIPoint
    from System import Convert

    from afsdk_wrapper.adapters import bridge, convert
    from afsdk_wrapper.adapters.client import PIClient
    from afsdk_wrapper.core import PIValueData, point_values_from_parts

    client = PIClient.connect(server_arg)
    time_range = convert.to_af_time_range(start, end)
    found = list(
        PIPoint.FindPIPoints(client._server, convert.to_string_list([config.tag]), None)  # noqa: SLF001
    )
    if not found:
        raise LookupError(f"PI Point not found: {config.tag}")
    pi_point = found[0]
    point_name = pi_point.Name

    # ウォームアップ兼・共通サンプルの取得
    af_values = pi_point.RecordedValues(
        time_range, AFBoundaryType.Inside, None, False, config.max_count
    )
    event_count = af_values.Count

    # Status の is キャッシュのヒット率と、Rust 計測用の事前取り出し列を作成
    seconds: list[float] = []
    data: list[PIValueData] = []
    statuses: list[int] = []
    last_status: object = _UNSET
    last_status_int = 0
    cache_hits = 0
    for value in af_values:
        ts = value.Timestamp
        if ts is None:
            raise ValueError("AFValue has no timestamp")
        seconds.append(ts.UtcSeconds)
        data.append(convert._to_value_data(value.Value))  # noqa: SLF001
        status = value.Status
        if status is last_status:
            cache_hits += 1
        else:
            last_status = status
            last_status_int = Convert.ToInt32(status)
        statuses.append(last_status_int)
    status_cache_hit_rate = (cache_hits / event_count) if event_count > 0 else 0.0

    def iterate_only() -> int:
        total = 0
        for _ in af_values:
            total += 1
        return total

    def net_timestamp() -> list[float]:
        out: list[float] = []
        append = out.append
        for value in af_values:
            ts = value.Timestamp
            if ts is None:
                raise ValueError("AFValue has no timestamp")
            append(ts.UtcSeconds)
        return out

    def net_value() -> list[object]:
        out: list[object] = []
        append = out.append
        for value in af_values:
            append(value.Value)
        return out

    def net_status_uncached() -> list[int]:
        out: list[int] = []
        append = out.append
        to_int = Convert.ToInt32
        for value in af_values:
            append(to_int(value.Status))
        return out

    def net_status_cached() -> list[int]:
        out: list[int] = []
        append = out.append
        to_int = Convert.ToInt32
        cached: object = _UNSET
        cached_int = 0
        for value in af_values:
            status = value.Status
            if status is not cached:
                cached = status
                cached_int = to_int(status)
            append(cached_int)
        return out

    def materialize_timestamps() -> int:
        pv = point_values_from_parts(point_name, seconds, data, statuses)
        count = 0
        for item in pv.values:
            _ = item.timestamp
            count += 1
        return count

    timings: dict[str, TimingStats] = {
        "afsdk_recorded_values_ms": _measure(
            lambda: pi_point.RecordedValues(
                time_range, AFBoundaryType.Inside, None, False, config.max_count
            ),
            config.repeat,
        ),
        "net_iterate_only_ms": _measure(iterate_only, config.repeat),
        "net_timestamp_utc_seconds_ms": _measure(net_timestamp, config.repeat),
        "net_value_ms": _measure(net_value, config.repeat),
        "net_status_to_int32_ms": _measure(net_status_uncached, config.repeat),
        "net_status_cached_ms": _measure(net_status_cached, config.repeat),
        "rust_point_values_from_parts_ms": _measure(
            lambda: point_values_from_parts(point_name, seconds, data, statuses),
            config.repeat,
        ),
        "wrapper_to_point_values_ms": _measure(
            lambda: convert.to_point_values(point_name, af_values), config.repeat
        ),
        "wrapper_to_point_columns_python_ms": _measure(
            lambda: convert._to_point_columns_python(point_name, af_values),  # noqa: SLF001
            config.repeat,
        ),
        "wrapper_to_point_columns_ms": _measure(
            lambda: convert.to_point_columns(point_name, af_values), config.repeat
        ),
        "client_recorded_values_ms": _measure(
            lambda: client.recorded_values(config.tag, start, end, max_count=config.max_count),
            config.repeat,
        ),
        "client_recorded_values_columns_ms": _measure(
            lambda: client.recorded_values_columns(
                config.tag, start, end, max_count=config.max_count
            ),
            config.repeat,
        ),
        "timestamp_materialize_ms": _measure(materialize_timestamps, config.repeat),
    }

    bridge_extractor = bridge.get_column_extractor()
    if bridge_extractor is not None:
        timings["bridge_extract_columns_ms"] = _measure(
            lambda: bridge_extractor(af_values), config.repeat
        )

    total_ms = timings["client_recorded_values_ms"].min_ms
    io_ms = timings["afsdk_recorded_values_ms"].min_ms
    convert_ms = timings["wrapper_to_point_values_ms"].min_ms
    rust_ms = timings["rust_point_values_from_parts_ms"].min_ms
    net_extract_ms = max(0.0, convert_ms - rust_ms)

    denom = total_ms if total_ms > 0.0 else 1.0
    return BenchmarkReport(
        mode=config.mode,
        server_name=client.server_name,
        tag=point_name,
        start=start,
        end=end,
        max_count=config.max_count,
        repeat=config.repeat,
        event_count=event_count,
        status_cache_hit_rate=status_cache_hit_rate,
        bridge_loaded=bridge_extractor is not None,
        python_version=platform.python_version(),
        platform=platform.platform(),
        package_version=_package_version(),
        timings=timings,
        io_share_pct=(io_ms / denom) * 100.0,
        net_extract_share_pct=(net_extract_ms / denom) * 100.0,
        rust_build_share_pct=(rust_ms / denom) * 100.0,
    )


def format_report(report: BenchmarkReport) -> str:
    """計測結果を読みやすいテキスト表に整形する。"""
    lines = [
        f"Mode: {report.mode} | Server: {report.server_name} | Tag: {report.tag}",
        (
            f"Range: {report.start} .. {report.end} | "
            f"Events: {report.event_count:,} | Repeat: {report.repeat}"
        ),
        (
            f"Env: Python {report.python_version} | "
            f"afsdk-wrapper {report.package_version} | {report.platform}"
        ),
        f"Status `is` cache hit rate: {report.status_cache_hit_rate * 100.0:.2f}% | "
        f"C# bridge loaded: {report.bridge_loaded}",
        "",
        f"{'Phase':<36} {'min (ms)':>10} {'median (ms)':>12}",
        "-" * 60,
    ]
    for name, stats in report.timings.items():
        lines.append(f"{name:<36} {stats.min_ms:>10.2f} {stats.median_ms:>12.2f}")
    lines.extend(
        [
            "",
            "Breakdown vs client_recorded_values_ms (min):",
            f"  PI I/O (afsdk_recorded_values) : {report.io_share_pct:5.1f}%",
            f"  .NET / pythonnet extraction    : {report.net_extract_share_pct:5.1f}%",
            f"  Rust PointValues assembly      : {report.rust_build_share_pct:5.1f}%",
        ]
    )
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None) -> tuple[BenchmarkConfig, Path | None]:
    parser = argparse.ArgumentParser(
        description="AF SDK / afsdk-wrapper の recorded_values ボトルネック内訳を計測する。"
    )
    parser.add_argument("--mode", choices=("real", "fake"), default="real")
    parser.add_argument("--server", default=None, help="PI Data Archive 名（省略時は既定サーバー）")
    parser.add_argument("--tag", default=None, help="計測対象のタグ名（real モードでは必須）")
    parser.add_argument("--start", default="*-1d", help="開始時刻（既定: *-1d）")
    parser.add_argument("--end", default="*", help="終了時刻（既定: *）")
    parser.add_argument("--max-count", type=int, default=0, help="最大件数（0 は全件）")
    parser.add_argument("--repeat", type=int, default=5, help="timeit 繰り返し回数（既定: 5）")
    parser.add_argument(
        "--fake-count", type=int, default=10_000, help="fake モードで生成するイベント件数"
    )
    parser.add_argument("--json-out", type=Path, default=None, help="結果 JSON の出力パス")
    args = parser.parse_args(argv)

    tag: str | None = args.tag
    if args.mode == "real" and not tag:
        parser.error("--tag is required in real mode")
    config = BenchmarkConfig(
        mode=args.mode,
        server=args.server,
        tag=tag or "Plant.Bench",
        start=args.start,
        end=args.end,
        max_count=args.max_count,
        repeat=args.repeat,
        fake_count=args.fake_count,
    )
    return config, args.json_out


def main(argv: Sequence[str] | None = None) -> int:
    config, json_out = _parse_args(argv)
    report = run_benchmark(config)
    print(format_report(report))
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(
            json.dumps(asdict(report), indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
