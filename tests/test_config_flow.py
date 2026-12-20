from asyncio import Future
from collections.abc import Awaitable
from typing import Any
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import pytest

from custom_components.hubitat.compat import vol
from custom_components.hubitat.const import (
    H_CONF_APP_ID,
    H_CONF_HUB_ID,
    H_CONF_LEGACY_LIGHT_NAME_HEURISTIC,
    H_CONF_SERVER_PORT,
    H_CONF_SYNC_AREAS,
    H_CONF_SYNC_DEVICES,
    H_CONF_USE_EVENT_SERVER,
    H_CONF_WEBHOOK_ID,
    TEMP_C,
    TEMP_F,
)
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_HOST, CONF_TEMPERATURE_UNIT
from homeassistant.helpers.selector import SelectSelector, SelectSelectorMode


@patch("custom_components.hubitat.config_flow.HubitatHub")
@pytest.mark.asyncio
async def test_validate_input(HubitatHub: Mock) -> None:
    check_called = False

    def check_config() -> Awaitable[None]:
        nonlocal check_called
        check_called = True
        future: Future[None] = Future()
        future.set_result(None)
        return future

    HubitatHub.return_value.check_config = check_config

    from custom_components.hubitat import config_flow

    with pytest.raises(KeyError):
        _ = await config_flow._validate_input({})
    with pytest.raises(KeyError):
        _ = await config_flow._validate_input({"host": "host"})
    with pytest.raises(KeyError):
        _ = await config_flow._validate_input({"host": "host", "app_id": "app_id"})
    _ = await config_flow._validate_input(
        {
            "host": "host",
            "app_id": "app_id",
            "access_token": "token",
            "server_port": 0,
            "server_url": None,
        }
    )
    assert check_called


def test_new_config_defaults_to_synchronizing_devices() -> None:
    """New config entries opt into Maker API device synchronization."""
    from custom_components.hubitat.config_flow import CONFIG_SCHEMA

    config = CONFIG_SCHEMA(
        {
            CONF_HOST: "hub.local",
            H_CONF_APP_ID: "123",
            CONF_ACCESS_TOKEN: "token",
        }
    )

    assert config[H_CONF_SYNC_DEVICES] is True


def test_temperature_unit_uses_dropdown_selector() -> None:
    """Temperature unit selection is shown as a dropdown."""
    from custom_components.hubitat.config_flow import CONFIG_SCHEMA

    temperature_key = next(
        key for key in CONFIG_SCHEMA.schema if key.schema == CONF_TEMPERATURE_UNIT
    )
    selector = CONFIG_SCHEMA.schema[temperature_key]

    assert isinstance(selector, SelectSelector)
    assert selector.config["options"] == [TEMP_F, TEMP_C]
    assert selector.config["mode"] == SelectSelectorMode.DROPDOWN
    assert selector.config["translation_key"] == "temperature_unit"

    data = CONFIG_SCHEMA(
        {CONF_HOST: "hub.local", H_CONF_APP_ID: "123", CONF_ACCESS_TOKEN: "token"}
    )
    assert CONF_TEMPERATURE_UNIT not in data


def test_options_schema_keeps_saved_temperature_unit() -> None:
    """Prepopulate options with an explicit saved temperature unit only."""
    from custom_components.hubitat.config_flow import _temperature_unit_option

    entry = Mock()
    entry.data = {CONF_TEMPERATURE_UNIT: "F"}
    entry.options = {CONF_TEMPERATURE_UNIT: "C"}

    schema = vol.Schema({_temperature_unit_option(entry): str})

    assert schema({})[CONF_TEMPERATURE_UNIT] == "C"


