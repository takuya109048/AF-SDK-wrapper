from datetime import UTC, datetime

import pytest
from afsdk_fake.assets import (
    FakeAttribute,
    FakeDatabase,
    FakeElement,
    PIPointReference,
    register_pi_system,
)
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF.Asset import AFEnumerationValue
from OSIsoft.AF.PI import PIPointType

from afsdk_wrapper.adapters import (
    AssetNotFoundError,
    DatabaseNotFoundError,
    InvalidArgumentError,
    PointDataError,
    ServerNotFoundError,
)
from afsdk_wrapper.adapters.af_client import AFClient
from afsdk_wrapper.core import (
    AttributeInfo,
    AttributeValue,
    DigitalState,
    ElementInfo,
    PIValue,
)

T0 = datetime(2025, 12, 31, tzinfo=UTC)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
BASE = "\\\\AF01\\Plant"


@pytest.fixture
def client() -> AFClient:
    register_server(
        "PIDA01",
        (FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(T0, 42.0),)),),
    )
    pump = FakeElement(
        "Pump01",
        attributes=(
            FakeAttribute(
                "Flow",
                pi_point=PIPointReference("PIDA01", "Plant.Flow"),
                attributes=(FakeAttribute("High Limit", value=120.0),),
                description="流量",
            ),
            FakeAttribute("State", value=AFEnumerationValue("Running", 1)),
            FakeAttribute("Empty"),
        ),
        description="ポンプ",
    )
    broken = FakeElement(
        "Broken",
        attributes=(FakeAttribute("Flow", pi_point=PIPointReference("PIDA01", "Missing")),),
    )
    area = FakeElement("Area1", elements=(pump, broken))
    register_pi_system(
        "AF01",
        (FakeDatabase("Archive"), FakeDatabase("Plant", elements=(area,), default=True)),
        default=True,
    )
    return AFClient.connect()


class TestConnect:
    def test_default_system_and_database(self, client: AFClient) -> None:
        assert client.database_path == BASE

    def test_named_system_and_database(self, client: AFClient) -> None:
        assert AFClient.connect("af01", "archive").database_path == "\\\\AF01\\Archive"

    def test_missing_system(self, client: AFClient) -> None:
        with pytest.raises(ServerNotFoundError):
            AFClient.connect("missing")

    def test_missing_database(self, client: AFClient) -> None:
        with pytest.raises(DatabaseNotFoundError):
            AFClient.connect("AF01", "missing")

    def test_no_systems(self) -> None:
        with pytest.raises(ServerNotFoundError):
            AFClient.connect()

    def test_no_databases(self) -> None:
        register_pi_system("AF01")
        with pytest.raises(DatabaseNotFoundError):
            AFClient.connect()


class TestElements:
    def test_top_level_and_children(self, client: AFClient) -> None:
        assert client.elements() == (ElementInfo("Area1", f"{BASE}\\Area1", "", True),)
        assert client.elements("area1") == (
            ElementInfo("Pump01", f"{BASE}\\Area1\\Pump01", "ポンプ", False),
            ElementInfo("Broken", f"{BASE}\\Area1\\Broken", "", False),
        )
        assert client.elements("Area1\\Pump01") == ()

    def test_element(self, client: AFClient) -> None:
        assert client.element("Area1\\Pump01").path == f"{BASE}\\Area1\\Pump01"

    def test_missing_element(self, client: AFClient) -> None:
        with pytest.raises(AssetNotFoundError, match="Area1"):
            client.element("Area1\\Missing")

    @pytest.mark.parametrize(
        "path", ["\\\\AF01\\Plant\\Area1", "..\\Area1", ".\\Area1", "Area1\\", "Area1|Flow"]
    )
    def test_invalid_element_paths(self, client: AFClient, path: str) -> None:
        with pytest.raises(InvalidArgumentError):
            client.element(path)


