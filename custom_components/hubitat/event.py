"""Hubitat event entities."""

from logging import getLogger
from typing import Unpack, override

from homeassistant.components.event import (
    EventDeviceClass,
    EventEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import EventName
from .device import HubitatEntity, HubitatEntityArgs
from .hub import get_hub
from .hubitatmaker import DeviceAttribute, DeviceCapability, Event
from .lock_operation import LockOperationTracker

_LOGGER = getLogger(__name__)

ATTR_EVENTS = {
    DeviceAttribute.PUSHED: EventName.PUSHED,
    DeviceAttribute.HELD: EventName.HELD,
    DeviceAttribute.DOUBLE_TAPPED: EventName.DOUBLE_TAPPED,
    DeviceAttribute.RELEASED: EventName.RELEASED,
}


class HubitatButtonEventEntity(EventEntity, HubitatEntity):
    """Representation of an Hubitat button event"""

    _button_id: str

    def __init__(self, button_id: str, **kwargs: Unpack[HubitatEntityArgs]):
        """Initialize a hubitat button event entity"""
        HubitatEntity.__init__(self, **kwargs)
        EventEntity.__init__(self)
        self._attr_device_class = EventDeviceClass.BUTTON
        self._button_id = button_id
        self._attr_unique_id: str | None = (
            f"{super().unique_id}::button_event::{self._button_id}"
        )
        self._attr_name: str | None = self._entity_name(f"button {self._button_id}")
        self._attr_event_types: list[str] = self.get_event_types()

    @override
    def load_state(self):
        pass

    @override
    def handle_event(self, event: Event) -> None:
        if not self.enabled:
            return

        try:
            attribute = DeviceAttribute(event.attribute)
        except ValueError:
            _LOGGER.debug("Ignoring unknown button attribute: %s", event.attribute)
            return

        if attribute not in ATTR_EVENTS:
            return

        if event.value != self._button_id:
            return

        # Hubitat events can arrive before Home Assistant has added the entity
        if getattr(self, "hass", None) is None:
            return

        event_type = ATTR_EVENTS[attribute]
        self._trigger_event(event_type)
        self.async_write_ha_state()

    def get_event_types(self) -> list[str]:
        return [
            ATTR_EVENTS[attr] for attr in self._device.attributes if attr in ATTR_EVENTS
        ]


class HubitatLockEventEntity(EventEntity, HubitatEntity):
    """Events for each time a lock is locked or unlocked.

    Each event says how the lock was operated (keypad, manual, remote, or
    auto) and, when the driver reports it, the name and slot of the code used.
    Unlike the lock's state, this fires for every operation, even repeats.
    """

    def __init__(self, **kwargs: Unpack[HubitatEntityArgs]):
        """Initialize a lock operation event entity."""
        HubitatEntity.__init__(self, **kwargs)
        EventEntity.__init__(self)
        self._attr_unique_id: str | None = f"{super().unique_id}::lock_event"
        self._attr_name: str | None = self._entity_name(
            "lock operation", can_be_unnamed=False
        )
        self._attr_event_types: list[str] = ["locked", "unlocked"]
        self._operations: LockOperationTracker = LockOperationTracker()

    @override
    def load_state(self):
        pass

    @override
    def handle_event(self, event: Event) -> None:
        # Track events even while disabled, so a code name isn't paired with a
        # later operation.
        operation = self._operations.handle_event(event)
        if operation is None or not self.enabled or getattr(self, "hass", None) is None:
            return

        self._trigger_event(
            operation.type,
            {
                "method": operation.method.value,
                "code_name": operation.code_name,
                "code_slot": operation.code_slot,
                "hubitat_type": operation.hubitat_type,
                "description": operation.description,
            },
        )
        self.async_write_ha_state()


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Initialize hubitat button events entities."""
    hub = get_hub(hass, config_entry.entry_id)

    event_entities: list[HubitatButtonEventEntity | HubitatLockEventEntity] = []
    for id in hub.devices:
        device = hub.devices[id]
        if DeviceCapability.LOCK in device.capabilities:
            event_entities.append(HubitatLockEventEntity(hub=hub, device=device))

        if DeviceAttribute.NUM_BUTTONS not in device.attributes:
            continue

        num_buttons = device.attributes[DeviceAttribute.NUM_BUTTONS].int_value
        if num_buttons is None:
            continue

        for i in range(1, num_buttons + 1):
            event_entities.append(
                HubitatButtonEventEntity(button_id=str(i), hub=hub, device=device)
            )

    if len(event_entities) > 0:
        hub.add_entities(event_entities)
        async_add_entities(event_entities)
