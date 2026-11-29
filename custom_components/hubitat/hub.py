import asyncio
import os
import ssl
from collections.abc import Collection, Mapping
from logging import getLogger
from ssl import SSLContext
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Callable, TypeVar, cast, override

from aiohttp import web

from custom_components.hubitat.hubitatmaker.const import DeviceAttribute
from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_ACCESS_TOKEN,
    CONF_HOST,
    CONF_TEMPERATURE_UNIT,
    EVENT_CORE_CONFIG_UPDATE,
    UnitOfTemperature,
)
from homeassistant.core import (
    Event as HassEvent,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry, device_registry, entity_registry
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

try:
    from homeassistant.helpers.discovery_flow import (
        DiscoveryKey,
    )
except ImportError:

    class DiscoveryKey:  # type: ignore[no-redef]
        pass


from .const import (
    ATTR_ATTRIBUTE,
    ATTR_HA_DEVICE_ID,
    ATTR_HUB,
    DOMAIN,
    H_CONF_APP_ID,
    H_CONF_EVENT_URL,
    H_CONF_HUB_ID,
    H_CONF_HUBITAT_EVENT,
    H_CONF_SERVER_PORT,
    H_CONF_SERVER_SSL_CERT,
    H_CONF_SERVER_SSL_KEY,
    H_CONF_SERVER_URL,
    H_CONF_SYNC_AREAS,
    H_CONF_SYNC_DEVICES,
    H_CONF_USE_EVENT_SERVER,
    H_CONF_WEBHOOK_ID,
    PLATFORMS,
    TEMP_F,
    TRIGGER_CAPABILITIES,
    Platform,
)
from .event_delivery import (
    CloudNotConnected,
    async_get_event_url,
    async_listen_cloud_changes,
    is_cloud_host,
)
from .hubitatmaker import (
    Device,
    Event,
    Hub as HubitatHub,
    HubVariable,
)
from .types import Removable, UpdateableEntity
from .util import (
    HasId,
    get_device_identifiers,
    get_hub_device_id,
    get_hub_short_id,
    get_token_hash,
)

_LOGGER = getLogger(__name__)

Listener = Callable[[Event], None]
ConnectionListener = Callable[[bool], None]

HUB_DEVICE_NAME = "Hub"
HUB_NAME = "Hubitat Elevation"
ATTRIBUTE_UNIT_STORE_VERSION = 1
ATTRIBUTE_UNIT_SAVE_DELAY = 60
# Seconds to wait before retrying a failed event URL update
EVENT_URL_RETRY_DELAY = 60
# Core config keys that can change the event URL
_URL_CONFIG_KEYS = frozenset({"internal_url", "external_url"})

# Hubitat attributes that should be emitted as HA events
_TRIGGER_ATTRS = tuple([v.attr for v in TRIGGER_CAPABILITIES.values()])
# A mapping from Hubitat attribute names to the attribute names that should be
# used for HA events
_TRIGGER_ATTR_MAP = {v.attr: v.event for v in TRIGGER_CAPABILITIES.values()}

E = TypeVar("E", bound=UpdateableEntity)
M = TypeVar("M", bound=Removable)


class Hub(HasId):
    """Representation of a Hubitat hub."""

    hass: HomeAssistant
    config_entry: ConfigEntry
    token: str
    unsub_config_listener: Callable[[Any], None]
    device: Device

    _temperature_unit: str | None
    _hub_entity_id: str
    _hub_device_listeners: list[Listener]
    _device_listeners: dict[str, list[Listener]]
    _hub: HubitatHub
    _is_connected: bool
    _connection_listeners: list[ConnectionListener]
    _setup_platforms: set[Platform]
    _attribute_unit_store: Store[dict[str, dict[str, str]]]
    _cached_attribute_units: dict[str, dict[str, str]]

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        index: int,
        hub: HubitatHub,
        device: Device,
    ):
        """Initialize a Hubitat manager."""
        if CONF_HOST not in entry.data:
            raise ValueError("Missing host in config entry")
        if H_CONF_APP_ID not in entry.data:
            raise ValueError("Missing app ID in config entry")
        if CONF_ACCESS_TOKEN not in entry.data:
            raise ValueError("Missing access token in config entry")

        self.hass = hass
        self.config_entry = entry
        self.token = cast(str, self.config_entry.data.get(CONF_ACCESS_TOKEN))
        self.entities: list[UpdateableEntity] = []
        self.event_emitters: list[Removable] = []

        self._temperature_unit = entry.options.get(
            CONF_TEMPERATURE_UNIT, entry.data.get(CONF_TEMPERATURE_UNIT)
        )

        if index == 1:
            self._hub_entity_id = "hubitat.hub"
        else:
            self._hub_entity_id = f"hubitat.hub_{index}"

        self.unsub_config_listener = entry.add_update_listener(_update_entry)
        self._hub_device_listeners = []
        self._device_listeners = {}
        self._hub = hub
        self.device = device
        self._is_connected = False
        self._connection_listeners = []
        self._setup_platforms = set()
        self._attribute_unit_store = Store(
            hass,
            ATTRIBUTE_UNIT_STORE_VERSION,
            f"{DOMAIN}.attribute_units_{entry.entry_id}",
        )
        self._cached_attribute_units = {}

        self._connect_task: asyncio.Task[None] | None = None

        # Webhook event delivery state
        self._webhook_registered = False
        self._accept_webhook_events = False
        self._unsub_url_listeners: list[Callable[[], None]] = []
        self._cancel_event_url_retry: Callable[[], None] | None = None
        self._event_url_lock = asyncio.Lock()
        # The URL last sent to Maker API
        self._event_url: str | None = None
        # True if the hub fell back to the legacy event server
        self._using_fallback_server = False

    def set_connect_task(self, task: asyncio.Task[None]) -> None:
        """Store the background connect task so unload can cancel it."""
        self._connect_task = task

    def get_connect_task(self) -> asyncio.Task[None] | None:
        return self._connect_task

    @property
    def use_event_server(self) -> bool:
        """True if events are delivered through the standalone event server."""
        return uses_event_server(self.config_entry)

    @property
    def webhook_id(self) -> str | None:
        """The ID of the webhook Hubitat delivers events to."""
        return cast(str | None, self.config_entry.data.get(H_CONF_WEBHOOK_ID))

    def async_register_webhook(self) -> None:
        """Register the webhook that receives events from the hub."""
        webhook_id = self.webhook_id
        if self.use_event_server or webhook_id is None or self._webhook_registered:
            return

        # Requests through Home Assistant Cloud, or from a hub on another network
        # using a configured event URL, don't come from a local address.
        local_only = not is_cloud_host(self.host) and not self._event_base_url
        # Setup may have failed after registering the webhook on a previous
        # attempt, so make sure it isn't still registered.
        webhook.async_unregister(self.hass, webhook_id)
        webhook.async_register(
            self.hass,
            DOMAIN,
            f"Hubitat ({self.id})",
            webhook_id,
            self._async_handle_webhook,
            local_only=local_only,
            allowed_methods=["POST"],
        )
        self._webhook_registered = True
        _LOGGER.debug("Registered webhook for %s", self.config_entry.entry_id)

    @property
    def _event_base_url(self) -> str | None:
        """The user-configured base URL the hub should use to reach HA."""
        return get_event_base_url(self.config_entry)

    @property
    def uses_cloudhook(self) -> bool:
        """True if this hub may deliver events through a cloudhook."""
        return (
            not self.use_event_server
            and self.webhook_id is not None
            and is_cloud_host(self.host)
            and not self._event_base_url
        )

    def async_unregister_webhook(self) -> None:
        """Unregister the event webhook."""
        if self._webhook_registered and self.webhook_id is not None:
            webhook.async_unregister(self.hass, self.webhook_id)
        self._webhook_registered = False

    async def _async_handle_webhook(
        self, _hass: HomeAssistant, _webhook_id: str, request: web.Request
    ) -> web.Response | None:
        """Handle an event POSTed by the hub."""
        try:
            event = cast(Any, await request.json())
        except ValueError:
            _LOGGER.warning("Received invalid event data from hub")
            return web.Response(status=400)

        if not isinstance(event, dict):
            _LOGGER.warning("Received invalid event from hub: %s", event)
            return web.Response(status=400)

        # The hub may still be posting events from a previous session while
        # devices are loading; ignore them until the hub has started.
        if not self._accept_webhook_events:
            _LOGGER.debug("Ignoring event received before hub started: %s", event)
            return None

        self._hub.process_event(cast(dict[str, Any], event))
        return None

    async def _async_update_event_url(self, *, initial: bool = False) -> None:
        """Point Maker API at this hub's webhook.

        initial:
          True when the hub has just started. The URL is always sent to Maker API
          then, and a local hub with no usable URL falls back to the legacy
          event server. Otherwise the URL is only sent if it has changed, and a
          missing URL leaves the current one in place.
        """
        webhook_id = self.webhook_id
        if self.use_event_server or webhook_id is None:
            return

        async with self._event_url_lock:
            try:
                url = await async_get_event_url(
                    self.hass, webhook_id, self.host, self._event_base_url
                )
            except CloudNotConnected:
                # The cloud listener sets the URL once Home Assistant Cloud
                # connects. Until then, a cloudhook the hub already has keeps
                # working.
                if self._event_url is None:
                    _LOGGER.info(
                        "Waiting for Home Assistant Cloud to connect before "
                        "setting the Hubitat event URL"
                    )
                return
            except HomeAssistantError as e:
                if is_cloud_host(self.host):
                    _LOGGER.error(
                        "Unable to set up Hubitat event delivery (will retry in "
                        "%d seconds): %s",
                        EVENT_URL_RETRY_DELAY,
                        e,
                    )
                    self._schedule_event_url_retry()
                    return
                if not initial:
                    _LOGGER.warning("%s; keeping the current Hubitat event URL", e)
                    return
                # A local hub can still reach the standalone event server, which
                # is what entries used before webhook delivery.
                _LOGGER.warning(
                    "%s; falling back to the legacy event server. Set Home "
                    "Assistant's internal URL or the integration's Event URL "
                    "option to use the webhook instead.",
                    e,
                )
                await self._hub.start_event_server()
                self._using_fallback_server = True
                return

            if url == self._event_url and not initial:
                return

            await self._hub.set_event_url(url)
            self._event_url = url

            if self._using_fallback_server:
                _LOGGER.info("Switching from the legacy event server to the webhook")
                # Stopping the server blocks while it shuts down
                await self.hass.async_add_executor_job(self._hub.stop_event_server)
                self._using_fallback_server = False

    def _listen_for_event_url_changes(self) -> None:
        """Update the event URL when the settings it depends on change."""
        webhook_id = self.webhook_id
        if self.use_event_server or webhook_id is None or self._unsub_url_listeners:
            return

        @callback
        def handle_core_config_update(event: HassEvent[Any]) -> None:
            if _URL_CONFIG_KEYS.isdisjoint(event.data):
                return
            _LOGGER.debug("Home Assistant URLs changed; updating Hubitat event URL")
            self._schedule_event_url_update()

        self._unsub_url_listeners.append(
            self.hass.bus.async_listen(
                EVENT_CORE_CONFIG_UPDATE, handle_core_config_update
            )
        )

        if is_cloud_host(self.host):
            self._unsub_url_listeners.extend(
                async_listen_cloud_changes(
                    self.hass, webhook_id, self._schedule_event_url_update
                )
            )

    @callback
    def _schedule_event_url_update(self) -> None:
        """Update the event URL in the background."""
        if not self._accept_webhook_events:
            return
        _ = self.config_entry.async_create_background_task(
            self.hass,
            self._async_update_event_url_or_retry(),
            name=f"hubitat_event_url_{self.config_entry.entry_id}",
        )

    def _stop_listening_for_event_url_changes(self) -> None:
        for unsub in self._unsub_url_listeners:
            unsub()
        self._unsub_url_listeners = []

    async def _async_update_event_url_or_retry(self) -> None:
        """Update the event URL, retrying later if the update fails.

        This is used outside of async_connect, where a failure wouldn't
        otherwise be retried.
        """
        try:
            await self._async_update_event_url()
        except Exception as e:
            _LOGGER.warning(
                "Unable to set the Hubitat event URL (will retry in %d seconds): %s",
                EVENT_URL_RETRY_DELAY,
                e,
            )
            self._schedule_event_url_retry()

    def _schedule_event_url_retry(self) -> None:
        if self._cancel_event_url_retry is not None:
            return

        @callback
        def retry(_now: Any) -> None:
            self._cancel_event_url_retry = None
            self._schedule_event_url_update()

        self._cancel_event_url_retry = async_call_later(
            self.hass, EVENT_URL_RETRY_DELAY, retry
        )

    def _reset_event_url_state(self) -> None:
        """Stop webhook event handling and URL updates (the hub has stopped)."""
        self._accept_webhook_events = False
        self._stop_listening_for_event_url_changes()
        self._cancel_event_url_retries()
        self._event_url = None
        self._using_fallback_server = False

    def _cancel_event_url_retries(self) -> None:
        if self._cancel_event_url_retry is not None:
            self._cancel_event_url_retry()
            self._cancel_event_url_retry = None

    @property
    def app_id(self) -> str:
        """The Maker API app ID for this hub."""
        return cast(str, self.config_entry.data.get(H_CONF_APP_ID))

    @property
    def is_connected(self) -> bool:
        """Return whether the hub is currently connected."""
        return self._is_connected

    @property
    def devices(self) -> Mapping[str, Device]:
        """The Hubitat devices known to this hub."""
        return self._hub.devices

    @property
    def hub_variables(self) -> Mapping[str, HubVariable]:
        """The Hub Variables known to this hub."""
        return self._hub.hub_variables

    def add_hub_variable_listener(self, name: str, listener: Listener) -> None:
        """Listen for updates to a Hub Variable."""
        self._hub.add_hub_variable_listener(name, listener)

    async def set_hub_variable(self, name: str, value: str | float) -> None:
        """Set a Hub Variable."""
        await self._hub.set_hub_variable(name, value)

    @property
    def entity_id(self) -> str:
        """The entity ID of this hub."""
        return self._hub_entity_id

    @property
    def host(self) -> str:
        """The IP address of the  associated Hubitat hub."""
        return cast(
            str,
            self.config_entry.options.get(
                CONF_HOST, self.config_entry.data.get(CONF_HOST)
            ),
        )

    @property
    @override
    def id(self) -> str:
        """A unique ID for this hub instance."""
        # Use stored hub_id if available, fall back to token-derived
        stored_id: str | None = self.config_entry.data.get(H_CONF_HUB_ID)
        if stored_id:
            return str(stored_id)
        return get_hub_short_id(self._hub)

    @property
    def port(self) -> int | None:
        """The port used for the Hubitat event receiver."""
        return self._hub.port

    @property
    def event_url(self) -> str | None:
        """The event URL that Hubitat should POST events to."""
        return self._hub.event_url

    @property
    def ssl_context(self) -> SSLContext | None:
        """The SSLContext that the event listener server is using."""
        return self._hub.ssl_context

    @property
    def mode(self) -> str | None:
        """Return the current mode of this hub."""
        return self._hub.mode

    @property
    def modes(self) -> list[str] | None:
        """Return the available modes of this hub."""
        return self._hub.modes

    @property
    def mode_supported(self) -> bool | None:
        """Return true if this hub supports mode setting and status."""
        return self._hub.mode_supported

    @property
    def hsm_status(self) -> str | None:
        """Return the current HSM status of this hub."""
        return self._hub.hsm_status

    @property
    def hsm_alert(self) -> str | None:
        """Return the active HSM alert of this hub, if any."""
        return self._hub.hsm_alert

    @property
    def hsm_supported(self) -> bool | None:
        """Return true if this hub supports HSM setting and status."""
        return self._hub.hsm_supported

    def _sync_hsm_attrs(self) -> None:
        """Copy the hub's HSM status and alert to the hub device."""
        if self.hsm_status:
            self.device.update_attr(DeviceAttribute.HSM_STATUS, self.hsm_status, None)
        # Attributes can't hold None, so an empty string means "no alert"
        self.device.update_attr(DeviceAttribute.HSM_ALERT, self.hsm_alert or "", None)

    def _handle_hsm_event(self, event: Event) -> None:
        """Handle an HSM status or alert event from the hub."""
        self._sync_hsm_attrs()
        for listener in self._hub_device_listeners:
            listener(event)

    @property
    def temperature_unit(self) -> UnitOfTemperature:
        """The units used for temperature values."""
        if self._temperature_unit is None:
            return self.hass.config.units.temperature_unit
        return (
            UnitOfTemperature.FAHRENHEIT
            if self._temperature_unit == TEMP_F
            else UnitOfTemperature.CELSIUS
        )

    def add_device_listener(self, device_id: str, listener: Listener) -> None:
        """Add a listener for events for a specific device."""
        if device_id == self.id:
            self._hub_device_listeners.append(listener)
        else:
            if device_id not in self._device_listeners:
                self._device_listeners[device_id] = []
            self._device_listeners[device_id].append(listener)

    def remove_device_listener(self, device_id: str, listener: Listener) -> None:
        """Remove a listener for events for a specific device."""
        if device_id == self.id:
            if listener in self._hub_device_listeners:
                self._hub_device_listeners.remove(listener)
        else:
            if (
                device_id in self._device_listeners
                and listener in self._device_listeners[device_id]
            ):
                self._device_listeners[device_id].remove(listener)

    def add_entities(self, entities: list[E]) -> None:
        """Add entities to this hub."""
        self.entities.extend(entities)

    def add_connection_listener(self, listener: ConnectionListener) -> None:
        """Add a listener for hub connection status changes."""
        self._connection_listeners.append(listener)

    def remove_connection_listener(self, listener: ConnectionListener) -> None:
        """Remove a connection status listener."""
        if listener in self._connection_listeners:
            self._connection_listeners.remove(listener)

    def set_connected(self, connected: bool) -> None:
        """Set the connection status and notify listeners on change."""
        if self._is_connected == connected:
            return

        self._is_connected = connected

        @callback
        def notify_connection_listener(listener: ConnectionListener) -> None:
            try:
                listener(connected)
            except Exception:
                _LOGGER.exception(
                    "Error notifying connection listener for hub %s",
                    self.id,
                )

        for listener in self._connection_listeners.copy():
            self.hass.add_job(notify_connection_listener, listener)

    def add_event_emitters(self, emitters: list[M]) -> None:
        """Add event emitters to this hub."""
        self.event_emitters.extend(emitters)

    def mark_platforms_setup(self, platforms: tuple[Platform, ...]) -> None:
        """Record that the listed platforms have been set up."""
        self._setup_platforms.update(platforms)

    def get_unsetup_platforms(
        self, platforms: tuple[Platform, ...] = PLATFORMS
    ) -> tuple[Platform, ...]:
        """Return platforms that have not been set up yet."""
        return tuple(p for p in platforms if p not in self._setup_platforms)

    def remove_device_listeners(self, device_id: str) -> None:
        """Remove all listeners for a specific device."""
        self._device_listeners[device_id] = []
        self._hub_device_listeners = []

    async def set_mode(self, mode: str) -> None:
        """Set the hub mode"""
        _LOGGER.debug("Setting hub mode to %s", mode)
        if self._hub:
            await self._hub.set_mode(mode)

    async def set_hsm(self, mode: str) -> None:
        """Set the hub HSM"""
        _LOGGER.debug("Setting hub HSM to %s", mode)
        if self._hub:
            await self._hub.set_hsm(mode)

    def set_temperature_unit(self, temp_unit: str | None) -> None:
        """Set the hub's temperature units."""
        _LOGGER.debug("Setting hub temperature unit to %s", temp_unit)
        self._temperature_unit = temp_unit

    def stop(self) -> None:
        """Stop the hub."""
        if self._hub:
            self._hub.stop()
        self._reset_event_url_state()
        self.set_connected(False)
        self._device_listeners = {}
        self._hub_device_listeners = []

    async def unload(self) -> None:
        """Unload the hub."""
        self.async_unregister_webhook()
        for emitter in self.event_emitters:
            await emitter.async_will_remove_from_hass()
        self.unsub_config_listener()

        await self._attribute_unit_store.async_save(self._cached_attribute_units)

    async def async_load_cached_attribute_units(self) -> None:
        """Load previously reported attribute units for this config entry."""
        stored_units = await self._attribute_unit_store.async_load()
        if not isinstance(stored_units, dict):
            return

        self._cached_attribute_units = {
            device_id: {
                attribute: unit
                for attribute, unit in attributes.items()
                if isinstance(attribute, str) and isinstance(unit, str) and unit
            }
            for device_id, attributes in stored_units.items()
            if isinstance(device_id, str) and isinstance(attributes, dict)
        }

    def apply_cached_attribute_units(self, device_id: str | None = None) -> None:
        """Apply cached units where the Maker API did not return one."""
        devices = self.devices
        device_ids = (device_id,) if device_id is not None else devices
        for cached_device_id in device_ids:
            device = devices.get(cached_device_id)
            if device is None:
                continue
            for attribute_name, unit in self._cached_attribute_units.get(
                cached_device_id, {}
            ).items():
                attribute = device.attributes.get(cast(DeviceAttribute, attribute_name))
                if attribute is not None and attribute.unit is None:
                    value = attribute.value
                    if value is not None:
                        attribute.update_value(value, unit)

    def prune_cached_attribute_units(self, device_id: str | None = None) -> None:
        """Remove cache entries absent from a successful device-state load."""
        devices = self.devices
        if device_id is None:
            device_ids = tuple(self._cached_attribute_units)
        else:
            device_ids = (device_id,)

        changed = False
        for cached_device_id in device_ids:
            device = devices.get(cached_device_id)
            if device is None:
                changed = (
                    self._cached_attribute_units.pop(cached_device_id, None) is not None
                )
                continue

            cached_units = self._cached_attribute_units.get(cached_device_id)
            if cached_units is None:
                continue
            attribute_names = {str(attribute) for attribute in device.attributes}
            updated_units = {
                attribute: unit
                for attribute, unit in cached_units.items()
                if attribute in attribute_names
            }
            if updated_units != cached_units:
                changed = True
                if updated_units:
                    self._cached_attribute_units[cached_device_id] = updated_units
                else:
                    del self._cached_attribute_units[cached_device_id]

        if changed:
            self._schedule_attribute_unit_save()

    def _cache_attribute_unit(self, event: Event) -> None:
        """Persist a non-empty unit reported by a device event."""
        if not event.unit:
            return

        device_units = self._cached_attribute_units.setdefault(event.device_id, {})
        if device_units.get(event.attribute) == event.unit:
            return

        device_units[event.attribute] = event.unit
        self._schedule_attribute_unit_save()

    def _schedule_attribute_unit_save(self) -> None:
        """Schedule a durable write of the cached event units."""
        self._attribute_unit_store.async_delay_save(
            lambda: {
                device_id: units.copy()
                for device_id, units in self._cached_attribute_units.items()
            },
            delay=ATTRIBUTE_UNIT_SAVE_DELAY,
        )

    @staticmethod
    async def create(hass: HomeAssistant, entry: ConfigEntry, index: int) -> "Hub":
        """Initialize this hub instance."""

        if CONF_HOST not in entry.data:
            raise ValueError("Missing host in config entry")
        if H_CONF_APP_ID not in entry.data:
            raise ValueError("Missing app ID in config entry")
        if CONF_ACCESS_TOKEN not in entry.data:
            raise ValueError("Missing access token in config entry")

        url = get_event_server_url(entry)
        port = cast(
            int | None,
            entry.options.get(H_CONF_SERVER_PORT, entry.data.get(H_CONF_SERVER_PORT)),
        )

        ssl_cert = cast(
            str | None,
            entry.options.get(
                H_CONF_SERVER_SSL_CERT,
                entry.data.get(H_CONF_SERVER_SSL_CERT),
            ),
        )
        ssl_key = cast(
            str | None,
            entry.options.get(
                H_CONF_SERVER_SSL_KEY, entry.data.get(H_CONF_SERVER_SSL_KEY)
            ),
        )
        ssl_context = await hass.async_add_executor_job(
            _create_ssl_context, ssl_cert, ssl_key
        )

        host = cast(
            str,
            entry.options.get(CONF_HOST, entry.data.get(CONF_HOST)),
        )
        app_id = cast(str, entry.data.get(H_CONF_APP_ID))
        token = cast(str, entry.data.get(CONF_ACCESS_TOKEN))

        _LOGGER.debug(
            "Initializing Hubitat hub with event server on port %s with SSL %s",
            port,
            "disabled" if ssl_context is None else "enabled",
        )
        hubitat_hub = HubitatHub(
            host,
            app_id,
            token,
            port=port,
            event_url=url if uses_event_server(entry) else None,
            ssl_context=ssl_context,
            start_server=uses_event_server(entry),
        )
        await hubitat_hub.start()

        # setup proxy Device representing the hub that can be used for linked
        # entities
        hub_device_id = cast(str | None, entry.data.get(H_CONF_HUB_ID))
        if hub_device_id is None:
            hub_device_id = get_hub_short_id(hubitat_hub)
        device = Device(
            {
                "id": hub_device_id,
                "name": HUB_DEVICE_NAME,
                "label": HUB_DEVICE_NAME,
                "type": HUB_DEVICE_NAME,
                "model": "Cx",
                "manufacturer": HUB_NAME,
                "attributes": [
                    {
                        "name": "mode",
                        "currentValue": hubitat_hub.mode,
                        "dataType": "ENUM",
                    },
                    {
                        "name": "hsm_status",
                        "currentValue": hubitat_hub.hsm_status,
                        "dataType": "ENUM",
                    },
                    {
                        "name": "hsm_alert",
                        "currentValue": hubitat_hub.hsm_alert or "",
                        "dataType": "STRING",
                    },
                ],
                "capabilities": [],
                "commands": [],
            }
        )

        hub = Hub(hass, entry, index, hubitat_hub, device)
        await hub.async_load_cached_attribute_units()
        hub.apply_cached_attribute_units()
        hub.prune_cached_attribute_units()
        hub.set_connected(True)
        domain_data = get_domain_data(hass)
        domain_data[entry.entry_id] = hub

        # Add a listener for every device exported by the hub. The listener
        # will re-export the Hubitat event as a hubitat_event in HA if it
        # matches a trigger condition.
        for device_id in hubitat_hub.devices:
            hubitat_hub.add_device_listener(device_id, hub.handle_event)

        # Update device identifiers to include the Maker API instance ID to
        # ensure that devices coming from separate hubs (or Maker API installs)
        # are handled properly.
        if hub.id:
            _update_device_ids(hub.id, hass)

        # Migrate entity unique IDs from old token-hash format to new hub-id format
        _migrate_entity_unique_ids(hass, hub.id, token)

        # Initialize entities
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        hub.mark_platforms_setup(PLATFORMS)

        _LOGGER.debug("Registered platforms")

        should_update_rooms = cast(
            bool | None,
            entry.options.get(H_CONF_SYNC_AREAS, entry.data.get(H_CONF_SYNC_AREAS)),
        )
        if should_update_rooms:
            _update_device_rooms(hub, hass)

        if hub.mode_supported:

            def handle_mode_event(event: Event):
                device.update_attr(DeviceAttribute.MODE, cast(str, event.value), None)
                for listener in hub._hub_device_listeners:
                    listener(event)

            hub._hub.add_mode_listener(handle_mode_event)
            if hub.mode:
                hub.device.update_attr(DeviceAttribute.MODE, hub.mode, None)

        if hub.hsm_supported:
            hub._hub.add_hsm_listener(hub._handle_hsm_event)
            hub._sync_hsm_attrs()

        return hub

    @staticmethod
    async def create_offline(
        hass: HomeAssistant, entry: ConfigEntry, index: int
    ) -> "Hub":
        """Create a hub instance without connecting to it.

        This is used when the hub is unavailable at startup but we still want
        to register the integration and retry later.
        """

        if CONF_HOST not in entry.data:
            raise ValueError("Missing host in config entry")
        if H_CONF_APP_ID not in entry.data:
            raise ValueError("Missing app ID in config entry")
        if CONF_ACCESS_TOKEN not in entry.data:
            raise ValueError("Missing access token in config entry")

        url = get_event_server_url(entry)
        port = cast(
            int | None,
            entry.options.get(H_CONF_SERVER_PORT, entry.data.get(H_CONF_SERVER_PORT)),
        )

        ssl_cert = cast(
            str | None,
            entry.options.get(
                H_CONF_SERVER_SSL_CERT,
                entry.data.get(H_CONF_SERVER_SSL_CERT),
            ),
        )
        ssl_key = cast(
            str | None,
            entry.options.get(
                H_CONF_SERVER_SSL_KEY, entry.data.get(H_CONF_SERVER_SSL_KEY)
            ),
        )
        ssl_context = await hass.async_add_executor_job(
            _create_ssl_context, ssl_cert, ssl_key
        )

        host = cast(
            str,
            entry.options.get(CONF_HOST, entry.data.get(CONF_HOST)),
        )
        app_id = cast(str, entry.data.get(H_CONF_APP_ID))
        token = cast(str, entry.data.get(CONF_ACCESS_TOKEN))

        _LOGGER.debug("Creating offline Hubitat hub instance")

        # Create the HubitatHub but don't start it yet
        hubitat_hub = HubitatHub(
            host,
            app_id,
            token,
            port=port,
            event_url=url if uses_event_server(entry) else None,
            ssl_context=ssl_context,
            start_server=uses_event_server(entry),
        )

        # Create a placeholder device for the hub
        hub_device_id = cast(str | None, entry.data.get(H_CONF_HUB_ID))
        if hub_device_id is None:
            hub_device_id = get_hub_short_id(hubitat_hub)
        device = Device(
            {
                "id": hub_device_id,
                "name": HUB_DEVICE_NAME,
                "label": HUB_DEVICE_NAME,
                "type": HUB_DEVICE_NAME,
                "model": "Cx",
                "manufacturer": HUB_NAME,
                "attributes": [],
                "capabilities": [],
                "commands": [],
            }
        )

        hub = Hub(hass, entry, index, hubitat_hub, device)
        await hub.async_load_cached_attribute_units()
        hub.set_connected(False)
        domain_data = get_domain_data(hass)
        domain_data[entry.entry_id] = hub

        return hub

    async def async_connect(self) -> None:
        """Connect to the Hubitat hub.

        This is called after create_offline() to complete initialization.
        """
        if self._is_connected:
            _LOGGER.debug("Hub is already connected")
            return

        _LOGGER.debug("Connecting to Hubitat hub...")

        # Force refresh if devices were partially loaded from a previous failed
        # connection attempt
        force_refresh = len(self._hub.devices) > 0

        try:
            # Start the hub (this will raise ConnectionError if it fails)
            await self._hub.start(force_refresh=force_refresh)
            self._accept_webhook_events = True
            self._listen_for_event_url_changes()
            await self._async_update_event_url(initial=True)
            self.apply_cached_attribute_units()
            self.prune_cached_attribute_units()

            # Update the device with hub info
            self.device = Device(
                {
                    "id": self.id,
                    "name": HUB_DEVICE_NAME,
                    "label": HUB_DEVICE_NAME,
                    "type": HUB_DEVICE_NAME,
                    "model": "Cx",
                    "manufacturer": HUB_NAME,
                    "attributes": [
                        {
                            "name": "mode",
                            "currentValue": self._hub.mode,
                            "dataType": "ENUM",
                        },
                        {
                            "name": "hsm_status",
                            "currentValue": self._hub.hsm_status,
                            "dataType": "ENUM",
                        },
                        {
                            "name": "hsm_alert",
                            "currentValue": self._hub.hsm_alert or "",
                            "dataType": "STRING",
                        },
                    ],
                    "capabilities": [],
                    "commands": [],
                }
            )

            # Add listeners for all devices
            for device_id in self._hub.devices:
                self._hub.add_device_listener(device_id, self.handle_event)

            # Update device identifiers
            if self.id:
                _update_device_ids(self.id, self.hass)

            # Migrate entity unique IDs from old token-hash format to new hub-id format
            _migrate_entity_unique_ids(self.hass, self.id, self.token)

            # Register the hub before creating its devices so their via_device_id links
            # can reference an existing device-registry entry.
            self.async_update_device_registry()

            # Initialize entities only for platforms that are not set up yet.
            platforms_to_setup = self.get_unsetup_platforms()
            if len(platforms_to_setup) > 0:
                await self.hass.config_entries.async_forward_entry_setups(
                    self.config_entry, platforms_to_setup
                )
                self.mark_platforms_setup(platforms_to_setup)

            _LOGGER.debug("Registered platforms")

            should_update_rooms = cast(
                bool | None,
                self.config_entry.options.get(
                    H_CONF_SYNC_AREAS, self.config_entry.data.get(H_CONF_SYNC_AREAS)
                ),
            )
            if should_update_rooms:
                _update_device_rooms(self, self.hass)

            if self.mode_supported:

                def handle_mode_event(event: Event):
                    self.device.update_attr(
                        DeviceAttribute.MODE, cast(str, event.value), None
                    )
                    for listener in self._hub_device_listeners:
                        listener(event)

                self._hub.add_mode_listener(handle_mode_event)
                if self.mode:
                    self.device.update_attr(DeviceAttribute.MODE, self.mode, None)

            if self.hsm_supported:
                self._hub.add_hsm_listener(self._handle_hsm_event)
                self._sync_hsm_attrs()

            self.set_connected(True)
            should_sync_devices = cast(
                bool,
                self.config_entry.options.get(
                    H_CONF_SYNC_DEVICES,
                    self.config_entry.data.get(H_CONF_SYNC_DEVICES, False),
                ),
            )
            if should_sync_devices:
                try:
                    _remove_unshared_devices(self, self.hass)
                except Exception:
                    _LOGGER.exception(
                        "Unable to remove devices no longer shared by Maker API"
                    )
            _LOGGER.debug("Hub connection complete")

        except BaseException:
            # If connection fails, clean up to allow clean retry
            # Stop the event server to avoid "address in use" errors
            self._hub.stop()
            self._reset_event_url_state()

            # Clear device listeners that were added
            for device_id in self._hub.devices:
                self._hub.remove_device_listeners(device_id)

            # Clear mode and HSM listeners
            self._hub.remove_mode_listeners()
            self._hub.remove_hsm_status_listeners()
            self.set_connected(False)

            raise

    def async_update_device_registry(self) -> None:
        """Add a device for this hub to the device registry."""
        dreg = device_registry.async_get(self.hass)
        _ = dreg.async_get_or_create(
            config_entry_id=self.config_entry.entry_id,
            connections={(device_registry.CONNECTION_NETWORK_MAC, self._hub.mac)},
            identifiers={(DOMAIN, self.id)},
            manufacturer="Hubitat",
            name=HUB_NAME,
        )

    @staticmethod
    async def async_update_options(
        hass: HomeAssistant, config_entry: ConfigEntry
    ) -> None:
        """Handle options update."""
        _LOGGER.debug("Handling options update...")
        hub = get_hub(hass, config_entry.entry_id)

        host = cast(
            str | None,
            config_entry.options.get(CONF_HOST, config_entry.data.get(CONF_HOST)),
        )
        if host is not None and host != hub.host:
            await hub.set_host(host)
            _LOGGER.debug("Set hub host to %s", host)

        port = (
            config_entry.options.get(
                H_CONF_SERVER_PORT,
                config_entry.data.get(H_CONF_SERVER_PORT),
            )
            or 0
        )
        if port != hub.port:
            await hub.set_port(port)
            _LOGGER.debug("Set event server port to %s", port)

        url = get_event_server_url(config_entry)
        if url != hub.event_url:
            await hub.set_event_url(url)
            _LOGGER.debug("Set event server URL to %s", url)

        ssl_cert = cast(
            str | None,
            config_entry.options.get(
                H_CONF_SERVER_SSL_CERT,
                config_entry.data.get(H_CONF_SERVER_SSL_CERT),
            ),
        )
        ssl_key = cast(
            str | None,
            config_entry.options.get(
                H_CONF_SERVER_SSL_KEY,
                config_entry.data.get(H_CONF_SERVER_SSL_KEY),
            ),
        )
        ssl_context = await hass.async_add_executor_job(
            _create_ssl_context, ssl_cert, ssl_key
        )
        await hub.set_ssl_context(ssl_context)
        _LOGGER.debug(
            "Set event server SSL cert to %s and SSL key to %s",
            ssl_cert,
            ssl_key,
        )

        temp_unit = config_entry.options.get(
            CONF_TEMPERATURE_UNIT,
            config_entry.data.get(CONF_TEMPERATURE_UNIT),
        )
        if temp_unit != hub._temperature_unit:
            hub.set_temperature_unit(temp_unit)
            for entity in hub.entities:
                entity.load_state()
            _LOGGER.debug("Set temperature units to %s", temp_unit)

    async def check_config(self) -> None:
        """Verify that the hub is accessible."""
        await self._hub.check_config()

    async def refresh_device(self, device_id: str) -> None:
        """Load current data for a specific device."""
        await self._hub.refresh_device(device_id)
        self.apply_cached_attribute_units(device_id)
        self.prune_cached_attribute_units(device_id)

    async def send_command(
        self, device_id: str, command: str, arg: str | int | None
    ) -> None:
        """Send a device command to Hubitat."""
        _ = await self._hub.send_command(device_id, command, arg)

    async def set_host(self, host: str) -> None:
        """Set the host address that the Hubitat hub is accessible at."""
        _LOGGER.debug("Setting Hubitat host to %s", host)
        self._hub.set_host(host)

    async def set_port(self, port: int) -> None:
        """Set the port that the event listener server will listen on."""
        _LOGGER.debug("Setting event listener port to %s", port)
        await self._hub.set_port(port)

    async def set_ssl_context(self, ssl_context: SSLContext | None) -> None:
        """Set the SSLContext that the event listener server will use."""
        if ssl_context is None:
            _LOGGER.warning("Disabling SSL for event listener server")
        else:
            _LOGGER.warning("Enabling SSL for event listener server")
        await self._hub.set_ssl_context(ssl_context)

    async def set_event_url(self, url: str | None) -> None:
        """Set the port that the event listener server will listen on."""
        _LOGGER.debug("Setting event server URL to %s", url)
        await self._hub.set_event_url(url)

    def handle_event(self, event: Event) -> None:
        """Handle events received from the Hubitat hub."""
        self._cache_attribute_unit(event)
        if event.unit is None:
            self.apply_cached_attribute_units(event.device_id)
        if self._device_listeners[event.device_id]:
            for listener in self._device_listeners[event.device_id]:
                try:
                    listener(event)
                except Exception as e:
                    _LOGGER.warning(f"Error handling event {event}: {e}")
        if event.attribute in _TRIGGER_ATTRS:
            evt: dict[str, Any] = dict(event)
            evt[ATTR_ATTRIBUTE] = _TRIGGER_ATTR_MAP[event.attribute]
            evt[ATTR_HUB] = self.id
            evt[ATTR_HA_DEVICE_ID] = get_hub_device_id(self, event.device_id)
            self.hass.bus.async_fire(H_CONF_HUBITAT_EVENT, evt)
            _LOGGER.debug("Emitted event %s", evt)


