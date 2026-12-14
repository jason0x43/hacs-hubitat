from logging import getLogger
from typing import TYPE_CHECKING, Any, Unpack, override

from homeassistant.components.lock import ATTR_CHANGED_BY, LockEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import HassStateAttribute
from .device import HubitatEntity, HubitatEntityArgs
from .entities import create_and_add_entities
from .hubitatmaker import (
    Device,
    DeviceAttribute,
    DeviceCapability,
    DeviceCommand,
    DeviceState,
    Event,
)
from .lock_operation import LockOperationTracker

_LOGGER = getLogger(__name__)

_device_attrs = (
    DeviceAttribute.CODE_LENGTH,
    DeviceAttribute.LAST_CODE_NAME,
    DeviceAttribute.LOCK,
    DeviceAttribute.LOCK_CODES,
    DeviceAttribute.MAX_CODES,
)


class HubitatLock(RestoreEntity, LockEntity, HubitatEntity):
    """Representation of a Hubitat lock."""

    def __init__(self, **kwargs: Unpack[HubitatEntityArgs]):
        """Initialize a Hubitat lock."""
        HubitatEntity.__init__(self, **kwargs)
        LockEntity.__init__(self)
        self._attr_unique_id: str | None = f"{super().unique_id}::lock"
        self._operations: LockOperationTracker = LockOperationTracker()
        self.load_state()

    @override
    async def async_added_to_hass(self) -> None:
        """Restore changed_by, which Hubitat doesn't keep."""
        await super().async_added_to_hass()
        if self._attr_changed_by is not None:
            return
        last_state = await self.async_get_last_state()
        if last_state is None:
            return
        changed_by = last_state.attributes.get(ATTR_CHANGED_BY)
        if isinstance(changed_by, str):
            self._attr_changed_by = changed_by

    @override
    def handle_event(self, event: Event) -> None:
        """Record how the lock was operated, then update its state."""
        if operation := self._operations.handle_event(event):
            self._attr_changed_by = operation.changed_by
        super().handle_event(event)

    @override
    def load_state(self):
        self._attr_code_format: str | None = self._get_code_format()
        self._attr_is_locked: bool | None = self._get_is_locked()
        self._attr_extra_state_attributes: dict[str, Any] = {
            HassStateAttribute.CODES: self.codes,
            HassStateAttribute.CODE_LENGTH: self.code_length,
            HassStateAttribute.LAST_CODE_NAME: self.last_code_name,
            HassStateAttribute.MAX_CODES: self.max_codes,
        }

    def _get_code_format(self) -> str | None:
        """Regex for code format or None if no code is required."""
        code_length = self.get_attr(DeviceAttribute.CODE_LENGTH)
        if code_length is not None:
            return f"^(\\d{{{code_length}}}|)$"
        return None

    def _get_is_locked(self) -> bool | None:
        """Return True if locked, False if unlocked, or None if the state is unknown.

        Hubitat reports "unknown" when a lock can't confirm its state, such as when
        it jams while locking. Treating that as unlocked would hide the problem, so
        it maps to None, which Home Assistant shows as unknown.
        """
        state = self.get_attr(DeviceAttribute.LOCK)
        if state == DeviceState.LOCKED:
            return True
        if state in (DeviceState.UNLOCKED, DeviceState.UNLOCKED_WITH_TIMEOUT):
            return False
        return None

    @property
    def code_length(self) -> int | None:
        return self.get_int_attr(DeviceAttribute.CODE_LENGTH)

    @property
    def codes(self) -> str | dict[str, dict[str, str]] | None:
        try:
            codes = self.get_dict_attr(DeviceAttribute.LOCK_CODES)
            if codes:
                for id in codes:
                    del codes[id]["code"]
            return codes
        except Exception:
            return self.get_str_attr(DeviceAttribute.LOCK_CODES)

    @property
    def last_code_name(self) -> str | None:
        return self.get_str_attr(DeviceAttribute.LAST_CODE_NAME)

    @property
    def max_codes(self) -> int | None:
        return self.get_int_attr(DeviceAttribute.MAX_CODES)

    @property
    @override
    def device_attrs(self) -> tuple[DeviceAttribute, ...] | None:
        """Return this entity's associated attributes"""
        return _device_attrs

    @override
    async def async_lock(self, **kwargs: Any) -> None:
        """Lock the lock."""
        await self.send_command(DeviceCommand.LOCK)

    @override
    async def async_unlock(self, **kwargs: Any) -> None:
        """Unlock the lock."""
        await self.send_command(DeviceCommand.UNLOCK)

    async def clear_code(self, position: int) -> None:
        await self.send_command(DeviceCommand.DELETE_CODE, position)

    async def set_code(self, position: int, code: str, name: str | None) -> None:
        arg = f"{position},{code}"
        if name is not None:
            arg = f"{arg},{name}"
        await self.send_command(DeviceCommand.SET_CODE, arg)

    async def set_code_length(self, length: int) -> None:
        await self.send_command(DeviceCommand.SET_CODE_LENGTH, length)


def is_lock(device: Device, _overrides: dict[str, str] | None = None) -> bool:
    """Return True if device looks like a lock."""
    return DeviceCapability.LOCK in device.capabilities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Initialize lock devices."""
    _ = create_and_add_entities(
        hass, entry, async_add_entities, "lock", HubitatLock, is_lock
    )


if TYPE_CHECKING:
    from .hub import DEVICE_TYPECHECK, HUB_TYPECHECK

    test_alarm = HubitatLock(
        hub=HUB_TYPECHECK,
        device=DEVICE_TYPECHECK,
    )
