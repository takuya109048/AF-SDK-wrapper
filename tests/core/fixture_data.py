import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "core"


def load_cases(name: str) -> list[dict[str, object]]:
    """tests/fixtures/core/<name>.json のケースを読み込む。"""
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    cases: list[dict[str, object]] = data["cases"]
    return cases


def load_fixture(name: str) -> dict[str, list[dict[str, object]]]:
    """tests/fixtures/core/<name>.json の全体（ケースの種類ごとの一覧）を読み込む。"""
    data: dict[str, list[dict[str, object]]] = json.loads(
        (FIXTURES / f"{name}.json").read_text(encoding="utf-8")
    )
    return data