def get_event_base_url(entry: ConfigEntry) -> str | None:
    """Return the user-configured base URL the hub should use to reach HA.

    This is stored separately from the legacy event server URL. Older versions of
    the integration only know the server URL and pass it to Maker API as-is, so
    keeping the webhook base URL out of it lets them work after a downgrade.
    """
    url = cast(
        str | None,
        entry.options.get(H_CONF_EVENT_URL, entry.data.get(H_CONF_EVENT_URL)),
    )
    return url or None


def get_event_server_url(entry: ConfigEntry) -> str | None:
    """Return the user-configured URL for the legacy event server.

    Previous versions of the integration may have saved "" to mean "no URL", so
    that's normalized to None.
    """
    url = cast(
        str | None,
        entry.options.get(H_CONF_SERVER_URL, entry.data.get(H_CONF_SERVER_URL)),
    )
    return url or None


def uses_event_server(entry: ConfigEntry) -> bool:
    """Return True if an entry delivers events through the standalone server."""
    if entry.data.get(H_CONF_WEBHOOK_ID) is None:
        return True
    return bool(
        entry.options.get(
            H_CONF_USE_EVENT_SERVER, entry.data.get(H_CONF_USE_EVENT_SERVER, False)
        )
    )


async def _update_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    _ = await hass.config_entries.async_reload(config_entry.entry_id)


