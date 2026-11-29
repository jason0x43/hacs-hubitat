"""Tests for entity names, which are relative to the device (has_entity_name)."""

from contextlib import ExitStack
from importlib import import_module
from typing import Any, cast
from unittest.mock import Mock, patch

import pytest

from custom_components.hubitat.binary_sensor import (
    HubitatContactSensor,
    HubitatHubConnectionBinarySensor,
    HubitatMotionSensor,
)
from custom_components.hubitat.const import (
    H_CONF_DEVICE_TYPE_OVERRIDES,
    H_CONF_LEGACY_LIGHT_NAME_HEURISTIC,
    PLATFORMS,
)
from custom_components.hubitat.cover import HubitatGarageDoorControl
from custom_components.hubitat.device import (
    HubitatEntity,
    HubitatEventEmitter,
    device_has_primary_entity,
)
from custom_components.hubitat.event import HubitatButtonEventEntity
from custom_components.hubitat.hubitatmaker.const import (
    DeviceAttribute,
    DeviceCapability,
)
from custom_components.hubitat.hubitatmaker.types import Device
from custom_components.hubitat.light import HubitatLight
from custom_components.hubitat.select import HubitatModeSelect
from custom_components.hubitat.sensor import (
    HubitatBatterySensor,
    HubitatSensor,
    HubitatTemperatureSensor,
    _create_generic_sensor,
)
from custom_components.hubitat.switch import HubitatAlarm, HubitatSwitch
from custom_components.hubitat.util import label_suffix_length
from homeassistant.const import UnitOfTemperature


def _create_hub(
    *, options: dict[str, Any] | None = None, data: dict[str, Any] | None = None
) -> Mock:
    hub = Mock()
    hub.configure_mock(id="hub", token="test-token")
    hub.config_entry.options = options or {}
    hub.config_entry.data = data or {}
    return hub


def _create_device(
    label: str | None,
    attributes: dict[str, Any],
    capabilities: list[str] | None = None,
    device_id: str = "42",
) -> Device:
    return Device(
        {
            "id": device_id,
            "name": label,
            "label": label,
            "type": "Virtual Device",
            "attributes": [
                {
                    "name": name,
                    "currentValue": value,
                    "dataType": "NUMBER" if isinstance(value, int) else "STRING",
                    "unit": None,
                }
                for name, value in attributes.items()
            ],
            "capabilities": capabilities or [],
            "commands": [],
        }
    )


@pytest.mark.parametrize(
    ("label", "name", "expected"),
    [
        ("Family Room Motion", "motion", 1),
        ("family room MOTION", "Motion", 1),
        ("Motion", "motion", 1),
        ("Office Carbon Dioxide", "carbonDioxide", 2),
        ("Pool Water Temperature", "water temperature", 2),
        ("Family Room Promotion", "motion", 0),
        ("Motion Sensor", "motion", 0),
        ("Family Room Motion", "", 0),
        ("Motion", "room motion", 0),
    ],
)
def test_label_suffix_length(label: str, name: str, expected: int) -> None:
    assert label_suffix_length(label, name) == expected


def test_main_entity_has_no_name() -> None:
    """A device's main entity shows as the device name."""
    device = _create_device(
        "Kitchen Light",
        {DeviceAttribute.SWITCH: "on"},
        [DeviceCapability.SWITCH, DeviceCapability.SWITCH_LEVEL],
    )

    light = HubitatLight(hub=_create_hub(), device=device)

    assert light.has_entity_name is True
    assert light.name is None


def test_attribute_entity_name_is_only_the_attribute() -> None:
    """An entity for one part of a device doesn't repeat the device label."""
    device = _create_device(
        "Front Door",
        {DeviceAttribute.CONTACT: "closed", DeviceAttribute.BATTERY: 90},
        [DeviceCapability.CONTACT_SENSOR, DeviceCapability.BATTERY],
    )

    battery = HubitatBatterySensor(hub=_create_hub(), device=device)
    contact = HubitatContactSensor(hub=_create_hub(), device=device)

    assert battery.has_entity_name is True
    assert battery.name == "Battery"
    assert contact.name == "Contact"


