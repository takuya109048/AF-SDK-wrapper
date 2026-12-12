"""一括取得の結果の並べ替え。"""

from collections.abc import Sequence

from afsdk_wrapper import _rust
from afsdk_wrapper.core.types import (
    PointColumns,
    PointError,
    PointSummaries,
    PointSummaryColumns,
    PointValue,
    PointValues,
)


def order_results[T: (PointValue, PointValues, PointColumns, PointSummaries, PointSummaryColumns)](
    requested: Sequence[str], results: Sequence[T | PointError]
) -> tuple[T | PointError, ...]:
    """一括取得の結果を、要求したタグ名の順に並べる。

    - タグ名は ASCII の大文字・小文字を区別せずに照合する
    - 要求に重複があれば、同じ結果をそれぞれの位置に置く
    - 結果がないタグ名は PointError(kind=NOT_FOUND) にする
    - 同じ名前の結果が複数あれば最初のものを使い、要求にない結果は捨てる

    照合・並べ替え・NOT_FOUND 生成は Rust クレート `afsdk-core` に委譲する。
    """
    return _rust.order_results(requested, results)


def order_result_indices(
    requested: Sequence[str], result_names: Sequence[str]
) -> list[int | PointError]:
    """要求したタグ名の順に、一致する結果のインデックスまたは PointError(NOT_FOUND) を返す。"""
    return _rust.order_result_indices(requested, result_names)
