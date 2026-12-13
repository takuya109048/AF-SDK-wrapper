"""scripts/benchmark_afsdk.py の疑似 AF SDK モードでの動作検証テスト。"""

from __future__ import annotations

import ctypes
import importlib.util
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest
from OSIsoft.AF.Asset import AFValues

from afsdk_wrapper.adapters.bridge import set_batch_stream_opener, set_column_extractor
from afsdk_wrapper.core import COLUMN_FLAG_NUMERIC, COLUMN_QUALITY_GOOD

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "benchmark_afsdk.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("benchmark_afsdk", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_benchmark_script_runs_in_fake_mode_and_writes_json(tmp_path: Path) -> None:
    module = _load_script()
    out_file = tmp_path / "result.json"
    exit_code = module.main(
        [
            "--mode",
            "fake",
            "--tag",
            "Plant.TestBench",
            "--fake-count",
            "50",
            "--repeat",
            "2",
            "--json-out",
            str(out_file),
        ]
    )
    assert exit_code == 0
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["mode"] == "fake"
    assert payload["tag"] == "Plant.TestBench"
    assert payload["event_count"] == 50
    assert 0.0 <= payload["status_cache_hit_rate"] <= 1.0
    # 疑似 AF SDK では同一の AFValueStatus.Good が返るため、2 件目以降はヒットする
    assert payload["status_cache_hit_rate"] == pytest.approx(49 / 50)
    assert payload["bridge_loaded"] is False
    expected_phases = {
        "afsdk_recorded_values_ms",
        "net_iterate_only_ms",
        "net_timestamp_utc_seconds_ms",
        "net_value_ms",
        "net_status_to_int32_ms",
        "net_status_cached_ms",
        "rust_point_values_from_parts_ms",
        "wrapper_to_point_values_ms",
        "wrapper_to_point_columns_python_ms",
        "wrapper_to_point_columns_ms",
        "client_recorded_values_ms",
        "client_recorded_values_columns_ms",
        "timestamp_materialize_ms",
    }
    assert set(payload["timings"]) == expected_phases
    for stats in payload["timings"].values():
        assert stats["min_ms"] >= 0.0
        assert stats["median_ms"] >= stats["min_ms"]


@dataclass(frozen=True)
class _BenchPackResult:
    Count: int
    TimestampsUsBytes: bytes
    ValuesBytes: bytes
    QualitiesBytes: bytes
    FlagsBytes: bytes


def test_benchmark_script_reports_bridge_phase_when_loaded() -> None:
    module = _load_script()

    def fake_extractor(values: object) -> _BenchPackResult:
        assert isinstance(values, AFValues)
        count = values.Count
        ts_bytes = b"".join(
            struct.pack("<q", round(item.Timestamp.UtcSeconds * 1_000_000.0))
            for item in values
            if item.Timestamp is not None
        )
        val_bytes = b"".join(struct.pack("<d", float(item.Value)) for item in values)
        return _BenchPackResult(
            Count=count,
            TimestampsUsBytes=ts_bytes,
            ValuesBytes=val_bytes,
            QualitiesBytes=bytes([COLUMN_QUALITY_GOOD]) * count,
            FlagsBytes=bytes([COLUMN_FLAG_NUMERIC]) * count,
        )

    set_column_extractor(fake_extractor)
    config = module.BenchmarkConfig(
        mode="fake",
        server="PIDA01",
        tag="Plant.BridgeBench",
        start="*-1d",
        end="*",
        repeat=2,
        fake_count=20,
    )
    report = module.run_benchmark(config)
    assert report.bridge_loaded is True
    assert report.bridge_output_equal is True
    assert "bridge_extract_columns_ms" in report.timings
    formatted = module.format_report(report)
    assert "C# bridge loaded: True" in formatted
    assert "Bridge output equal: True" in formatted
    assert "bridge_extract_columns_ms" in formatted