class TestAttributes:
    def test_attributes_of_element(self, client: AFClient) -> None:
        pump = f"{BASE}\\Area1\\Pump01"
        flow, state, empty = client.attributes("Area1\\Pump01")
        assert flow == AttributeInfo("Flow", f"{pump}|Flow", "流量", True, "Plant.Flow")
        assert state == AttributeInfo("State", f"{pump}|State", "", False, None)
        assert empty.pi_point is None

    def test_child_attributes(self, client: AFClient) -> None:
        (limit,) = client.attributes("Area1\\Pump01|Flow")
        assert limit.path == f"{BASE}\\Area1\\Pump01|Flow|High Limit"
        assert client.attribute("Area1\\Pump01|Flow|High Limit") == limit

    def test_unresolved_pi_point_is_data_error(self, client: AFClient) -> None:
        with pytest.raises(PointDataError):
            client.attribute("Area1\\Broken|Flow")
        with pytest.raises(PointDataError):
            client.attributes("Area1\\Broken")

    def test_missing_attribute(self, client: AFClient) -> None:
        with pytest.raises(AssetNotFoundError):
            client.attribute("Area1\\Pump01|Missing")
        with pytest.raises(AssetNotFoundError):
            client.attribute("Area1\\Missing|Flow")

    @pytest.mark.parametrize("path", ["Area1\\Pump01", "Area1\\Pump01|", "Area1\\Pump01|Flow|"])
    def test_invalid_attribute_paths(self, client: AFClient, path: str) -> None:
        with pytest.raises(InvalidArgumentError):
            client.attribute(path)


class TestAttributeValue:
    def test_pi_point_attribute_returns_snapshot(self, client: AFClient) -> None:
        assert client.attribute_value("Area1\\Pump01|Flow") == AttributeValue(
            f"{BASE}\\Area1\\Pump01|Flow", PIValue(T0, 42.0)
        )

    def test_static_values(self, client: AFClient) -> None:
        limit = client.attribute_value("Area1\\Pump01|Flow|High Limit")
        assert limit.value == PIValue(EPOCH, 120.0)
        state = client.attribute_value("Area1\\Pump01|State")
        assert state.value == PIValue(EPOCH, DigitalState("Running", 1))

    def test_null_value(self, client: AFClient) -> None:
        empty = client.attribute_value("Area1\\Pump01|Empty")
        assert empty == AttributeValue(f"{BASE}\\Area1\\Pump01|Empty", None)

    def test_unresolved_pi_point(self, client: AFClient) -> None:
        with pytest.raises(PointDataError):
            client.attribute_value("Area1\\Broken|Flow")


class TestErrorTranslation:
    def test_connect_and_read_methods_translate_net_errors(
        self, client: AFClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from OSIsoft.AF import AFDatabase, PISystems
        from OSIsoft.AF.Asset import AFAttribute, AFElement
        from OSIsoft.AF.PI import PIException

        from afsdk_wrapper.adapters import af_client as af_client_mod

        class _FailingPISystems:
            def __getitem__(self, name: str) -> object:
                del name
                raise PIException("af server unreachable")

            @property
            def DefaultPISystem(self) -> object:
                raise PIException("af server unreachable")

        monkeypatch.setattr(af_client_mod, "PISystems", _FailingPISystems)
        with pytest.raises(PointDataError, match="af server unreachable"):
            AFClient.connect()
        with pytest.raises(PointDataError, match="af server unreachable"):
            AFClient.connect("AF01")
        monkeypatch.setattr(af_client_mod, "PISystems", PISystems)

        def fail_get_path(self_obj: object) -> str:
            del self_obj
            raise PIException("path rpc failed")

        monkeypatch.setattr(AFDatabase, "GetPath", fail_get_path)
        with pytest.raises(PointDataError, match="path rpc failed"):
            _ = client.database_path

        monkeypatch.setattr(AFElement, "GetPath", fail_get_path)
        with pytest.raises(PointDataError, match="path rpc failed"):
            client.element("Area1\\Pump01")
        with pytest.raises(PointDataError, match="path rpc failed"):
            client.elements("Area1")

        monkeypatch.setattr(AFAttribute, "GetPath", fail_get_path)
        with pytest.raises(PointDataError, match="path rpc failed"):
            client.attribute_value("Area1\\Pump01|Flow")
