import sys
from pathlib import Path
from types import ModuleType

import pytest

from afsdk_wrapper.adapters import AfsdkNotAvailableError, load_afsdk
from afsdk_wrapper.adapters.bridge import BRIDGE_DLL_ENV
from afsdk_wrapper.adapters.loader import ASSEMBLY_DIR_ENV


class _FileNotFoundException(Exception):
    pass


class _Clr(ModuleType):
    def __init__(self, fail: bool = False) -> None:
        super().__init__("clr")
        self.references: list[str] = []
        self._fail = fail

    def AddReference(self, name: str) -> None:
        if self._fail:
            raise _FileNotFoundException(name)
        self.references.append(name)


class _SystemIO(ModuleType):
    FileNotFoundException = _FileNotFoundException

    def __init__(self) -> None:
        super().__init__("System.IO")


@pytest.fixture
def clr(monkeypatch: pytest.MonkeyPatch) -> _Clr:
    module = _Clr()
    monkeypatch.setitem(sys.modules, "clr", module)
    monkeypatch.setitem(sys.modules, "System.IO", _SystemIO())
    monkeypatch.delenv(ASSEMBLY_DIR_ENV, raising=False)
    monkeypatch.delenv(BRIDGE_DLL_ENV, raising=False)
    return module


def test_adds_reference(clr: _Clr) -> None:
    load_afsdk()
    assert clr.references == ["OSIsoft.AFSDK"]


def test_assembly_dir_is_added_to_search_path(
    clr: _Clr, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(ASSEMBLY_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(sys, "path", list(sys.path))
    load_afsdk()
    assert str(tmp_path) in sys.path


def test_assembly_dir_must_exist(
    clr: _Clr, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(ASSEMBLY_DIR_ENV, str(tmp_path / "missing"))
    with pytest.raises(AfsdkNotAvailableError):
        load_afsdk()


def test_missing_assembly(monkeypatch: pytest.MonkeyPatch, clr: _Clr) -> None:
    monkeypatch.setitem(sys.modules, "clr", _Clr(fail=True))
    with pytest.raises(AfsdkNotAvailableError, match="OSIsoft.AFSDK"):
        load_afsdk()


def test_pythonnet_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "clr", None)
    with pytest.raises(AfsdkNotAvailableError, match="pythonnet"):
        load_afsdk()


class _FileLoadException(Exception):
    pass


class _BadImageFormatException(Exception):
    pass


def test_loader_translates_file_load_bad_image_os_and_runtime_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ClrError(ModuleType):
        def __init__(self, exc: Exception) -> None:
            super().__init__("clr")
            self._exc = exc

        def AddReference(self, name: str) -> None:
            del name
            raise self._exc

    sys_io = _SystemIO()
    sys_io.FileLoadException = _FileLoadException  # type: ignore[attr-defined]
    sys_mod = ModuleType("System")
    sys_mod.BadImageFormatException = _BadImageFormatException  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "System.IO", sys_io)
    monkeypatch.setitem(sys.modules, "System", sys_mod)
    monkeypatch.delenv(ASSEMBLY_DIR_ENV, raising=False)
    monkeypatch.delenv(BRIDGE_DLL_ENV, raising=False)

    for exc in (
        _FileLoadException("blocked by Zone.Identifier"),
        _BadImageFormatException("x86/x64 mismatch"),
        OSError("io failure"),
        RuntimeError("clr runtime failure"),
    ):
        monkeypatch.setitem(sys.modules, "clr", _ClrError(exc))
        with pytest.raises(AfsdkNotAvailableError, match="OSIsoft.AFSDK"):
            load_afsdk()
