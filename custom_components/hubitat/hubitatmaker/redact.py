"""Hide lock codes in values that are logged."""

import json
from typing import Any, cast
from urllib.parse import unquote, urlsplit, urlunsplit

from .const import DeviceAttribute, DeviceCommand

REDACTED = "[redacted]"


def redact_codes(value: Any) -> Any:
    """Return a copy of a lock code map with the codes hidden.

    Hubitat reports lock codes, and the code used to unlock a lock, as JSON
    such as {"6": {"name": "Quinn", "code": "1234"}}, either as a string or
    already parsed. Every "code" value is replaced. A string that isn't JSON,
    such as an encrypted code list, is returned unchanged.
    """
    if isinstance(value, str):
        try:
            parsed = cast(Any, json.loads(value))
        except ValueError:
            return value
        if not isinstance(parsed, dict | list):
            return value
        return json.dumps(redact_codes(parsed))
    if isinstance(value, dict):
        items = cast(dict[Any, Any], value).items()
        return {
            key: REDACTED if key == "code" else redact_codes(item)
            for key, item in items
        }
    if isinstance(value, list):
        return [redact_codes(item) for item in cast(list[Any], value)]
    return value


def redact_event(event: Any) -> Any:
    """Return a copy of an event from the hub that is safe to log."""
    if not isinstance(event, dict):
        return event
    redacted = dict(cast(dict[str, Any], event))
    if isinstance(redacted.get("content"), dict):
        redacted["content"] = redact_event(redacted["content"])
    if redacted.get("data"):
        redacted["data"] = redact_codes(redacted["data"])
    if redacted.get("name") == DeviceAttribute.LOCK_CODES:
        redacted["value"] = redact_codes(redacted.get("value"))
    return redacted


def redact_attr_value(attr: str, value: Any) -> Any:
    """Return an attribute value that is safe to log."""
    if attr == DeviceAttribute.LOCK_CODES:
        return redact_codes(value)
    return value


def redact_device_info(info: Any) -> Any:
    """Return a copy of a device's details from the hub that is safe to log."""
    if not isinstance(info, dict):
        return info
    redacted = dict(cast(dict[str, Any], info))
    attrs = redacted.get("attributes")
    if isinstance(attrs, list):
        redacted["attributes"] = [
            _redact_attr_data(attr) for attr in cast(list[Any], attrs)
        ]
    return redacted


def redact_command_arg(command: str, arg: str | int | None) -> str | int | None:
    """Return a command argument that is safe to log.

    setCode takes "position,code[,name]", so the code is hidden.
    """
    if command == DeviceCommand.SET_CODE and isinstance(arg, str):
        parts = arg.split(",", 2)
        if len(parts) > 1:
            parts[1] = REDACTED
        return ",".join(parts)
    return arg


def redact_path(path: str) -> str:
    """Return a Maker API request path that is safe to log.

    A setCode request path, such as "devices/5/setCode/3,1234,Quinn", has the
    code hidden.
    """
    segments = path.split("/")
    for i, segment in enumerate(segments[:-1]):
        if segment == DeviceCommand.SET_CODE:
            arg = redact_command_arg(DeviceCommand.SET_CODE, unquote(segments[i + 1]))
            segments[i + 1] = str(arg)
    return "/".join(segments)


def redact_url(url: str) -> str:
    """Return a Maker API request URL that is safe to log.

    The query string, which holds the access token, is dropped, and a setCode
    argument in the path is hidden.
    """
    parts = urlsplit(url)
    return urlunsplit(
        (parts.scheme, parts.netloc, redact_path(parts.path), "", parts.fragment)
    )


def _redact_attr_data(attr: Any) -> Any:
    if not isinstance(attr, dict):
        return attr
    data = dict(cast(dict[str, Any], attr))
    if data.get("name") == DeviceAttribute.LOCK_CODES:
        data["currentValue"] = redact_codes(data.get("currentValue"))
    return data