def get_hub(hass: HomeAssistant, config_entry_id: str) -> Hub:
    """Get the Hub device associated with a given config entry."""
    domain_data = get_domain_data(hass)
    return domain_data[config_entry_id]


def _create_ssl_context(ssl_cert: str | None, ssl_key: str | None) -> SSLContext | None:
    if (
        ssl_cert is not None
        and os.path.isfile(ssl_cert)
        and ssl_key is not None
        and os.path.isfile(ssl_key)
    ):
        ssl_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ssl_context.load_cert_chain(ssl_cert, ssl_key)
        return ssl_context
    else:
        return None


def _migrate_entity_unique_ids(
    hass: HomeAssistant, hub_id: str, old_token: str
) -> None:
    """Migrate entity unique IDs from old token-hash format to new hub-id format.

    Old format: {sha256_hash_of_token}::{device_id}
    New format: {hub_id}::{device_id}
    """
    ereg = entity_registry.async_get(hass)
    old_hash = get_token_hash(old_token)
    old_prefix = f"{old_hash}::"

    entities_to_update: list[tuple[str, str]] = []

    for entity_id in ereg.entities:
        entity = ereg.entities[entity_id]
        if not entity.unique_id:
            _LOGGER.warning("Skipping entity %s with no unique_id", entity.entity_id)
            continue

        if not isinstance(entity.unique_id, str):
            _LOGGER.warning(
                "Skipping entity %s with non-str unique_id %s (%s)",
                entity.entity_id,
                entity.unique_id,
                type(entity.unique_id),
            )
            continue

        if entity.unique_id.startswith(old_prefix):
            # Extract device_id from old format
            device_id = entity.unique_id[len(old_prefix) :]
            new_unique_id = f"{hub_id}::{device_id}"
            entities_to_update.append((entity_id, new_unique_id))

    for entity_id, new_unique_id in entities_to_update:
        ereg.async_update_entity(entity_id, new_unique_id=new_unique_id)
        _LOGGER.info("Migrated entity %s unique_id to %s", entity_id, new_unique_id)


