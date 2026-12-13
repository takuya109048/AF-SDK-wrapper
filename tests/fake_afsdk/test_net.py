import math
from collections.abc import Iterator

import pytest
from afsdk_fake.exceptions import (
    ArgumentException,
    ArgumentOutOfRangeException,
    FakeNotSupportedError,
    KeyNotFoundException,
)
from afsdk_fake.net import OneShotEnumerable, require_net_enumerable
from afsdk_fake.server import FakePoint, register_server
from OSIsoft.AF.Asset import AFValues
from OSIsoft.AF.PI import PIException, PIPoint, PIPointList, PIPointType, PIServer
from System import (
    AggregateException,
    Convert,
    InvalidOperationException,
    OperationCanceledException,
    String,
    TimeSpan,
)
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


class TestTimeSpan:
    def test_factories_and_properties(self) -> None:
        from_sec = TimeSpan.FromSeconds(1.5)
        assert from_sec.TotalSeconds == 1.5
        assert from_sec.TotalMilliseconds == 1500.0

        from_ms = TimeSpan.FromMilliseconds(250)
        assert from_ms.TotalSeconds == 0.25
        assert from_ms.TotalMilliseconds == 250.0

        hms = TimeSpan(1, 2, 3)
        assert hms.TotalSeconds == 3723.0
        assert TimeSpan.Zero == TimeSpan() == TimeSpan.FromSeconds(0)

    def test_ordering_equality_and_hash(self) -> None:
        short = TimeSpan.FromSeconds(10)
        long = TimeSpan.FromSeconds(60)
        assert short < long and long > short and short <= short and long >= short
        assert short == TimeSpan.FromMilliseconds(10_000)
        assert len({short, TimeSpan.FromMilliseconds(10_000)}) == 1
        assert "10.0" in repr(short)

    def test_invalid_values(self) -> None:
        with pytest.raises(ArgumentException):
            TimeSpan.FromSeconds(math.nan)
        with pytest.raises(ArgumentException):
            TimeSpan.FromMilliseconds(math.nan)
        from System import OverflowException

        assert issubclass(OverflowException, NetException)
        with pytest.raises(OverflowException):
            TimeSpan.FromSeconds(math.inf)
        with pytest.raises(OverflowException):
            TimeSpan.FromSeconds(-math.inf)
        with pytest.raises(OverflowException):
            TimeSpan.FromSeconds(1e20)
        # .NET TimeSpan.MaxValue は約 10,675,199.02 日。10,675,200 日は OverflowException
        assert TimeSpan.FromSeconds(10_675_199 * 86_400).TotalSeconds == 10_675_199 * 86_400
        with pytest.raises(OverflowException):
            TimeSpan.FromSeconds(10_675_200 * 86_400)
        with pytest.raises(OverflowException):
            TimeSpan.FromSeconds(-10_675_200 * 86_400)
        with pytest.raises(OverflowException):
            TimeSpan.FromMilliseconds(math.inf)
        with pytest.raises(OverflowException):
            TimeSpan.FromMilliseconds(10_675_200 * 86_400 * 1000)
        with pytest.raises(ArgumentOutOfRangeException):
            TimeSpan(300_000_000, 0, 0)
        with pytest.raises(TypeError):
            TimeSpan.FromSeconds(True)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            TimeSpan(True, 0, 0)  # type: ignore[arg-type]


class TestOneShotEnumerable:
    def test_lazy_and_single_pass(self) -> None:
        log: list[int] = []

        def gen() -> Iterator[int]:
            for i in range(3):
                log.append(i)
                yield i

        stream = OneShotEnumerable(gen)
        assert log == []
        it = iter(stream)
        assert log == []
        assert next(it) == 0
        assert log == [0]
        # 反復途中でも 2 回目の iter() は失敗する
        with pytest.raises(InvalidOperationException):
            iter(stream)
        assert list(it) == [1, 2]
        assert log == [0, 1, 2]
        # 反復終了後の 2 回目も失敗する
        with pytest.raises(InvalidOperationException):
            list(stream)

    def test_no_len_or_indexing(self) -> None:
        stream = OneShotEnumerable(lambda: iter([1, 2]))
        with pytest.raises(TypeError):
            len(stream)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            _ = stream[0]  # type: ignore[index]


def test_convert_to_int32() -> None:
    assert Convert.ToInt32(PIPointType.Digital) == 101
    assert Convert.ToInt32(7) == 7
    with pytest.raises(FakeNotSupportedError):
        Convert.ToInt32("7")


def test_exceptions_derive_from_system_exception() -> None:
    assert issubclass(PIException, NetException)
    assert issubclass(ArgumentException, NetException)
    assert issubclass(InvalidOperationException, NetException)
    assert issubclass(OperationCanceledException, NetException)
    assert issubclass(AggregateException, NetException)
    assert not issubclass(RuntimeError, NetException)


class TestAggregateException:
    def test_construction_and_inner_exceptions(self) -> None:
        empty = AggregateException()
        assert empty.InnerExceptions == ()
        assert empty.InnerExceptions.Count == 0
        assert empty.InnerException is None

        first = PIException("first error")
        second = PIException("second error")
        agg = AggregateException([first, second])
        assert agg.InnerExceptions == (first, second)
        assert agg.InnerExceptions.Count == 2
        assert agg.InnerException is first
        assert "first error" in str(agg) and "second error" in str(agg)

        custom = AggregateException("batch failed", [first])
        assert custom.InnerExceptions == (first,)
        assert "batch failed" in str(custom) and "first error" in str(custom)

    def test_rejects_non_net_inner_exception(self) -> None:
        with pytest.raises(TypeError):
            AggregateException([RuntimeError("boom")])  # type: ignore[list-item]


class TestRequireNetEnumerable:
    @pytest.mark.parametrize(
        "value",
        [["A"], ("A",), {"A"}, iter(["A"]), (name for name in ["A"])],
    )
    def test_python_collections_are_rejected(self, value: object) -> None:
        with pytest.raises(FakeNotSupportedError):
            require_net_enumerable(value, "names")  # type: ignore[arg-type]

    def test_net_collections_are_accepted(self) -> None:
        one_shot: OneShotEnumerable[str] = OneShotEnumerable(lambda: iter(["A"]))
        for value in (List(["A"]), AFValues(), PIPointList(), one_shot):
            assert require_net_enumerable(value, "items") is value  # type: ignore[arg-type]

    def test_find_pi_points_rejects_python_list(self) -> None:
        register_server("S", [FakePoint("A", PIPointType.Float64)])
        with pytest.raises(FakeNotSupportedError):
            PIPoint.FindPIPoints(PIServer("S"), ["A"])
        assert [p.Name for p in PIPoint.FindPIPoints(PIServer("S"), List(["A"]))] == ["A"]
