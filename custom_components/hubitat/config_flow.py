"""Config flow for Hubitat integration."""

import logging
from copy import deepcopy
from typing import Any, TypedDict, cast, override

import homeassistant.helpers.config_validation as cv
from homeassistant.components import webhook
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_ACCESS_TOKEN,
    CONF_HOST,
    CONF_TEMPERATURE_UNIT,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .compat import vol
from .const import (
    DOMAIN,
    H_CONF_APP_ID,
    H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES,
    H_CONF_DEVICE_TYPE_OVERRIDES,
    H_CONF_EVENT_URL,
    H_CONF_HSM_ARM_MODES,
    H_CONF_HUB_ID,
    H_CONF_LEGACY_LIGHT_NAME_HEURISTIC,
    H_CONF_SERVER_PORT,
    H_CONF_SERVER_SSL_CERT,
    H_CONF_SERVER_SSL_KEY,
    H_CONF_SERVER_URL,
    H_CONF_SYNC_AREAS,
    H_CONF_SYNC_DEVICES,
    H_CONF_USE_EVENT_SERVER,
    H_CONF_WEBHOOK_ID,
    H_SECTION_DEVICE_TYPE_OVERRIDES,
    H_SECTION_EVENT_SERVER,
    TEMP_C,
    TEMP_F,
    ConfigStep,
    HsmArmMode,
)
from .event_delivery import can_deliver_cloud_events, is_cloud_host
from .hub import get_domain_data
from .hubitatmaker import (
    ConnectionError,
    Hub as HubitatHub,
    InvalidConfig,
    InvalidToken,
    RequestError,
)
from .switch import SwitchType
from .util import (
    get_device_identifiers,
    get_device_overrides,
    get_hsm_arm_modes,
    get_hub_short_id,
)

_LOGGER = logging.getLogger(__name__)


CONFIG_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(H_CONF_APP_ID): str,
        vol.Required(CONF_ACCESS_TOKEN): str,
        vol.Optional(H_CONF_EVENT_URL): str,
        vol.Optional(H_SECTION_EVENT_SERVER, default={}): section(
            vol.Schema(
                {
                    vol.Optional(H_CONF_USE_EVENT_SERVER, default=False): bool,
                    vol.Optional(H_CONF_SERVER_URL): str,
                    vol.Optional(H_CONF_SERVER_PORT): int,
                    vol.Optional(H_CONF_SERVER_SSL_CERT): str,
                    vol.Optional(H_CONF_SERVER_SSL_KEY): str,
                }
            ),
            {"collapsed": True},
        ),
        vol.Optional(CONF_TEMPERATURE_UNIT): SelectSelector(
            SelectSelectorConfig(
                options=[TEMP_F, TEMP_C],
                mode=SelectSelectorMode.DROPDOWN,
                translation_key="temperature_unit",
            )
        ),
        vol.Optional(H_CONF_SYNC_DEVICES, default=True): bool,
        vol.Optional(H_CONF_SYNC_AREAS, default=False): bool,
    }
)


def _flatten_sections(user_input: dict[str, Any]) -> dict[str, Any]:
    """Move the values of form sections to the top level.

    Entry data and options store every value at the top level, regardless of how
    the form groups them.
    """
    data = dict(user_input)
    for section_key in (H_SECTION_EVENT_SERVER, H_SECTION_DEVICE_TYPE_OVERRIDES):
        data.update(data.pop(section_key, None) or {})
    return data


def _entry_hub_id(entry: ConfigEntry) -> str:
    """Return the hub ID used in an entry's device and entity IDs."""
    return cast(str, entry.data.get(H_CONF_HUB_ID) or entry.data[CONF_ACCESS_TOKEN][:8])


def _temperature_unit_option(entry: ConfigEntry) -> vol.Marker:
    """Return the option key with a default only for a saved user choice."""
    temperature_unit = entry.options.get(
        CONF_TEMPERATURE_UNIT, entry.data.get(CONF_TEMPERATURE_UNIT)
    )
    if temperature_unit is None:
        return vol.Optional(CONF_TEMPERATURE_UNIT)
    return vol.Optional(CONF_TEMPERATURE_UNIT, default=temperature_unit)


class HubitatConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Hubitat."""

    VERSION: int = 2
    MINOR_VERSION: int = 4

    hub: HubitatHub | None = None

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HubitatOptionsFlow(config_entry)

    # TODO: remove the 'type: ignore' when were not falling back on
    # FlowResult
    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the user step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = _flatten_sections(user_input)
            try:
                info = await _validate_input(user_input, self.hass)
                entry_data = deepcopy(user_input)
                entry_data[H_CONF_LEGACY_LIGHT_NAME_HEURISTIC] = False
                entry_data[H_CONF_WEBHOOK_ID] = webhook.async_generate_id()
                self.hub = info["hub"]

                # Generate hub_id from initial token and store it
                hub_id = get_hub_short_id(self.hub)
                entry_data[H_CONF_HUB_ID] = hub_id

                # Set unique_id to prevent duplicate config entries
                await self.async_set_unique_id(hub_id)
                self._abort_if_unique_id_configured()

                placeholders: dict[str, Any] = {}
                for key in user_input:
                    if user_input[key] is not None and key in placeholders:
                        placeholders[key] = user_input[key]

                return self.async_create_entry(
                    title=info["label"],
                    data=entry_data,
                    description_placeholders=placeholders,
                )

            except ConnectionError:
                _LOGGER.exception("Connection error")
                errors["base"] = "cannot_connect"
            except InvalidToken:
                _LOGGER.exception("Invalid access token")
                errors["base"] = "invalid_access_token"
            except InvalidConfig:
                _LOGGER.exception("Invalid config")
                errors["base"] = "invalid_hub_config"
            except RequestError:
                _LOGGER.exception("Request error")
                errors["base"] = "request_error"
            except vol.Invalid:
                _LOGGER.exception("Invalid event URL")
                errors["base"] = "invalid_event_url"
            except CloudRequiresWebhook:
                errors["base"] = "cloud_requires_webhook"
            except NoPublicUrl:
                errors["base"] = "no_public_url"
            except Exception as e:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception: %s", e)
                errors["base"] = "unknown"

        if len(errors) == 0:
            form_errors = None
        else:
            form_errors = errors
            self.hub = None

        return self.async_show_form(
            step_id=ConfigStep.USER,
            data_schema=CONFIG_SCHEMA,
            errors=form_errors,
        )


class HubitatOptionsFlow(OptionsFlow):
    """Handle an options flow for Hubitat."""

    def __init__(self, config_entry: ConfigEntry):
        """Initialize an options flow."""
        # The config_entry property is provided by Home Assistant once the flow
        # is running; only a working copy of the options is kept here.
        self._options: dict[str, Any] = deepcopy(dict(config_entry.options))

    @property
    def options(self) -> dict[str, Any]:
        """Return the options being edited."""
        return self._options

    async def async_step_init(
        self, _user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle integration options."""
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle integration options."""
        entry = self.config_entry
        errors: dict[str, str] = {}

        _LOGGER.debug("Setting up entry with user input: %s", user_input)

        if user_input is not None:
            user_input = _flatten_sections(user_input)
            try:
                # Use new app_id/token if provided, otherwise fall back to existing
                app_id = user_input.get(H_CONF_APP_ID) or entry.data.get(H_CONF_APP_ID)
                access_token = user_input.get(CONF_ACCESS_TOKEN) or entry.data.get(
                    CONF_ACCESS_TOKEN
                )

                check_input: dict[str, str | None] = {
                    CONF_HOST: user_input[CONF_HOST],
                    H_CONF_APP_ID: app_id,
                    CONF_ACCESS_TOKEN: access_token,
                    H_CONF_SERVER_PORT: user_input.get(H_CONF_SERVER_PORT),
                    H_CONF_EVENT_URL: user_input.get(H_CONF_EVENT_URL),
                    H_CONF_SERVER_URL: user_input.get(H_CONF_SERVER_URL),
                    H_CONF_USE_EVENT_SERVER: user_input.get(H_CONF_USE_EVENT_SERVER),
                    H_CONF_SERVER_SSL_CERT: user_input.get(H_CONF_SERVER_SSL_CERT),
                    H_CONF_SERVER_SSL_KEY: user_input.get(H_CONF_SERVER_SSL_KEY),
                    H_CONF_SYNC_AREAS: user_input.get(H_CONF_SYNC_AREAS),
                    H_CONF_SYNC_DEVICES: user_input.get(H_CONF_SYNC_DEVICES),
                }

                _ = await _validate_input(check_input, self.hass)
                self.options[CONF_HOST] = user_input[CONF_HOST]
                self.options[H_CONF_SERVER_PORT] = user_input.get(H_CONF_SERVER_PORT)
                self.options[H_CONF_EVENT_URL] = user_input.get(H_CONF_EVENT_URL)
                self.options[H_CONF_SERVER_URL] = user_input.get(H_CONF_SERVER_URL)
                self.options[H_CONF_USE_EVENT_SERVER] = bool(
                    user_input.get(H_CONF_USE_EVENT_SERVER)
                )
                self.options[H_CONF_SERVER_SSL_CERT] = user_input.get(
                    H_CONF_SERVER_SSL_CERT
                )
                self.options[H_CONF_SERVER_SSL_KEY] = user_input.get(
                    H_CONF_SERVER_SSL_KEY
                )
                self.options[CONF_TEMPERATURE_UNIT] = user_input.get(
                    CONF_TEMPERATURE_UNIT
                )
                self.options[H_CONF_SYNC_DEVICES] = user_input.get(H_CONF_SYNC_DEVICES)
                self.options[H_CONF_SYNC_AREAS] = user_input.get(H_CONF_SYNC_AREAS)
                if H_CONF_HSM_ARM_MODES in user_input:
                    self.options[H_CONF_HSM_ARM_MODES] = user_input[
                        H_CONF_HSM_ARM_MODES
                    ]

                # Track if connection values changed (to update entry.data later)
                if user_input.get(H_CONF_APP_ID):
                    self.options[H_CONF_APP_ID] = user_input[H_CONF_APP_ID]
                if user_input.get(CONF_ACCESS_TOKEN):
                    self.options[CONF_ACCESS_TOKEN] = user_input[CONF_ACCESS_TOKEN]

                if user_input.get(H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES):
                    self._clear_device_type_overrides(
                        user_input[H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES]
                    )

                return self._async_create_entry()
            except ConnectionError:
                _LOGGER.exception("Connection error")
                errors["base"] = "cannot_connect"
            except InvalidToken:
                _LOGGER.exception("Invalid access token")
                errors["base"] = "invalid_access_token"
            except InvalidConfig:
                _LOGGER.exception("Invalid config")
                errors["base"] = "invalid_hub_config"
            except RequestError:
                _LOGGER.exception("Request error")
                errors["base"] = "request_error"
            except vol.Invalid:
                _LOGGER.exception("Invalid event URL")
                errors["base"] = "invalid_event_url"
            except CloudRequiresWebhook:
                errors["base"] = "cloud_requires_webhook"
            except NoPublicUrl:
                errors["base"] = "no_public_url"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        if len(errors) == 0:
            form_errors = None
        else:
            form_errors = errors
        overrides_section: dict[vol.Marker, Any] = {}
        if override_options := self._device_type_override_options():
            overrides_section[
                vol.Optional(H_SECTION_DEVICE_TYPE_OVERRIDES, default={})
            ] = section(
                vol.Schema(
                    {
                        vol.Optional(
                            H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES, default=[]
                        ): SelectSelector(
                            SelectSelectorConfig(
                                options=override_options,
                                multiple=True,
                                mode=SelectSelectorMode.LIST,
                            )
                        ),
                    }
                ),
                {"collapsed": True},
            )
        hsm_section: dict[vol.Marker, Any] = {}
        if self._hsm_supported():
            hsm_section[
                vol.Optional(
                    H_CONF_HSM_ARM_MODES,
                    default=[str(mode) for mode in get_hsm_arm_modes(entry)],
                )
            ] = SelectSelector(
                SelectSelectorConfig(
                    options=[str(mode) for mode in HsmArmMode],
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                    translation_key=H_CONF_HSM_ARM_MODES,
                )
            )
        use_event_server = bool(
            entry.options.get(
                H_CONF_USE_EVENT_SERVER,
                entry.data.get(H_CONF_USE_EVENT_SERVER, False),
            )
        )
        return self.async_show_form(
            step_id=ConfigStep.USER,
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_HOST,
                        default=entry.options.get(CONF_HOST, entry.data.get(CONF_HOST)),
                    ): str,
                    vol.Optional(
                        H_CONF_APP_ID,
                        description={
                            "suggested_value": entry.options.get(
                                H_CONF_APP_ID,
                                entry.data.get(H_CONF_APP_ID),
                            )
                            or ""
                        },
                    ): str,
                    vol.Optional(
                        CONF_ACCESS_TOKEN,
                        description={
                            "suggested_value": entry.options.get(
                                CONF_ACCESS_TOKEN,
                                entry.data.get(CONF_ACCESS_TOKEN),
                            )
                            or ""
                        },
                    ): str,
                    vol.Optional(
                        H_CONF_EVENT_URL,
                        description={
                            "suggested_value": entry.options.get(
                                H_CONF_EVENT_URL,
                                entry.data.get(H_CONF_EVENT_URL),
                            )
                            or ""
                        },
                    ): str,
                    vol.Optional(H_SECTION_EVENT_SERVER, default={}): section(
                        vol.Schema(
                            {
                                vol.Optional(
                                    H_CONF_USE_EVENT_SERVER, default=use_event_server
                                ): bool,
                                vol.Optional(
                                    H_CONF_SERVER_URL,
                                    description={
                                        "suggested_value": entry.options.get(
                                            H_CONF_SERVER_URL,
                                            entry.data.get(H_CONF_SERVER_URL),
                                        )
                                        or ""
                                    },
                                ): str,
                                vol.Optional(
                                    H_CONF_SERVER_PORT,
                                    description={
                                        "suggested_value": entry.options.get(
                                            H_CONF_SERVER_PORT,
                                            entry.data.get(H_CONF_SERVER_PORT),
                                        )
                                        or ""
                                    },
                                ): int,
                                vol.Optional(
                                    H_CONF_SERVER_SSL_CERT,
                                    description={
                                        "suggested_value": entry.options.get(
                                            H_CONF_SERVER_SSL_CERT,
                                            entry.data.get(H_CONF_SERVER_SSL_CERT),
                                        )
                                        or ""
                                    },
                                ): str,
                                vol.Optional(
                                    H_CONF_SERVER_SSL_KEY,
                                    description={
                                        "suggested_value": entry.options.get(
                                            H_CONF_SERVER_SSL_KEY,
                                            entry.data.get(H_CONF_SERVER_SSL_KEY),
                                        )
                                        or ""
                                    },
                                ): str,
                            }
                        ),
                        {"collapsed": not use_event_server},
                    ),
                    _temperature_unit_option(entry): SelectSelector(
                        SelectSelectorConfig(
                            options=[TEMP_F, TEMP_C],
                            mode=SelectSelectorMode.DROPDOWN,
                            translation_key="temperature_unit",
                        )
                    ),
                    vol.Optional(
                        H_CONF_SYNC_DEVICES,
                        default=entry.options.get(
                            H_CONF_SYNC_DEVICES,
                            entry.data.get(H_CONF_SYNC_DEVICES, False),
                        ),
                    ): bool,
                    vol.Optional(
                        H_CONF_SYNC_AREAS,
                        default=entry.options.get(
                            H_CONF_SYNC_AREAS,
                            entry.data.get(H_CONF_SYNC_AREAS),
                        )
                        or False,
                    ): bool,
                    **hsm_section,
                    **overrides_section,
                }
            ),
            errors=form_errors,
        )

    def _hsm_supported(self) -> bool:
        """Return True if the entry's hub is loaded and has HSM."""
        hub = get_domain_data(self.hass).get(self.config_entry.entry_id)
        return bool(hub and hub.hsm_supported)

    def _device_type_override_options(self) -> list[SelectOptionDict]:
        """Return a choice for each saved device type override.

        Each choice is labeled with the device's name and the type it's
        overridden to, such as "Kitchen dimmer (switch)".
        """
        entry = self.config_entry
        overrides = get_device_overrides(entry)
        if not overrides:
            return []

        hub_id = _entry_hub_id(entry)
        dreg = device_registry.async_get(self.hass)
        options: list[SelectOptionDict] = []

        for device_id, platform in overrides.items():
            identifiers = get_device_identifiers(hub_id, device_id)
            if hasattr(dreg, "async_get_device_by_identifier"):
                device = dreg.async_get_device_by_identifier(
                    next(iter(identifiers)), entry.entry_id
                )
            else:
                # Home Assistant versions before the identifier-scoped lookup was added.
                device = dreg.async_get_device(identifiers=identifiers)
            name = (device and (device.name_by_user or device.name)) or (
                f"Device {device_id}"
            )
            options.append(
                SelectOptionDict(value=device_id, label=f"{name} ({platform})")
            )

        return sorted(options, key=lambda option: option["label"].casefold())

    def _clear_device_type_overrides(self, device_ids: list[str]) -> None:
        """Remove device type overrides and the entities they created.

        Overrides could only be set by older versions of the integration, which
        offered "light" and "switch" overrides. Removing the overridden entities
        lets each device come back as its default entity when the entry reloads.
        """
        entry = self.config_entry
        overrides = dict(get_device_overrides(entry))
        hub_id = _entry_hub_id(entry)
        ereg = entity_registry.async_get(self.hass)

        for device_id in device_ids:
            platform = overrides.pop(device_id, None)
            if platform is None:
                continue
            for unique_id in _overridden_entity_unique_ids(hub_id, device_id, platform):
                entity_id = ereg.async_get_entity_id(platform, DOMAIN, unique_id)
                if entity_id is not None:
                    ereg.async_remove(entity_id)
                    _LOGGER.debug("Removed overridden entity %s", entity_id)
            _LOGGER.debug("Cleared %s override for device %s", platform, device_id)

        if overrides:
            self.options[H_CONF_DEVICE_TYPE_OVERRIDES] = overrides
        else:
            _ = self.options.pop(H_CONF_DEVICE_TYPE_OVERRIDES, None)

    def _async_create_entry(self) -> ConfigFlowResult:
        """Update connection data and create the options entry."""
        entry = self.config_entry
        new_data = {**entry.data}

        for key in (H_CONF_APP_ID, CONF_ACCESS_TOKEN):
            if self.options.get(key) and self.options[key] != entry.data.get(key):
                new_data[key] = self.options.pop(key)

        if new_data != entry.data:
            self.hass.config_entries.async_update_entry(entry, data=new_data)

        return self.async_create_entry(title="", data=self.options)


