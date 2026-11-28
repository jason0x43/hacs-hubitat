from typing import cast
from unittest.mock import AsyncMock, Mock, patch

import pytest

from custom_components.hubitat.const import (
    H_CONF_DOUBLE_TAPPED,
    H_CONF_HELD,
    H_CONF_PUSHED,
    H_CONF_SUBTYPE,
    H_CONF_UNLOCKED_WITH_CODE,
)
from custom_components.hubitat.device_trigger import (
    DeviceWrapper,
    async_attach_trigger,
    async_get_triggers,
    async_validate_trigger_config,
    get_hubitat_device,
    get_lock_codes,
    get_trigger_subtypes,
    get_trigger_types,
    get_valid_subtypes,
    resolve_trigger_target,
)
from custom_components.hubitat.error import DeviceError
from custom_components.hubitat.hubitatmaker import DeviceAttribute, DeviceCapability
from custom_components.hubitat.hubitatmaker.types import Attribute
from homeassistant.components.device_automation.exceptions import (
    InvalidDeviceAutomationConfig,
)
from homeassistant.const import CONF_DEVICE_ID, CONF_TYPE
from homeassistant.helpers.trigger import TriggerActionType, TriggerInfo


def attr(name: DeviceAttribute, value: str) -> Attribute:
    return Attribute(
        {"name": name, "currentValue": value, "dataType": "STRING", "unit": None}
    )


def test_trigger_types_and_subtypes() -> None:
    device = Mock(
        capabilities={
            DeviceCapability.DOUBLE_TAPABLE_BUTTON,
            DeviceCapability.HOLDABLE_BUTTON,
            DeviceCapability.PUSHABLE_BUTTON,
            DeviceCapability.LOCK,
        },
        attributes={
            DeviceAttribute.NUM_BUTTONS: attr(DeviceAttribute.NUM_BUTTONS, "2"),
            DeviceAttribute.LOCK_CODES: attr(
                DeviceAttribute.LOCK_CODES,
                '{"1":{"name":"Alice"},"2":{"name":"Bob"}}',
            ),
        },
    )

    assert get_trigger_types(device) == [
        H_CONF_DOUBLE_TAPPED,
        H_CONF_HELD,
        H_CONF_PUSHED,
        H_CONF_UNLOCKED_WITH_CODE,
    ]
    assert get_trigger_subtypes(device, H_CONF_PUSHED) == ["1", "2"]
    assert get_trigger_subtypes(device, H_CONF_UNLOCKED_WITH_CODE) == ["Alice", "Bob"]
    assert get_trigger_subtypes(device, "unknown") == []
    assert get_valid_subtypes(H_CONF_PUSHED) is not None
    assert get_valid_subtypes("unknown") is None

    device.attributes[DeviceAttribute.LOCK_CODES] = attr(
        DeviceAttribute.LOCK_CODES, "invalid"
    )
    assert get_lock_codes(device) == []


@pytest.mark.asyncio
async def test_get_triggers() -> None:
    device = Mock(
        id="42",
        capabilities={DeviceCapability.PUSHABLE_BUTTON},
        attributes={
            DeviceAttribute.NUM_BUTTONS: attr(DeviceAttribute.NUM_BUTTONS, "2")
        },
    )
    hub = Mock(id="hub", devices={"42": device})
    wrapper = DeviceWrapper(device, hub)

    with patch(
        "custom_components.hubitat.device_trigger.get_hubitat_device",
        return_value=wrapper,
    ):
        triggers = await async_get_triggers(Mock(), "ha-device")
        assert [trigger[H_CONF_SUBTYPE] for trigger in triggers] == [
            "1",
            "2",
        ]

    with patch(
        "custom_components.hubitat.device_trigger.get_hubitat_device",
        return_value=None,
    ):
        assert await async_get_triggers(Mock(), "missing") == []


def _hub(connected: bool, devices: dict[str, Mock] | None = None) -> Mock:
    return Mock(id="hub", is_connected=connected, devices=devices or {})


def _patch_registry(
    hubs: dict[str, Mock],
    identifiers: set[tuple[str, ...]] | None = None,
    entry_hub: Mock | None = None,
):
    entry = Mock(identifiers=identifiers or {("hubitat", "hub:42")})
    return (
        patch(
            "custom_components.hubitat.device_trigger.get_device_entry_by_device_id",
            return_value=entry,
        ),
        patch(
            "custom_components.hubitat.device_trigger.get_domain_data",
            return_value=hubs,
        ),
        patch(
            "custom_components.hubitat.device_trigger.get_hub_for_device",
            return_value=entry_hub,
        ),
    )


async def _attach(config: dict[str, str]) -> AsyncMock:
    attach = AsyncMock(return_value=Mock())
    with (
        patch(
            "custom_components.hubitat.device_trigger.event.async_attach_trigger",
            attach,
        ),
        patch(
            "custom_components.hubitat.device_trigger.event.TRIGGER_SCHEMA",
            side_effect=lambda config: config,
        ),
    ):
        await async_attach_trigger(
            Mock(),
            config,
            cast(TriggerActionType, Mock()),
            cast(TriggerInfo, Mock()),
        )
    return attach


PUSHED_1 = {CONF_DEVICE_ID: "ha-device", CONF_TYPE: H_CONF_PUSHED, H_CONF_SUBTYPE: "1"}
PUSHED_1_EVENT = {
    "device_id": "42",
    "hub": "hub",
    "attribute": H_CONF_PUSHED,
    "value": "1",
}