@pytest.mark.asyncio
async def test_options_update_finishes_from_the_first_form() -> None:
    """Saving ordinary options does not enter device management steps."""
    from custom_components.hubitat.config_flow import HubitatOptionsFlow

    entry = Mock()
    entry.data = {
        CONF_HOST: "hub.local",
        H_CONF_APP_ID: "123",
        CONF_ACCESS_TOKEN: "old-token",
    }
    entry.options = {"device_type_overrides": {"6": "light"}}
    flow = HubitatOptionsFlow(entry)
    flow.hass = Mock()
    user_input: dict[str, Any] = {
        CONF_HOST: "hub.local",
        H_CONF_APP_ID: "",
        CONF_ACCESS_TOKEN: "new-token",
        H_CONF_SERVER_PORT: None,
        "event_url": None,
        "server_url": None,
        "server_ssl_cert": None,
        "server_ssl_key": None,
        CONF_TEMPERATURE_UNIT: "F",
        H_CONF_SYNC_DEVICES: False,
        H_CONF_SYNC_AREAS: False,
    }

    with (
        patch("custom_components.hubitat.config_flow._validate_input", AsyncMock()),
        patch.object(
            HubitatOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ),
        patch.object(
            flow, "async_create_entry", return_value={"type": "create_entry"}
        ) as create_entry,
    ):
        result = await flow.async_step_user(user_input)

    assert result == {"type": "create_entry"}
    flow.hass.config_entries.async_update_entry.assert_called_once()
    create_entry.assert_called_once_with(
        title="",
        data={
            CONF_HOST: "hub.local",
            H_CONF_SERVER_PORT: None,
            "event_url": None,
            "server_url": None,
            H_CONF_USE_EVENT_SERVER: False,
            "server_ssl_cert": None,
            "server_ssl_key": None,
            CONF_TEMPERATURE_UNIT: "F",
            H_CONF_SYNC_DEVICES: False,
            H_CONF_SYNC_AREAS: False,
            "device_type_overrides": {"6": "light"},
        },
    )


@pytest.mark.asyncio
async def test_async_migrate_entry_v1_to_v2() -> None:
    """Test migration from config entry version 1 to version 2."""
    from custom_components.hubitat import async_migrate_entry

    # Create a mock config entry at version 1
    mock_entry = Mock()
    mock_entry.version = 1
    mock_entry.minor_version = 1
    mock_entry.data = {
        CONF_ACCESS_TOKEN: "abcd1234efgh5678",
        H_CONF_APP_ID: "123",
    }
    mock_entry.options = {}

    # Create a mock hass
    mock_hass = Mock()
    mock_hass.config_entries = Mock()
    mock_hass.config_entries.async_update_entry = Mock()

    # Run migration
    result = await async_migrate_entry(mock_hass, mock_entry)

    # Verify migration succeeded
    assert result is True

    # Verify async_update_entry was called with correct args
    mock_hass.config_entries.async_update_entry.assert_called_once()
    call_args = mock_hass.config_entries.async_update_entry.call_args

    # Check the new data includes hub_id
    new_data = call_args.kwargs["data"]
    assert H_CONF_HUB_ID in new_data
    assert new_data[H_CONF_HUB_ID] == "abcd1234"  # First 8 chars of token

    # Check version was updated
    assert call_args.kwargs["version"] == 2
    assert call_args.kwargs["minor_version"] == 4
    assert new_data[H_CONF_LEGACY_LIGHT_NAME_HEURISTIC] is True
    assert new_data[H_CONF_WEBHOOK_ID]

    # Check unique_id was set
    assert call_args.kwargs["unique_id"] == "abcd1234"


@pytest.mark.asyncio
async def test_async_migrate_entry_no_token() -> None:
    """Test migration fails gracefully when no token is present."""
    from custom_components.hubitat import async_migrate_entry

    mock_entry = Mock()
    mock_entry.version = 1
    mock_entry.minor_version = 1
    mock_entry.data = {
        H_CONF_APP_ID: "123",
        # No access token
    }
    mock_entry.options = {}

    mock_hass = Mock()
    mock_hass.config_entries = Mock()
    mock_hass.config_entries.async_update_entry = Mock()

    result = await async_migrate_entry(mock_hass, mock_entry)

    # Migration should fail without a token
    assert result is False


@pytest.mark.asyncio
async def test_async_migrate_entry_preserves_existing_unique_id() -> None:
    """A minor migration must not clear the existing config entry unique ID."""
    from custom_components.hubitat import async_migrate_entry

    mock_entry = Mock()
    mock_entry.version = 2
    mock_entry.minor_version = 1
    mock_entry.data = {CONF_ACCESS_TOKEN: "token"}
    mock_entry.options = {}
    mock_hass = Mock()
    mock_hass.config_entries.async_update_entry = Mock()

    assert await async_migrate_entry(mock_hass, mock_entry) is True
    assert (
        "unique_id" not in mock_hass.config_entries.async_update_entry.call_args.kwargs
    )


