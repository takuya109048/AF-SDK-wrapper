"""一括取得の結果の並べ替え。"""

from collections.abc import Sequence

from afsdk_wrapper import _rust
from afsdk_wrapper.core.types import (
    PointError,
    PointErrorKind,
    PointSummaries,
    PointValue,
    PointValues,
)


def order_results[T: (PointValue, PointValues, PointSummaries)](
    requested: Sequence[str], results: Sequence[T | PointError]
) -> tuple[T | PointError, ...]:
    """一括取得の結果を、要求したタグ名の順に並べる。

    - タグ名は ASCII の大文字・小文字を区別せずに照合する
    - 要求に重複があれば、同じ結果をそれぞれの位置に置く
    - 結果がないタグ名は PointError(kind=NOT_FOUND) にする
    - 同じ名前の結果が複数あれば最初のものを使い、要求にない結果は捨てる

    照合・並べ替え・NOT_FOUND 生成は Rust クレート `afsdk-core` に委譲する。
    """
    plan = _rust.order_result_indices(list(requested), [result.point_name for result in results])
    ordered: list[T | PointError] = []
    for entry in plan:
        if isinstance(entry, int):
            ordered.append(results[entry])
        else:
            point_name, kind_value, message = entry
            ordered.append(
                PointError(
                    point_name=point_name,
                    kind=PointErrorKind(kind_value),
                    message=message,
                )
            )
    return tuple(ordered)