def _update_device_ids(hub_id: str, hass: HomeAssistant) -> None:
    dreg = device_registry.async_get(hass)
    all_devices = _get_all_devices(dreg)

    hubitat_devices: list[DeviceEntry] = []
    for dev in all_devices:
        ids = list(dev.identifiers)
        if len(ids) != 1:
            continue
        id_set = ids[0]
        if id_set[0] == DOMAIN and dev.name != HUB_NAME:
            hubitat_devices.append(dev)

    old_devs: dict[str, DeviceEntry] = {}
    new_devs: dict[str, DeviceEntry] = {}

    for dev in hubitat_devices:
        # Hubitat devices have 1 identifier tuple
        id_set = list(dev.identifiers)[0]

        if len(id_set) == 3:
            # devices created by v0.7.2b1 may have 3 values in the ID tuple
            new_devs[id_set[-1]] = dev
        elif len(id_set) == 2:
            if ":" in id_set[1]:
                # new device identifiers will use a string with the format
                # "hub_id:dev_id", like "abc123:23", as the second value
                hub_id, dev_id = id_set[1].split(":")

                if hub_id == dev_id:
                    # this is a dummy device with the identifier
                    # "hub_id:hub_id"; remove it.
                    dreg.async_remove_device(dev.id)
                    _LOGGER.info(f"Removed dummy device {dev.identifiers}")
                else:
                    try:
                        _ = int(dev_id)
                        new_devs[dev_id] = dev
                    except ValueError:
                        _LOGGER.warning(f"Device ID in unknown format: {id_set[1]}")
            else:
                try:
                    # old device identifiers will use the bare Hubitat device
                    # ID as the second value in the tuple
                    _ = int(id_set[1])
                    old_devs[id_set[1]] = dev
                except ValueError:
                    _LOGGER.warning(f"Device ID in unknown format: {id_set[1]}")
        else:
            _LOGGER.warning(f"Device identifier in unknown format: {id_set}")

    # Update any devices with 3-part identifiers to use 2-part identifiers in
    # the new format
    for id in new_devs:
        new_dev = new_devs[id]
        dev_ids = list(new_dev.identifiers)
        id_set = dev_ids[0]
        if len(id_set) == 3:
            new_ids = {
                (
                    cast(tuple[str, str, str], id_set)[0],
                    f"{id_set[1]}:{id_set[2]}",
                )
            }
            _ = dreg.async_update_device(new_dev.id, new_identifiers=new_ids)
            _LOGGER.info(
                f"Updated identifiers of device {new_dev.identifiers} to {new_ids}"
            )

    for id in old_devs:
        dev = old_devs[id]
        if id in new_devs:
            # A new device exists with the same Hubitat device ID as this old
            # device; remove the old device
            dreg.async_remove_device(dev.id)
            _LOGGER.info(
                f"Removed device {dev.identifiers} in favor of "
                + f"{new_devs[id].identifiers}"
            )
        else:
            # No new device exists with the same Hubitat device ID as this old
            # device; update the identifiers of the old device to use the new
            # format
            dev_ids = list(dev.identifiers)
            id_set = dev_ids[0]
            new_ids = {(id_set[0], f"{hub_id}:{id_set[1]}")}
            _ = dreg.async_update_device(dev.id, new_identifiers=new_ids)
            _LOGGER.info(
                f"Updated identifiers of device {dev.identifiers} to {new_ids}"
            )