@pytest.mark.asyncio
async def test_migrate_entity_unique_ids() -> None:
    """Test entity unique ID migration from token-hash format to hub-id format."""
    from custom_components.hubitat.hub import _migrate_entity_unique_ids
    from custom_components.hubitat.util import get_token_hash

    # Create mock entity registry
    mock_ereg = Mock()
    old_token = "abcd1234efgh5678"
    old_hash = get_token_hash(old_token)
    hub_id = "abcd1234"

    # Create mock entities - one with old format, one with new format
    mock_entity_old = Mock()
    mock_entity_old.unique_id = f"{old_hash}::42"

    mock_entity_new = Mock()
    mock_entity_new.unique_id = f"{hub_id}::99"

    mock_entity_other = Mock()
    mock_entity_other.unique_id = "some_other_format"

    mock_entity_int = Mock()
    mock_entity_int.unique_id = 42

    mock_ereg.entities = {
        "sensor.temp": mock_entity_old,
        "switch.light": mock_entity_new,
        "binary_sensor.motion": mock_entity_other,
        "sensor.int_id": mock_entity_int,
    }
    mock_ereg.async_update_entity = Mock()

    mock_hass = Mock()

    with patch(
        "custom_components.hubitat.hub.entity_registry.async_get",
        return_value=mock_ereg,
    ):
        _migrate_entity_unique_ids(mock_hass, hub_id, old_token)

    # Only the old format entity should be updated
    mock_ereg.async_update_entity.assert_called_once_with(
        "sensor.temp", new_unique_id=f"{hub_id}::42"
    )


def test_hub_id_with_stored_hub_id() -> None:
    """Test Hub.id returns stored hub_id when available."""
    from custom_components.hubitat.hub import Hub

    mock_entry = Mock()
    mock_entry.data = {
        H_CONF_HUB_ID: "stored_id",
        H_CONF_APP_ID: "123",
        CONF_ACCESS_TOKEN: "token123abc",
    }
    mock_entry.options = {}

    mock_hubitat_hub = Mock()
    mock_hubitat_hub.token = "token123abc"

    # Create Hub instance directly (bypassing factory method)
    with patch.object(Hub, "__init__", lambda self, *args, **kwargs: None):
        hub = Hub.__new__(Hub)
        hub.config_entry = mock_entry
        hub._hub = mock_hubitat_hub

    assert hub.id == "stored_id"


def test_hub_id_fallback_to_token() -> None:
    """Test Hub.id falls back to token-derived ID when hub_id not stored."""
    from custom_components.hubitat.hub import Hub

    mock_entry = Mock()
    mock_entry.data = {
        # No H_CONF_HUB_ID
        H_CONF_APP_ID: "123",
        CONF_ACCESS_TOKEN: "token123abc",
    }
    mock_entry.options = {}

    mock_hubitat_hub = Mock()
    mock_hubitat_hub.token = "token123abc"

    with patch.object(Hub, "__init__", lambda self, *args, **kwargs: None):
        hub = Hub.__new__(Hub)
        hub.config_entry = mock_entry
        hub._hub = mock_hubitat_hub

    # Should return first 8 chars of token
    assert hub.id == "token123"


def test_get_hub_device_id_uses_hub_id() -> None:
    """Test get_hub_device_id uses hub.id property."""
    from custom_components.hubitat.util import get_hub_device_id

    mock_hub = Mock()
    mock_hub.id = "my_hub_id"

    result = get_hub_device_id(mock_hub, "device_42")
    assert result == "my_hub_id::device_42"

    mock_device = Mock()
    mock_device.id = "device_99"
    result = get_hub_device_id(mock_hub, mock_device)
    assert result == "my_hub_id::device_99"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("data", "options", "use_event_server"),
    [
        ({}, {}, False),
        ({H_CONF_SERVER_PORT: 0}, {H_CONF_SERVER_PORT: None}, False),
        ({H_CONF_SERVER_PORT: 12345}, {}, True),
        ({}, {"server_url": "http://10.0.0.2:12345"}, True),
        ({"server_ssl_cert": "/ssl/cert.pem"}, {}, True),
    ],
)
async def test_migration_enables_webhook_unless_server_was_customized(
    data: dict[str, Any], options: dict[str, Any], use_event_server: bool
) -> None:
    """Entries move to webhook delivery unless they customized the event server."""
    from custom_components.hubitat import async_migrate_entry

    mock_entry = Mock()
    mock_entry.version = 2
    mock_entry.minor_version = 2
    mock_entry.data = {CONF_ACCESS_TOKEN: "token", **data}
    mock_entry.options = options
    mock_hass = Mock()
    mock_hass.config_entries.async_update_entry = Mock()

    assert await async_migrate_entry(mock_hass, mock_entry) is True

    kwargs = mock_hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["minor_version"] == 4
    assert len(kwargs["data"][H_CONF_WEBHOOK_ID]) == 64
    assert kwargs["data"][H_CONF_USE_EVENT_SERVER] is use_event_server
    # A legacy server URL stays where the event server reads it
    assert kwargs["options"] == options


