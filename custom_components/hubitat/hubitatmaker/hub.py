"""Hubitat API."""

import asyncio
import json
import re
import socket
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from logging import getLogger
from ssl import SSLContext
from types import MappingProxyType
from typing import Any, Callable, Literal, cast, override
from urllib.parse import ParseResult, quote, urlparse

import aiohttp
from aiohttp.client_exceptions import (
    ClientConnectionError,
    ContentTypeError,
)

from .const import (
    HUBITAT_CLOUD_HOST,
    ID_HSM_STATUS,
    ID_MODE,
    DeviceAttribute,
    HsmAlert,
    HsmStatus,
)
from .error import InvalidConfig, InvalidMode, InvalidToken, RequestError
from .redact import (
    redact_attr_value,
    redact_command_arg,
    redact_device_info,
    redact_event,
    redact_path,
)
from .server import Server, create_server
from .types import Device, Event, HubVariable, Mode

Listener = Callable[[Event], None]

MAX_REQUEST_ATTEMPT_COUNT = 3
REQUEST_RETRY_DELAY_INTERVAL = 0.5

_LOGGER = getLogger(__name__)


class Hub:
    """A representation of a Hubitat hub.

    This class downloads initial device data from a Hubitat hub and waits for
    the hub to push it state updates for devices.
    """

    api_url: str | None = None
    base_url: str | None = None
    app_id: str
    host: str | None = None
    scheme: str | None = None
    token: str
    mac: str

    _server: Server | None = None

    def __init__(
        self,
        host: str,
        app_id: str,
        access_token: str,
        port: int | None = None,
        event_url: str | None = None,
        ssl_context: SSLContext | None = None,
        start_server: bool = True,
    ):
        """Initialize a Hubitat hub interface.

        host:
          The URL of the host to connect to (e.g., http://10.0.1.99), or just
          the host name/address. If only a name or address are provided, http
          is assumed. A URL with a path (e.g., a Hubitat cloud URL like
          https://cloud.hubitat.com/api/<hub uid>/apps/<app id>) is used as
          the Maker API base URL.
        app_id:
          The ID of the Maker API instance this interface should use
        access_token:
          The access token for the Maker API instance
        port:
          The port to listen on for events (optional). Defaults to a random open port.
        event_url:
          The URL that Hubitat should send events to (optional). Defaults the server's
          actual address and port.
        ssl_context:
          The SSLContext the event listener server will use. Passing in a SSLContext
          object will make the event listener server HTTPS only.
        start_server:
          If True (the default), start a local event listener server and point
          Maker API at it. If False, events must be delivered by some other means
          (see process_event) to a URL set with set_event_url.
        """
        if not host or not app_id or not access_token:
            raise InvalidConfig()

        self._devices: dict[str, Device] = {}
        self._hub_variables: dict[str, HubVariable] = {}
        self._listeners: dict[str, list[Listener]] = {}
        self._hub_variable_listeners: dict[str, list[Listener]] = {}
        self._modes: list[Mode] = []
        self._mode_supported: bool | None = None
        self._hsm_status: str | None = None
        self._hsm_alert: str | None = None
        self._hsm_supported: bool | None = None

        self.event_url: str | None = _get_event_url(port, event_url)
        self.port: int | None = _get_event_port(port, event_url)
        self.app_id = app_id
        self.token = access_token
        self.mac = ""
        self.ssl_context: SSLContext | None = ssl_context
        self.use_server: bool = start_server
        self._default_use_server = start_server

        self.set_host(host)

        _LOGGER.info("Created hub %s", self)

    @override
    def __repr__(self) -> str:
        """Return a string representation of this hub."""
        return f"<Hub host={self.host} app_id={self.app_id}>"

    @property
    def devices(self) -> Mapping[str, Device]:
        """Return a list of devices managed by the Hubitat hub."""
        return MappingProxyType(self._devices)

    @property
    def hub_variables(self) -> Mapping[str, HubVariable]:
        """Return the Hub Variables authorized in Maker API."""
        return MappingProxyType(self._hub_variables)

    @property
    def mode(self) -> str | None:
        """Return the current hub mode."""
        for mode in self._modes:
            if mode.active:
                return mode.name
        return None

    @property
    def mode_supported(self) -> bool | None:
        return self._mode_supported

    @property
    def modes(self) -> list[str]:
        """Return the available hub modes."""
        return [m.name for m in self._modes]

    @property
    def hsm_status(self) -> str | None:
        return self._hsm_status

    @property
    def hsm_alert(self) -> str | None:
        """Return the active HSM alert, if any."""
        return self._hsm_alert

    @property
    def hsm_supported(self) -> bool | None:
        return self._hsm_supported

    def add_device_listener(self, device_id: str, listener: Listener) -> None:
        """Listen for updates for a particular device."""
        if device_id not in self._listeners:
            self._listeners[device_id] = []
        self._listeners[device_id].append(listener)

    def add_mode_listener(self, listener: Listener) -> None:
        """Listen for updates for the hub mode."""
        if ID_MODE not in self._listeners:
            self._listeners[ID_MODE] = []
        self._listeners[ID_MODE].append(listener)

    def add_hsm_listener(self, listener: Listener) -> None:
        """Listen for updates for the hub HSM status and alerts."""
        if ID_HSM_STATUS not in self._listeners:
            self._listeners[ID_HSM_STATUS] = []
        self._listeners[ID_HSM_STATUS].append(listener)

    def add_hub_variable_listener(self, name: str, listener: Listener) -> None:
        """Listen for updates to a Hub Variable."""
        self._hub_variable_listeners.setdefault(name, []).append(listener)

    def remove_device_listeners(self, device_id: str) -> None:
        """Remove all listeners for a particular device."""
        self._listeners[device_id] = []

    def remove_mode_listeners(self) -> None:
        """Remove all listeners for mode changes."""
        self._listeners[ID_MODE] = []

    def remove_hsm_status_listeners(self) -> None:
        """Remove all listeners for HSM status changes."""
        self._listeners[ID_HSM_STATUS] = []

    async def check_config(self) -> None:
        """Verify that the hub is accessible.

        This method will raise a ConnectionError if there was a problem
        communicating with the hub.
        """
        try:
            await self._check_api()
        except aiohttp.ClientError as e:
            raise ConnectionError(str(e))

    async def load_devices(self, force_refresh: bool = False) -> None:
        """Load the current state of all devices."""
        if force_refresh or len(self._devices) == 0:
            devices = cast(list[dict[str, Any]], await self._api_request("devices"))
            _LOGGER.debug("Loaded device list")

            # load devices sequentially to avoid overloading the hub
            loaded_devices: dict[str, tuple[dict[str, Any], Device]] = {}
            for dev in devices:
                device_id = cast(str, dev["id"])
                _LOGGER.debug("Loading device %s", device_id)
                data = cast(
                    dict[str, Any], await self._api_request(f"devices/{device_id}")
                )
                try:
                    # Validate every response before changing the live inventory.
                    loaded_devices[device_id] = (data, Device(data))
                except Exception:
                    _LOGGER.error("Invalid device info: %s", redact_device_info(data))
                    raise

            # Replace the inventory only after every detail request has completed.
            # Preserve existing instances so already-created entities continue to
            # receive state changes after a forced refresh.
            refreshed_devices: dict[str, Device] = {}
            for device_id, (data, device) in loaded_devices.items():
                if existing_device := self._devices.get(device_id):
                    existing_device.update_state(data)
                    refreshed_devices[device_id] = existing_device
                else:
                    refreshed_devices[device_id] = device
            self._devices = refreshed_devices

    async def load_hub_variables(self) -> None:
        """Load Hub Variables authorized in Maker API."""
        variables = cast(list[dict[str, Any]], await self._api_request("hubvariables"))
        variable_names = set()
        for properties in variables:
            name = cast(str, properties["name"])
            variable_names.add(name)
            if variable := self._hub_variables.get(name):
                variable.update(properties)
            else:
                self._hub_variables[name] = HubVariable(properties)
        for name in set(self._hub_variables) - variable_names:
            self._hub_variables[name].available = False

    async def start(self, force_refresh: bool = False) -> None:
        """Download initial state data, and start an event server if requested.

        Hub and device data will not be available until this method has
        completed. Methods that rely on that data will raise an error if called
        before this method has completed.

        force_refresh:
          If True, force a refresh of all device data even if devices have
          already been loaded. This is useful when reconnecting after a
          failed initialization.
        """

        self._mode_supported = None
        self._hsm_supported = None

        # First verify we can connect to the hub by loading devices
        # Don't start the event server until we know the hub is reachable
        try:
            await self.load_devices(force_refresh=force_refresh)
            _LOGGER.debug("Connected to Hubitat hub at %s", self.host)
        except aiohttp.ClientError as e:
            raise ConnectionError(str(e))

        try:
            await self.load_hub_variables()
        except Exception:
            _LOGGER.warning("Unable to access Hub Variables")

        try:
            await self._load_modes()
            self._mode_supported = True
        except Exception as e:
            self._mode_supported = False
            _LOGGER.warning(f"Unable to access modes: {e}")

        try:
            await self._load_hsm_status()
            self._hsm_supported = True
        except Exception as e:
            self._hsm_supported = False
            _LOGGER.warning(f"Unable to access HSM status: {e}")

        # Only start the event server after successfully connecting to the hub
        if self.use_server:
            await self._start_server()

    def stop(self) -> None:
        """Remove all listeners and stop the event server (if running)."""
        self.stop_event_server()
        self._listeners = {}

    async def start_event_server(self) -> None:
        """Start the event server and point Maker API at it.

        This is used as a fallback when a hub created with start_server=False
        has no other way to receive events. The server runs until stop() is
        called.
        """
        self.use_server = True
        if self._server is None:
            await self._start_server()

    def stop_event_server(self) -> None:
        """Stop the event server, keeping listeners (unlike stop()).

        This is used to stop a fallback server started by start_event_server once
        events can be delivered another way.
        """
        if self._server:
            self._server.stop()
            self._server = None
            _LOGGER.debug("Stopped event server")
        self.use_server = self._default_use_server

    async def refresh_device(self, device_id: str) -> None:
        """Refresh a device's state."""
        await self._load_device(device_id, force_refresh=True)

    async def set_hub_variable(self, name: str, value: str | float) -> None:
        """Set an authorized Hub Variable and retain the returned state."""
        path = f"hubvariables/{quote(name, safe='')}/{quote(str(value), safe='')}"
        properties = cast(dict[str, Any], await self._api_request(path))
        variable = self._hub_variables.get(cast(str, properties["name"]))
        if variable is None:
            self._hub_variables[cast(str, properties["name"])] = HubVariable(properties)
        else:
            variable.update(properties)

    async def send_command(
        self, device_id: str, command: str, arg: str | int | None
    ) -> dict[str, Any]:
        """Send a device command to the hub."""
        path = f"devices/{device_id}/{command}"
        if arg:
            path += f"/{arg}"
        _LOGGER.debug(
            "Sending command %s(%s) to %s",
            command,
            redact_command_arg(command, arg),
            device_id,
        )
        return cast(dict[str, Any], await self._api_request(path))

    async def set_event_url(self, event_url: str | None) -> None:
        """Set the URL that Hubitat will POST device events to.

        If event_url is empty, the URL of the local event server is used (if one
        is running).
        """
        if not event_url:
            if not self._server:
                return
            event_url = self._server.url
        # Webhook URLs are secrets, so only log where events are going
        _LOGGER.info("Setting event update URL to %s", _redact_url(str(event_url)))
        url = quote(str(event_url), safe="")
        await self._api_request(f"postURL/{url}")

    async def set_hsm(self, hsm_mode: str) -> None:
        """Update the hub's HSM status.

        hsm_mode must be one of the HSM_* constants.
        """
        new_mode = cast(dict[str, str], await self._api_request(f"hsm/{hsm_mode}"))
        # Only keep the reply if it's a real status. HSM reports the change in
        # an hsmStatus event, and doesn't change at all for a mode it ignores.
        status = new_mode.get("hsm")
        if status in HsmStatus:
            self._hsm_status = status

    async def set_mode(self, name: str) -> None:
        """Update the hub's mode"""
        id = None
        for mode in self._modes:
            if mode.name == name:
                id = mode.id
                break
        if id is None:
            _LOGGER.error("Invalid mode: %s", name)
            raise InvalidMode(name)

        new_modes = cast(list[dict[str, Any]], await self._api_request(f"modes/{id}"))
        self._modes = [Mode(m) for m in new_modes]

    def set_host(self, host: str) -> None:
        """Set the host address that the hub is accessible at."""
        _LOGGER.debug("Setting host to %s", host)
        # Without a scheme, urlparse treats "host:port" as "scheme:path", so
        # parse scheme-less values as a network location.
        host_url = urlparse(host if "://" in host else f"//{host}")
        self.scheme = host_url.scheme or "http"
        self.host = host_url.netloc or host_url.path

        base_url = f"{self.scheme}://{self.host}"
        self.base_url = base_url

        if host_url.hostname == HUBITAT_CLOUD_HOST and host_url.path.strip("/"):
            # A Hubitat cloud URL, which includes the hub's UID
            self.api_url = f"{base_url}{_get_api_path(host_url.path, self.app_id)}"
        else:
            self.api_url = f"{base_url}/apps/api/{self.app_id}"

    async def set_port(self, port: int) -> None:
        """Set the port that the event listener server will listen on.

        Setting this will stop and restart the event listener server.
        """
        self.port = port
        _LOGGER.info("Setting port to %s", port)
        if not self.use_server:
            return
        if self._server:
            self._server.stop()
        await self._start_server()

    async def set_ssl_context(self, ssl_context: SSLContext | None) -> None:
        """Set the SSLContext that the event listener server will use. Passing in a
        SSLContext object will make the event listener server HTTPS only. Passing in
        None will revert the server back to HTTP.

        Setting this will stop and restart the event listener server.
        """
        self.ssl_context = ssl_context

        if ssl_context is None:
            _LOGGER.debug("Disabling SSL for event listener server")
        else:
            _LOGGER.debug("Enabling SSL for event listener server")

        if not self.use_server:
            return
        if self._server:
            self._server.stop()
        await self._start_server()

    async def _check_api(self) -> None:
        """Check for api access.

        An error will be raised if a test API request fails.
        """
        await self._api_request("devices")

    def process_event(self, event: dict[str, Any]) -> None:
        """Process an event POSTed by the hub.

        Events come from the built-in event server or from something else, such
        as a Home Assistant webhook.
        """
        content = event.get("content", event)
        if not isinstance(content, dict):
            _LOGGER.warning("Received invalid event: %s", redact_event(event))
            return

        _LOGGER.debug("Received event: %s", redact_event(content))

        try:
            device_id = content["deviceId"]
            event_name = content["name"]
            event_value = content["value"]
        except KeyError:
            _LOGGER.warning("Received invalid event: %s", redact_event(event))
            return

        if device_id is not None:
            device_id = cast(str, device_id)
            name = cast(DeviceAttribute, event_name)
            value = cast(int | str, event_value)
            unit = cast(str, content.get("unit"))
            self._update_device_attr(device_id, name, value, unit)

            evt = Event(content)

            if device_id in self._listeners:
                for listener in self._listeners[device_id]:
                    listener(evt)
        elif event_name.startswith("variable:"):
            variable_name = event_name.removeprefix("variable:")
            variable = self._hub_variables.get(variable_name)
            if variable is None:
                _LOGGER.debug(
                    "Received update for unauthorized Hub Variable %s", variable_name
                )
                return
            variable.update_value(event_value)
            evt = Event(content)
            for listener in self._hub_variable_listeners.get(variable_name, []):
                listener(evt)

        elif event_name == "mode":
            name = cast(str, event_value)
            mode_set = False
            for mode in self._modes:
                if mode.name == name:
                    mode.active = True
                    mode_set = True
                else:
                    mode.active = False

            # If the mode wasn't set, this is a new mode. Add a placeholder
            # to the modes list, and reload the modes
            if not mode_set:
                self._modes.append(Mode({"active": True, "name": name}))
                _ = self._load_modes()

            evt = Event(content)

            for listener in self._listeners.get(ID_MODE, []):
                listener(evt)

        elif event_name == "hsmStatus":
            self._hsm_status = event_value
            # A status change ends any active alert
            self._hsm_alert = None
            evt = Event(content)
            for listener in self._listeners.get(ID_HSM_STATUS, []):
                listener(evt)

        elif event_name == "hsmAlert":
            self._hsm_alert = None if event_value == HsmAlert.CANCEL else event_value
            evt = Event(content)
            for listener in self._listeners.get(ID_HSM_STATUS, []):
                listener(evt)

    def _update_device_attr(
        self,
        device_id: str,
        attr_name: DeviceAttribute,
        value: int | str,
        value_unit: str,
    ) -> None:
        """Update a device attribute value."""
        _LOGGER.debug(
            "Setting %s to %s (%s) for device %s from api %s at hub %s",
            attr_name,
            redact_attr_value(attr_name, value),
            value_unit,
            device_id,
            self.app_id,
            self.host,
        )
        try:
            dev = self._devices[device_id]
        except KeyError:
            _LOGGER.warning(
                "Tried to update unknown device %s from api %s at hub %s",
                device_id,
                self.app_id,
                self.host,
            )
            return

        try:
            dev.update_attr(attr_name, value, value_unit)
        except KeyError:
            _LOGGER.warning(
                "Tried to update unknown attribute %s from api %s at hub %s",
                attr_name,
                self.app_id,
                self.host,
            )

    async def _load_device(self, device_id: str, force_refresh: bool = False) -> None:
        """Return full info for a specific device."""
        if force_refresh or device_id not in self._devices:
            _LOGGER.debug("Loading device %s", device_id)
            data = cast(dict[str, Any], await self._api_request(f"devices/{device_id}"))
            try:
                if device_id in self._devices:
                    self._devices[device_id].update_state(data)
                else:
                    self._devices[device_id] = Device(data)
            except Exception as e:
                _LOGGER.error("Invalid device info: %s", redact_device_info(data))
                raise e
            _LOGGER.debug("Loaded device %s", device_id)

    async def _load_hsm_status(self) -> None:
        """Load the current hub HSM status."""
        hsm = cast(dict[str, str], await self._api_request("hsm"))
        _LOGGER.debug("Loaded hsm status")
        self._hsm_status = hsm["hsm"]

    async def _load_modes(self) -> None:
        """Load the current hub mode."""
        modes = cast(list[dict[str, Any]], await self._api_request("modes"))
        _LOGGER.debug("Loaded modes")
        self._modes = [Mode(m) for m in modes]

    async def _api_request(
        self, path: str, method: Literal["GET", "POST"] = "GET"
    ) -> Any:
        """Make a Maker API request."""
        params = {"access_token": self.token}

        attempt = 0
        while attempt <= MAX_REQUEST_ATTEMPT_COUNT:
            attempt += 1
            conn = aiohttp.TCPConnector(ssl=False)
            try:
                timeout = aiohttp.ClientTimeout(total=15)
                async with aiohttp.request(
                    method,
                    f"{self.api_url}/{path}",
                    params=params,
                    connector=conn,
                    timeout=timeout,
                ) as resp:
                    if resp.status >= 400:
                        # retry on server errors or request timeout w/ increasing delay
                        if resp.status >= 500 or resp.status == 408:
                            if attempt < MAX_REQUEST_ATTEMPT_COUNT:
                                _LOGGER.debug(
                                    "%s request to %s failed with code %d: %s."
                                    + " Retrying...",
                                    method,
                                    redact_path(path),
                                    resp.status,
                                    resp.reason,
                                )
                                await asyncio.sleep(
                                    attempt * REQUEST_RETRY_DELAY_INTERVAL
                                )
                                continue

                        if resp.status == 401:
                            raise InvalidToken()
                        else:
                            raise RequestError(resp)
                    try:
                        # Manually parse the response as JSON because Hubitat
                        # sometimes mis-reports the content type as text/html
                        # even though the data is JSON
                        text = await resp.text()
                        data = json.loads(text)
                        if "error" in data and data["error"]:
                            raise RequestError(resp)
                        return data
                    except ContentTypeError as e:
                        text = await resp.text()
                        _LOGGER.warning("Unable to parse as JSON: %s", text)
                        raise e
            except (
                ClientConnectionError,
                asyncio.TimeoutError,
                ContentTypeError,
            ) as e:
                # Don't retry on connection errors - if we can't reach the hub,
                # retrying immediately won't help. Higher-level retry logic will
                # handle reconnection attempts. Do retry on timeouts and content
                # errors as those might be transient.
                if (
                    not isinstance(e, ClientConnectionError)
                    and attempt < MAX_REQUEST_ATTEMPT_COUNT
                ):
                    _LOGGER.debug(
                        "%s request to %s failed with %s. Retrying...",
                        method,
                        redact_path(path),
                        str(e),
                    )
                    await asyncio.sleep(attempt * REQUEST_RETRY_DELAY_INTERVAL)
                    continue
                else:
                    raise e
            finally:
                await conn.close()

    async def _start_server(self) -> None:
        """Start an event listener server."""
        # First, figure out what address to listen on. Open a connection to
        # the Hubitat hub and see what address it used. This assumes this
        # machine and the Hubitat hub are on the same network. The host may
        # include a port (e.g. "hub.example.com:8443"), which socket.connect
        # can't resolve, so use the bare hostname.
        hostname = urlparse(self.base_url).hostname or self.host
        with _open_socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((hostname, 80))
            address = cast(str, s.getsockname()[0])

        self._server = create_server(
            self.process_event, address, self.port or 0, self.ssl_context
        )
        self._server.start()
        _LOGGER.debug(
            "Listening on %s:%d with SSL %s",
            address,
            self._server.port,
            "disabled" if self.ssl_context is None else "enabled",
        )

        await self.set_event_url(self.event_url)


