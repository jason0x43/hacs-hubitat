from typing import cast
from unittest.mock import Mock, patch

import pytest

from custom_components.hubitat.hubitatmaker.const import (
    DeviceAttribute,
    DeviceCapability,
)
from custom_components.hubitat.hubitatmaker.types import Attribute, AttributeData
from custom_components.hubitat.sensor import (
    _SENSOR_ATTRS,
    HubitatBatterySensor,
    HubitatCpuSensor,
    HubitatCurrentSensor,
    HubitatDewPointSensor,
    HubitatEnergySensor,
    HubitatHumiditySensor,
    HubitatIlluminanceSensor,
    HubitatPowerSensor,
    HubitatPressureSensor,
    HubitatRainDailySensor,
    HubitatRainRateSensor,
    HubitatSensor,
    HubitatTemperatureSensor,
    HubitatThreeAxisXSensor,
    HubitatThreeAxisYSensor,
    HubitatThreeAxisZSensor,
    HubitatUpdateSensor,
    HubitatVoltageSensor,
    HubitatWindDirectionSensor,
    _create_generic_sensor,
    add_hub_entities,
    async_setup_entry,
    is_update_sensor,
    parse_three_axis,
)
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    DEGREE,
    PERCENTAGE,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfVolumetricFlux,
)

pytestmark = pytest.mark.usefixtures("no_primary_entity")