@pytest.mark.asyncio
async def test_migration_keeps_existing_webhook_id() -> None:
    """Entries that already have a webhook keep it."""
    from custom_components.hubitat import async_migrate_entry

    data = {
        CONF_ACCESS_TOKEN: "token",
        H_CONF_WEBHOOK_ID: "hook-id",
        H_CONF_USE_EVENT_SERVER: False,
    }
    mock_entry = Mock()
    mock_entry.version = 2
    mock_entry.minor_version = 3
    mock_entry.data = data
    mock_entry.options = {}
    mock_hass = Mock()

    assert await async_migrate_entry(mock_hass, mock_entry) is True
    kwargs = mock_hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["minor_version"] == 4
    assert kwargs["data"] == data
    assert kwargs["options"] == {}


@pytest.mark.asyncio
async def test_migration_leaves_current_entries_alone() -> None:
    from custom_components.hubitat import async_migrate_entry

    mock_entry = Mock()
    mock_entry.version = 2
    mock_entry.minor_version = 4
    mock_entry.data = {CONF_ACCESS_TOKEN: "token", H_CONF_WEBHOOK_ID: "hook-id"}
    mock_entry.options = {"server_url": "http://10.0.0.2:8123"}
    mock_hass = Mock()

    assert await async_migrate_entry(mock_hass, mock_entry) is True
    mock_hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("data", "options", "expected_data", "expected_options"),
    [
        # Webhook base URL saved by a pre-release 0.12 options flow
        (
            {H_CONF_USE_EVENT_SERVER: False},
            {"server_url": "http://10.0.0.2:8123", H_CONF_USE_EVENT_SERVER: False},
            {H_CONF_USE_EVENT_SERVER: False},
            {"event_url": "http://10.0.0.2:8123", H_CONF_USE_EVENT_SERVER: False},
        ),
        # Webhook base URL saved by a pre-release 0.12 config flow
        (
            {"server_url": "http://10.0.0.2:8123", H_CONF_USE_EVENT_SERVER: False},
            {},
            {"event_url": "http://10.0.0.2:8123", H_CONF_USE_EVENT_SERVER: False},
            {},
        ),
        # Legacy event server URLs stay put
        (
            {H_CONF_USE_EVENT_SERVER: False},
            {"server_url": "http://10.0.0.2:12345", H_CONF_USE_EVENT_SERVER: True},
            {H_CONF_USE_EVENT_SERVER: False},
            {"server_url": "http://10.0.0.2:12345", H_CONF_USE_EVENT_SERVER: True},
        ),
        # An event_url that's already set wins
        (
            {H_CONF_USE_EVENT_SERVER: False},
            {"server_url": "http://10.0.0.2:12345", "event_url": "http://ha:8123"},
            {H_CONF_USE_EVENT_SERVER: False},
            {"server_url": "http://10.0.0.2:12345", "event_url": "http://ha:8123"},
        ),
    ],
)
async def test_migration_moves_webhook_base_url_to_event_url(
    data: dict[str, Any],
    options: dict[str, Any],
    expected_data: dict[str, Any],
    expected_options: dict[str, Any],
) -> None:
    from custom_components.hubitat import async_migrate_entry

    base = {CONF_ACCESS_TOKEN: "token", H_CONF_WEBHOOK_ID: "hook-id"}
    mock_entry = Mock()
    mock_entry.version = 2
    mock_entry.minor_version = 3
    mock_entry.data = {**base, **data}
    mock_entry.options = options
    mock_hass = Mock()

    assert await async_migrate_entry(mock_hass, mock_entry) is True
    kwargs = mock_hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["minor_version"] == 4
    assert kwargs["data"] == {**base, **expected_data}
    assert kwargs["options"] == expected_options


CLOUD_HOST = "https://cloud.hubitat.com/api/abc-123/apps/123"


@patch("custom_components.hubitat.config_flow.HubitatHub")
@pytest.mark.asyncio
async def test_validate_input_rejects_event_server_for_cloud_hub(
    HubitatHub: Mock,
) -> None:
    HubitatHub.return_value.check_config = AsyncMock()
    from custom_components.hubitat import config_flow

    with pytest.raises(config_flow.CloudRequiresWebhook):
        _ = await config_flow._validate_input(
            {
                CONF_HOST: CLOUD_HOST,
                H_CONF_APP_ID: "123",
                CONF_ACCESS_TOKEN: "token",
                H_CONF_USE_EVENT_SERVER: True,
            },
            Mock(),
        )