def _redact_url(url: str) -> str:
    """Return a URL with everything but the scheme and host removed."""
    parsed = urlparse(url)
    if not parsed.hostname:
        return "[redacted]"
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{parsed.hostname}{port}/[redacted]"


def _get_api_path(path: str, app_id: str) -> str:
    """Return the Maker API base path for a user-supplied URL path.

    Users may paste a full Maker API URL (e.g., a cloud "get all devices" URL),
    so anything after the app ID is dropped. If the path doesn't include an app
    ID, the configured one is appended.
    """
    path = path.rstrip("/")
    match = re.match(r"^(.*?/apps(?:/api)?/\d+)(?:/.*)?$", path)
    if match:
        return match.group(1)
    if path.endswith("/apps"):
        return f"{path}/{app_id}"
    return f"{path}/apps/{app_id}"


@contextmanager
def _open_socket(
    family: socket.AddressFamily | int = -1,
    type: socket.SocketKind | int = -1,
) -> Iterator[socket.socket]:
    """Open a socket as a context manager."""
    s = socket.socket(family, type)
    try:
        yield s
    finally:
        s.close()


def _get_event_port(port: int | None, event_url: str | None) -> int | None:
    """Given an optional port and event URL, return the event port"""
    if port is not None:
        return port
    if event_url is not None:
        u = urlparse(event_url)
        return u.port
    return None


def _get_event_url(port: int | None, event_url: str | None) -> str | None:
    """Given an optional port and event URL, return a complete event URL"""
    if event_url is not None:
        u = urlparse(event_url)
        if u.port is None and port is not None:
            return ParseResult(
                scheme=u.scheme,
                netloc=f"{u.hostname}:{port}",
                path=u.path,
                params=u.params,
                query=u.query,
                fragment=u.fragment,
            ).geturl()
        return event_url
    return None