def _update_device_rooms(hub: Hub, hass: HomeAssistant) -> None:
    """Update the area ID of devices in Home Assistant to match the room from
    Hubitat
    """

    _LOGGER.debug("Synchronizing device rooms...")

    dreg = device_registry.async_get(hass)
    all_devices = _get_all_devices(dreg)
    hubitat_devices: list[DeviceEntry] = []
    for dev in all_devices:
        ids = list(dev.identifiers)
        if len(ids) != 1:
            continue
        id_set = ids[0]
        if id_set[0] == DOMAIN and dev.name != HUB_NAME:
            hubitat_devices.append(dev)

    areg = area_registry.async_get(hass)

    for device_id in hub.devices:
        # if the device area from Hubitat is defined and differs from
        # Home Assistant, update the device area ID
        device = hub.devices[device_id]
        identifiers = get_device_identifiers(hub.id, device.id)
        if hasattr(dreg, "async_get_device_by_identifier"):
            hass_device = dreg.async_get_device_by_identifier(
                next(iter(identifiers)), hub.config_entry.entry_id
            )
        else:
            # Home Assistant versions before the identifier-scoped lookup was added.
            hass_device = dreg.async_get_device(identifiers)

        if not hass_device:
            _LOGGER.debug(
                "Skipping room check for %s because no HA device", device.name
            )
            continue

        if device.room:
            area = areg.async_get_or_create(device.room)
            if hass_device.area_id != area.id:
                _ = dreg.async_update_device(hass_device.id, area_id=area.id)
                _LOGGER.debug("Updated location of %s to %s", device.name, area.id)
        elif hass_device.area_id:
            dreg.async_clear_area_id(hass_device.id)
            _LOGGER.debug("Cleared location of %s", device.name)


