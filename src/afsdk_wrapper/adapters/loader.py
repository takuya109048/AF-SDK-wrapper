"""本物の AF SDK（OSIsoft.AFSDK.dll）を pythonnet で読み込む。"""

import importlib
import os
import sys
from pathlib import Path

from afsdk_wrapper.adapters.bridge import BRIDGE_DLL_ENV, load_bridge
from afsdk_wrapper.adapters.errors import AfsdkNotAvailableError

ASSEMBLY_DIR_ENV = "AFSDK_ASSEMBLY_DIR"
"""AF SDK のアセンブリのフォルダーを指定する環境変数。"""

_ASSEMBLY_NAME = "OSIsoft.AFSDK"


def load_afsdk() -> None:
    """pythonnet で AF SDK のアセンブリを読み込み、`OSIsoft.AF` を import できるようにする。

    環境変数 AFSDK_ASSEMBLY_DIR があれば、そのフォルダーをアセンブリの検索パスに加える。
    未指定なら .NET の既定の解決（GAC）に任せる。
    """
    try:
        clr = importlib.import_module("clr")
    except ImportError as error:
        raise AfsdkNotAvailableError(
            "pythonnet is not installed; install afsdk-wrapper[afsdk]"
        ) from error
    assembly_dir = os.environ.get(ASSEMBLY_DIR_ENV)
    if assembly_dir:
        directory = Path(assembly_dir)
        if not directory.is_dir():
            raise AfsdkNotAvailableError(f"{ASSEMBLY_DIR_ENV} is not a directory: {directory}")
        if str(directory) not in sys.path:
            sys.path.append(str(directory))
    # clr を読み込んだ後は System / System.IO 名前空間から .NET の読み込み例外を取得できる
    load_errors = _assembly_load_errors()
    try:
        clr.AddReference(_ASSEMBLY_NAME)
    except load_errors as error:
        raise AfsdkNotAvailableError(f"cannot load {_ASSEMBLY_NAME}: {error}") from error
    if os.environ.get(BRIDGE_DLL_ENV):
        load_bridge()


def _assembly_load_errors() -> tuple[type[BaseException], ...]:
    """clr.AddReference が送出しうるアセンブリ読み込み関連の例外型を収集する。"""
    errors: list[type[BaseException]] = [OSError, RuntimeError]
    try:
        system_io = importlib.import_module("System.IO")
    except ImportError:
        system_io = None
    if system_io is not None:
        for attr in ("FileNotFoundException", "FileLoadException"):
            exc_type = getattr(system_io, attr, None)
            if isinstance(exc_type, type) and issubclass(exc_type, BaseException):
                errors.append(exc_type)
    try:
        system = importlib.import_module("System")
    except ImportError:
        system = None
    if system is not None:
        for attr in ("BadImageFormatException", "Exception"):
            exc_type = getattr(system, attr, None)
            if isinstance(exc_type, type) and issubclass(exc_type, BaseException):
                errors.append(exc_type)
    return tuple(errors)
