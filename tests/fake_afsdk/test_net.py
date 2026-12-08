import pytest
from afsdk_fake.exceptions import (
    ArgumentException,
    FakeNotSupportedError,
    KeyNotFoundException,
)
from afsdk_fake.net import require_net_enumerable
from afsdk_fake.server import FakePoint, register_server
from OSIsoft.AF.Asset import AFValues
from OSIsoft.AF.PI import PIException, PIPoint, PIPointList, PIPointType, PIServer
from System import Convert, String
from System import Exception as NetException
from System.Collections.Generic import Dictionary, KeyValuePair, List


class TestList:
    def test_typed_construction_and_add(self) -> None:
        names = List[String]()
        names.Add("A")
        names.Add("B")
        assert names.Count == 2
        assert list(names) == ["A", "B"]


class TestDictionary:
    def test_iteration_yields_key_value_pairs(self) -> None:
        table: Dictionary[str, int] = Dictionary()
        table.Add("a", 1)
        table.Add("b", 2)
        assert list(table) == [KeyValuePair("a", 1), KeyValuePair("b", 2)]
        assert list(table.Keys) == ["a", "b"]
        assert list(table.Values) == [1, 2]
        assert table.Count == len(table) == 2
        assert table["b"] == 2
        assert table.ContainsKey("a") and not table.ContainsKey("c")

    def test_duplicate_key(self) -> None:
        table: Dictionary[str, int] = Dictionary()
        table.Add("a", 1)
        with pytest.raises(ArgumentException):
            table.Add("a", 2)

    def test_missing_key(self) -> None:
        table: Dictionary[str, int] = Dictionary()
        with pytest.raises(KeyNotFoundException):
            table["a"]


def test_convert_to_int32() -> None:
    assert Convert.ToInt32(PIPointType.Digital) == 101
    assert Convert.ToInt32(7) == 7
    with pytest.raises(FakeNotSupportedError):
        Convert.ToInt32("7")


def test_exceptions_derive_from_system_exception() -> None:
    assert issubclass(PIException, NetException)
    assert issubclass(ArgumentException, NetException)
    assert not issubclass(RuntimeError, NetException)


class TestRequireNetEnumerable:
    @pytest.mark.parametrize(
        "value",
        [["A"], ("A",), {"A"}, iter(["A"]), (name for name in ["A"])],
    )
    def test_python_collections_are_rejected(self, value: object) -> None:
        with pytest.raises(FakeNotSupportedError):
            require_net_enumerable(value, "names")  # type: ignore[arg-type]

    def test_net_collections_are_accepted(self) -> None:
        for value in (List(["A"]), AFValues(), PIPointList()):
            assert require_net_enumerable(value, "items") is value  # type: ignore[arg-type]

    def test_find_pi_points_rejects_python_list(self) -> None:
        register_server("S", [FakePoint("A", PIPointType.Float64)])
        with pytest.raises(FakeNotSupportedError):
            PIPoint.FindPIPoints(PIServer("S"), ["A"])
        assert [p.Name for p in PIPoint.FindPIPoints(PIServer("S"), List(["A"]))] == ["A"]
