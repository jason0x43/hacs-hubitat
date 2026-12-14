from unittest.mock import Mock, patch

import pytest

from custom_components.hubitat.event import (
    HubitatButtonEventEntity,
    HubitatLockEventEntity,
)
from custom_components.hubitat.hubitatmaker.const import DeviceAttribute
from custom_components.hubitat.hubitatmaker.types import Attribute, Event
from homeassistant.components.event import EventDeviceClass


def test_button_event_entity_init():
    """Test that a button event entity can be initialized."""
    hub = Mock()
    hub.configure_mock(token="test-token")

    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Button",
        label="Test Button",
        attributes={
            DeviceAttribute.PUSHED: Attribute(
                {
                    "name": DeviceAttribute.PUSHED,
                    "currentValue": "1",
                    "dataType": "STRING",
                    "unit": None,
                }
            ),
            DeviceAttribute.HELD: Attribute(
                {
                    "name": DeviceAttribute.HELD,
                    "currentValue": "1",
                    "dataType": "STRING",
                    "unit": None,
                }
            ),
        },
    )

    entity = HubitatButtonEventEntity(button_id="1", hub=hub, device=device)

    assert entity._button_id == "1"
    assert entity.device_class == EventDeviceClass.BUTTON


def test_button_event_entity_device_class():
    """Test that button event entity has correct device class."""
    hub = Mock()
    hub.configure_mock(token="test-token")

    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Button",
        label="Test Button",
        attributes={
            DeviceAttribute.PUSHED: Attribute(
                {
                    "name": DeviceAttribute.PUSHED,
                    "currentValue": "2",
                    "dataType": "STRING",
                    "unit": None,
                }
            ),
        },
    )

    entity = HubitatButtonEventEntity(button_id="2", hub=hub, device=device)

    assert entity.device_class == EventDeviceClass.BUTTON


def test_button_event_entity_handles_matching_events():
    hub = Mock()
    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id",
        name="Test Button",
        label="Test Button",
        attributes={
            DeviceAttribute.PUSHED: Attribute(
                {
                    "name": DeviceAttribute.PUSHED,
                    "currentValue": "1",
                    "dataType": "STRING",
                    "unit": None,
                }
            )
        },
    )
    entity = HubitatButtonEventEntity(button_id="1", hub=hub, device=device)
    entity._attr_entity_registry_enabled_default = True
    entity.hass = Mock()

    with (
        patch.object(entity, "_trigger_event") as trigger_event,
        patch.object(entity, "async_write_ha_state") as write_state,
    ):
        entity.handle_event(
            Event({"deviceId": "test-id", "name": "pushed", "value": "1"})
        )
        trigger_event.assert_called_once_with("pushed")
        write_state.assert_called_once()

        trigger_event.reset_mock()
        entity.handle_event(
            Event({"deviceId": "test-id", "name": "unknown", "value": "1"})
        )
        entity.handle_event(
            Event({"deviceId": "test-id", "name": "pushed", "value": "2"})
        )
        trigger_event.assert_not_called()


@pytest.mark.asyncio
async def test_button_event_setup_entry():
    button = Mock()
    button.configure_mock(
        id="button",
        name="Button",
        label="Button",
        capabilities=(),
        attributes={
            DeviceAttribute.NUM_BUTTONS: Attribute(
                {
                    "name": DeviceAttribute.NUM_BUTTONS,
                    "currentValue": "2",
                    "dataType": "NUMBER",
                    "unit": None,
                }
            )
        },
    )
    no_buttons = Mock(attributes={}, capabilities=())
    lock = Mock(id="lock", label="Front Door", attributes={}, capabilities=("Lock",))
    hub = Mock(
        devices={"button": button, "other": no_buttons, "lock": lock},
        add_entities=Mock(),
    )
    add_entities = Mock()

    with patch("custom_components.hubitat.event.get_hub", return_value=hub):
        from custom_components.hubitat.event import async_setup_entry

        await async_setup_entry(Mock(), Mock(entry_id="entry"), add_entities)

    entities = add_entities.call_args.args[0]
    buttons = [e for e in entities if isinstance(e, HubitatButtonEventEntity)]
    locks = [e for e in entities if isinstance(e, HubitatLockEventEntity)]
    assert [entity._button_id for entity in buttons] == ["1", "2"]
    assert len(locks) == 1
    assert locks[0].event_types == ["locked", "unlocked"]
    hub.add_entities.assert_called_once_with(entities)


def test_lock_event_entity_fires_for_each_operation():
    hub = Mock()
    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id", name="Front Door", label="Front Door", attributes={}
    )
    entity = HubitatLockEventEntity(hub=hub, device=device)
    entity.hass = Mock()
    assert entity.name == "Lock Operation"

    with (
        patch.object(entity, "_trigger_event") as trigger_event,
        patch.object(entity, "async_write_ha_state") as write_state,
    ):
        entity.handle_event(
            Event({"deviceId": "test-id", "name": "lastCodeName", "value": "Quinn"})
        )
        trigger_event.assert_not_called()

        unlock_by_code = Event(
            {
                "deviceId": "test-id",
                "name": "lock",
                "value": "unlocked",
                "descriptionText": "Front Door was unlocked by Quinn",
                "type": "physical",
                "data": '{"6":{"name":"Quinn","code":"1234"}}',
            }
        )
        entity.handle_event(unlock_by_code)
        trigger_event.assert_called_once_with(
            "unlocked",
            {
                "method": "keypad",
                "code_name": "Quinn",
                "code_slot": 6,
                "hubitat_type": "physical",
                "description": "Front Door was unlocked by Quinn",
            },
        )
        write_state.assert_called_once()

        # A repeat operation fires again, without the earlier code name
        trigger_event.reset_mock()
        manual_unlock = Event(
            {
                "deviceId": "test-id",
                "name": "lock",
                "value": "unlocked",
                "type": "physical",
            }
        )
        entity.handle_event(manual_unlock)
        assert trigger_event.call_args.args[1]["method"] == "manual"
        assert trigger_event.call_args.args[1]["code_name"] is None


def test_event_entities_ignore_events_before_being_added():
    hub = Mock()
    hub.configure_mock(token="test-token")
    device = Mock()
    device.configure_mock(
        id="test-id", name="Front Door", label="Front Door", attributes={}
    )
    lock_entity = HubitatLockEventEntity(hub=hub, device=device)
    button_entity = HubitatButtonEventEntity(button_id="1", hub=hub, device=device)

    with (
        patch.object(lock_entity, "async_write_ha_state") as lock_write,
        patch.object(button_entity, "async_write_ha_state") as button_write,
    ):
        lock_entity.handle_event(
            Event(
                {
                    "deviceId": "test-id",
                    "name": "lock",
                    "value": "locked",
                    "type": "digital",
                }
            )
        )
        button_entity.handle_event(
            Event({"deviceId": "test-id", "name": "pushed", "value": "1"})
        )

    lock_write.assert_not_called()
    button_write.assert_not_called()