def test_benchmark_script_detects_bridge_output_mismatch() -> None:
    module = _load_script()

    def wrong_extractor(values: object) -> _BenchPackResult:
        assert isinstance(values, AFValues)
        count = values.Count
        return _BenchPackResult(
            Count=count,
            TimestampsUsBytes=b"\x00" * (count * 8),
            ValuesBytes=b"\x00" * (count * 8),
            QualitiesBytes=bytes([COLUMN_QUALITY_GOOD]) * count,
            FlagsBytes=bytes([COLUMN_FLAG_NUMERIC]) * count,
        )

    set_column_extractor(wrong_extractor)
    config = module.BenchmarkConfig(
        mode="fake",
        server="PIDA01",
        tag="Plant.Mismatch",
        start="*-1d",
        end="*",
        repeat=1,
        fake_count=10,
    )
    report = module.run_benchmark(config)
    assert report.bridge_loaded is True
    assert report.bridge_output_equal is False


def test_benchmark_script_bulk_event_paging_and_buffer_probe(tmp_path: Path) -> None:
    module = _load_script()
    out_file = tmp_path / "bulk_result.json"
    exit_code = module.main(
        [
            "--mode",
            "fake",
            "--tag",
            "Plant.Bulk",
            "--fake-tags",
            "4",
            "--fake-count",
            "25",
            "--page-type",
            "event",
            "--page-size",
            "50",
            "--probe-buffers",
            "--repeat",
            "2",
            "--json-out",
            str(out_file),
        ]
    )
    assert exit_code == 0
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bulk"] is not None
    bulk = payload["bulk"]
    assert bulk["requested_tag_count"] == 4
    assert bulk["resolved_tag_count"] == 4
    assert bulk["total_event_count"] == 100
    assert bulk["page_type"] == "event"
    assert bulk["page_size"] == 50
    assert set(bulk["timings"]) == {
        "bulk_afsdk_recorded_values_ms",
        "bulk_to_point_columns_python_ms",
        "bulk_to_point_columns_ms",
        "client_bulk_recorded_values_columns_ms",
    }

    probe = payload["buffer_probe"]
    assert probe is not None
    assert probe["source"] == "python"
    assert probe["sample_count"] == 1024
    labels = {entry["label"]: entry for entry in probe["arrays"]}
    assert set(labels) == {"byte_array", "int64_array", "double_array"}
    for entry in labels.values():
        assert entry["isinstance_abc_buffer"] is True
        assert entry["memoryview_ok"] is True
        assert entry["memoryview_ms"]["min_ms"] >= 0.0
    assert probe["direct_from_buffers_ms"]["min_ms"] >= 0.0
    assert probe["bytes_from_buffers_ms"]["min_ms"] >= 0.0
    assert probe["typed_arrays_direct_from_buffers_ok"] is True
    assert probe["typed_arrays_direct_from_buffers_ms"]["min_ms"] >= 0.0


def test_benchmark_script_explicit_tags_with_bridge_and_format() -> None:
    module = _load_script()

    def fake_extractor(values: object) -> _BenchPackResult:
        assert isinstance(values, AFValues)
        count = values.Count
        ts_bytes = b"".join(
            struct.pack("<q", round(item.Timestamp.UtcSeconds * 1_000_000.0))
            for item in values
            if item.Timestamp is not None
        )
        val_bytes = b"".join(struct.pack("<d", float(item.Value)) for item in values)
        return _BenchPackResult(
            Count=count,
            TimestampsUsBytes=ts_bytes,
            ValuesBytes=val_bytes,
            QualitiesBytes=bytes([COLUMN_QUALITY_GOOD]) * count,
            FlagsBytes=bytes([COLUMN_FLAG_NUMERIC]) * count,
        )

    set_column_extractor(fake_extractor)
    config, _ = module._parse_args(
        [
            "--mode",
            "fake",
            "--tags",
            "Plant.A,Plant.B",
            "--tags",
            "Plant.C",
            "--fake-count",
            "15",
            "--page-type",
            "tag",
            "--page-size",
            "2",
            "--probe-buffers",
            "--repeat",
            "2",
        ]
    )
    assert config.tag == "Plant.A"
    assert config.tags == ("Plant.A", "Plant.B", "Plant.C")

    report = module.run_benchmark(config)
    assert report.bulk is not None
    assert report.bulk.resolved_tag_count == 3
    assert report.bulk.total_event_count == 45
    assert "bulk_bridge_extract_columns_ms" in report.bulk.timings
    assert report.buffer_probe is not None
    probe_labels = [item.label for item in report.buffer_probe.arrays]
    assert "bridge_timestamps_bytes" in probe_labels

    formatted = module.format_report(report)
    assert "Bulk (3/3 tags" in formatted
    assert "bulk_bridge_extract_columns_ms" in formatted
    assert "Buffer Protocol probe" in formatted
    assert "typed Int64[]/Double[] direct: ok=True" in formatted


