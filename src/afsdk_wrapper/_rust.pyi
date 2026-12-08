"""PyO3 拡張モジュール `afsdk_wrapper._rust` の型スタブ。"""

from collections.abc import Sequence

def quality_from_status(status: int) -> tuple[str, bool, bool]: ...
def order_result_indices(
    requested: Sequence[str], result_names: Sequence[str]
) -> list[int | tuple[str, str, str]]: ...