@patch("custom_components.hubitat.config_flow.HubitatHub")
@pytest.mark.asyncio
async def test_validate_input_requires_a_public_url_for_cloud_hub(
    HubitatHub: Mock,
) -> None:
    HubitatHub.return_value.check_config = AsyncMock()
    from custom_components.hubitat import config_flow

    user_input = {
        CONF_HOST: CLOUD_HOST,
        H_CONF_APP_ID: "123",
        CONF_ACCESS_TOKEN: "token",
    }

    with (
        patch.object(config_flow, "can_deliver_cloud_events", return_value=False),
        pytest.raises(config_flow.NoPublicUrl),
    ):
        _ = await config_flow._validate_input(user_input, Mock())

    with patch.object(config_flow, "can_deliver_cloud_events", return_value=True):
        _ = await config_flow._validate_input(user_input, Mock())


@patch("custom_components.hubitat.config_flow.HubitatHub")
@pytest.mark.asyncio
async def test_config_flow_creates_entry_with_webhook_id(HubitatHub: Mock) -> None:
    HubitatHub.return_value.check_config = AsyncMock()
    HubitatHub.return_value.token = "abcd1234efgh"
    from custom_components.hubitat import config_flow

    flow = config_flow.HubitatConfigFlow()
    flow.hass = Mock()
    with (
        patch.object(flow, "async_set_unique_id", AsyncMock()),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(
            flow, "async_create_entry", return_value={"type": "create_entry"}
        ) as create_entry,
    ):
        _ = await flow.async_step_user(
            {
                CONF_HOST: "10.0.1.2",
                H_CONF_APP_ID: "123",
                CONF_ACCESS_TOKEN: "abcd1234efgh",
                H_CONF_USE_EVENT_SERVER: False,
            }
        )

    data = create_entry.call_args.kwargs["data"]
    assert len(data[H_CONF_WEBHOOK_ID]) == 64
    assert data[H_CONF_USE_EVENT_SERVER] is False


def _section_key(schema: vol.Schema) -> Any:
    from custom_components.hubitat.const import H_SECTION_EVENT_SERVER

    return next(key for key in schema.schema if key.schema == H_SECTION_EVENT_SERVER)


def test_config_schema_groups_event_server_fields_in_collapsed_section() -> None:
    """The legacy event server fields are in a section that starts collapsed."""
    from custom_components.hubitat.config_flow import CONFIG_SCHEMA
    from custom_components.hubitat.const import H_SECTION_EVENT_SERVER
    from homeassistant.data_entry_flow import section

    event_server = CONFIG_SCHEMA.schema[_section_key(CONFIG_SCHEMA)]
    assert isinstance(event_server, section)
    assert event_server.options["collapsed"] is True
    assert {key.schema for key in event_server.schema.schema} == {
        H_CONF_USE_EVENT_SERVER,
        "server_url",
        H_CONF_SERVER_PORT,
        "server_ssl_cert",
        "server_ssl_key",
    }
    top_level = {key.schema for key in CONFIG_SCHEMA.schema}
    assert H_CONF_SERVER_PORT not in top_level
    assert "server_url" not in top_level
    assert "event_url" in top_level

    data = CONFIG_SCHEMA(
        {CONF_HOST: "hub.local", H_CONF_APP_ID: "123", CONF_ACCESS_TOKEN: "token"}
    )
    assert data[H_SECTION_EVENT_SERVER] == {H_CONF_USE_EVENT_SERVER: False}


@patch("custom_components.hubitat.config_flow.HubitatHub")
@pytest.mark.asyncio
async def test_config_flow_stores_section_values_at_top_level(
    HubitatHub: Mock,
) -> None:
    HubitatHub.return_value.check_config = AsyncMock()
    HubitatHub.return_value.token = "abcd1234efgh"
    from custom_components.hubitat import config_flow
    from custom_components.hubitat.const import H_SECTION_EVENT_SERVER

    flow = config_flow.HubitatConfigFlow()
    flow.hass = Mock()
    with (
        patch.object(flow, "async_set_unique_id", AsyncMock()),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(
            flow, "async_create_entry", return_value={"type": "create_entry"}
        ) as create_entry,
    ):
        _ = await flow.async_step_user(
            {
                CONF_HOST: "10.0.1.2",
                H_CONF_APP_ID: "123",
                CONF_ACCESS_TOKEN: "abcd1234efgh",
                H_SECTION_EVENT_SERVER: {
                    H_CONF_USE_EVENT_SERVER: True,
                    H_CONF_SERVER_PORT: 12345,
                },
            }
        )

    data = create_entry.call_args.kwargs["data"]
    assert H_SECTION_EVENT_SERVER not in data
    assert data[H_CONF_USE_EVENT_SERVER] is True
    assert data[H_CONF_SERVER_PORT] == 12345