def _get_shared_identifiers(hub: Hub) -> set[tuple[str, str]]:
    """Return the registry identifiers of the devices Maker API shares."""
    return {
        identifier
        for hubitat_device in hub.devices.values()
        for identifier in get_device_identifiers(hub.id, hubitat_device.id)
    }


def is_unshared_device(
    hub: Hub,
    device: DeviceEntry,
    shared_identifiers: set[tuple[str, str]] | None = None,
) -> bool:
    """Return whether a registered device is a Hubitat device that Maker API
    no longer shares.

    The hub device itself never counts as unshared. Pass shared_identifiers
    when checking many devices, so they're only computed once.
    """
    if shared_identifiers is None:
        shared_identifiers = _get_shared_identifiers(hub)
    hub_prefix = f"{hub.id}:"
    identifiers = set(device.identifiers)
    is_hubitat_child = any(
        domain == DOMAIN and identifier.startswith(hub_prefix)
        for domain, identifier in identifiers
    )
    return is_hubitat_child and not identifiers & shared_identifiers


def _remove_unshared_devices(hub: Hub, hass: HomeAssistant) -> None:
    """Remove registered devices no longer returned by a complete Maker API load."""
    dreg = device_registry.async_get(hass)
    shared_identifiers = _get_shared_identifiers(hub)

    for device in device_registry.async_entries_for_config_entry(
        dreg, hub.config_entry.entry_id
    ):
        if is_unshared_device(hub, device, shared_identifiers):
            dreg.async_remove_device(device.id)
            _LOGGER.info(
                "Removed device %s because it is no longer shared by Maker API",
                device.name,
            )