def test_benchmark_script_rejects_invalid_arguments() -> None:
    module = _load_script()
    with pytest.raises(SystemExit):
        module.main(["--mode", "real"])
    config = module.BenchmarkConfig(
        mode="fake",
        server=None,
        tag="Plant.Bench",
        start="*-1d",
        end="*",
        repeat=0,
    )
    with pytest.raises(ValueError, match="repeat must be positive"):
        module.run_benchmark(config)
    with pytest.raises(ValueError, match="page_size must be positive"):
        module.run_benchmark(
            module.BenchmarkConfig(
                mode="fake",
                server=None,
                tag="Plant.Bench",
                start="*-1d",
                end="*",
                repeat=1,
                page_size=0,
            )
        )
    with pytest.raises(ValueError, match="fake_tags must be positive"):
        module.run_benchmark(
            module.BenchmarkConfig(
                mode="fake",
                server=None,
                tag="Plant.Bench",
                start="*-1d",
                end="*",
                repeat=1,
                fake_tags=0,
            )
        )
    for bad_conc in (0, 65):
        with pytest.raises(ValueError, match="max_concurrency must be between 1 and 64"):
            module.run_benchmark(
                module.BenchmarkConfig(
                    mode="fake",
                    server=None,
                    tag="Plant.Bench",
                    start="*-1d",
                    end="*",
                    repeat=1,
                    max_concurrency=bad_conc,
                )
            )


