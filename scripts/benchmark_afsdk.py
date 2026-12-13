"""本物 / 疑似 AF SDK 上で recorded_values のボトルネック内訳を計測するスクリプト。

単一タグ内訳に加え、複数タグ一括取得（PIPointList + PIPageType.TagCount / EventCount）、
C# ブリッジ出力の等価性検証、および .NET 配列の Buffer Protocol 転送診断に対応する。
使い方は scripts/README.md を参照。
"""

from __future__ import annotations

import argparse
import array
import importlib
import importlib.metadata
import json
import math
import platform
import statistics
import sys
import time
import timeit
from collections.abc import Buffer, Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

if TYPE_CHECKING:
    from afsdk_wrapper.core import PointColumns

_UNSET = object()
_MIN_PROBE_SAMPLES = 1024
_MAX_CONCURRENCY = 64


@dataclass(frozen=True)
class TimingStats:
    """1 計測項目の統計値（ミリ秒）。"""

    min_ms: float
    median_ms: float


@dataclass(frozen=True)
class BulkBenchmarkReport:
    """複数タグ一括取得（PIPointList.RecordedValues）の計測結果。"""

    requested_tag_count: int
    resolved_tag_count: int
    total_event_count: int
    page_type: Literal["tag", "event"]
    page_size: int
    timings: dict[str, TimingStats]
    max_concurrency: int = 1


@dataclass(frozen=True)
class ArrayBufferProbe:
    """1 配列型に対する Buffer Protocol 適合性と転送コストの診断結果。"""

    label: str
    type_name: str
    element_count: int
    isinstance_abc_buffer: bool
    memoryview_ok: bool
    memoryview_format: str | None
    memoryview_nbytes: int | None
    memoryview_ms: TimingStats | None
    bytes_copy_ms: TimingStats | None
    error: str | None = None


@dataclass(frozen=True)
class BufferProbeReport:
    """Buffer Protocol / .NET 配列転送診断の結果。"""

    source: Literal["dotnet", "python"]
    sample_count: int
    arrays: tuple[ArrayBufferProbe, ...]
    direct_from_buffers_ms: TimingStats | None
    bytes_from_buffers_ms: TimingStats | None
    typed_arrays_direct_from_buffers_ok: bool
    typed_arrays_direct_from_buffers_ms: TimingStats | None
    typed_arrays_error: str | None = None
    copy_to_from_buffers_ms: TimingStats | None = None
    copy_to_sample_count: int | None = None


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
    tags: tuple[str, ...] = ()
    fake_tags: int = 1
    page_type: Literal["tag", "event"] = "tag"
    page_size: int = 1000
    probe_buffers: bool = False
    max_concurrency: int = 1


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
    bridge_output_equal: bool | None = None
    bulk: BulkBenchmarkReport | None = None
    buffer_probe: BufferProbeReport | None = None


def _measure(fn: Callable[[], object], repeat: int) -> TimingStats:
    samples = [elapsed * 1000.0 for elapsed in timeit.repeat(fn, number=1, repeat=repeat)]
    return TimingStats(min_ms=min(samples), median_ms=statistics.median(samples))


def _measure_with_setup[T](
    setup: Callable[[], T], fn: Callable[[T], object], repeat: int
) -> TimingStats:
    """setup を計測時間に含めずに fn を repeat 回計測する。"""
    samples: list[float] = []
    for _ in range(repeat):
        state = setup()
        start_ns = time.perf_counter_ns()
        fn(state)
        samples.append((time.perf_counter_ns() - start_ns) / 1_000_000.0)
    return TimingStats(min_ms=min(samples), median_ms=statistics.median(samples))


def _point_columns_equal_including_nan(left: PointColumns, right: PointColumns) -> bool:
    """2 つの PointColumns が一致するか比較する（同一位置の数値 NaN も一致扱い）。"""
    if left == right:
        return True
    if left.point_name != right.point_name or len(left) != len(right):
        return False
    if (
        left.timestamps_us.tobytes() != right.timestamps_us.tobytes()
        or left.qualities.tobytes() != right.qualities.tobytes()
        or left.flags.tobytes() != right.flags.tobytes()
    ):
        return False
    for a, b in zip(left.values, right.values, strict=True):
        if a != b and not (math.isnan(a) and math.isnan(b)):
            return False
    return True