def test_entity_matching_label_suffix_has_no_name() -> None:
    """A label that ends with the attribute isn't repeated (#143)."""
    device = _create_device(
        "Family Room Motion",
        {DeviceAttribute.MOTION: "active", DeviceAttribute.BATTERY: 90},
        [DeviceCapability.MOTION_SENSOR, DeviceCapability.BATTERY],
    )
    hub = _create_hub()

    motion = HubitatMotionSensor(hub=hub, device=device)
    battery = HubitatBatterySensor(hub=hub, device=device)

    assert motion.name is None
    assert battery.name == "Battery"


def test_entity_matching_label_suffix_keeps_name_with_main_entity() -> None:
    """Only one entity shows as the device name: the main entity wins."""
    device = _create_device(
        "Hallway Motion",
        {DeviceAttribute.SWITCH: "on", DeviceAttribute.MOTION: "active"},
        [DeviceCapability.SWITCH, DeviceCapability.MOTION_SENSOR],
    )
    hub = _create_hub()

    switch = HubitatSwitch(hub=hub, device=device)
    motion = HubitatMotionSensor(hub=hub, device=device)

    assert switch.name is None
    assert motion.name == "Motion"


def test_longest_label_suffix_match_wins() -> None:
    """Only the attribute that matches most of the label drops its name."""
    device = _create_device(
        "Pool Water Temperature",
        {DeviceAttribute.TEMPERATURE: 25, "waterTemperature": 24},
        [DeviceCapability.TEMPERATURE_MEASUREMENT],
    )
    hub = _create_hub()

    temperature = HubitatTemperatureSensor(hub=hub, device=device)
    water_temperature = HubitatSensor(
        hub=hub, device=device, attribute=cast(DeviceAttribute, "waterTemperature")
    )

    assert temperature.name == "Temperature"
    assert water_temperature.name is None


def test_generic_sensor_keeps_its_name() -> None:
    """A generic sensor never shows as the device name."""
    device = _create_device("Pool Water Temperature", {"waterTemperature": 24})

    water_temperature = _create_generic_sensor(
        _create_hub(), device, cast(DeviceAttribute, "waterTemperature")
    )

    assert water_temperature.name == "Water Temperature"


@pytest.mark.parametrize("label", [None, ""])
def test_missing_label_keeps_entity_names(label: str | None) -> None:
    """A device without a label doesn't break naming."""
    device = _create_device(
        label,
        {DeviceAttribute.BATTERY: 90},
        [DeviceCapability.BATTERY],
    )

    battery = HubitatBatterySensor(hub=_create_hub(), device=device)

    assert battery.name == "Battery"


def test_unique_ids_are_unchanged() -> None:
    """Naming changes don't affect unique IDs."""
    device = _create_device(
        "Family Room Motion",
        {DeviceAttribute.MOTION: "active"},
        [DeviceCapability.MOTION_SENSOR],
    )

    motion = HubitatMotionSensor(hub=_create_hub(), device=device)

    assert motion.unique_id == "hub::42::binary_sensor::motion"


@pytest.mark.parametrize(
    ("capabilities", "options", "data", "expected"),
    [
        ([DeviceCapability.MOTION_SENSOR], {}, {}, False),
        ([DeviceCapability.SWITCH], {}, {}, True),
        ([DeviceCapability.SWITCH_LEVEL], {}, {}, True),
        ([DeviceCapability.LOCK], {}, {}, True),
        ([DeviceCapability.FAN_CONTROL], {}, {}, True),
        ([DeviceCapability.THERMOSTAT], {}, {}, True),
        ([DeviceCapability.VALVE], {}, {}, True),
        ([DeviceCapability.SECURITY_KEYPAD], {}, {}, True),
        # An override can only pick which kind of main entity a device gets
        (
            [DeviceCapability.SWITCH],
            {H_CONF_DEVICE_TYPE_OVERRIDES: {"42": "light"}},
            {},
            True,
        ),
        # A fan override on a device without fan control removes its main entity
        (
            [DeviceCapability.SWITCH],
            {H_CONF_DEVICE_TYPE_OVERRIDES: {"42": "fan"}},
            {H_CONF_LEGACY_LIGHT_NAME_HEURISTIC: False},
            False,
        ),
    ],
)
def test_device_has_primary_entity(
    capabilities: list[str],
    options: dict[str, Any],
    data: dict[str, Any],
    expected: bool,
) -> None:
    device = _create_device("Device", {}, capabilities)
    hub = _create_hub(options=options, data=data)

    assert device_has_primary_entity(hub, device) is expected