def test_benchmark_script_reports_copy_to_csr_batch_and_max_concurrency(tmp_path: Path) -> None:
    module = _load_script()

    class _CopyToPack:
        def __init__(self, values: AFValues) -> None:
            self.Count = values.Count
            self.TimestampsUsBytes = b"".join(
                struct.pack("<q", round(item.Timestamp.UtcSeconds * 1_000_000.0))
                for item in values
                if item.Timestamp is not None
            )
            self.ValuesBytes = b"".join(struct.pack("<d", float(item.Value)) for item in values)
            self.QualitiesBytes = bytes([COLUMN_QUALITY_GOOD]) * self.Count
            self.FlagsBytes = bytes([COLUMN_FLAG_NUMERIC]) * self.Count

        def CopyTo(self, ts_ptr: int, val_ptr: int, q_ptr: int, f_ptr: int) -> None:
            if self.Count == 0:
                return
            ctypes.memmove(ts_ptr, self.TimestampsUsBytes, len(self.TimestampsUsBytes))
            ctypes.memmove(val_ptr, self.ValuesBytes, len(self.ValuesBytes))
            ctypes.memmove(q_ptr, self.QualitiesBytes, len(self.QualitiesBytes))
            ctypes.memmove(f_ptr, self.FlagsBytes, len(self.FlagsBytes))

    @dataclass(frozen=True)
    class _BenchBatchPack:
        WindowIndex: int
        TagCount: int
        TotalEventCount: int
        PointNames: list[str]
        OffsetsBytes: bytes
        TimestampsUsBytes: bytes
        ValuesBytes: bytes
        QualitiesBytes: bytes
        FlagsBytes: bytes
        ErrorPointNames: tuple[str, ...] = ()
        ErrorMessages: tuple[str, ...] = ()

    class _BenchBatchReader:
        def __init__(self, stream: object) -> None:
            self._items = list(stream)  # type: ignore[call-overload]
            self._done = False

        def ReadNextBatch(self) -> _BenchBatchPack | None:
            if self._done or not self._items:
                return None
            self._done = True
            names: list[str] = []
            offsets: list[int] = [0]
            ts_parts: list[bytes] = []
            val_parts: list[bytes] = []
            q_parts: list[bytes] = []
            f_parts: list[bytes] = []
            total = 0
            for item in self._items:
                assert isinstance(item, AFValues)
                pack = _CopyToPack(item)
                assert item.PIPoint is not None
                names.append(item.PIPoint.Name)
                ts_parts.append(pack.TimestampsUsBytes)
                val_parts.append(pack.ValuesBytes)
                q_parts.append(pack.QualitiesBytes)
                f_parts.append(pack.FlagsBytes)
                total += pack.Count
                offsets.append(total)
            return _BenchBatchPack(
                WindowIndex=0,
                TagCount=len(names),
                TotalEventCount=total,
                PointNames=names,
                OffsetsBytes=b"".join(struct.pack("<Q", o) for o in offsets),
                TimestampsUsBytes=b"".join(ts_parts),
                ValuesBytes=b"".join(val_parts),
                QualitiesBytes=b"".join(q_parts),
                FlagsBytes=b"".join(f_parts),
            )

        def Dispose(self) -> None:
            return None

    def extractor(values: object) -> _CopyToPack:
        assert isinstance(values, AFValues)
        return _CopyToPack(values)

    def batch_opener(stream: object, max_tags: int, max_events: int) -> _BenchBatchReader:
        from afsdk_fake.net import require_net_enumerable

        del max_tags, max_events
        require_net_enumerable(stream, "stream")  # type: ignore[arg-type]
        return _BenchBatchReader(stream)

    set_column_extractor(extractor)
    set_batch_stream_opener(batch_opener)

    out_file = tmp_path / "step3_bench.json"
    exit_code = module.main(
        [
            "--mode",
            "fake",
            "--tag",
            "Plant.Step3",
            "--fake-tags",
            "3",
            "--fake-count",
            "20",
            "--page-type",
            "event",
            "--page-size",
            "50",
            "--max-concurrency",
            "4",
            "--probe-buffers",
            "--repeat",
            "2",
            "--json-out",
            str(out_file),
        ]
    )
    assert exit_code == 0
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bulk"]["max_concurrency"] == 4
    assert "bulk_bridge_csr_batch_ms" in payload["bulk"]["timings"]
    assert payload["buffer_probe"]["copy_to_from_buffers_ms"]["min_ms"] >= 0.0
    assert payload["buffer_probe"]["copy_to_sample_count"] == 20

    config, _ = module._parse_args(
        [
            "--mode",
            "fake",
            "--fake-tags",
            "2",
            "--fake-count",
            "10",
            "--max-concurrency",
            "4",
            "--probe-buffers",
            "--repeat",
            "1",
        ]
    )
    formatted = module.format_report(module.run_benchmark(config))
    assert "Concurrency: 4" in formatted
    assert "bulk_bridge_csr_batch_ms" in formatted
    assert "via CopyTo=" in formatted
    assert "(n=10)" in formatted


def test_benchmark_point_columns_equal_treats_matching_nan_as_equal() -> None:
    module = _load_script()
    from afsdk_wrapper.core import point_columns_from_parts

    left = point_columns_from_parts("Tag", [0.0, 1.0], [1.5, float("nan")], [192, 192])
    right = point_columns_from_parts("Tag", [0.0, 1.0], [1.5, float("nan")], [192, 192])
    diff = point_columns_from_parts("Tag", [0.0, 1.0], [1.5, 2.0], [192, 192])
    assert left != right  # PointColumns.__eq__ は IEEE 754 NaN != NaN
    assert module._point_columns_equal_including_nan(left, right) is True
    assert module._point_columns_equal_including_nan(left, diff) is False


def test_benchmark_buffer_probe_catches_net_exception_in_copy_to() -> None:
    module = _load_script()
    from System import ArgumentException

    class _FailingCopyToPack:
        Count = 4
        TimestampsUsBytes = b"\x00" * 32
        ValuesBytes = b"\x00" * 32
        QualitiesBytes = bytes([COLUMN_QUALITY_GOOD]) * 4
        FlagsBytes = bytes([COLUMN_FLAG_NUMERIC]) * 4

        def CopyTo(self, ts_ptr: int, val_ptr: int, q_ptr: int, f_ptr: int) -> None:
            del ts_ptr, val_ptr, q_ptr, f_ptr
            raise ArgumentException("simulated CopyTo .NET failure")

    report = module._run_buffer_probe("fake", "Tag", 1024, 1, _FailingCopyToPack())
    assert report.copy_to_from_buffers_ms is None
    assert report.copy_to_sample_count is None