def _ensure_fake_afsdk_on_path() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    fake_dir = repo_root / "fakes" / "afsdk"
    if fake_dir.is_dir():
        fake_str = str(fake_dir)
        if fake_str not in sys.path:
            sys.path.insert(0, fake_str)


def _setup_fake_server(server_name: str, tags: Sequence[str], count: int) -> tuple[str, str]:
    _ensure_fake_afsdk_on_path()
    from afsdk_fake.server import FakeEvent, FakePoint, register_server, reset_servers
    from OSIsoft.AF.PI import PIPointType

    reset_servers()
    base = datetime(2025, 1, 1, tzinfo=UTC)
    seen: set[str] = set()
    points: list[FakePoint] = []
    for tag_index, tag_name in enumerate(tags):
        key = tag_name.lower()
        if key in seen:
            continue
        seen.add(key)
        offset = float(tag_index) * 10.0
        events = tuple(
            FakeEvent(base + timedelta(seconds=i), float(i) * 0.5 + offset) for i in range(count)
        )
        points.append(FakePoint(tag_name, PIPointType.Float64, events=events))
    register_server(server_name, tuple(points), default=True)
    start_iso = base.isoformat().replace("+00:00", "Z")
    end_iso = (base + timedelta(seconds=max(count, 1))).isoformat().replace("+00:00", "Z")
    return start_iso, end_iso


def _package_version() -> str:
    try:
        return importlib.metadata.version("afsdk-wrapper")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _resolve_bulk_tags(config: BenchmarkConfig) -> tuple[str, ...]:
    if config.tags:
        return config.tags
    if config.mode == "fake" and config.fake_tags > 1:
        return (config.tag, *(f"{config.tag}_{i:04d}" for i in range(1, config.fake_tags)))
    return ()


def _probe_single_array(
    label: str, arr: object, element_count: int, repeat: int
) -> ArrayBufferProbe:
    isinstance_abc = isinstance(arr, Buffer)
    mv_ok = False
    mv_format: str | None = None
    mv_nbytes: int | None = None
    mv_ms: TimingStats | None = None
    error: str | None = None

    try:
        with memoryview(cast(Buffer, arr)) as view:
            mv_ok = True
            mv_format = view.format
            mv_nbytes = view.nbytes
    except (TypeError, BufferError, ValueError) as exc:
        error = f"{type(exc).__name__}: {exc}"

    if mv_ok:

        def take_view() -> int:
            with memoryview(cast(Buffer, arr)) as view:
                return view.nbytes

        mv_ms = _measure(take_view, repeat)

    bytes_ms: TimingStats | None = None
    try:
        _ = bytes(cast(Iterable[int], arr))
        bytes_ms = _measure(lambda: bytes(cast(Iterable[int], arr)), repeat)
    except (TypeError, ValueError, OverflowError):
        bytes_ms = None

    return ArrayBufferProbe(
        label=label,
        type_name=f"{type(arr).__module__}.{type(arr).__qualname__}",
        element_count=element_count,
        isinstance_abc_buffer=isinstance_abc,
        memoryview_ok=mv_ok,
        memoryview_format=mv_format,
        memoryview_nbytes=mv_nbytes,
        memoryview_ms=mv_ms,
        bytes_copy_ms=bytes_ms,
        error=error,
    )


def _create_dotnet_array(array_cls: object, clr_mod: object, elem_type: object, n: int) -> object:
    """pythonnet 3 の Array[T](n) または Array.CreateInstance(GetClrType(T), n) で配列を作る。"""
    try:
        return array_cls[elem_type](n)  # type: ignore[index]
    except (TypeError, AttributeError):
        get_clr_type = getattr(clr_mod, "GetClrType", None)
        clr_type = get_clr_type(elem_type) if callable(get_clr_type) else elem_type
        return array_cls.CreateInstance(clr_type, n)  # type: ignore[attr-defined]


