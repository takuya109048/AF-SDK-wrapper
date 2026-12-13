"""公開 API: AFClient（docs/api.md の「AFClient」）。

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
    parse_asset_path,
    parse_attribute_path,
    parse_element_path,
)


class AFClient:
    """AF データベースへの接続。connect() で作る。パスは AF データベースからの相対パス。"""

    __slots__ = ("_database",)

    def __init__(self, database: AFDatabase) -> None:
        self._database = database

    @staticmethod
    def connect(system_name: str | None = None, database_name: str | None = None) -> "AFClient":
        """AF データベースに接続する。None は既定の PI System・既定の AF データベース。"""
        with translate_errors():
            systems = PISystems()
            system = systems.DefaultPISystem if system_name is None else systems[system_name]
        if system is None:
            raise ServerNotFoundError(
                "no default PI System" if system_name is None else system_name
            )
        with translate_errors():
            databases = system.Databases
            database = (
                databases.DefaultDatabase if database_name is None else databases[database_name]
            )
        if database is None:
            raise DatabaseNotFoundError(
                "no default AF database" if database_name is None else database_name
            )
        return AFClient(database)

    @property
    def database_path(self) -> str:
        """接続先の AF データベースの完全なパス（\\\\PI System\\データベース）。"""
        with translate_errors():
            return self._database.GetPath()

    def elements(self, parent_path: str = "") -> tuple[ElementInfo, ...]:
        """子要素の一覧。parent_path が空なら AF データベース直下の要素。"""
        if parent_path == "":
            with translate_errors():
                return tuple(
                    convert.to_element_info(element) for element in self._database.Elements
                )
        parent = self._element(parent_path)
        with translate_errors():
            return tuple(convert.to_element_info(element) for element in parent.Elements)

    def element(self, path: str) -> ElementInfo:
        found = self._element(path)
        with translate_errors():
            return convert.to_element_info(found)

    def attributes(self, path: str) -> tuple[AttributeInfo, ...]:
        """要素の属性（path に | がない場合）、または属性の子属性（| がある場合）の一覧。"""
        element_path, attribute_path = parse_asset_path(path)
        element = self._find_element(element_path)
        owner = (
            element
            if attribute_path is None
            else self._find_attribute(element, path, attribute_path)
        )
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
        return self._find_element(parse_element_path(path))

    def _attribute(self, path: str) -> AFAttribute:
        element_path, attribute_path = parse_attribute_path(path)
        return self._find_attribute(self._find_element(element_path), path, attribute_path)

    def _find_element(self, element_path: str) -> AFElement:
        """検査済みの要素のパスで要素を探す。"""
        with translate_errors():
            found = self._database.Elements[element_path]
        if found is None:
            raise AssetNotFoundError(element_path)
        return found

    @staticmethod
    def _find_attribute(element: AFElement, path: str, attribute_path: str) -> AFAttribute:
        """検査済みの属性のパスで要素の属性を探す。見つからなければ path を示す。"""
        with translate_errors():
            found = element.Attributes[attribute_path]
        if found is None:
            raise AssetNotFoundError(path)
        return found
