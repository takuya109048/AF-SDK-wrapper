"""サマリーの列指向データ型 PointSummaryColumns と組み立て・結合の仕様テスト。

入出力は tests/fixtures/core/summary_columns.json（Rust と共通）で定める。
"""

from __future__ import annotations

import array
import math
import struct

import pytest
from fixture_data import load_fixture

from afsdk_wrapper.core import (
    COLUMN_FLAG_NUMERIC,
    COLUMN_QUALITY_GOOD,
    InvalidArgumentError,
    PointColumns,
    PointError,
    PointErrorKind,
    PointSummaryColumns,
    SummaryType,
    concat_point_summary_columns,
    order_results,
    point_columns_from_buffers,
    point_summary_columns_batch_from_buffers,
    point_summary_columns_from_parts,
    point_summary_columns_from_value_parts,
)

FIXTURE = load_fixture("summary_columns")


def _column(default_name: str, raw: dict) -> PointColumns:
    """すべて Good・数値の列を作る（フィクスチャの `timestamps_us` / `values`）。"""
    count = len(raw["timestamps_us"])
    return point_columns_from_buffers(
        raw.get("point_name", default_name),
        array.array("q", raw["timestamps_us"]),
        array.array("d", raw["values"]),
        array.array("B", [COLUMN_QUALITY_GOOD] * count),
        array.array("B", [COLUMN_FLAG_NUMERIC] * count),
    )


def _chunk(raw: dict) -> PointSummaryColumns:
    name = raw["point_name"]
    return point_summary_columns_from_parts(
        name, raw["summary_types"], [_column(name, column) for column in raw["columns"]]
    )


def _snapshot(columns: PointColumns) -> tuple[list[int], list[float]]:
    return columns.timestamps_us.tolist(), columns.values.tolist()


@pytest.mark.parametrize(
    "case", FIXTURE["cases"], ids=[str(case["name"]) for case in FIXTURE["cases"]]
)
def test_from_parts_matches_fixture(case: dict) -> None:
    inp = case["input"]
    result = _chunk(inp)
    assert isinstance(result, PointSummaryColumns)
    assert result.point_name == inp["point_name"]
    assert [member.value for member in result.summaries] == case["expected"]["summary_types"]
    for column, raw in zip(result.summaries.values(), inp["columns"], strict=True):
        assert _snapshot(column) == (raw["timestamps_us"], raw["values"])


@pytest.mark.parametrize(
    "case",
    FIXTURE["error_cases"],
    ids=[str(case["name"]) for case in FIXTURE["error_cases"]],
)
def test_from_parts_errors_match_fixture(case: dict) -> None:
    with pytest.raises(InvalidArgumentError):
        _chunk(case["input"])


@pytest.mark.parametrize(
    "case",
    FIXTURE["concat_cases"],
    ids=[str(case["name"]) for case in FIXTURE["concat_cases"]],
)
def test_concat_matches_fixture(case: dict) -> None:
    chunks = [_chunk(raw) for raw in case["input"]["chunks"]]
    result = concat_point_summary_columns(chunks)
    expected = case["expected"]
    assert result.point_name == expected["point_name"]
    assert [member.value for member in result.summaries] == expected["summary_types"]
    for column, raw in zip(result.summaries.values(), expected["columns"], strict=True):
        assert column.point_name == expected["point_name"]
        assert _snapshot(column) == (raw["timestamps_us"], raw["values"])


@pytest.mark.parametrize(
    "case",
    FIXTURE["concat_error_cases"],
    ids=[str(case["name"]) for case in FIXTURE["concat_error_cases"]],
)
def test_concat_errors_match_fixture(case: dict) -> None:
    chunks = [_chunk(raw) for raw in case["input"]["chunks"]]
    with pytest.raises(InvalidArgumentError):
        concat_point_summary_columns(chunks)