def _run_buffer_probe(
    mode: Literal["real", "fake"],
    point_name: str,
    sample_count: int,
    repeat: int,
    bridge_packed: object | None,
) -> BufferProbeReport:
    from afsdk_wrapper.core import point_columns_from_buffers

    source: Literal["dotnet", "python"] = "python"
    ts_i64: object
    val_f64: object
    q_u8: object
    f_u8: object
    ts_bytes: object
    val_bytes: object
    net_exc_types: tuple[type[BaseException], ...] = ()
    try:
        system_mod = importlib.import_module("System")
        net_exc_attr = getattr(system_mod, "Exception", None)
        if isinstance(net_exc_attr, type) and issubclass(net_exc_attr, BaseException):
            net_exc_types = (net_exc_attr,)
    except ImportError:
        system_mod = None

    create_exc: tuple[type[BaseException], ...] = (
        TypeError,
        AttributeError,
        RuntimeError,
    ) + net_exc_types
    buffer_exc: tuple[type[BaseException], ...] = (
        TypeError,
        BufferError,
        ValueError,
    ) + net_exc_types
    bytes_exc: tuple[type[BaseException], ...] = (
        TypeError,
        BufferError,
        ValueError,
        OverflowError,
    ) + net_exc_types
    copy_to_exc: tuple[type[BaseException], ...] = (
        TypeError,
        BufferError,
        ValueError,
        OSError,
    ) + net_exc_types

    if mode == "real" and system_mod is not None:
        try:
            clr_mod = importlib.import_module("clr")
            array_cls = system_mod.Array
            try:
                ts_i64 = _create_dotnet_array(array_cls, clr_mod, system_mod.Int64, sample_count)
                val_f64 = _create_dotnet_array(array_cls, clr_mod, system_mod.Double, sample_count)
                q_u8 = _create_dotnet_array(array_cls, clr_mod, system_mod.Byte, sample_count)
                f_u8 = _create_dotnet_array(array_cls, clr_mod, system_mod.Byte, sample_count)
                ts_bytes = _create_dotnet_array(
                    array_cls, clr_mod, system_mod.Byte, sample_count * 8
                )
                val_bytes = _create_dotnet_array(
                    array_cls, clr_mod, system_mod.Byte, sample_count * 8
                )
                # 全要素 0 だと bytes(Int64[]) が各要素を 0..255 の整数として誤成功するため
                # 255 を超える値を入れて Buffer Protocol の有無を正確に判定する
                if sample_count > 0:
                    ts_i64[0] = 1_000_000  # type: ignore[index]
                source = "dotnet"
            except create_exc:
                source = "python"
        except (ImportError, AttributeError):
            source = "python"

    if source == "python":
        ts_i64 = array.array("q", [1_000_000]) * sample_count
        val_f64 = array.array("d", [0.0]) * sample_count
        q_u8 = bytes(sample_count)
        f_u8 = bytes(sample_count)
        ts_bytes = bytes(ts_i64)
        val_bytes = bytes(sample_count * 8)

    probes: list[ArrayBufferProbe] = [
        _probe_single_array("byte_array", ts_bytes, sample_count * 8, repeat),
        _probe_single_array("int64_array", ts_i64, sample_count, repeat),
        _probe_single_array("double_array", val_f64, sample_count, repeat),
    ]
    if bridge_packed is not None:
        packed_ts = getattr(bridge_packed, "TimestampsUsBytes", None)
        packed_count = getattr(bridge_packed, "Count", 0)
        if packed_ts is not None and isinstance(packed_count, int):
            probes.append(
                _probe_single_array("bridge_timestamps_bytes", packed_ts, packed_count * 8, repeat)
            )

    direct_ms: TimingStats | None = None
    try:
        point_columns_from_buffers(
            point_name,
            cast(Buffer, ts_bytes),
            cast(Buffer, val_bytes),
            cast(Buffer, q_u8),
            cast(Buffer, f_u8),
        )
        direct_ms = _measure(
            lambda: point_columns_from_buffers(
                point_name,
                cast(Buffer, ts_bytes),
                cast(Buffer, val_bytes),
                cast(Buffer, q_u8),
                cast(Buffer, f_u8),
            ),
            repeat,
        )
    except buffer_exc:
        direct_ms = None

    bytes_ms: TimingStats | None = None
    try:
        point_columns_from_buffers(
            point_name,
            bytes(cast(Iterable[int], ts_bytes)),
            bytes(cast(Iterable[int], val_bytes)),
            bytes(cast(Iterable[int], q_u8)),
            bytes(cast(Iterable[int], f_u8)),
        )
        bytes_ms = _measure(
            lambda: point_columns_from_buffers(
                point_name,
                bytes(cast(Iterable[int], ts_bytes)),
                bytes(cast(Iterable[int], val_bytes)),
                bytes(cast(Iterable[int], q_u8)),
                bytes(cast(Iterable[int], f_u8)),
            ),
            repeat,
        )
    except bytes_exc:
        bytes_ms = None

    typed_ok = False
    typed_ms: TimingStats | None = None
    typed_error: str | None = None
    try:
        point_columns_from_buffers(
            point_name,
            cast(Buffer, ts_i64),
            cast(Buffer, val_f64),
            cast(Buffer, q_u8),
            cast(Buffer, f_u8),
        )
        typed_ok = True
        typed_ms = _measure(
            lambda: point_columns_from_buffers(
                point_name,
                cast(Buffer, ts_i64),
                cast(Buffer, val_f64),
                cast(Buffer, q_u8),
                cast(Buffer, f_u8),
            ),
            repeat,
        )
    except buffer_exc as exc:
        typed_error = f"{type(exc).__name__}: {exc}"

    copy_to_ms: TimingStats | None = None
    copy_to_sample_count: int | None = None
    if bridge_packed is not None:
        copy_to_fn = getattr(bridge_packed, "CopyTo", None)
        if callable(copy_to_fn):
            from afsdk_wrapper.adapters import bridge

            packed_proto = cast(bridge.ColumnPackResultProtocol, bridge_packed)
            typed_copy_to = cast(Callable[[int, int, int, int], object], copy_to_fn)
            try:
                bridge._copy_single_via_copy_to(point_name, packed_proto, typed_copy_to)  # noqa: SLF001
                copy_to_ms = _measure(
                    lambda: bridge._copy_single_via_copy_to(  # noqa: SLF001
                        point_name, packed_proto, typed_copy_to
                    ),
                    repeat,
                )
                copy_to_sample_count = packed_proto.Count
            except copy_to_exc:
                copy_to_ms = None
                copy_to_sample_count = None

    return BufferProbeReport(
        source=source,
        sample_count=sample_count,
        arrays=tuple(probes),
        direct_from_buffers_ms=direct_ms,
        bytes_from_buffers_ms=bytes_ms,
        typed_arrays_direct_from_buffers_ok=typed_ok,
        typed_arrays_direct_from_buffers_ms=typed_ms,
        typed_arrays_error=typed_error,
        copy_to_from_buffers_ms=copy_to_ms,
        copy_to_sample_count=copy_to_sample_count,
    )


