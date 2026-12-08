"""PyO3 拡張モジュール `afsdk_wrapper._rust` 経由の Rust 連携テスト。"""

from pathlib import Path

import pytest

from afsdk_wrapper import _rust
from afsdk_wrapper.core import InvalidArgumentError, Quality, StatusFlags, quality_from_status


def test_rust_extension_module_is_compiled_binary() -> None:
    module_file = _rust.__file__
    assert module_file is not None
    assert Path(module_file).suffix in {".so", ".pyd", ".dylib"}


def test_rust_quality_from_status_direct_and_error_translation() -> None:
    assert _rust.quality_from_status(192) == ("good", False, False)
    with pytest.raises(ValueError, match="negative"):
        _rust.quality_from_status(-1)
    assert quality_from_status(192) == StatusFlags(Quality.GOOD, False, False)
    with pytest.raises(InvalidArgumentError):
        quality_from_status(-(1 << 80))
    with pytest.raises(InvalidArgumentError):
        quality_from_status(1 << 80)


def test_rust_order_result_indices_direct() -> None:
    assert _rust.order_result_indices(["b", "Missing", "A"], ["a", "B"]) == [
        1,
        ("Missing", "not_found", "PI Point not found: Missing"),
        0,
    ]