def _get_all_devices(dreg: device_registry.DeviceRegistry) -> list[DeviceEntry]:
    """Return registry entries across Home Assistant device-registry APIs."""
    devices: object = dreg.devices
    if isinstance(devices, Mapping):
        return list(cast(Mapping[str, DeviceEntry], devices).values())
    return list(cast(Collection[DeviceEntry], devices))


def get_domain_data(hass: HomeAssistant) -> dict[str, Hub]:
    """Return the Hubitat domain data dictionary, creating it if necessary."""
    data = cast(dict[str, Hub] | None, hass.data.get(DOMAIN))
    if data is None:
        data = {}
        hass.data[DOMAIN] = data
    return data


if TYPE_CHECKING:
    test_hass = HomeAssistant("")
    test_discovery_keys: MappingProxyType[str, tuple[DiscoveryKey, ...]] = (
        MappingProxyType({})
    )
    test_entry = ConfigEntry(
        version=1,
        domain="Hubitat",
        title="Hubitat",
        data={},
        source="",
        minor_version=0,
        discovery_keys=test_discovery_keys,
        options=None,
        unique_id=None,
        subentries_data=None,
    )
    hubitat_hub = HubitatHub("", "", "")
    device = Device({})
    HUB_TYPECHECK = Hub(
        hass=test_hass,
        entry=test_entry,
        index=0,
        hub=hubitat_hub,
        device=device,
    )
    DEVICE_TYPECHECK = Device({})