def run_benchmark(config: BenchmarkConfig) -> BenchmarkReport:
    """指定条件で recorded_values の内訳を計測する。"""
    if config.repeat <= 0:
        raise ValueError("repeat must be positive")
    if config.max_count < 0:
        raise ValueError("max_count must not be negative")
    if config.page_size <= 0:
        raise ValueError("page_size must be positive")
    if config.max_concurrency <= 0 or config.max_concurrency > _MAX_CONCURRENCY:
        raise ValueError(f"max_concurrency must be between 1 and {_MAX_CONCURRENCY}")
    if config.mode == "fake" and config.fake_count <= 0:
        raise ValueError("fake_count must be positive")
    if config.mode == "fake" and config.fake_tags <= 0:
        raise ValueError("fake_tags must be positive")

    start = config.start
    end = config.end
    server_arg = config.server
    bulk_tags = _resolve_bulk_tags(config)

    if config.mode == "real":
        from afsdk_wrapper.adapters import load_afsdk

        load_afsdk()
    else:
        server_arg = config.server or "PIDA01"
        fake_tag_list = (config.tag, *bulk_tags) if bulk_tags else (config.tag,)
        start, end = _setup_fake_server(server_arg, fake_tag_list, config.fake_count)

    from OSIsoft.AF.Asset import AFValues
    from OSIsoft.AF.Data import AFBoundaryType
    from OSIsoft.AF.PI import PIPageType, PIPagingConfiguration, PIPoint, PIPointList
    from System import Convert
    from System.Collections.Generic import List

    from afsdk_wrapper.adapters import bridge, convert
    from afsdk_wrapper.adapters.client import PIClient
    from afsdk_wrapper.core import PageType, PIValueData, PointValues, point_values_from_parts

    client_page_type = PageType.EVENT_COUNT if config.page_type == "event" else PageType.TAG_COUNT
    client = PIClient.connect(server_arg, page_size=config.page_size, page_type=client_page_type)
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

    def materialize_only(pv: PointValues) -> int:
        count = 0
        for item in pv.values:
            _ = item.timestamp
            count += 1
        return count

    bridge_extractor = bridge.get_column_extractor()
    bridge_packed: object | None = None
    bridge_output_equal: bool | None = None
    if bridge_extractor is not None:
        # C# ブリッジの初回 JIT コンパイルが計測へ混入しないよう事前にウォームアップする
        bridge_packed = bridge_extractor(af_values)
        python_cols = convert._to_point_columns_python(point_name, af_values)  # noqa: SLF001
        bridge_cols = convert.to_point_columns(point_name, af_values)
        bridge_output_equal = _point_columns_equal_including_nan(python_cols, bridge_cols)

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
        "timestamp_materialize_ms": _measure_with_setup(
            lambda: point_values_from_parts(point_name, seconds, data, statuses),
            materialize_only,
            config.repeat,
        ),
    }

    if bridge_extractor is not None:
        timings["bridge_extract_columns_ms"] = _measure(
            lambda: bridge_extractor(af_values), config.repeat
        )

    bulk_report: BulkBenchmarkReport | None = None
    if bulk_tags:
        found_bulk = list(
            PIPoint.FindPIPoints(client._server, convert.to_string_list(bulk_tags), None)  # noqa: SLF001
        )
        if not found_bulk:
            raise LookupError(f"No PI Points found for --tags: {', '.join(bulk_tags)}")
        point_list = PIPointList()
        for pt in found_bulk:
            point_list.Add(pt)
        af_page_type = PIPageType.EventCount if config.page_type == "event" else PIPageType.TagCount

        # ウォームアップ兼・変換計測用の全タグ AFValues サンプル収集
        warm_paging = PIPagingConfiguration(af_page_type, config.page_size)
        bulk_samples: list[tuple[str, AFValues]] = []
        total_bulk_events = 0
        for item_values in point_list.RecordedValues(
            time_range, AFBoundaryType.Inside, None, False, warm_paging, config.max_count
        ):
            if convert.wrapped_error(item_values) is not None:
                continue
            bulk_samples.append((convert.point_name(item_values), item_values))
            total_bulk_events += item_values.Count

        def bulk_io_only() -> int:
            # PIPagingConfiguration は Error 状態を持つため呼び出しごとに生成する
            paging = PIPagingConfiguration(af_page_type, config.page_size)
            total = 0
            for vals in point_list.RecordedValues(
                time_range, AFBoundaryType.Inside, None, False, paging, config.max_count
            ):
                total += vals.Count
            return total

        bulk_tag_list = list(bulk_tags)
        bulk_timings: dict[str, TimingStats] = {
            "bulk_afsdk_recorded_values_ms": _measure(bulk_io_only, config.repeat),
            "bulk_to_point_columns_python_ms": _measure(
                lambda: [
                    convert._to_point_columns_python(name, vals)  # noqa: SLF001
                    for name, vals in bulk_samples
                ],
                config.repeat,
            ),
            "bulk_to_point_columns_ms": _measure(
                lambda: [convert.to_point_columns(name, vals) for name, vals in bulk_samples],
                config.repeat,
            ),
            "client_bulk_recorded_values_columns_ms": _measure(
                lambda: client.recorded_values_columns(
                    bulk_tag_list,
                    start,
                    end,
                    max_count=config.max_count,
                    max_concurrency=config.max_concurrency,
                ),
                config.repeat,
            ),
        }
        if bridge_extractor is not None:
            bulk_timings["bulk_bridge_extract_columns_ms"] = _measure(
                lambda: [bridge_extractor(vals) for _, vals in bulk_samples],
                config.repeat,
            )
        if bridge.is_batch_bridge_loaded():
            # pythonnet 3 は Python list を IEnumerable<AFValues> へ暗黙変換しないため
            # .NET の List[AFValues] に詰めて渡す
            bulk_values_net: List[AFValues] = List[AFValues]()
            for _, vals in bulk_samples:
                bulk_values_net.Add(vals)

            def bulk_csr_batch() -> int:
                stream = bridge.iter_batch_stream_results(bulk_values_net)
                assert stream is not None
                return len(list(stream))

            bulk_timings["bulk_bridge_csr_batch_ms"] = _measure(bulk_csr_batch, config.repeat)

        bulk_report = BulkBenchmarkReport(
            requested_tag_count=len(bulk_tags),
            resolved_tag_count=len(found_bulk),
            total_event_count=total_bulk_events,
            page_type=config.page_type,
            page_size=config.page_size,
            timings=bulk_timings,
            max_concurrency=config.max_concurrency,
        )

    buffer_probe: BufferProbeReport | None = None
    if config.mode == "real" or config.probe_buffers:
        probe_count = max(event_count, _MIN_PROBE_SAMPLES)
        buffer_probe = _run_buffer_probe(
            config.mode, point_name, probe_count, config.repeat, bridge_packed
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
        bridge_output_equal=bridge_output_equal,
        bulk=bulk_report,
        buffer_probe=buffer_probe,
    )


