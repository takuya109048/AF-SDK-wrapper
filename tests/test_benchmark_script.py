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
    assert "bridge_extract_columns_ms" in report.timings
    formatted = module.format_report(report)
    assert "C# bridge loaded: True" in formatted
    assert "bridge_extract_columns_ms" in formatted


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
