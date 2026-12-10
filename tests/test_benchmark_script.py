"""scripts/benchmark_afsdk.py の疑似 AF SDK モードでの動作検証テスト。"""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest
from OSIsoft.AF.Asset import AFValues

from afsdk_wrapper.adapters.bridge import set_column_extractor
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
