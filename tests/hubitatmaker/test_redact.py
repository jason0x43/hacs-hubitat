import json

import pytest

from custom_components.hubitat.hubitatmaker.redact import (
    REDACTED,
    redact_attr_value,
    redact_command_arg,
    redact_device_info,
    redact_event,
    redact_path,
    redact_url,
)

CODES = '{"1":{"name":"Quinn","code":"1234"},"2":{"name":"Sam","code":"5678"}}'


def test_redact_event_hides_unlock_code() -> None:
    event = {
        "name": "lock",
        "value": "unlocked",
        "deviceId": "1",
        "data": '{"6":{"name":"Quinn","code":"1234"}}',
    }

    redacted = redact_event(event)

    assert "1234" not in str(redacted)
    assert json.loads(redacted["data"]) == {"6": {"name": "Quinn", "code": REDACTED}}
    # The original event is unchanged
    assert "1234" in event["data"]


def test_redact_event_hides_lock_codes_value() -> None:
    redacted = redact_event({"name": "lockCodes", "value": CODES, "deviceId": "1"})
    assert "1234" not in str(redacted)
    assert "5678" not in str(redacted)
    assert "Quinn" in str(redacted)


def test_redact_event_handles_wrapped_content() -> None:
    redacted = redact_event(
        {"content": {"name": "lock", "value": "locked", "data": CODES}}
    )
    assert "1234" not in str(redacted)


@pytest.mark.parametrize(
    "event",
    [
        {"name": "switch", "value": "on", "data": None},
        {"name": "lock", "value": "locked", "data": "not json"},
        "not a dict",
    ],
)
def test_redact_event_leaves_other_events(event: object) -> None:
    assert redact_event(event) == event


def test_redact_attr_value() -> None:
    assert "1234" not in str(redact_attr_value("lockCodes", CODES))
    assert redact_attr_value("lockCodes", "encrypted") == "encrypted"
    assert redact_attr_value("switch", "on") == "on"


def test_redact_device_info() -> None:
    info = {
        "id": "1",
        "attributes": [
            {"name": "lockCodes", "currentValue": CODES},
            {"name": "lock", "currentValue": "locked"},
        ],
    }
    redacted = redact_device_info(info)
    assert "1234" not in str(redacted)
    assert redacted["attributes"][1] == {"name": "lock", "currentValue": "locked"}


@pytest.mark.parametrize(
    ("command", "arg", "expected"),
    [
        ("setCode", "3,1234,Quinn", f"3,{REDACTED},Quinn"),
        ("setCode", "3,1234", f"3,{REDACTED}"),
        ("setCode", "3", "3"),
        ("deleteCode", "3", "3"),
        ("setLevel", 50, 50),
        ("on", None, None),
    ],
)
def test_redact_command_arg(
    command: str, arg: str | int | None, expected: object
) -> None:
    assert redact_command_arg(command, arg) == expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("devices/5/setCode/3,1234,Quinn", f"devices/5/setCode/3,{REDACTED},Quinn"),
        ("devices/5/setCode/3%2C1234", f"devices/5/setCode/3,{REDACTED}"),
        ("devices/5/lock", "devices/5/lock"),
        ("devices/5/setCode", "devices/5/setCode"),
    ],
)
def test_redact_path(path: str, expected: str) -> None:
    assert redact_path(path) == expected


def test_redact_url_drops_token_and_code() -> None:
    url = "http://hub/apps/api/7/devices/5/setCode/3,1234,Quinn?access_token=secret"
    redacted = redact_url(url)
    assert "secret" not in redacted
    assert "1234" not in redacted
    assert redacted == f"http://hub/apps/api/7/devices/5/setCode/3,{REDACTED},Quinn"
