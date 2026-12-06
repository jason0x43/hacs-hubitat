"""Classes for managing Hubitat devices."""

from abc import ABC
from datetime import datetime
from functools import cached_property
from logging import getLogger
from typing import Any, TypedDict, Unpack

from typing_extensions import override

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry
from homeassistant.helpers.typing import UndefinedType

from .const import DOMAIN
from .hub import Hub
from .hubitatmaker import Device, DeviceAttribute, Event
from .types import Removable, UpdateableEntity
from .util import get_device_identifiers, get_hub_device_id

_LOGGER = getLogger(__name__)

# Newer Home Assistant versions link devices by registry ID (via_device_id) and
# deprecate linking by identifier (via_device).
HAS_DEVICE_ID_LOOKUP = hasattr(device_registry, "async_get_device_id_by_identifier")


class HubitatBase(Removable):
    """Base class for Hubitat entities and event emitters."""

    def __init__(self, hub: Hub, device: Device) -> None:
        """Initialize a device."""
        self._hub: Hub = hub
        self._device: Device = device

    @property
    def device_id(self) -> str:
        """Return the hub-local id for this device."""
        return self._device.id

    @property
    def device_name(self) -> str:
        """Return the hub-local name for this device."""
        return self._device.name

    @property
    def type(self) -> str:
        """Return the type name of this device."""
        return self._device.type

    @property
    def room(self) -> str | None:
        """Return the room name of this device."""
        return self._device.room

    @override
    async def async_will_remove_from_hass(self):
        """Run when entity will be removed from hass."""
        self._hub.remove_device_listeners(self.device_id)

    @callback
    def get_attr(self, attr: DeviceAttribute) -> float | int | str | datetime | None:
        """Get the current value of an attribute."""
        if attr in self._device.attributes:
            return self._device.attributes[attr].value
        return None

    @callback
    def get_attr_unit(self, attr: DeviceAttribute) -> str | None:
        """Get the unit of an attribute."""
        if attr in self._device.attributes:
            return self._device.attributes[attr].unit
        return None

    @callback
    def get_float_attr(self, attr: DeviceAttribute) -> float | None:
        """Get the current value of an attribute as a float."""
        if attr in self._device.attributes:
            return self._device.attributes[attr].float_value

    @callback
    def get_int_attr(self, attr: DeviceAttribute) -> int | None:
        """Get the current value of an attribute as an int."""
        if attr in self._device.attributes:
            return self._device.attributes[attr].int_value

    @callback
    def get_list_attr(self, attr: DeviceAttribute) -> list[Any] | None:
        """Get the current value of an attribute as a list."""
        if attr in self._device.attributes:
            return self._device.attributes[attr].list_value

    @callback
    def get_dict_attr(self, attr: DeviceAttribute) -> dict[str, Any] | None:
        """Get the current value of an attribute as a dict."""
        if attr in self._device.attributes:
            return self._device.attributes[attr].dict_value

    @callback
    def get_str_attr(self, attr: DeviceAttribute) -> str | None:
        """Get the current value of an attribute as a string."""
        if attr in self._device.attributes:
            return self._device.attributes[attr].str_value


class HubitatEntityArgs(TypedDict):
    hub: Hub
    device: Device


