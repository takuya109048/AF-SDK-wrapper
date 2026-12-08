"""疑似 AF SDK の OSIsoft.AF 名前空間（AFListResults）。"""

from collections.abc import Iterator

from afsdk_fake.exceptions import NetException
from afsdk_fake.net import Dictionary, List


class AFListResults[TKey, TResult]:
    """一括単一値取得の結果（OSIsoft.AF.AFListResults<TKey, TResult> に対応）。

    IList<TResult> / IEnumerable<TResult> を実装するため、
    反復・添字アクセスは Results に対して行う。
    """

    __slots__ = ("_results", "_errors")

    def __init__(self) -> None:
        self._results: List[TResult] = List()
        self._errors: Dictionary[TKey, NetException] = Dictionary()

    @property
    def Results(self) -> List[TResult]:
        return self._results

    @property
    def Errors(self) -> Dictionary[TKey, NetException]:
        return self._errors

    @property
    def HasErrors(self) -> bool:
        return self._errors.Count > 0

    @property
    def Count(self) -> int:
        return self._results.Count

    def AddResult(self, item: TResult) -> None:
        self._results.Add(item)

    def AddError(self, key: TKey, error: NetException) -> None:
        if not self._errors.ContainsKey(key):
            self._errors.Add(key, error)

    def __getitem__(self, index: int) -> TResult:
        return self._results[index]

    def __iter__(self) -> Iterator[TResult]:
        return iter(self._results)

    def __len__(self) -> int:
        return len(self._results)


__all__ = ["AFListResults"]