@pytest.mark.asyncio
async def test_attach_trigger_before_hub_devices_load() -> None:
    # The hub connects in the background, so its devices may not be loaded
    # yet when automations attach their triggers at startup
    p1, p2, p3 = _patch_registry({"entry": _hub(connected=False)})
    with p1, p2, p3:
        attach = await _attach(PUSHED_1)
    assert attach.call_args.args[1]["event_data"] == PUSHED_1_EVENT


@pytest.mark.asyncio
async def test_attach_trigger_with_loaded_device() -> None:
    p1, p2, p3 = _patch_registry({"entry": _hub(True, {"42": Mock()})})
    with p1, p2, p3:
        attach = await _attach(PUSHED_1)
    assert attach.call_args.args[1]["event_data"] == PUSHED_1_EVENT


@pytest.mark.asyncio
async def test_attach_trigger_rejects_device_missing_from_connected_hub() -> None:
    p1, p2, p3 = _patch_registry({"entry": _hub(connected=True)})
    with p1, p2, p3, pytest.raises(InvalidDeviceAutomationConfig):
        await _attach(PUSHED_1)


@pytest.mark.asyncio
async def test_attach_trigger_without_matching_hub() -> None:
    other = Mock(id="other", is_connected=False, devices={})
    p1, p2, p3 = _patch_registry({"entry": other}, entry_hub=other)
    with p1, p2, p3, pytest.raises(InvalidDeviceAutomationConfig):
        await _attach(PUSHED_1)


@pytest.mark.asyncio
async def test_attach_trigger_without_registry_device() -> None:
    with (
        patch(
            "custom_components.hubitat.device_trigger.get_device_entry_by_device_id",
            side_effect=DeviceError("missing"),
        ),
        pytest.raises(InvalidDeviceAutomationConfig),
    ):
        await _attach({CONF_DEVICE_ID: "missing", CONF_TYPE: H_CONF_PUSHED})


def test_resolve_trigger_target_identifier_formats() -> None:
    hub = _hub(connected=False)

    # The hub is taken from the identifier's prefix, not the config entries
    p1, p2, p3 = _patch_registry({"entry": hub}, entry_hub=Mock(id="other"))
    with p1, p2, p3:
        assert resolve_trigger_target(Mock(), "ha-device") == ("42", hub)

    # Legacy 3-part identifiers
    p1, p2, p3 = _patch_registry({"entry": hub}, {("hubitat", "hub", "42")})
    with p1, p2, p3:
        assert resolve_trigger_target(Mock(), "ha-device") == ("42", hub)

    # Legacy bare identifiers fall back to the device's config entries
    p1, p2, p3 = _patch_registry({}, {("hubitat", "42")}, entry_hub=hub)
    with p1, p2, p3:
        assert resolve_trigger_target(Mock(), "ha-device") == ("42", hub)

    # Non-Hubitat identifiers are ignored
    p1, p2, p3 = _patch_registry({"entry": hub}, {("other", "hub:42")})
    with p1, p2, p3, pytest.raises(InvalidDeviceAutomationConfig):
        _ = resolve_trigger_target(Mock(), "ha-device")


@pytest.mark.asyncio
async def test_validate_trigger_config() -> None:
    device = Mock(
        capabilities={DeviceCapability.PUSHABLE_BUTTON},
        attributes={
            DeviceAttribute.NUM_BUTTONS: attr(DeviceAttribute.NUM_BUTTONS, "2")
        },
    )
    config = {"platform": "device", "domain": "hubitat", **PUSHED_1}
    held = {**config, CONF_TYPE: H_CONF_HELD}

    # Before the hub connects, capabilities can't be checked yet
    p1, p2, p3 = _patch_registry({"entry": _hub(connected=False)})
    with p1, p2, p3:
        assert (await async_validate_trigger_config(Mock(), held))[CONF_TYPE] == (
            H_CONF_HELD
        )

    p1, p2, p3 = _patch_registry({"entry": _hub(True, {"42": device})})
    with p1, p2, p3:
        assert await async_validate_trigger_config(Mock(), config)
        with pytest.raises(InvalidDeviceAutomationConfig):
            _ = await async_validate_trigger_config(Mock(), held)

    # A device deleted from the registry is an invalid config, not a crash
    with (
        patch(
            "custom_components.hubitat.device_trigger.get_device_entry_by_device_id",
            side_effect=DeviceError("missing"),
        ),
        pytest.raises(InvalidDeviceAutomationConfig),
    ):
        _ = await async_validate_trigger_config(Mock(), config)


def test_get_hubitat_device() -> None:
    device = Mock()
    connected = _hub(True, {"42": device})
    p1, p2, p3 = _patch_registry({"entry": connected})
    with p1, p2, p3:
        wrapper = get_hubitat_device(Mock(), "ha-device")
        assert wrapper is not None
        assert wrapper.device is device
        assert wrapper.hub is connected

    # Not loaded yet: no device, and no warning
    p1, p2, p3 = _patch_registry({"entry": _hub(connected=False)})
    with (
        p1,
        p2,
        p3,
        patch("custom_components.hubitat.device_trigger._LOGGER") as logger,
    ):
        assert get_hubitat_device(Mock(), "ha-device") is None
        logger.warning.assert_not_called()

    # Loaded, but the hub doesn't export the device
    p1, p2, p3 = _patch_registry({"entry": _hub(connected=True)})
    with (
        p1,
        p2,
        p3,
        patch("custom_components.hubitat.device_trigger._LOGGER") as logger,
    ):
        assert get_hubitat_device(Mock(), "ha-device") is None
        logger.warning.assert_called_once()

    p1, p2, p3 = _patch_registry({})
    with p1, p2, p3:
        assert get_hubitat_device(Mock(), "ha-device") is None