def format_report(report: BenchmarkReport) -> str:
    """計測結果を読みやすいテキスト表に整形する。"""
    bridge_line = (
        f"Status `is` cache hit rate: {report.status_cache_hit_rate * 100.0:.2f}% | "
        f"C# bridge loaded: {report.bridge_loaded}"
    )
    if report.bridge_output_equal is not None:
        bridge_line += f" | Bridge output equal: {report.bridge_output_equal}"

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
        bridge_line,
        "",
        f"{'Phase':<40} {'min (ms)':>10} {'median (ms)':>12}",
        "-" * 64,
    ]
    for name, stats in report.timings.items():
        lines.append(f"{name:<40} {stats.min_ms:>10.2f} {stats.median_ms:>12.2f}")
    lines.extend(
        [
            "",
            "Breakdown vs client_recorded_values_ms (min):",
            f"  PI I/O (afsdk_recorded_values) : {report.io_share_pct:5.1f}%",
            f"  .NET / pythonnet extraction    : {report.net_extract_share_pct:5.1f}%",
            f"  Rust PointValues assembly      : {report.rust_build_share_pct:5.1f}%",
        ]
    )

    if report.bulk is not None:
        bulk = report.bulk
        lines.extend(
            [
                "",
                (
                    f"Bulk ({bulk.resolved_tag_count}/{bulk.requested_tag_count} tags, "
                    f"Events: {bulk.total_event_count:,}, "
                    f"PageType: {bulk.page_type}, PageSize: {bulk.page_size:,}, "
                    f"Concurrency: {bulk.max_concurrency}):"
                ),
                f"{'Phase':<40} {'min (ms)':>10} {'median (ms)':>12}",
                "-" * 64,
            ]
        )
        for name, stats in bulk.timings.items():
            lines.append(f"{name:<40} {stats.min_ms:>10.2f} {stats.median_ms:>12.2f}")

    if report.buffer_probe is not None:
        probe = report.buffer_probe
        lines.extend(
            [
                "",
                f"Buffer Protocol probe (source={probe.source}, samples={probe.sample_count:,}):",
            ]
        )
        for item in probe.arrays:
            mv_str = f"{item.memoryview_ms.min_ms:.3f} ms" if item.memoryview_ms else "n/a"
            bytes_str = f"{item.bytes_copy_ms.min_ms:.3f} ms" if item.bytes_copy_ms else "n/a"
            lines.append(
                f"  {item.label:<24} abc.Buffer={item.isinstance_abc_buffer!s:<5} "
                f"memoryview={item.memoryview_ok!s:<5} (fmt={item.memoryview_format}, "
                f"mv={mv_str}, bytes()={bytes_str})"
            )
            if item.error is not None:
                lines.append(f"    error: {item.error}")
        direct_str = (
            f"{probe.direct_from_buffers_ms.min_ms:.3f} ms"
            if probe.direct_from_buffers_ms
            else "n/a"
        )
        bytes_buf_str = (
            f"{probe.bytes_from_buffers_ms.min_ms:.3f} ms" if probe.bytes_from_buffers_ms else "n/a"
        )
        typed_str = (
            f"{probe.typed_arrays_direct_from_buffers_ms.min_ms:.3f} ms"
            if probe.typed_arrays_direct_from_buffers_ms
            else "n/a"
        )
        buf_line = (
            f"  point_columns_from_buffers: direct={direct_str} | via bytes()={bytes_buf_str}"
        )
        if probe.copy_to_from_buffers_ms is not None:
            copy_suffix = ""
            if (
                probe.copy_to_sample_count is not None
                and probe.copy_to_sample_count != probe.sample_count
            ):
                copy_suffix = f" (n={probe.copy_to_sample_count:,})"
            buf_line += f" | via CopyTo={probe.copy_to_from_buffers_ms.min_ms:.3f} ms{copy_suffix}"
        lines.append(buf_line)
        lines.append(
            f"  typed Int64[]/Double[] direct: ok={probe.typed_arrays_direct_from_buffers_ok} "
            f"({typed_str})"
        )
        if probe.typed_arrays_error is not None:
            lines.append(f"    error: {probe.typed_arrays_error}")

    return "\n".join(lines)