def _overridden_entity_unique_ids(
    hub_id: str, device_id: str, platform: str
) -> list[str]:
    """Return the unique IDs an override could have given a device's entity.

    A device overridden to a switch gets a power meter switch instead of a
    plain one when it can measure power.
    """
    unique_id = f"{hub_id}::{device_id}::{platform}"
    if platform == "switch":
        return [unique_id, f"{unique_id}::{SwitchType.POWER}"]
    return [unique_id]


class CloudRequiresWebhook(Exception):
    """A hub accessed through the Hubitat cloud can't use the event server."""


class NoPublicUrl(Exception):
    """A hub accessed through the Hubitat cloud has no way to reach HA."""


class ValidatedInput(TypedDict):
    label: str
    hub: HubitatHub


async def _validate_input(
    user_input: dict[str, Any], hass: HomeAssistant | None = None
) -> ValidatedInput:
    """Validate that the user input can create a working connection."""

    # data has the keys from CONFIG_SCHEMA with values provided by the user.
    host = cast(str, user_input[CONF_HOST])
    app_id = cast(str, user_input[H_CONF_APP_ID])
    token = cast(str, user_input[CONF_ACCESS_TOKEN])
    port: int | None = user_input.get(H_CONF_SERVER_PORT)
    # The base URL the hub uses to reach HA's webhook
    event_url: str | None = user_input.get(H_CONF_EVENT_URL)
    # The full URL the hub uses to reach the legacy event server
    server_url: str | None = user_input.get(H_CONF_SERVER_URL)

    if event_url:
        event_url = cv.url(event_url)
    if server_url:
        server_url = cv.url(server_url)

    if is_cloud_host(host):
        if user_input.get(H_CONF_USE_EVENT_SERVER):
            raise CloudRequiresWebhook()
        if hass is not None and not can_deliver_cloud_events(hass, event_url):
            raise NoPublicUrl()

    hub = HubitatHub(host, app_id, token, port=port, event_url=server_url)
    await hub.check_config()

    return {"label": f"Hubitat ({get_hub_short_id(hub)})", "hub": hub}