@pytest.mark.asyncio
@pytest.mark.parametrize("use_event_server", [False, True])
async def test_options_section_is_expanded_when_event_server_is_used(
    use_event_server: bool,
) -> None:
    from custom_components.hubitat.config_flow import HubitatOptionsFlow

    entry = Mock()
    entry.data = {
        CONF_HOST: "hub.local",
        H_CONF_APP_ID: "123",
        CONF_ACCESS_TOKEN: "token",
        H_CONF_USE_EVENT_SERVER: use_event_server,
        H_CONF_SERVER_PORT: 12345,
    }
    entry.options = {}
    flow = HubitatOptionsFlow(entry)
    flow.hass = Mock()

    with (
        patch.object(
            HubitatOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ),
        patch.object(flow, "async_show_form") as show_form,
    ):
        _ = await flow.async_step_user()

    schema = show_form.call_args.kwargs["data_schema"]
    event_server = schema.schema[_section_key(schema)]
    assert event_server.options["collapsed"] is not use_event_server
    assert event_server.schema({})[H_CONF_USE_EVENT_SERVER] is use_event_server


@pytest.mark.asyncio
async def test_options_flow_stores_section_values_at_top_level() -> None:
    from custom_components.hubitat.config_flow import HubitatOptionsFlow
    from custom_components.hubitat.const import H_SECTION_EVENT_SERVER

    entry = Mock()
    entry.data = {CONF_HOST: "hub.local", H_CONF_APP_ID: "123", CONF_ACCESS_TOKEN: "t"}
    entry.options = {}
    flow = HubitatOptionsFlow(entry)
    flow.hass = Mock()

    with (
        patch(
            "custom_components.hubitat.config_flow._validate_input", AsyncMock()
        ) as validate,
        patch.object(
            HubitatOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ),
        patch.object(
            flow, "async_create_entry", return_value={"type": "create_entry"}
        ) as create_entry,
    ):
        _ = await flow.async_step_user(
            {
                CONF_HOST: "hub.local",
                H_SECTION_EVENT_SERVER: {
                    H_CONF_USE_EVENT_SERVER: True,
                    H_CONF_SERVER_PORT: 12345,
                },
            }
        )

    assert validate.call_args.args[0][H_CONF_USE_EVENT_SERVER] is True
    data = create_entry.call_args.kwargs["data"]
    assert H_SECTION_EVENT_SERVER not in data
    assert data[H_CONF_USE_EVENT_SERVER] is True
    assert data[H_CONF_SERVER_PORT] == 12345