def _batch(inp: dict) -> tuple[PointSummaryColumns, ...]:
    count = len(inp["values"])
    return point_summary_columns_batch_from_buffers(
        inp["point_names"],
        inp["summary_types"],
        struct.pack(f"<{len(inp['offsets'])}q", *inp["offsets"]),
        struct.pack(f"<{len(inp['timestamps_us'])}q", *inp["timestamps_us"]),
        struct.pack(f"<{count}d", *inp["values"]),
        bytes([COLUMN_QUALITY_GOOD] * count),
        bytes([COLUMN_FLAG_NUMERIC] * count),
    )


@pytest.mark.parametrize(
    "case", FIXTURE["batch_cases"], ids=[str(case["name"]) for case in FIXTURE["batch_cases"]]
)
def test_batch_matches_fixture(case: dict) -> None:
    result = _batch(case["input"])
    assert len(result) == len(case["expected"])
    for group, want in zip(result, case["expected"], strict=True):
        assert group.point_name == want["point_name"]
        assert [member.value for member in group.summaries] == want["summary_types"]
        for column, raw in zip(group.summaries.values(), want["columns"], strict=True):
            assert column.point_name == want["point_name"]
            assert _snapshot(column) == (raw["timestamps_us"], raw["values"])


@pytest.mark.parametrize(
    "case",
    FIXTURE["batch_error_cases"],
    ids=[str(case["name"]) for case in FIXTURE["batch_error_cases"]],
)
def test_batch_errors_match_fixture(case: dict) -> None:
    with pytest.raises(InvalidArgumentError):
        _batch(case["input"])


def test_batch_rejects_str_point_names() -> None:
    with pytest.raises(TypeError):
        point_summary_columns_batch_from_buffers("A", [2], b"\0" * 16, b"", b"", b"", b"")


def _value_parts(inp: dict) -> PointSummaryColumns:
    return point_summary_columns_from_value_parts(
        inp["point_name"],
        inp["summary_types"],
        inp["counts"],
        inp["utc_seconds"],
        inp["values"],
        inp["statuses"],
    )


@pytest.mark.parametrize(
    "case",
    FIXTURE["value_parts_cases"],
    ids=[str(case["name"]) for case in FIXTURE["value_parts_cases"]],
)
def test_value_parts_match_fixture(case: dict) -> None:
    inp = case["input"]
    result = _value_parts(inp)
    expected = case["expected"]
    assert result.point_name == inp["point_name"]
    assert [member.value for member in result.summaries] == expected["summary_types"]
    for column, want in zip(result.summaries.values(), expected["columns"], strict=True):
        assert column.point_name == inp["point_name"]
        assert column.timestamps_us.tolist() == want["timestamps_us"]
        values = column.values.tolist()
        assert len(values) == len(want["values"])
        for actual, raw in zip(values, want["values"], strict=True):
            assert (math.isnan(actual) and raw == "nan") or actual == raw
        assert column.qualities.tolist() == want["qualities"]
        assert column.flags.tolist() == want["flags"]


@pytest.mark.parametrize(
    "case",
    FIXTURE["value_parts_error_cases"],
    ids=[str(case["name"]) for case in FIXTURE["value_parts_error_cases"]],
)
def test_value_parts_errors_match_fixture(case: dict) -> None:
    with pytest.raises(InvalidArgumentError):
        _value_parts(case["input"])


def test_value_parts_accept_non_list_sequences() -> None:
    # リスト以外の列（タプル）は取り出してから変換する経路になるが、結果は同じ
    inp = FIXTURE["value_parts_cases"][0]["input"]
    as_tuples = point_summary_columns_from_value_parts(
        inp["point_name"],
        tuple(inp["summary_types"]),
        tuple(inp["counts"]),
        tuple(inp["utc_seconds"]),
        tuple(inp["values"]),
        tuple(inp["statuses"]),
    )
    assert as_tuples == _value_parts(inp)


class _ShrinkingStatus:
    """整数への変換（__index__）で値の列を空にする状態（変換中の列の変更を再現する）。"""

    def __init__(self, target: list[object]) -> None:
        self._target = target

    def __index__(self) -> int:
        self._target.clear()
        return 192