def test_sensor_init():
    """Test that a generic sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Sensor",
        label="Test Sensor",
        attributes={
            DeviceAttribute.TEMPERATURE: Attribute(
                {
                    "name": DeviceAttribute.TEMPERATURE,
                    "currentValue": "72.5",
                    "dataType": "NUMBER",
                    "unit": "",
                }
            )
        },
    )

    sensor = HubitatSensor(
        hub=hub,
        device=device,
        attribute=DeviceAttribute.TEMPERATURE,
    )

    assert sensor.native_value == "72.5"
    assert sensor.device_attrs == (DeviceAttribute.TEMPERATURE,)


def test_battery_sensor():
    """Test that a battery sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Battery",
        label="Test Battery",
        attributes={
            DeviceAttribute.BATTERY: Attribute(
                {
                    "name": DeviceAttribute.BATTERY,
                    "currentValue": "85",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatBatterySensor(hub=hub, device=device)

    assert sensor.native_value == 85.0
    assert sensor.device_class == SensorDeviceClass.BATTERY
    assert sensor.native_unit_of_measurement == PERCENTAGE
    assert sensor.state_class == SensorStateClass.MEASUREMENT


def test_battery_sensor_string_value():
    """Test that battery sensor handles string values."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Battery",
        label="Test Battery",
        attributes={
            DeviceAttribute.BATTERY: Attribute(
                {
                    "name": DeviceAttribute.BATTERY,
                    "currentValue": "Battery 90%",
                    "dataType": "STRING",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatBatterySensor(hub=hub, device=device)

    # Should extract "90" from "Battery 90%"
    assert sensor.native_value == 90.0


@pytest.mark.parametrize("unit", ["F", "°F"])
def test_temperature_sensor(unit: str):
    """Test that a temperature sensor can be initialized."""
    hub = Mock()
    hub.configure_mock(
        token="test-token", temperature_unit=UnitOfTemperature.FAHRENHEIT
    )

    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Temp",
        label="Test Temp",
        attributes={
            DeviceAttribute.TEMPERATURE: Attribute(
                {
                    "name": DeviceAttribute.TEMPERATURE,
                    "currentValue": "72.5",
                    "dataType": "NUMBER",
                    "unit": unit,
                }
            )
        },
    )

    sensor = HubitatTemperatureSensor(hub=hub, device=device)

    assert sensor.native_value == "72.5"
    assert sensor.device_class == SensorDeviceClass.TEMPERATURE
    assert sensor.state_class == SensorStateClass.MEASUREMENT
    assert sensor.native_unit_of_measurement == UnitOfTemperature.FAHRENHEIT


@pytest.mark.parametrize("unit", ["C", "°C"])
def test_temperature_sensor_celsius(unit: str):
    """Test that temperature sensor handles Celsius."""
    hub = Mock()
    hub.configure_mock(token="test-token", temperature_unit=UnitOfTemperature.CELSIUS)

    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Temp",
        label="Test Temp",
        attributes={
            DeviceAttribute.TEMPERATURE: Attribute(
                {
                    "name": DeviceAttribute.TEMPERATURE,
                    "currentValue": "22.5",
                    "dataType": "NUMBER",
                    "unit": unit,
                }
            )
        },
    )

    sensor = HubitatTemperatureSensor(hub=hub, device=device)

    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS


def test_humidity_sensor():
    """Test that a humidity sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Humidity",
        label="Test Humidity",
        attributes={
            DeviceAttribute.HUMIDITY: Attribute(
                {
                    "name": DeviceAttribute.HUMIDITY,
                    "currentValue": "45",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatHumiditySensor(hub=hub, device=device)

    assert sensor.native_value == "45"
    assert sensor.device_class == SensorDeviceClass.HUMIDITY
    assert sensor.native_unit_of_measurement == PERCENTAGE


def test_illuminance_sensor():
    """Test that an illuminance sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Lux",
        label="Test Lux",
        attributes={
            DeviceAttribute.ILLUMINANCE: Attribute(
                {
                    "name": DeviceAttribute.ILLUMINANCE,
                    "currentValue": "150",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatIlluminanceSensor(hub=hub, device=device)

    assert sensor.native_value == "150"
    assert sensor.device_class == SensorDeviceClass.ILLUMINANCE


def test_power_sensor():
    """Test that a power sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Power",
        label="Test Power",
        attributes={
            DeviceAttribute.POWER: Attribute(
                {
                    "name": DeviceAttribute.POWER,
                    "currentValue": "125.5",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatPowerSensor(hub=hub, device=device)

    assert sensor.native_value == "125.5"
    assert sensor.device_class == SensorDeviceClass.POWER
    assert sensor.native_unit_of_measurement == UnitOfPower.WATT
    assert sensor.state_class == SensorStateClass.MEASUREMENT


def test_energy_sensor():
    """Test that an energy sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Energy",
        label="Test Energy",
        attributes={
            DeviceAttribute.ENERGY: Attribute(
                {
                    "name": DeviceAttribute.ENERGY,
                    "currentValue": "25.5",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatEnergySensor(hub=hub, device=device)

    assert sensor.native_value == "25.5"
    assert sensor.device_class == SensorDeviceClass.ENERGY
    assert sensor.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR
    assert sensor.state_class == SensorStateClass.TOTAL


@pytest.mark.parametrize(
    ("sensor_type", "attribute", "hubitat_unit", "expected_unit"),
    [
        (
            HubitatEnergySensor,
            DeviceAttribute.ENERGY,
            "Wh",
            UnitOfEnergy.WATT_HOUR,
        ),
        (
            HubitatPowerSensor,
            DeviceAttribute.POWER,
            "kw",
            UnitOfPower.KILO_WATT,
        ),
        (
            HubitatRainRateSensor,
            DeviceAttribute.RAIN_RATE,
            "in/h",
            UnitOfVolumetricFlux.INCHES_PER_HOUR,
        ),
        (
            HubitatRainDailySensor,
            DeviceAttribute.RAIN_DAILY,
            "in",
            UnitOfPrecipitationDepth.INCHES,
        ),
    ],
)
def test_sensor_uses_supported_hubitat_unit(
    sensor_type: type[HubitatSensor],
    attribute: DeviceAttribute,
    hubitat_unit: str,
    expected_unit: str,
) -> None:
    """Use Hubitat units that Home Assistant supports for the device class."""
    device = Mock(
        id="test-id",
        name="Test Sensor",
        label="Test Sensor",
        attributes={
            attribute: Attribute(
                {
                    "name": attribute,
                    "currentValue": "1",
                    "dataType": "NUMBER",
                    "unit": hubitat_unit,
                }
            )
        },
    )

    sensor = sensor_type(  # type: ignore[call-arg]
        hub=Mock(token="token"), device=device
    )

    assert sensor.native_unit_of_measurement == expected_unit


def test_rain_daily_sensor_uses_precipitation_depth() -> None:
    """Expose daily rain as accumulated precipitation."""
    device = Mock(
        id="test-id",
        name="Test Sensor",
        label="Test Sensor",
        attributes={
            DeviceAttribute.RAIN_DAILY: Attribute(
                {
                    "name": DeviceAttribute.RAIN_DAILY,
                    "currentValue": "1",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatRainDailySensor(hub=Mock(token="token"), device=device)

    assert sensor.device_class == SensorDeviceClass.PRECIPITATION
    assert sensor.native_unit_of_measurement == UnitOfPrecipitationDepth.MILLIMETERS
    assert sensor.state_class == SensorStateClass.TOTAL_INCREASING


def test_wind_direction_sensor_uses_direction_device_class() -> None:
    """Expose wind direction in degrees, not as a wind speed."""
    device = Mock(
        id="test-id",
        name="Test Sensor",
        label="Test Sensor",
        attributes={
            DeviceAttribute.WIND_DIRECTION: Attribute(
                {
                    "name": DeviceAttribute.WIND_DIRECTION,
                    "currentValue": "180",
                    "dataType": "NUMBER",
                    "unit": DEGREE,
                }
            )
        },
    )

    sensor = HubitatWindDirectionSensor(hub=Mock(token="token"), device=device)

    assert sensor.device_class == SensorDeviceClass.WIND_DIRECTION
    assert sensor.native_unit_of_measurement == DEGREE
    assert sensor.state_class == SensorStateClass.MEASUREMENT_ANGLE


def test_sensor_ignores_unsupported_hubitat_unit() -> None:
    """Retain the sensor default when Hubitat sends an unsupported unit."""
    device = Mock(
        id="test-id",
        name="Test Energy",
        label="Test Energy",
        attributes={
            DeviceAttribute.ENERGY: Attribute(
                {
                    "name": DeviceAttribute.ENERGY,
                    "currentValue": "1",
                    "dataType": "NUMBER",
                    "unit": "not an energy unit",
                }
            )
        },
    )

    sensor = HubitatEnergySensor(hub=Mock(token="token"), device=device)

    assert sensor.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR


def test_voltage_sensor():
    """Test that a voltage sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Voltage",
        label="Test Voltage",
        attributes={
            DeviceAttribute.VOLTAGE: Attribute(
                {
                    "name": DeviceAttribute.VOLTAGE,
                    "currentValue": "120.5",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatVoltageSensor(hub=hub, device=device)

    assert sensor.native_value == "120.5"
    assert sensor.device_class == SensorDeviceClass.VOLTAGE
    assert sensor.native_unit_of_measurement == UnitOfElectricPotential.VOLT


def test_current_sensor():
    """Test that a current sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Current",
        label="Test Current",
        attributes={
            DeviceAttribute.AMPERAGE: Attribute(
                {
                    "name": DeviceAttribute.AMPERAGE,
                    "currentValue": "5.5",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatCurrentSensor(hub=hub, device=device)

    assert sensor.native_value == "5.5"
    assert sensor.device_class == SensorDeviceClass.CURRENT
    assert sensor.native_unit_of_measurement == UnitOfElectricCurrent.AMPERE


def test_pressure_sensor():
    """Test that a pressure sensor can be initialized."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Pressure",
        label="Test Pressure",
        attributes={
            DeviceAttribute.PRESSURE: Attribute(
                {
                    "name": DeviceAttribute.PRESSURE,
                    "currentValue": "1013",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatPressureSensor(hub=hub, device=device)

    assert sensor.native_value == "1013"
    assert sensor.device_class == SensorDeviceClass.PRESSURE
    # Default is mbar
    assert sensor.native_unit_of_measurement == UnitOfPressure.MBAR


def test_pressure_sensor_with_unit():
    """Test that pressure sensor uses Hubitat unit if available."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Pressure",
        label="Test Pressure",
        attributes={
            DeviceAttribute.PRESSURE: Attribute(
                {
                    "name": DeviceAttribute.PRESSURE,
                    "currentValue": "29.92",
                    "dataType": "NUMBER",
                    "unit": "inHg",
                }
            )
        },
    )

    sensor = HubitatPressureSensor(hub=hub, device=device)

    assert sensor.native_unit_of_measurement == UnitOfPressure.INHG


def test_dewpoint_sensor():
    """Test that a dewpoint sensor can be initialized."""
    hub = Mock()
    hub.configure_mock(
        token="test-token", temperature_unit=UnitOfTemperature.FAHRENHEIT
    )

    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Dewpoint",
        label="Test Dewpoint",
        attributes={
            DeviceAttribute.DEW_POINT: Attribute(
                {
                    "name": DeviceAttribute.DEW_POINT,
                    "currentValue": "55",
                    "dataType": "NUMBER",
                    "unit": "°F",
                }
            )
        },
    )

    sensor = HubitatDewPointSensor(hub=hub, device=device)

    assert sensor.native_value == "55"
    assert sensor.device_class == SensorDeviceClass.TEMPERATURE
    assert sensor.native_unit_of_measurement == UnitOfTemperature.FAHRENHEIT


def test_sensor_custom_name():
    """Test that sensor can have a custom name."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Device",
        label="Test Device",
        attributes={
            DeviceAttribute.TEMPERATURE: Attribute(
                {
                    "name": DeviceAttribute.TEMPERATURE,
                    "currentValue": "72",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatSensor(
        hub=hub,
        device=device,
        attribute=DeviceAttribute.TEMPERATURE,
        attribute_name="Custom Temp",
    )

    name = sensor.name
    assert name is not None and isinstance(name, str)
    assert "Custom Temp" in name


def test_sensor_enabled_default():
    """Test that sensor respects enabled_default parameter."""
    hub = Mock()

    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Device",
        label="Test Device",
        attributes={
            DeviceAttribute.TEMPERATURE: Attribute(
                {
                    "name": DeviceAttribute.TEMPERATURE,
                    "currentValue": "72",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )

    sensor = HubitatSensor(
        hub=hub,
        device=device,
        attribute=DeviceAttribute.TEMPERATURE,
        enabled_default=False,
    )

    assert sensor.entity_registry_enabled_default is False


def test_battery_sensor_unparseable_string() -> None:
    device = Mock(
        id="test-id",
        name="Test Battery",
        label="Test Battery",
        attributes={
            DeviceAttribute.BATTERY: Attribute(
                {
                    "name": DeviceAttribute.BATTERY,
                    "currentValue": "unknown",
                    "dataType": "STRING",
                    "unit": None,
                }
            )
        },
    )
    sensor = HubitatBatterySensor(hub=Mock(token="token"), device=device)
    assert sensor.native_value == "unknown"


def test_temperature_sensor_uses_hub_unit_without_attribute_unit() -> None:
    device = Mock(
        id="test-id",
        name="Test Temp",
        label="Test Temp",
        attributes={
            DeviceAttribute.TEMPERATURE: Attribute(
                {
                    "name": DeviceAttribute.TEMPERATURE,
                    "currentValue": "20",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )
    sensor = HubitatTemperatureSensor(
        hub=Mock(token="token", temperature_unit=UnitOfTemperature.CELSIUS),
        device=device,
    )
    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS


def test_pressure_sensor_unknown_unit_uses_default() -> None:
    device = Mock(
        id="test-id",
        name="Test Pressure",
        label="Test Pressure",
        attributes={
            DeviceAttribute.PRESSURE: Attribute(
                {
                    "name": DeviceAttribute.PRESSURE,
                    "currentValue": "10",
                    "dataType": "NUMBER",
                    "unit": "unknown",
                }
            )
        },
    )
    sensor = HubitatPressureSensor(hub=Mock(token="token"), device=device)
    assert sensor.native_unit_of_measurement == UnitOfPressure.MBAR


def _generic_sensor(
    *,
    value: str | int | None,
    data_type: str | None,
    unit: str | None,
    attribute: DeviceAttribute = DeviceAttribute.LEVEL,
) -> HubitatSensor:
    """Create a catch-all sensor through the same factory async_setup_entry uses."""
    properties: dict[str, object] = {
        "name": attribute,
        "currentValue": value,
        "unit": unit,
    }
    if data_type is not None:
        properties["dataType"] = data_type
    device = Mock(
        id="test-id",
        name="Test Sensor",
        label="Test Sensor",
        attributes={attribute: Attribute(cast(AttributeData, properties))},
    )
    return _create_generic_sensor(Mock(token="token"), device, attribute)


def test_generic_number_sensor_has_measurement_and_unit() -> None:
    """A NUMBER attribute without a sensor type is graphed (#188)."""
    sensor = _generic_sensor(value="42", data_type="NUMBER", unit="%")

    assert sensor.device_class is None
    assert sensor.native_value == "42"
    assert sensor.native_unit_of_measurement == PERCENTAGE
    assert sensor.state_class == SensorStateClass.MEASUREMENT


@pytest.mark.parametrize("value", [None, "", "n/a", "nan", "inf"])
def test_generic_number_sensor_non_numeric_value_is_unknown(
    value: str | None,
) -> None:
    sensor = _generic_sensor(value=value, data_type="NUMBER", unit="%")

    assert sensor.native_value is None
    assert sensor.state_class == SensorStateClass.MEASUREMENT


@pytest.mark.parametrize("unit", [None, ""])
def test_generic_number_sensor_without_unit(unit: str | None) -> None:
    sensor = _generic_sensor(value="8", data_type="NUMBER", unit=unit)

    assert sensor.native_value == "8"
    assert sensor.native_unit_of_measurement is None
    assert sensor.state_class == SensorStateClass.MEASUREMENT


def test_generic_number_sensor_picks_up_later_unit() -> None:
    """A unit from a later event (or the unit cache) is used on reload."""
    sensor = _generic_sensor(value="8", data_type="NUMBER", unit=None)
    assert sensor.native_unit_of_measurement is None

    sensor._device.attributes[DeviceAttribute.LEVEL].update_value("9", "ppm")
    sensor.load_state()

    assert sensor.native_value == "9"
    assert sensor.native_unit_of_measurement == "ppm"


@pytest.mark.parametrize("unit", [None, ""])
def test_generic_number_sensor_keeps_unit_when_event_has_none(
    unit: str | None,
) -> None:
    """A later event without a unit doesn't clear a known unit.

    Clearing it would make Home Assistant raise a units_changed statistics
    repair.
    """
    sensor = _generic_sensor(value="8", data_type="NUMBER", unit="ppm")
    assert sensor.native_unit_of_measurement == "ppm"

    sensor._device.attributes[DeviceAttribute.LEVEL].update_value("9", unit)
    sensor.load_state()

    assert sensor.native_value == "9"
    assert sensor.native_unit_of_measurement == "ppm"


def test_generic_number_sensor_huge_value_is_unknown() -> None:
    """A value too large for a float is unknown instead of raising."""
    sensor = _generic_sensor(value=10**400, data_type="NUMBER", unit=None)

    assert sensor.native_value is None


def test_generic_sensor_without_data_type_stays_text() -> None:
    sensor = _generic_sensor(value="8", data_type=None, unit="%")

    assert sensor.native_value == "8"
    assert sensor.native_unit_of_measurement is None
    assert sensor.state_class is None


@pytest.mark.parametrize(
    ("data_type", "value"),
    [("STRING", "Day"), ("ENUM", "Day"), ("ENUM", "1"), ("STRING", "1.2")],
)
def test_generic_non_number_sensor_stays_text(data_type: str, value: str) -> None:
    sensor = _generic_sensor(
        value=value, data_type=data_type, unit="%", attribute=DeviceAttribute.MODE
    )

    assert sensor.native_value == value
    assert sensor.native_unit_of_measurement is None
    assert sensor.state_class is None


def test_known_sensor_without_device_class_ignores_generic_handling() -> None:
    device = Mock(
        id="test-id",
        name="Test Sensor",
        label="Test Sensor",
        attributes={
            DeviceAttribute.CPU: Attribute(
                {
                    "name": DeviceAttribute.CPU,
                    "currentValue": "10",
                    "dataType": "NUMBER",
                    "unit": "unrelated-hubitat-unit",
                }
            )
        },
    )

    sensor = HubitatCpuSensor(hub=Mock(token="token"), device=device)

    assert sensor.device_class is None
    assert sensor.native_unit_of_measurement == PERCENTAGE
    assert sensor.state_class == SensorStateClass.MEASUREMENT


@pytest.mark.parametrize(("attribute", "sensor_type", "capability"), _SENSOR_ATTRS)
def test_all_known_sensor_types_can_be_initialized(
    attribute: DeviceAttribute,
    sensor_type: type[HubitatSensor],
    capability: DeviceCapability | None,
) -> None:
    capabilities = {capability} if capability is not None else set()
    device = Mock(
        id="test-id",
        name="Test Sensor",
        label="Test Sensor",
        capabilities=capabilities,
        attributes={
            attribute: Attribute(
                {
                    "name": attribute,
                    "currentValue": "1",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )
    sensor = sensor_type(  # type: ignore[call-arg]
        hub=Mock(token="token", temperature_unit=UnitOfTemperature.FAHRENHEIT),
        device=device,
    )
    assert sensor.device_attrs == (attribute,)


def test_is_update_sensor() -> None:
    assert is_update_sensor(Mock())


def test_update_sensor() -> None:
    device = Mock(
        id="test-id",
        name="Test Sensor",
        label="Test Sensor",
        attributes={
            DeviceAttribute.LAST_UPDATE: Attribute(
                {
                    "name": DeviceAttribute.LAST_UPDATE,
                    "currentValue": "2026-01-01",
                    "dataType": "STRING",
                    "unit": None,
                }
            )
        },
    )
    sensor = HubitatUpdateSensor(hub=Mock(token="token"), device=device)
    assert sensor.entity_registry_enabled_default is False


def test_add_hub_entities() -> None:
    hub = Mock(
        token="token",
        hsm_supported=True,
        mode_supported=True,
        add_entities=Mock(),
    )
    hub.device = Mock(
        id="hub",
        name="Hub",
        label="Hub",
        attributes={
            DeviceAttribute.HSM_STATUS: Attribute(
                {
                    "name": DeviceAttribute.HSM_STATUS,
                    "currentValue": "disarmed",
                    "dataType": "STRING",
                    "unit": None,
                }
            ),
            DeviceAttribute.MODE: Attribute(
                {
                    "name": DeviceAttribute.MODE,
                    "currentValue": "Day",
                    "dataType": "STRING",
                    "unit": None,
                }
            ),
        },
    )
    add_entities = Mock()

    with patch("custom_components.hubitat.sensor.get_hub", return_value=hub):
        add_hub_entities(Mock(), Mock(entry_id="entry"), add_entities)

    entities = add_entities.call_args.args[0]
    assert len(entities) == 2
    hub.add_entities.assert_called_once_with(entities)


@pytest.mark.asyncio
async def test_sensor_setup_adds_unknown_attributes() -> None:
    known_entity = Mock(
        device_id="device",
        device_attrs=(DeviceAttribute.TEMPERATURE,),
    )
    device = Mock(
        id="device",
        name="Device",
        label="Device",
        attributes={
            DeviceAttribute.TEMPERATURE: Attribute(
                {
                    "name": DeviceAttribute.TEMPERATURE,
                    "currentValue": "20",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            ),
            DeviceAttribute.MODE: Attribute(
                {
                    "name": DeviceAttribute.MODE,
                    "currentValue": "Day",
                    "dataType": "STRING",
                    "unit": None,
                }
            ),
            DeviceAttribute.LEVEL: Attribute(
                {
                    "name": DeviceAttribute.LEVEL,
                    "currentValue": "50",
                    "dataType": "NUMBER",
                    "unit": "%",
                }
            ),
        },
    )
    hub = Mock(
        token="token",
        devices={"device": device},
        entities=[known_entity],
        hsm_supported=False,
        mode_supported=False,
        add_entities=Mock(),
    )
    add_entities = Mock()
    matcher_results: dict[str, bool] = {}

    def run_matchers(
        _hass: Mock,
        _entry: Mock,
        _add_entities: Mock,
        _platform: str,
        sensor_type: type[HubitatSensor],
        matcher: Mock,
    ) -> list[HubitatSensor]:
        if sensor_type is HubitatTemperatureSensor:
            matcher_results["temperature_present"] = matcher(device)
            matcher_results["temperature_absent"] = matcher(
                Mock(attributes={}, capabilities=set())
            )
        if sensor_type is HubitatPowerSensor:
            matcher_results["power_without_capability"] = matcher(
                Mock(attributes={DeviceAttribute.POWER: Mock()}, capabilities=set())
            )
            matcher_results["power_with_capability"] = matcher(
                Mock(
                    attributes={DeviceAttribute.POWER: Mock()},
                    capabilities={DeviceCapability.POWER_METER},
                )
            )
        return []

    with (
        patch("custom_components.hubitat.sensor.get_hub", return_value=hub),
        patch(
            "custom_components.hubitat.sensor.create_and_add_entities",
            side_effect=run_matchers,
        ),
    ):
        await async_setup_entry(Mock(), Mock(entry_id="entry"), add_entities)

    assert matcher_results == {
        "temperature_present": True,
        "temperature_absent": False,
        "power_without_capability": False,
        "power_with_capability": True,
    }

    unknown_entities = add_entities.call_args.args[0]
    by_attr = {entity.device_attrs: entity for entity in unknown_entities}
    assert set(by_attr) == {(DeviceAttribute.MODE,), (DeviceAttribute.LEVEL,)}
    for entity in unknown_entities:
        assert entity.entity_registry_enabled_default is False
    mode_sensor = by_attr[(DeviceAttribute.MODE,)]
    assert mode_sensor.state_class is None
    assert mode_sensor.native_unit_of_measurement is None
    level_sensor = by_attr[(DeviceAttribute.LEVEL,)]
    assert level_sensor.state_class == SensorStateClass.MEASUREMENT
    assert level_sensor.native_unit_of_measurement == PERCENTAGE
    hub.add_entities.assert_called_once_with(unknown_entities)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("[x:-980,y:25,z:-25]", (-980, 25, -25)),
        ("[x: -980, y: 25, z: -25]", (-980, 25, -25)),
        ('{"x": -980, "y": 25, "z": -25}', (-980, 25, -25)),
        ('{"x":"1.5","y":"-0.25","z":"0"}', (1.5, -0.25, 0)),
        ("[X:1,Y:2,Z:3]", (1, 2, 3)),
        ("[z:3,x:1,y:2]", (1, 2, 3)),
        ("[x:1,y:2]", (1, 2, None)),
        ("", (None, None, None)),
        ("n/a", (None, None, None)),
        ("[x:abc,y:,z:nan]", (None, None, None)),
        (None, (None, None, None)),
        (42, (None, None, None)),
    ],
)
def test_parse_three_axis(
    value: object, expected: tuple[float | None, float | None, float | None]
) -> None:
    assert (
        parse_three_axis(value, "x"),
        parse_three_axis(value, "y"),
        parse_three_axis(value, "z"),
    ) == expected


def _three_axis_device(value: str) -> Mock:
    return Mock(
        id="test-id",
        name="Garage Door",
        label="Garage Door",
        attributes={
            DeviceAttribute.THREE_AXIS: Attribute(
                {
                    "name": DeviceAttribute.THREE_AXIS,
                    "currentValue": value,
                    "dataType": "VECTOR3",
                    "unit": None,
                }
            )
        },
    )


@pytest.mark.parametrize(
    ("sensor_type", "axis", "expected"),
    [
        (HubitatThreeAxisXSensor, "x", -980),
        (HubitatThreeAxisYSensor, "y", 25),
        (HubitatThreeAxisZSensor, "z", -25),
    ],
)
def test_three_axis_sensors(
    sensor_type: type[HubitatSensor], axis: str, expected: int
) -> None:
    """Each axis of a threeAxis value is a numeric sensor (#174)."""
    device = _three_axis_device("[x:-980,y:25,z:-25]")
    sensor = sensor_type(hub=Mock(token="token"), device=device)  # type: ignore[call-arg]

    assert sensor.native_value == expected
    assert sensor.name == f"Three Axis {axis.upper()}"
    assert sensor.state_class == SensorStateClass.MEASUREMENT
    assert sensor.device_class is None
    assert sensor.native_unit_of_measurement is None
    assert sensor.entity_registry_enabled_default is False
    assert sensor.unique_id is not None
    assert sensor.unique_id.endswith(f"::sensor::threeAxis_{axis}")
    assert sensor.device_attrs == (DeviceAttribute.THREE_AXIS,)


def test_three_axis_sensor_updates_and_handles_bad_values() -> None:
    device = _three_axis_device("[x:-980,y:25,z:-25]")
    sensor = HubitatThreeAxisXSensor(hub=Mock(token="token"), device=device)

    device.attributes[DeviceAttribute.THREE_AXIS].update_value("[x:12,y:0,z:0]")
    sensor.load_state()
    assert sensor.native_value == 12

    device.attributes[DeviceAttribute.THREE_AXIS].update_value("garbage")
    sensor.load_state()
    assert sensor.native_value is None


@pytest.mark.asyncio
async def test_sensor_setup_keeps_raw_three_axis_sensor() -> None:
    """The raw threeAxis sensor stays alongside the per-axis sensors."""
    device = _three_axis_device("[x:-980,y:25,z:-25]")
    axis_entities = [
        Mock(device_id="test-id", device_attrs=(DeviceAttribute.THREE_AXIS,))
        for _ in range(3)
    ]
    hub = Mock(
        token="token",
        devices={"test-id": device},
        entities=axis_entities,
        hsm_supported=False,
        mode_supported=False,
        add_entities=Mock(),
    )
    add_entities = Mock()
    axis_matches: list[bool] = []

    def run_matchers(
        _hass: Mock,
        _entry: Mock,
        _add_entities: Mock,
        _platform: str,
        sensor_type: type[HubitatSensor],
        matcher: Mock,
    ) -> list[HubitatSensor]:
        if sensor_type in (
            HubitatThreeAxisXSensor,
            HubitatThreeAxisYSensor,
            HubitatThreeAxisZSensor,
        ):
            axis_matches.append(matcher(device))
        return []

    with (
        patch("custom_components.hubitat.sensor.get_hub", return_value=hub),
        patch(
            "custom_components.hubitat.sensor.create_and_add_entities",
            side_effect=run_matchers,
        ),
    ):
        await async_setup_entry(Mock(), Mock(entry_id="entry"), add_entities)

    assert axis_matches == [True, True, True]
    unknown_entities = add_entities.call_args.args[0]
    assert [e.device_attrs for e in unknown_entities] == [(DeviceAttribute.THREE_AXIS,)]
    raw = unknown_entities[0]
    assert raw.unique_id.endswith("::sensor::threeAxis")
    assert raw.native_value == "[x:-980,y:25,z:-25]"
    assert raw.entity_registry_enabled_default is False
