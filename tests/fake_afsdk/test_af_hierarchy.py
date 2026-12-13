from datetime import UTC, datetime

import pytest
from afsdk_fake.assets import (
    FakeAttribute,
    FakeDatabase,
    FakeElement,
    PIPointReference,
    register_pi_system,
)
from afsdk_fake.exceptions import ArgumentOutOfRangeException, FakeNotSupportedError
from afsdk_fake.server import FakeEvent, FakePoint, register_server
from OSIsoft.AF import AFDatabase, PISystem, PISystems
from OSIsoft.AF.Asset import AFAttribute, AFElement, AFEnumerationValue, AFValueStatus
from OSIsoft.AF.PI import PIException, PIPointType

T0 = datetime(2025, 12, 31, tzinfo=UTC)

PUMP = FakeElement(
    "Pump01",
    attributes=(
        FakeAttribute(
            "Flow",
            pi_point=PIPointReference("PIDA01", "Plant.Flow"),
            attributes=(FakeAttribute("High Limit", value=120.0),),
        ),
        FakeAttribute("Model", value="P-100", description="型式"),
        FakeAttribute("Empty"),
    ),
    description="ポンプ",
)
AREA = FakeElement("Area1", elements=(PUMP, FakeElement("Pump02")))
DATABASE = FakeDatabase("Plant", elements=(AREA, FakeElement("Utilities")), default=True)


@pytest.fixture
def system() -> PISystem:
    register_server(
        "PIDA01",
        (FakePoint("Plant.Flow", PIPointType.Float64, events=(FakeEvent(T0, 42.0),)),),
    )
    register_pi_system("AF01", (FakeDatabase("Archive"), DATABASE), default=True)
    register_pi_system("AF02")
    default = PISystems().DefaultPISystem
    assert default is not None
    return default


@pytest.fixture
def database(system: PISystem) -> AFDatabase:
    found = system.Databases.DefaultDatabase
    assert found is not None
    return found


def pump(database: AFDatabase) -> AFElement:
    found = database.Elements["Area1\\Pump01"]
    assert found is not None
    return found


def attribute(element: AFElement, path: str) -> AFAttribute:
    found = element.Attributes[path]
    assert found is not None
    return found


class TestPISystems:
    def test_default_lookup_and_order(self, system: PISystem) -> None:
        systems = PISystems()
        assert system.Name == "AF01"
        assert systems.Count == 2 == len(systems)
        assert [s.Name for s in systems] == ["AF01", "AF02"]
        assert systems["af02"] == systems[1]
        assert systems["missing"] is None

    def test_index_out_of_range(self, system: PISystem) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            PISystems()[2]

    def test_default_is_first_registered_when_not_specified(self) -> None:
        register_pi_system("B")
        register_pi_system("A")
        default = PISystems().DefaultPISystem
        assert default is not None and default.Name == "B"

    def test_no_systems(self) -> None:
        assert PISystems().DefaultPISystem is None
        assert PISystems().Count == 0


class TestDatabases:
    def test_default_and_lookup(self, system: PISystem, database: AFDatabase) -> None:
        databases = system.Databases
        assert database.Name == "Plant"
        assert database.PISystem == system
        assert databases.PISystem == system
        assert [db.Name for db in databases] == ["Archive", "Plant"]
        assert databases["ARCHIVE"] == databases[0]
        assert databases["missing"] is None
        assert database.GetPath() == "\\\\AF01\\Plant"

    def test_default_is_first_when_not_flagged(self) -> None:
        register_pi_system("S", (FakeDatabase("First"), FakeDatabase("Second")))
        system = PISystems()["S"]
        assert system is not None
        default = system.Databases.DefaultDatabase
        assert default is not None and default.Name == "First"

    def test_no_databases(self) -> None:
        register_pi_system("S")
        system = PISystems()["S"]
        assert system is not None and system.Databases.DefaultDatabase is None

    def test_only_one_default_database(self) -> None:
        with pytest.raises(ValueError, match="only one"):
            register_pi_system(
                "S", (FakeDatabase("A", default=True), FakeDatabase("B", default=True))
            )


