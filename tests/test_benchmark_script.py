"""scripts/benchmark_afsdk.py の疑似 AF SDK モードでの動作検証テスト。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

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
    expected_phases = {
        "afsdk_recorded_values_ms",
        "net_iterate_only_ms",
        "net_timestamp_utc_seconds_ms",
        "net_value_ms",
        "net_status_to_int32_ms",
        "net_status_cached_ms",
        "rust_point_values_from_parts_ms",
        "wrapper_to_point_values_ms",
        "client_recorded_values_ms",
        "timestamp_materialize_ms",
    }
    assert set(payload["timings"]) == expected_phases
    for stats in payload["timings"].values():
        assert stats["min_ms"] >= 0.0
        assert stats["median_ms"] >= stats["min_ms"]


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
