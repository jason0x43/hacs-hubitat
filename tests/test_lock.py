from unittest.mock import Mock

import pytest

from custom_components.hubitat.hubitatmaker.const import DeviceAttribute
from custom_components.hubitat.hubitatmaker.types import Attribute


def test_normal_lock_codes() -> None:
    hub = Mock()
    hub.configure_mock(token="abc1235Qbxyz")

    device = Mock()
    device.configure_mock(
        attributes={
            DeviceAttribute.LOCK_CODES: Attribute(
                {
                    "name": DeviceAttribute.LOCK_CODES,
                    "currentValue": '{"1":{"name":"Test","code":"1234"}}',
                    "dataType": "JSON_OBJECT",
                    "unit": None,
                }
            )
        }
    )

    from custom_components.hubitat.lock import HubitatLock

    lock = HubitatLock(hub=hub, device=device)
    codes = lock.codes
    assert isinstance(codes, dict)
    assert codes["1"].get("name") == "Test"
    assert codes["1"].get("code") is None


def test_encrypted_lock_codes() -> None:
    hub = Mock()
    hub.configure_mock(token="abc1235Qbxyz")

    device = Mock()
    device.configure_mock(
        attributes={
            DeviceAttribute.LOCK_CODES: Attribute(
                {
                    "name": DeviceAttribute.LOCK_CODES,
                    "currentValue": "abc1235Qbxyz",
                    "dataType": "STRING",
                    "unit": None,
                }
            )
        }
    )

    from custom_components.hubitat.lock import HubitatLock

    lock = HubitatLock(hub=hub, device=device)

    # A lock with encrypted codes should return a string for the `codes`
    # property
    assert isinstance(lock.codes, str)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("locked", True),
        ("unlocked", False),
        ("unlocked with timeout", False),
        ("unknown", None),
        (None, None),
    ],
)
def test_is_locked_state(state: str | None, expected: bool | None) -> None:
    hub = Mock()
    hub.configure_mock(token="abc1235Qbxyz")

    attributes = {}
    if state is not None:
        attributes[DeviceAttribute.LOCK] = Attribute(
            {
                "name": DeviceAttribute.LOCK,
                "currentValue": state,
                "dataType": "ENUM",
                "unit": None,
            }
        )

    device = Mock()
    device.configure_mock(attributes=attributes)

    from custom_components.hubitat.lock import HubitatLock

    lock = HubitatLock(hub=hub, device=device)

    # An unknown state (e.g. a lock that jammed while locking) must not be
    # reported as unlocked
    assert lock.is_locked is expected


def _lock_device() -> Mock:
    device = Mock()
    device.configure_mock(id="1", name="Front Door", label="Front Door", attributes={})
    return device


def test_changed_by_follows_lock_operations() -> None:
    from custom_components.hubitat.hubitatmaker.types import Event
    from custom_components.hubitat.lock import HubitatLock

    hub = Mock()
    hub.configure_mock(token="abc1235Qbxyz")
    lock = HubitatLock(hub=hub, device=_lock_device())
    assert lock.changed_by is None

    lock.handle_event(
        Event({"deviceId": "1", "name": "lastCodeName", "value": "Quinn"})
    )
    lock.handle_event(
        Event(
            {
                "deviceId": "1",
                "name": "lock",
                "value": "unlocked",
                "type": "physical",
                "data": '{"6":{"name":"Quinn","code":"1234"}}',
            }
        )
    )
    assert lock.changed_by == "keypad - Quinn"
    assert "changed_by" in lock.state_attributes

    lock.handle_event(
        Event({"deviceId": "1", "name": "lock", "value": "locked", "type": "digital"})
    )
    assert lock.changed_by == "remote"

    # Other events leave it alone
    lock.handle_event(Event({"deviceId": "1", "name": "battery", "value": "50"}))
    assert lock.changed_by == "remote"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("last_state", "expected"),
    [
        ({"changed_by": "keypad - Quinn"}, "keypad - Quinn"),
        ({}, None),
        (None, None),
    ],
)
async def test_changed_by_is_restored(
    last_state: dict[str, str] | None, expected: str | None
) -> None:
    from unittest.mock import AsyncMock, patch

    from custom_components.hubitat.lock import HubitatLock
    from homeassistant.core import State

    hub = Mock()
    hub.configure_mock(token="abc1235Qbxyz")
    lock = HubitatLock(hub=hub, device=_lock_device())
    state = (
        None if last_state is None else State("lock.front_door", "locked", last_state)
    )

    with patch.object(lock, "async_get_last_state", AsyncMock(return_value=state)):
        await lock.async_added_to_hass()

    assert lock.changed_by == expected
