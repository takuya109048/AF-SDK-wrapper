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
    # clr を読み込んだ後は System 名前空間を import できる
    file_not_found = importlib.import_module("System.IO").FileNotFoundException
    try:
        clr.AddReference(_ASSEMBLY_NAME)
    except file_not_found as error:
        raise AfsdkNotAvailableError(f"cannot load {_ASSEMBLY_NAME}: {error}") from error
    if os.environ.get(BRIDGE_DLL_ENV):
        load_bridge()
