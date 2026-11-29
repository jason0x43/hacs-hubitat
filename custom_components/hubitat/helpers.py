from typing import cast

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry
from homeassistant.helpers.device_registry import DeviceEntry

from .error import DeviceError
from .hub import Hub, get_domain_data

# Home Assistant 2026.11 added child devices, which device lookups must exclude.
HAS_CHILD_DEVICES = hasattr(device_registry, "ChildDeviceEntry")


def get_device_entry_by_device_id(hass: HomeAssistant, device_id: str) -> DeviceEntry:
    """Get the device entry for a given device ID."""
    dreg = device_registry.async_get(hass)
    if HAS_CHILD_DEVICES:
        device = dreg.async_get(device_id, include_child_devices=False)
    else:
        device = dreg.async_get(device_id)
    if device is None:
        raise DeviceError(f"Device {device_id} is not a valid device.")
    return cast(DeviceEntry, device)


def get_hub_for_device(hass: HomeAssistant, device: DeviceEntry) -> Hub | None:
    """Get the Hubitat hub associated with a device."""
    for entry_id in device.config_entries:
        hub = get_hub(hass, entry_id)
        if hub:
            return hub
    return None


def get_hub(hass: HomeAssistant, config_entry_id: str) -> Hub | None:
    """Get the Hub device associated with a given config entry."""
    return get_domain_data(hass).get(config_entry_id)