async def _set_up_platforms(
    devices: list[Device],
    *,
    options: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
) -> list[HubitatEntity]:
    """Set up every platform for some devices and return the device entities."""
    hub = _create_hub(options=options, data=data)
    hub.configure_mock(
        devices={device.id: device for device in devices},
        device=_create_device("Hub", {}, device_id="hub"),
        hub_variables={},
        hsm_supported=False,
        mode_supported=False,
        temperature_unit=UnitOfTemperature.FAHRENHEIT,
    )
    hub_entities: list[HubitatEntity] = []
    hub.entities = hub_entities
    hub.add_entities.side_effect = hub_entities.extend

    added: list[Any] = []

    def add_entities(new_entities: Any, *_args: Any, **_kwargs: Any) -> None:
        added.extend(new_entities)

    # The sensor platform adds generic sensors for attributes no other entity
    # uses, so it's set up last, as it can be in Home Assistant.
    platforms = sorted(PLATFORMS, key=lambda platform: platform == "sensor")
    modules = [import_module(f"custom_components.hubitat.{p}") for p in platforms]
    with ExitStack() as stack:
        for module in [*modules, import_module("custom_components.hubitat.entities")]:
            if hasattr(module, "get_hub"):
                stack.enter_context(patch.object(module, "get_hub", return_value=hub))
        stack.enter_context(
            patch(
                "custom_components.hubitat.entities.entity_registry.async_get",
                return_value=Mock(entities={}),
            )
        )
        stack.enter_context(patch.object(HubitatEventEmitter, "update_device_registry"))
        for module in modules:
            await module.async_setup_entry(Mock(), hub.config_entry, add_entities)

    return [
        entity
        for entity in added
        if isinstance(entity, HubitatEntity) and entity.device_id != "hub"
    ]


def _unnamed_entities(entities: list[HubitatEntity], device_id: str) -> list[Any]:
    return [e for e in entities if e.device_id == device_id and e.name is None]


# One device per capability, with the attributes its entities read
_DEVICES_BY_CAPABILITY: dict[str, dict[str, Any]] = {
    DeviceCapability.ALARM: {DeviceAttribute.ALARM: "off"},
    DeviceCapability.BATTERY: {DeviceAttribute.BATTERY: 90},
    DeviceCapability.COLOR_CONTROL: {DeviceAttribute.SWITCH: "on"},
    DeviceCapability.CONTACT_SENSOR: {DeviceAttribute.CONTACT: "closed"},
    DeviceCapability.DOOR_CONTROL: {DeviceAttribute.DOOR: "closed"},
    DeviceCapability.FAN_CONTROL: {DeviceAttribute.SPEED: "low"},
    DeviceCapability.GARAGE_DOOR_CONTROL: {DeviceAttribute.DOOR: "closed"},
    DeviceCapability.LIGHT: {DeviceAttribute.SWITCH: "on"},
    DeviceCapability.LOCK: {DeviceAttribute.LOCK: "locked"},
    DeviceCapability.MOTION_SENSOR: {DeviceAttribute.MOTION: "active"},
    DeviceCapability.PUSHABLE_BUTTON: {
        DeviceAttribute.NUM_BUTTONS: 2,
        DeviceAttribute.PUSHED: 1,
    },
    DeviceCapability.SECURITY_KEYPAD: {DeviceAttribute.SECURITY_KEYPAD: "disarmed"},
    DeviceCapability.SWITCH: {DeviceAttribute.SWITCH: "on"},
    DeviceCapability.SWITCH_LEVEL: {
        DeviceAttribute.SWITCH: "on",
        DeviceAttribute.LEVEL: 50,
    },
    DeviceCapability.TEMPERATURE_MEASUREMENT: {DeviceAttribute.TEMPERATURE: 20},
    DeviceCapability.THERMOSTAT: {
        DeviceAttribute.THERMOSTAT_MODE: "heat",
        DeviceAttribute.TEMPERATURE: 20,
    },
    DeviceCapability.VALVE: {DeviceAttribute.VALVE: "open"},
    DeviceCapability.WINDOW_BLIND: {DeviceAttribute.WINDOW_BLIND: "open"},
    DeviceCapability.WINDOW_SHADE: {DeviceAttribute.WINDOW_SHADE: "open"},
}