def _override_section_key(schema: vol.Schema) -> vol.Marker | None:
    from custom_components.hubitat.const import H_SECTION_DEVICE_TYPE_OVERRIDES

    return next(
        (key for key in schema.schema if key.schema == H_SECTION_DEVICE_TYPE_OVERRIDES),
        None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("has_overrides", [False, True])
@pytest.mark.parametrize("legacy_lookup", [False, True])
async def test_options_show_override_section_only_when_saved(
    has_overrides: bool,
    legacy_lookup: bool,
) -> None:
    from custom_components.hubitat.config_flow import HubitatOptionsFlow
    from custom_components.hubitat.const import (
        DOMAIN,
        H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES,
        H_CONF_DEVICE_TYPE_OVERRIDES,
    )

    entry = Mock()
    entry.data = {
        CONF_HOST: "hub.local",
        H_CONF_APP_ID: "123",
        CONF_ACCESS_TOKEN: "token",
        H_CONF_HUB_ID: "abc12345",
    }
    entry.options = (
        {H_CONF_DEVICE_TYPE_OVERRIDES: {"6": "switch", "7": "light", "8": "light"}}
        if has_overrides
        else {}
    )
    flow = HubitatOptionsFlow(entry)
    flow.hass = Mock()

    def device_entry(name: str, name_by_user: str | None = None) -> Mock:
        # Mock(name=...) names the mock itself, so set the attribute afterward.
        device = Mock(name_by_user=name_by_user)
        device.name = name
        return device

    devices = {
        (DOMAIN, "abc12345:6"): device_entry("Kitchen dimmer"),
        (DOMAIN, "abc12345:7"): device_entry("Plug", name_by_user="Porch lamp"),
    }
    if legacy_lookup:
        # Home Assistant versions without async_get_device_by_identifier
        dreg = Mock(spec=["async_get_device"])
        dreg.async_get_device.side_effect = lambda identifiers: devices.get(
            next(iter(identifiers))
        )
    else:
        dreg = Mock(spec=["async_get_device_by_identifier"])
        dreg.async_get_device_by_identifier.side_effect = (
            lambda identifier, config_entry_id: (
                devices.get(identifier) if config_entry_id == entry.entry_id else None
            )
        )

    with (
        patch(
            "custom_components.hubitat.config_flow.device_registry.async_get",
            return_value=dreg,
        ),
        patch.object(
            HubitatOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ),
        patch.object(flow, "async_show_form") as show_form,
    ):
        _ = await flow.async_step_user()

    schema = show_form.call_args.kwargs["data_schema"]
    section_key = _override_section_key(schema)
    if not has_overrides:
        assert section_key is None
        return

    assert section_key is not None
    overrides = schema.schema[section_key]
    assert overrides.options["collapsed"] is True
    assert overrides.schema({})[H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES] == []

    selector_key = next(iter(overrides.schema.schema))
    selector = overrides.schema.schema[selector_key]
    assert isinstance(selector, SelectSelector)
    assert selector.config["multiple"] is True
    assert selector.config["options"] == [
        {"value": "8", "label": "Device 8 (light)"},
        {"value": "6", "label": "Kitchen dimmer (switch)"},
        {"value": "7", "label": "Porch lamp (light)"},
    ]


@pytest.mark.asyncio
async def test_options_clear_selected_overrides_and_their_entities() -> None:
    from custom_components.hubitat.config_flow import HubitatOptionsFlow
    from custom_components.hubitat.const import (
        DOMAIN,
        H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES,
        H_CONF_DEVICE_TYPE_OVERRIDES,
        H_SECTION_DEVICE_TYPE_OVERRIDES,
    )

    entry = Mock()
    entry.data = {
        CONF_HOST: "hub.local",
        H_CONF_APP_ID: "123",
        CONF_ACCESS_TOKEN: "token",
        H_CONF_HUB_ID: "abc12345",
    }
    entry.options = {
        H_CONF_DEVICE_TYPE_OVERRIDES: {
            "6": "switch",
            "7": "light",
            "8": "switch",
            "9": "switch",
        }
    }
    flow = HubitatOptionsFlow(entry)
    flow.hass = Mock()

    registered = {
        ("switch", "abc12345::6::switch"): "switch.dimmer",
        ("light", "abc12345::7::light"): None,
        # A device that measures power gets a power meter switch.
        ("switch", "abc12345::9::switch::power_meter"): "switch.plug",
    }
    ereg = Mock()
    ereg.async_get_entity_id.side_effect = lambda domain, platform, unique_id: (
        registered.get((domain, unique_id)) if platform == DOMAIN else None
    )

    with (
        patch("custom_components.hubitat.config_flow._validate_input", AsyncMock()),
        patch(
            "custom_components.hubitat.config_flow.entity_registry.async_get",
            return_value=ereg,
        ),
        patch.object(
            HubitatOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ),
        patch.object(
            flow, "async_create_entry", return_value={"type": "create_entry"}
        ) as create_entry,
    ):
        _ = await flow.async_step_user(
            {
                CONF_HOST: "hub.local",
                H_SECTION_DEVICE_TYPE_OVERRIDES: {
                    H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES: ["6", "7", "9"]
                },
            }
        )

    assert [call.args[0] for call in ereg.async_remove.call_args_list] == [
        "switch.dimmer",
        "switch.plug",
    ]
    data = create_entry.call_args.kwargs["data"]
    assert data[H_CONF_DEVICE_TYPE_OVERRIDES] == {"8": "switch"}
    assert H_SECTION_DEVICE_TYPE_OVERRIDES not in data
    assert H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES not in data
    assert entry.options[H_CONF_DEVICE_TYPE_OVERRIDES] == {
        "6": "switch",
        "7": "light",
        "8": "switch",
        "9": "switch",
    }


@pytest.mark.asyncio
async def test_options_clearing_every_override_removes_the_option() -> None:
    from custom_components.hubitat.config_flow import HubitatOptionsFlow
    from custom_components.hubitat.const import (
        H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES,
        H_CONF_DEVICE_TYPE_OVERRIDES,
        H_SECTION_DEVICE_TYPE_OVERRIDES,
    )

    entry = Mock()
    entry.data = {CONF_HOST: "hub.local", H_CONF_APP_ID: "123", CONF_ACCESS_TOKEN: "t"}
    entry.options = {H_CONF_DEVICE_TYPE_OVERRIDES: {"6": "switch"}}
    flow = HubitatOptionsFlow(entry)
    flow.hass = Mock()
    ereg = Mock()
    ereg.async_get_entity_id.return_value = None

    with (
        patch("custom_components.hubitat.config_flow._validate_input", AsyncMock()),
        patch(
            "custom_components.hubitat.config_flow.entity_registry.async_get",
            return_value=ereg,
        ),
        patch.object(
            HubitatOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ),
        patch.object(
            flow, "async_create_entry", return_value={"type": "create_entry"}
        ) as create_entry,
    ):
        _ = await flow.async_step_user(
            {
                CONF_HOST: "hub.local",
                H_SECTION_DEVICE_TYPE_OVERRIDES: {
                    H_CONF_CLEAR_DEVICE_TYPE_OVERRIDES: ["6"]
                },
            }
        )

    # The entity's unique ID uses the token-derived hub ID when none is stored.
    assert [call.args for call in ereg.async_get_entity_id.call_args_list] == [
        ("switch", "hubitat", "t::6::switch"),
        ("switch", "hubitat", "t::6::switch::power_meter"),
    ]
    assert H_CONF_DEVICE_TYPE_OVERRIDES not in create_entry.call_args.kwargs["data"]


def _options_flow_with_hub(entry: Mock, hsm_supported: bool | None) -> Any:
    from custom_components.hubitat.config_flow import HubitatOptionsFlow
    from custom_components.hubitat.const import DOMAIN

    flow = HubitatOptionsFlow(entry)
    hubs = {} if hsm_supported is None else {"entry": Mock(hsm_supported=hsm_supported)}
    flow.hass = Mock(data={DOMAIN: hubs})
    return flow


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("hsm_supported", "options", "expected"),
    [
        (None, {}, None),
        (False, {}, None),
        (True, {}, ["away", "home", "night"]),
        (True, {"hsm_arm_modes": ["night", "away"]}, ["away", "night"]),
    ],
)
async def test_options_show_hsm_arm_modes_only_with_hsm(
    hsm_supported: bool | None,
    options: dict[str, Any],
    expected: list[str] | None,
) -> None:
    from custom_components.hubitat.config_flow import HubitatOptionsFlow

    entry = Mock(entry_id="entry")
    entry.data = {CONF_HOST: "hub.local", H_CONF_APP_ID: "123", CONF_ACCESS_TOKEN: "t"}
    entry.options = options
    flow = _options_flow_with_hub(entry, hsm_supported)

    with (
        patch.object(
            HubitatOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ),
        patch.object(flow, "async_show_form") as show_form,
    ):
        _ = await flow.async_step_user()

    schema = show_form.call_args.kwargs["data_schema"]
    key = next((k for k in schema.schema if k.schema == "hsm_arm_modes"), None)
    if expected is None:
        assert key is None
        return

    assert key is not None
    assert key.default() == expected
    selector = schema.schema[key]
    assert isinstance(selector, SelectSelector)
    assert selector.config["multiple"] is True
    assert selector.config["options"] == ["away", "home", "night"]


@pytest.mark.asyncio
async def test_options_flow_saves_hsm_arm_modes() -> None:
    from custom_components.hubitat.config_flow import HubitatOptionsFlow

    entry = Mock(entry_id="entry")
    entry.data = {CONF_HOST: "hub.local", H_CONF_APP_ID: "123", CONF_ACCESS_TOKEN: "t"}
    entry.options = {}
    flow = _options_flow_with_hub(entry, True)

    with (
        patch("custom_components.hubitat.config_flow._validate_input", AsyncMock()),
        patch.object(
            HubitatOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ),
        patch.object(
            flow, "async_create_entry", return_value={"type": "create_entry"}
        ) as create_entry,
    ):
        _ = await flow.async_step_user(
            {CONF_HOST: "hub.local", "hsm_arm_modes": ["away", "night"]}
        )

    data = create_entry.call_args.kwargs["data"]
    assert data["hsm_arm_modes"] == ["away", "night"]
