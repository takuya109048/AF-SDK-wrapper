import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest
from afsdk_fake import set_environment
from afsdk_fake.server import FakeEvent, FakePoint, register_server

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "capture_real_afsdk.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("capture_real_afsdk", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def t(hour: int) -> datetime:
    return datetime(2026, 1, 1, hour, tzinfo=UTC)


def test_capture_against_fake(script: ModuleType) -> None:
    events = (
        FakeEvent(t(1), 10.0),
        FakeEvent.system_state(t(2), "I/O Timeout"),
        FakeEvent(t(3), 30.0),
        FakeEvent(t(6), 60.0),
    )
    register_server("Secret.Server", (FakePoint("Secret.Tag", events=events),))
    with set_environment(now=t(12)):
        result = script.capture(
            "Secret.Server",
            "Secret.Tag",
            "2026-01-01T02:00:00Z",
            "2026-01-01T05:00:00Z",
            "1h",
            tag_alias="TAG1",
            server_alias="SERVER1",
        )
    text = json.dumps(result)
    assert "Secret" not in text
    assert (result["server"], result["tag"]) == ("SERVER1", "TAG1")
    checks = {check["name"]: check for check in result["pythonnet_checks"]}
    assert checks["list to IList<String>"]["found"] == 1
    flags = checks["AFSummaryTypes flags"]
    assert flags["combined"] == flags["expected"] == 130
    round_trip = checks["datetime round trip via AFTime(Double)"]
    assert round_trip["input"] == round_trip["output"]
    assert checks["missing server lookup"]["is_none"] is True

    captures = result["captures"]
    raw_times = [value["timestamp"] for value in captures["raw_outside"]["values"]]
    assert raw_times == ["2026-01-01T02:00:00Z", "2026-01-01T03:00:00Z", "2026-01-01T06:00:00Z"]
    assert set(captures["recorded"]) == {"inside", "outside", "interpolated"}
    assert len(captures["interpolated_at_midpoints"]["values"]) == 3
    assert set(captures["summary"]) == {basis for basis in captures["summary"]}
    assert len(captures["summary"]) == 7
    assert captures["find_points_lowercase"] == ["TAG1"]
    assert [entry.get("error") for entry in captures["bulk_with_missing_name"]] == [
        None,
        "not_found",
    ]


def test_main_writes_json(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    register_server("S", (FakePoint("Tag", events=(FakeEvent(t(1), 1.0),)),))
    monkeypatch.setattr(script, "capture", lambda *args: {"server": args[0], "tag": args[1]})
    monkeypatch.setattr("afsdk_wrapper.adapters.load_afsdk", lambda: None)
    output = tmp_path / "capture.json"
    argv = [
        "--server",
        "S",
        "--tag",
        "Tag",
        "--start",
        "*-1d",
        "--end",
        "*",
        "--output",
        str(output),
    ]
    assert script.main(argv) == 0
    assert json.loads(output.read_text(encoding="utf-8")) == {"server": "S", "tag": "Tag"}