@pytest.mark.parametrize(
    ("options", "data"),
    [
        ({}, {}),
        ({}, {H_CONF_LEGACY_LIGHT_NAME_HEURISTIC: False}),
        (
            {
                H_CONF_DEVICE_TYPE_OVERRIDES: {
                    DeviceCapability.SWITCH: "light",
                    DeviceCapability.SWITCH_LEVEL: "switch",
                    DeviceCapability.LIGHT: "fan",
                }
            },
            {},
        ),
    ],
)
async def test_primary_entity_check_matches_platforms(
    options: dict[str, Any], data: dict[str, Any]
) -> None:
    """device_has_primary_entity agrees with the entities the platforms create.

    The label matches none of the attributes, so the only entity without a
    name is the main entity the platforms create for the device, if any. The
    device IDs are the capabilities, so overrides can target them.
    """
    devices = [
        _create_device("Device", attributes, [capability], device_id=capability)
        for capability, attributes in _DEVICES_BY_CAPABILITY.items()
    ]

    entities = await _set_up_platforms(devices, options=options, data=data)

    hub = _create_hub(options=options, data=data)
    for device in devices:
        unnamed = _unnamed_entities(entities, device.id)
        expected = 1 if device_has_primary_entity(hub, device) else 0
        assert len(unnamed) == expected, (device.id, unnamed)


@pytest.mark.parametrize(
    ("label", "attributes", "capabilities", "unnamed_class", "named"),
    [
        # A cover isn't a main entity, so it can show as the device name
        (
            "Garage Door",
            {DeviceAttribute.DOOR: "closed", DeviceAttribute.CONTACT: "closed"},
            [DeviceCapability.GARAGE_DOOR_CONTROL, DeviceCapability.CONTACT_SENSOR],
            HubitatGarageDoorControl,
            {"Contact"},
        ),
        # The alarm switch shows as the device name, and the generic sensor
        # for the alarm attribute keeps its name
        (
            "Garage Siren Alarm",
            {DeviceAttribute.ALARM: "off"},
            [DeviceCapability.ALARM],
            HubitatAlarm,
            {"Alarm"},
        ),
        (
            "Office Remote Button 1",
            {DeviceAttribute.NUM_BUTTONS: 2, DeviceAttribute.PUSHED: 1},
            [DeviceCapability.PUSHABLE_BUTTON],
            HubitatButtonEventEntity,
            {"Button 2"},
        ),
    ],
)
async def test_one_entity_per_device_shows_as_device_name(
    label: str,
    attributes: dict[str, Any],
    capabilities: list[str],
    unnamed_class: type[HubitatEntity],
    named: set[str],
) -> None:
    """Across all platforms, at most one entity of a device has no name."""
    device = _create_device(label, attributes, capabilities)

    entities = await _set_up_platforms([device])

    unnamed = _unnamed_entities(entities, device.id)
    assert len(unnamed) == 1
    assert isinstance(unnamed[0], unnamed_class)
    names = {e.name for e in entities if e.device_id == device.id}
    assert named <= names


def test_hub_entity_names() -> None:
    """Hub entities are named relative to the hub device."""
    hub = _create_hub()
    hub.configure_mock(modes=["Day", "Night"])
    hub_device = _create_device("Hub", {DeviceAttribute.MODE: "Day"}, device_id="hub")

    status = HubitatHubConnectionBinarySensor(hub=hub, device=hub_device)
    mode = HubitatModeSelect(hub=hub, device=hub_device)

    assert status.name == "Status"
    assert mode.name == "Mode"