def test_value_parts_reject_lists_changed_during_conversion() -> None:
    values: list[object] = [1.0, 2.0, 3.0]
    statuses: list[object] = [_ShrinkingStatus(values), 192, 192]
    with pytest.raises(InvalidArgumentError, match="changed during conversion"):
        point_summary_columns_from_value_parts(
            "A",
            [2],
            [3],
            [0.0, 1.0, 2.0],
            values,
            statuses,  # type: ignore[arg-type]
        )


class TestPointSummaryColumns:
    def test_constructor_copies_mapping_and_supports_match(self) -> None:
        average = _column("A", {"timestamps_us": [0], "values": [1.0]})
        source = {SummaryType.AVERAGE: average}
        result = PointSummaryColumns("A", source)
        source[SummaryType.COUNT] = average
        assert list(result.summaries) == [SummaryType.AVERAGE]
        assert result.summaries[SummaryType.AVERAGE] is average
        match result:
            case PointSummaryColumns(name, summaries):
                assert name == "A"
                assert summaries == {SummaryType.AVERAGE: average}
            case _:
                pytest.fail("match failed")

    def test_equality_and_repr(self) -> None:
        first = _chunk(FIXTURE["cases"][0]["input"])
        second = _chunk(FIXTURE["cases"][0]["input"])
        assert first == second
        assert first != PointSummaryColumns("Plant.Flow", {})
        assert first != "Plant.Flow"
        assert repr(first).startswith("PointSummaryColumns(point_name='Plant.Flow'")

    def test_constructor_rejects_invalid_entries(self) -> None:
        average = _column("A", {"timestamps_us": [0], "values": [1.0]})
        with pytest.raises(TypeError):
            PointSummaryColumns("A", {2: average})  # type: ignore[dict-item]
        with pytest.raises(TypeError):
            PointSummaryColumns("A", {SummaryType.AVERAGE: [1.0]})  # type: ignore[dict-item]
        with pytest.raises(InvalidArgumentError, match="point_name mismatch"):
            PointSummaryColumns("B", {SummaryType.AVERAGE: average})

    def test_from_parts_rejects_non_columns(self) -> None:
        with pytest.raises(TypeError):
            point_summary_columns_from_parts("A", [2], [[1.0]])  # type: ignore[list-item]

    def test_concat_single_chunk_returns_same_object(self) -> None:
        chunk = _chunk(FIXTURE["cases"][0]["input"])
        assert concat_point_summary_columns([chunk]) is chunk
        assert concat_point_summary_columns(iter([chunk])) is chunk

    def test_order_results_accepts_summary_columns(self) -> None:
        first = _chunk(FIXTURE["cases"][0]["input"])
        error = PointError("Missing", PointErrorKind.NOT_FOUND, "not found")
        ordered = order_results(["Missing", "Plant.Flow"], [first, error])
        assert ordered == (error, first)

    def test_summaries_is_read_only_and_rejects_non_mapping(self) -> None:
        average = _column("A", {"timestamps_us": [0], "values": [1.0]})
        result = PointSummaryColumns("A", {SummaryType.AVERAGE: average})
        assert PointSummaryColumns.__hash__ is None
        with pytest.raises(TypeError):
            hash(result)
        with pytest.raises(TypeError):
            result.summaries[SummaryType.COUNT] = average  # type: ignore[index]
        # 読み取り専用ビューをそのままコンストラクターへ渡せる
        copied = PointSummaryColumns("A", result.summaries)
        assert copied == result
        for bad in (123, [1, 2], "not-a-mapping"):
            with pytest.raises(TypeError):
                PointSummaryColumns("A", bad)  # type: ignore[arg-type]

    def test_value_parts_negative_count_raises_invalid_argument(self) -> None:
        with pytest.raises(InvalidArgumentError):
            point_summary_columns_from_value_parts("A", [2], [-1], [], [], [])

    def test_batch_from_buffers_docstring_is_clean(self) -> None:
        doc = point_summary_columns_batch_from_buffers.__doc__ or ""
        assert "モジュールに登録" not in doc