class HubitatEntity(HubitatBase, UpdateableEntity, ABC):
    """An entity related to a Hubitat device."""

    hass: HomeAssistant
    _listens_for_device_events: bool = False

    def __init__(
        self,
        device_class: str | None = None,
        temp: bool = False,
        listen_for_device_events: bool = True,
        **kwargs: Unpack[HubitatEntityArgs],
    ):
        """
        Initialize an entity.

        Parameters
        ----------
        device_class : str | None
            The device class for this entity; default is None.
        temp : bool
            If true, this is a temporary entity; default is False
        listen_for_device_events : bool
            If true, register a Hubitat device event listener.
        """
        HubitatBase.__init__(self, **kwargs)
        UpdateableEntity.__init__(self)

        self._attr_name: str | None = self._device.label
        self._attr_unique_id: str | None = get_hub_device_id(self._hub, self._device)
        self._attr_should_poll: bool = False
        self._attr_device_info: device_registry.DeviceInfo | None = get_device_info(
            self._hub, self._device
        )
        self._listens_for_device_events = listen_for_device_events and not temp
        if self._listens_for_device_events:
            self._hub.add_device_listener(self._device.id, self.handle_event)
            _LOGGER.debug(
                "Added device listener for %s (%s)",
                self._device.id,
                self.__class__,
            )

    def __del__(self):
        if not getattr(self, "_listens_for_device_events", False):
            return

        hub = getattr(self, "_hub", None)
        device = getattr(self, "_device", None)
        if hub is None or device is None:
            return

        hub.remove_device_listener(device.id, self.handle_event)
        _LOGGER.debug(
            "Removed device listener for %s (%s)",
            device.id,
            self.__class__,
        )

    @property
    @override
    def device_attrs(self) -> tuple[DeviceAttribute, ...] | None:
        return None

    def async_schedule_update_ha_state(self): ...

    @cached_property
    def unique_id(self) -> str | None: ...

    @cached_property
    def name(self) -> str | UndefinedType | None: ...

    @property
    def enabled(self) -> bool:  # type: ignore[empty-body]
        ...

    async def async_added_to_hass(self) -> None:
        _LOGGER.debug("Added %s with hass=%s", self, self.hass)

    async def async_update(self) -> None:
        """Fetch new data for this device."""
        await self._hub.refresh_device(self.device_id)
        self.load_state()

        # The refresh updated the device that this entity shares with the
        # device's other entities, so reload those too. Home Assistant writes
        # this entity's state itself when the update finishes.
        for entity in self._hub.entities:
            if (
                entity is not self
                and isinstance(entity, HubitatEntity)
                and entity.device_id == self.device_id
            ):
                entity.reload_state()

    async def send_command(self, command: str, *args: float | str | None) -> None:
        """Send a command to this device."""
        arg = ",".join([str(a) for a in args]) if args else None
        await self._hub.send_command(self.device_id, command, arg)
        _LOGGER.debug("sent %s to %s", command, self.device_id)

    def handle_event(self, event: Event) -> None:
        """
        Handle a device event.

        If this entity is enabled, reload the entity state from the underlying
        device and tell HA that the state has updated.
        """
        _LOGGER.debug(f"handling event for {self} ({self.name}, {self.__class__})")
        self.reload_state()

    def reload_state(self) -> None:
        """
        Reload the entity state from the underlying device.

        If this entity is enabled and in Home Assistant, reload its state and
        tell HA that the state has updated.
        """
        # Entities that Home Assistant didn't add, such as disabled ones, have
        # no hass to write state to.
        if self.enabled and getattr(self, "hass", None) is not None:
            self.load_state()
            self.async_schedule_update_ha_state()


class HubitatEventEmitter(HubitatBase):
    """An event emitter related to a Hubitat device."""

    def update_device_registry(self) -> None:
        """Register a device for the event emitter."""
        # Create a device for the emitter since Home Assistant doesn't
        # automatically do that as it does for entities.
        entry = self._hub.config_entry
        dreg = device_registry.async_get(self._hub.hass)
        _ = dreg.async_get_or_create(
            config_entry_id=entry.entry_id,
            **get_device_info_fields(self._hub, self._device),
        )
        _LOGGER.debug("Created device for %s", self)

    @override
    def __repr__(self) -> str:
        """Return the representation."""
        return f"<HubitatEventEmitter {self.device_name}>"


def get_device_info(hub: Hub, device: Device) -> device_registry.DeviceInfo:
    """Return the device info."""
    # DeviceInfo is a TypedDict before Home Assistant 2026.11 and a dataclass
    # after, so it is built from keyword arguments, which both accept.
    return device_registry.DeviceInfo(**get_device_info_fields(hub, device))


def get_device_info_fields(hub: Hub, device: Device) -> dict[str, Any]:
    """
    Return the device info fields as a plain dict.

    These can be passed as keyword arguments to the device registry. A
    DeviceInfo shouldn't be unpacked for that, because unpacking a dataclass
    DeviceInfo is deprecated.
    """
    fields: dict[str, Any] = {"identifiers": get_device_identifiers(hub.id, device.id)}

    # if this entity's device isn't the hub, link it to the hub
    if device.id != hub.id:
        fields["name"] = device.label
        fields["suggested_area"] = device.room
        if HAS_DEVICE_ID_LOOKUP:
            try:
                fields["via_device_id"] = (
                    device_registry.async_get_device_id_by_identifier(
                        hub.hass,
                        (DOMAIN, hub.id),
                        config_entry_id=hub.config_entry.entry_id,
                    )
                )
            # The hub isn't registered (or the registry isn't available), so
            # there's nothing to link to. via_device is deprecated in versions
            # with this lookup, so it isn't used as a fallback. Separate except
            # clauses keep this parseable on Python 3.13.
            except TypeError:
                pass
            except ValueError:
                pass
        else:
            fields["via_device"] = (DOMAIN, hub.id)
        fields["model"] = device.type
        fields["manufacturer"] = "Hubitat"

    return fields
