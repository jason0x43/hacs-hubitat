"""Provide automation triggers for certain types of Hubitat device."""

import logging
from itertools import chain
from json import loads
from typing import Any, Callable, cast

from homeassistant.components.device_automation import (
    DEVICE_TRIGGER_BASE_SCHEMA,
)
from homeassistant.components.device_automation.exceptions import (
    InvalidDeviceAutomationConfig,
)
from homeassistant.components.homeassistant.triggers import event
from homeassistant.const import (
    CONF_DEVICE_ID,
    CONF_DOMAIN,
    CONF_EVENT_DATA,
    CONF_PLATFORM,
    CONF_TYPE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.trigger import (
    TriggerActionType,
    TriggerInfo,
)
from homeassistant.helpers.typing import ConfigType

from .compat import vol
from .const import (
    ATTR_ATTRIBUTE,
    ATTR_DEVICE_ID,
    ATTR_HUB,
    ATTR_VALUE,
    DOMAIN,
    H_CONF_DOUBLE_TAPPED,
    H_CONF_HELD,
    H_CONF_HUBITAT_EVENT,
    H_CONF_PUSHED,
    H_CONF_SUBTYPE,
    H_CONF_UNLOCKED_WITH_CODE,
    TRIGGER_BUTTONS,
    TRIGGER_CAPABILITIES,
)
from .error import DeviceError
from .helpers import (
    get_device_entry_by_device_id,
    get_hub_for_device,
)
from .hub import Hub, get_domain_data
from .hubitatmaker import Device, DeviceAttribute, DeviceCapability

TRIGGER_TYPES = tuple([v.conf for v in TRIGGER_CAPABILITIES.values()])
TRIGGER_SUBTYPES = set(
    chain.from_iterable(
        [v.subconfs for v in TRIGGER_CAPABILITIES.values() if v.subconfs]
    )
)

TRIGGER_SCHEMA = DEVICE_TRIGGER_BASE_SCHEMA.extend(
    {
        vol.Required(CONF_TYPE): vol.In(TRIGGER_TYPES),
        vol.Required(H_CONF_SUBTYPE): str,
    }
)

_LOGGER = logging.getLogger(__name__)


async def async_validate_trigger_config(
    hass: HomeAssistant, config: dict[str, Any]
) -> dict[str, Any]:
    """Validate a trigger config."""
    # Voluptuous returns unknown types, so we assert the expected type
    validated_config = cast(dict[str, Any], TRIGGER_SCHEMA(config))
    device_id = cast(str, validated_config[CONF_DEVICE_ID])
    hubitat_id, hub = resolve_trigger_target(hass, device_id)

    # The hub connects in the background, so its devices may not be loaded
    # yet. Only check capabilities once they are.
    hubitat_device = hub.devices.get(hubitat_id) if hub.is_connected else None
    if hubitat_device:
        types = get_trigger_types(hubitat_device)
        trigger_type = cast(str, validated_config[CONF_TYPE])
        if trigger_type not in types:
            _LOGGER.warning("Device doesn't support '%s'", trigger_type)
            raise InvalidDeviceAutomationConfig

        trigger_subtype = cast(str | None, validated_config.get(H_CONF_SUBTYPE))
        if trigger_subtype:
            subtypes = get_trigger_subtypes(hubitat_device, trigger_type)
            if not subtypes or trigger_subtype not in subtypes:
                _LOGGER.warning("Device doesn't support '%s'", trigger_subtype)

    return validated_config


async def async_get_triggers(
    hass: HomeAssistant, device_id: str
) -> list[dict[str, Any]]:
    """list device triggers for Hubitat devices."""
    device = get_hubitat_device(hass, device_id)
    if device is None:
        return []

    triggers: list[dict[str, Any]] = []
    trigger_types = get_trigger_types(device.device)

    for trigger_type in trigger_types:
        trigger_subtypes = get_trigger_subtypes(device.device, trigger_type)

        if trigger_subtypes:
            for trigger_subtype in trigger_subtypes:
                triggers.append(
                    {
                        CONF_DEVICE_ID: device_id,
                        CONF_DOMAIN: DOMAIN,
                        CONF_PLATFORM: "device",
                        CONF_TYPE: trigger_type,
                        H_CONF_SUBTYPE: trigger_subtype,
                    }
                )
        else:
            triggers.append(
                {
                    CONF_DEVICE_ID: device_id,
                    CONF_DOMAIN: DOMAIN,
                    CONF_PLATFORM: "device",
                    CONF_TYPE: trigger_type,
                }
            )

    _LOGGER.debug("Returning triggers: %s", triggers)
    return triggers


async def async_attach_trigger(
    hass: HomeAssistant,
    config: ConfigType,
    action: TriggerActionType,
    automation_info: TriggerInfo,
) -> Callable[[], None]:
    """Attach a trigger."""

    device_id = cast(str, config[CONF_DEVICE_ID])

    # Resolve IDs from the device registry rather than requiring the hub's
    # devices to be loaded. The hub connects in the background, so automations
    # may attach before its devices have loaded.
    hubitat_id, hub = resolve_trigger_target(hass, device_id)

    # Once the hub has loaded its devices, reject devices it no longer exports
    # so a stale trigger fails visibly instead of never firing.
    if hub.is_connected and hubitat_id not in hub.devices:
        _LOGGER.warning(
            "Hubitat device %s (%s) is not exported by hub %s",
            hubitat_id,
            device_id,
            hub.id,
        )
        raise InvalidDeviceAutomationConfig

    # Event data should match up to the data a hubitat_event event would
    # contain
    event_data: dict[str, Any] = {
        ATTR_DEVICE_ID: hubitat_id,
        ATTR_HUB: hub.id,
        ATTR_ATTRIBUTE: config[CONF_TYPE],
    }
    if H_CONF_SUBTYPE in config:
        event_data[ATTR_VALUE] = config[H_CONF_SUBTYPE]

    # Voluptuous schema returns unknown type, so we cast
    trigger = cast(
        dict[str, Any],
        event.TRIGGER_SCHEMA(
            {
                CONF_PLATFORM: "event",
                event.CONF_EVENT_TYPE: H_CONF_HUBITAT_EVENT,
                CONF_EVENT_DATA: event_data,
            }
        ),
    )

    _LOGGER.debug("Attaching trigger %s", trigger)

    return await event.async_attach_trigger(
        hass, trigger, action, automation_info, platform_type="device"
    )


class DeviceWrapper:
    _device: Device
    _hub: Hub

    def __init__(self, device: Device, hub: Hub):
        self._device = device
        self._hub = hub

    @property
    def device(self) -> Device:
        return self._device

    @property
    def hub(self) -> Hub:
        return self._hub


def resolve_trigger_target(hass: HomeAssistant, device_id: str) -> tuple[str, Hub]:
    """Return the Hubitat device ID and hub for a Home Assistant device ID.

    Both values come from the same device registry identifier, so they always
    belong together, and neither requires the hub to have loaded its devices.
    Raises InvalidDeviceAutomationConfig if the device can't be resolved.
    """
    try:
        device = get_device_entry_by_device_id(hass, device_id)
    except DeviceError as e:
        _LOGGER.warning("Could not find device for ID %s: %s", device_id, e)
        raise InvalidDeviceAutomationConfig from e

    hubs = {hub.id: hub for hub in get_domain_data(hass).values()}

    for id_set in device.identifiers:
        if id_set[0] != DOMAIN:
            continue

        parts = cast(tuple[str, ...], id_set)
        if len(parts) == 3:
            # Devices created by v0.7.2b1 use (domain, hub_id, device_id)
            hub_id, hubitat_id = parts[1], parts[2]
        else:
            hub_id, sep, hubitat_id = parts[1].partition(":")
            if not sep:
                # Legacy identifiers hold only the bare Hubitat device ID
                hub = get_hub_for_device(hass, device)
                if hub:
                    return parts[1], hub
                continue

        hub = hubs.get(hub_id)
        if hub:
            return hubitat_id, hub

    _LOGGER.warning("No Hubitat hub is associated with %s", device_id)
    raise InvalidDeviceAutomationConfig


def get_hubitat_device(hass: HomeAssistant, device_id: str) -> DeviceWrapper | None:
    """Return a Hubitat device for a given Home Assistant device ID."""
    try:
        hubitat_id, hub = resolve_trigger_target(hass, device_id)
    except InvalidDeviceAutomationConfig:
        return None

    device = hub.devices.get(hubitat_id)
    if device is None:
        # Before the hub connects, its devices simply haven't loaded yet
        if hub.is_connected:
            _LOGGER.warning(f"Invalid Hubitat ID for device {device_id}")
        return None

    return DeviceWrapper(device, hub)


def get_trigger_types(device: Device) -> list[str]:
    """Return the list of trigger types for a device."""
    types: list[str] = []

    if DeviceCapability.DOUBLE_TAPABLE_BUTTON in device.capabilities:
        types.append(H_CONF_DOUBLE_TAPPED)

    if DeviceCapability.HOLDABLE_BUTTON in device.capabilities:
        types.append(H_CONF_HELD)

    if DeviceCapability.PUSHABLE_BUTTON in device.capabilities:
        types.append(H_CONF_PUSHED)

    if DeviceCapability.LOCK in device.capabilities:
        types.append(H_CONF_UNLOCKED_WITH_CODE)

    return types


def get_trigger_subtypes(device: Device, trigger_type: str) -> list[str]:
    """Return the list of trigger subtypes for a device and a trigger type."""
    subtypes: list[str] = []

    if trigger_type in (
        H_CONF_DOUBLE_TAPPED,
        H_CONF_HELD,
        H_CONF_PUSHED,
    ):
        num_buttons = 1
        if DeviceAttribute.NUM_BUTTONS in device.attributes:
            num_buttons = device.attributes[DeviceAttribute.NUM_BUTTONS].int_value
        subtypes.extend(TRIGGER_BUTTONS[0:num_buttons])
    elif trigger_type == H_CONF_UNLOCKED_WITH_CODE:
        subtypes.extend(get_lock_codes(device))

    return subtypes


def get_valid_subtypes(trigger_type: str) -> tuple[str, ...] | None:
    """Return the list of valid trigger subtypes for a given type."""
    for trigger_info in TRIGGER_CAPABILITIES.values():
        if trigger_info.conf == trigger_type:
            return trigger_info.subconfs
    return None


def get_lock_codes(device: Device) -> list[str]:
    """Return the lock codes for a lock."""
    try:
        codes_str = cast(str, device.attributes[DeviceAttribute.LOCK_CODES].value)
        codes: dict[str, Any] = cast(dict[str, Any], loads(codes_str))
        return [cast(str, codes[id]["name"]) for id in codes]
    except Exception as e:
        _LOGGER.warning("Error getting lock codes for %s: %s", device, e)
        return []