class TestElements:
    def test_top_level_elements(self, database: AFDatabase) -> None:
        elements = database.Elements
        assert [e.Name for e in elements] == ["Area1", "Utilities"]
        assert elements.Count == 2
        area = elements["area1"]
        assert area is not None
        assert area.Parent is None
        assert area.Database == database
        assert area.HasChildren is True
        assert area.GetPath() == "\\\\AF01\\Plant\\Area1"

    def test_child_elements_and_relative_path(self, database: AFDatabase) -> None:
        element = pump(database)
        assert element.Name == "Pump01"
        assert element.Description == "ポンプ"
        assert element.Parent == database.Elements["Area1"]
        assert element.HasChildren is False
        assert element.GetPath() == "\\\\AF01\\Plant\\Area1\\Pump01"
        assert database.Elements["Area1\\missing"] is None
        assert database.Elements["missing\\Pump01"] is None

    @pytest.mark.parametrize("path", ["\\\\AF01\\Plant\\Area1", "..\\Area1", ".\\Area1"])
    def test_absolute_and_parent_paths_are_not_supported(
        self, database: AFDatabase, path: str
    ) -> None:
        with pytest.raises(FakeNotSupportedError):
            database.Elements[path]

    def test_index_out_of_range(self, database: AFDatabase) -> None:
        with pytest.raises(ArgumentOutOfRangeException):
            database.Elements[-1]
        with pytest.raises(TypeError):
            _ = PISystems()[True]
        with pytest.raises(TypeError):
            _ = database.PISystem.Databases[False]
        with pytest.raises(TypeError):
            _ = database.Elements[True]
        with pytest.raises(TypeError):
            _ = pump(database).Attributes[False]


class TestAttributes:
    def test_attributes_and_child_attributes(self, database: AFDatabase) -> None:
        element = pump(database)
        assert [a.Name for a in element.Attributes] == ["Flow", "Model", "Empty"]
        flow = attribute(element, "flow")
        assert flow.Element == element
        assert flow.Parent is None
        assert flow.HasChildren is True
        limit = attribute(element, "Flow|High Limit")
        assert limit.Parent == flow
        assert limit.Element == element
        assert limit.GetPath() == "\\\\AF01\\Plant\\Area1\\Pump01|Flow|High Limit"
        assert attribute(element, "Model").Description == "型式"
        assert element.Attributes["missing"] is None
        assert element.Attributes["Flow|missing"] is None

    def test_pi_point_reference(self, database: AFDatabase) -> None:
        element = pump(database)
        point = attribute(element, "Flow").PIPoint
        assert point is not None and point.Name == "Plant.Flow"
        assert attribute(element, "Model").PIPoint is None

    def test_get_value_of_pi_point_attribute_is_snapshot(self, database: AFDatabase) -> None:
        value = attribute(pump(database), "Flow").GetValue()
        assert value.Value == 42.0
        assert value.Timestamp is not None and value.Timestamp.UtcTime == T0
        assert value.IsGood

    def test_get_value_of_static_attribute(self, database: AFDatabase) -> None:
        element = pump(database)
        model = attribute(element, "Model").GetValue()
        assert model.Value == "P-100"
        assert model.Timestamp is not None
        assert model.Timestamp.UtcTime == datetime(1970, 1, 1, tzinfo=UTC)
        assert model.Status == AFValueStatus.Good
        assert attribute(element, "Flow|High Limit").GetValue().Value == 120.0
        assert attribute(element, "Empty").GetValue().Value is None

    def test_unresolved_pi_point(self) -> None:
        register_server("PIDA01", (FakePoint("Other"),))
        missing_point = FakeAttribute("A", pi_point=PIPointReference("PIDA01", "Missing"))
        missing_server = FakeAttribute("B", pi_point=PIPointReference("Nowhere", "Other"))
        element = FakeElement("E", attributes=(missing_point, missing_server))
        register_pi_system("S", (FakeDatabase("D", elements=(element,)),))
        system = PISystems()["S"]
        assert system is not None
        db = system.Databases["D"]
        assert db is not None
        found = db.Elements["E"]
        assert found is not None
        for name in ("A", "B"):
            with pytest.raises(PIException):
                attribute(found, name).GetValue()

    def test_digital_static_value(self) -> None:
        state = AFEnumerationValue("Running", 1)
        register_pi_system(
            "S",
            (FakeDatabase("D", elements=(FakeElement("E", (FakeAttribute("S", state),)),)),),
        )
        system = PISystems()["S"]
        assert system is not None
        db = system.Databases["D"]
        assert db is not None
        element = db.Elements["E"]
        assert element is not None
        assert attribute(element, "S").GetValue().Value == state


class TestRegistration:
    @pytest.mark.parametrize("name", ["", "A\\B", "A|B"])
    def test_invalid_names(self, name: str) -> None:
        with pytest.raises(ValueError, match="invalid name"):
            FakeElement("E", attributes=(FakeAttribute(name),))

    def test_duplicate_names_are_case_insensitive(self) -> None:
        with pytest.raises(ValueError, match="unique"):
            FakeDatabase("D", elements=(FakeElement("A"), FakeElement("a")))

    def test_static_value_and_pi_point_are_exclusive(self) -> None:
        with pytest.raises(ValueError, match="both"):
            FakeAttribute("A", value=1.0, pi_point=PIPointReference("S", "P"))

    def test_reregistering_replaces_system(self) -> None:
        register_pi_system("S", (FakeDatabase("Old"),))
        register_pi_system("s", (FakeDatabase("New"),))
        systems = PISystems()
        assert systems.Count == 1
        system = systems["S"]
        assert system is not None and [db.Name for db in system.Databases] == ["New"]
