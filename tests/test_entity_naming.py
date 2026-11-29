"""Tests for entity names, which are relative to the device (has_entity_name)."""

from typing import Any, cast
from unittest.mock import Mock

import pytest

from custom_components.hubitat.binary_sensor import (
    HubitatContactSensor,
    HubitatMotionSensor,
)
from custom_components.hubitat.const import (
    H_CONF_DEVICE_TYPE_OVERRIDES,
    H_CONF_LEGACY_LIGHT_NAME_HEURISTIC,
)
from custom_components.hubitat.device import device_has_primary_entity
from custom_components.hubitat.hubitatmaker.const import (
    DeviceAttribute,
    DeviceCapability,
)
from custom_components.hubitat.hubitatmaker.types import Device
from custom_components.hubitat.light import HubitatLight
from custom_components.hubitat.sensor import (
    HubitatBatterySensor,
    HubitatTemperatureSensor,
    _create_generic_sensor,
)
from custom_components.hubitat.switch import HubitatSwitch
from custom_components.hubitat.util import label_suffix_length


def _create_hub(
    *, options: dict[str, Any] | None = None, data: dict[str, Any] | None = None
) -> Mock:
    hub = Mock()
    hub.configure_mock(id="hub", token="test-token")
    hub.config_entry.options = options or {}
    hub.config_entry.data = data or {}
    return hub


def _create_device(
    label: str,
    attributes: dict[str, Any],
    capabilities: list[str] | None = None,
) -> Device:
    return Device(
        {
            "id": "42",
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
    water_temperature = _create_generic_sensor(
        hub, device, cast(DeviceAttribute, "waterTemperature")
    )

    assert temperature.name == "Temperature"
    assert water_temperature.name is None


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
