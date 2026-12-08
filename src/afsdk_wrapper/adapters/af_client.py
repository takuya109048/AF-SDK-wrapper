"""公開 API: AFClient（adapters/README.md の「公開 API: AFClient」）。

import 時に OSIsoft.AF を読み込むため、本番では先に load_afsdk() を呼ぶ。
"""

from OSIsoft.AF import AFDatabase, PISystems
from OSIsoft.AF.Asset import AFAttribute, AFElement

from afsdk_wrapper.adapters import convert
from afsdk_wrapper.adapters.errors import (
    AssetNotFoundError,
    DatabaseNotFoundError,
    ServerNotFoundError,
)
from afsdk_wrapper.adapters.net_errors import translate_errors
from afsdk_wrapper.core import (
    AttributeInfo,
    AttributeValue,
    ElementInfo,
    InvalidArgumentError,
)


class AFClient:
    """AF データベースへの接続。connect() で作る。パスは AF データベースからの相対パス。"""

    __slots__ = ("_database",)

    def __init__(self, database: AFDatabase) -> None:
        self._database = database

    @staticmethod
    def connect(system_name: str | None = None, database_name: str | None = None) -> "AFClient":
        """AF データベースに接続する。None は既定の PI System・既定の AF データベース。"""
        systems = PISystems()
        system = systems.DefaultPISystem if system_name is None else systems[system_name]
        if system is None:
            raise ServerNotFoundError(
                "no default PI System" if system_name is None else system_name
            )
        databases = system.Databases
        database = databases.DefaultDatabase if database_name is None else databases[database_name]
        if database is None:
            raise DatabaseNotFoundError(
                "no default AF database" if database_name is None else database_name
            )
        return AFClient(database)

    @property
    def database_path(self) -> str:
        """接続先の AF データベースの完全なパス（\\\\PI System\\データベース）。"""
        return self._database.GetPath()

    def elements(self, parent_path: str = "") -> tuple[ElementInfo, ...]:
        """子要素の一覧。parent_path が空なら AF データベース直下の要素。"""
        parent = (
            self._database.Elements if parent_path == "" else self._element(parent_path).Elements
        )
        return tuple(convert.to_element_info(element) for element in parent)

    def element(self, path: str) -> ElementInfo:
        return convert.to_element_info(self._element(path))

    def attributes(self, path: str) -> tuple[AttributeInfo, ...]:
        """要素の属性（path に | がない場合）、または属性の子属性（| がある場合）の一覧。"""
        owner = self._attribute(path) if "|" in path else self._element(path)
        with translate_errors():
            return tuple(convert.to_attribute_info(attribute) for attribute in owner.Attributes)

    def attribute(self, path: str) -> AttributeInfo:
        found = self._attribute(path)
        with translate_errors():
            return convert.to_attribute_info(found)

    def attribute_value(self, path: str) -> AttributeValue:
        """属性の現在値（PI Point データ参照ではスナップショット）。"""
        found = self._attribute(path)
        with translate_errors():
            value = found.GetValue()
        return convert.to_attribute_value(found, value)

    def _element(self, path: str) -> AFElement:
        _check_relative(path, "element")
        if "|" in path:
            raise InvalidArgumentError(f"element path must not contain '|': {path!r}")
        with translate_errors():
            found = self._database.Elements[path]
        if found is None:
            raise AssetNotFoundError(path)
        return found

    def _attribute(self, path: str) -> AFAttribute:
        element_path, _, attribute_path = path.partition("|")
        if not attribute_path:
            raise InvalidArgumentError(f"attribute path must be 'element|attribute': {path!r}")
        _check_relative(attribute_path, "attribute")
        element = self._element(element_path)
        with translate_errors():
            found = element.Attributes[attribute_path]
        if found is None:
            raise AssetNotFoundError(path)
        return found


def _check_relative(path: str, kind: str) -> None:
    """AF データベースからの相対パス（空の名前・先頭の \\ や . を含まない）か検査する。"""
    separator = "|" if kind == "attribute" else "\\"
    if path.startswith(("\\", ".", "|")) or any(part == "" for part in path.split(separator)):
        raise InvalidArgumentError(f"invalid {kind} path: {path!r}")
