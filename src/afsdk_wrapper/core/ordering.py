"""一括取得の結果の並べ替え。"""

from collections.abc import Sequence

from afsdk_wrapper.core.types import PointError, PointErrorKind, PointSummaries, PointValues


def _ascii_lower(name: str) -> str:
    """ASCII の英字だけを小文字にする（Rust の to_ascii_lowercase と同じ）。"""
    return "".join(char.lower() if char.isascii() else char for char in name)


def order_results[T: (PointValues, PointSummaries)](
    requested: Sequence[str], results: Sequence[T | PointError]
) -> tuple[T | PointError, ...]:
    """一括取得の結果を、要求したタグ名の順に並べる。

    - タグ名は ASCII の大文字・小文字を区別せずに照合する
    - 要求に重複があれば、同じ結果をそれぞれの位置に置く
    - 結果がないタグ名は PointError(kind=NOT_FOUND) にする
    - 同じ名前の結果が複数あれば最初のものを使い、要求にない結果は捨てる
    """
    by_name: dict[str, T | PointError] = {}
    for result in results:
        by_name.setdefault(_ascii_lower(result.point_name), result)
    ordered: list[T | PointError] = []
    for name in requested:
        found = by_name.get(_ascii_lower(name))
        if found is None:
            found = PointError(
                point_name=name,
                kind=PointErrorKind.NOT_FOUND,
                message=f"PI Point not found: {name}",
            )
        ordered.append(found)
    return tuple(ordered)