def _parse_tags_arg(raw_values: Sequence[str] | None) -> tuple[str, ...]:
    if not raw_values:
        return ()
    parsed: list[str] = []
    for entry in raw_values:
        for piece in entry.split(","):
            stripped = piece.strip()
            if stripped:
                parsed.append(stripped)
    return tuple(parsed)


def _parse_args(argv: Sequence[str] | None) -> tuple[BenchmarkConfig, Path | None]:
    parser = argparse.ArgumentParser(
        description="AF SDK / afsdk-wrapper の recorded_values ボトルネック内訳を計測する。"
    )
    parser.add_argument("--mode", choices=("real", "fake"), default="real")
    parser.add_argument("--server", default=None, help="PI Data Archive 名（省略時は既定サーバー）")
    parser.add_argument(
        "--tag", default=None, help="計測対象の単一タグ名（real モードでは --tag か --tags が必須）"
    )
    parser.add_argument(
        "--tags",
        action="append",
        default=None,
        help="複数タグ一括計測の対象タグ名（カンマ区切りまたは複数指定可）",
    )
    parser.add_argument("--start", default="*-1d", help="開始時刻（既定: *-1d）")
    parser.add_argument("--end", default="*", help="終了時刻（既定: *）")
    parser.add_argument("--max-count", type=int, default=0, help="最大件数（0 は全件）")
    parser.add_argument("--repeat", type=int, default=5, help="timeit 繰り返し回数（既定: 5）")
    parser.add_argument(
        "--fake-count", type=int, default=10_000, help="fake モードで生成するイベント件数"
    )
    parser.add_argument(
        "--fake-tags",
        type=int,
        default=1,
        help="fake モードで生成するタグ数（2 以上で複数タグ一括計測も実行）",
    )
    parser.add_argument(
        "--page-type",
        choices=("tag", "event"),
        default="tag",
        help="複数タグ一括計測の PIPageType（tag=TagCount, event=EventCount。既定: tag）",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=1000,
        help="複数タグ一括計測のページサイズ（既定: 1000）",
    )
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=1,
        help="複数タグ一括計測の並列度上限（C# 並列ブリッジ有効時に反映。既定: 1）",
    )
    parser.add_argument(
        "--probe-buffers",
        action="store_true",
        help="fake モードでも Buffer Protocol 転送診断を実行する（real モードでは常に実行）",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="結果 JSON の出力パス")
    args = parser.parse_args(argv)

    parsed_tags = _parse_tags_arg(args.tags)
    tag: str | None = args.tag or (parsed_tags[0] if parsed_tags else None)
    if args.mode == "real" and not tag:
        parser.error("--tag or --tags is required in real mode")
    config = BenchmarkConfig(
        mode=args.mode,
        server=args.server,
        tag=tag or "Plant.Bench",
        start=args.start,
        end=args.end,
        max_count=args.max_count,
        repeat=args.repeat,
        fake_count=args.fake_count,
        tags=parsed_tags,
        fake_tags=args.fake_tags,
        page_type=args.page_type,
        page_size=args.page_size,
        probe_buffers=args.probe_buffers,
        max_concurrency=args.max_concurrency,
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
