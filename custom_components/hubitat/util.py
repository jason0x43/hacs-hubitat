import re
from hashlib import sha256
from typing import Protocol, cast

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntry

from .const import (
    DOMAIN,
    H_CONF_DEVICE_TYPE_OVERRIDES,
    H_CONF_HSM_ARM_MODES,
    H_CONF_LEGACY_LIGHT_NAME_HEURISTIC,
    HsmArmMode,
)
from .error import DeviceError
from .hubitatmaker.types import Device
from .types import HasToken

_token_hashes: dict[str, str] = {}


def get_token_hash(token: str) -> str:
    if token not in _token_hashes:
        hasher = sha256()
        hasher.update(token.encode("utf-8"))
        _token_hashes[token] = hasher.hexdigest()
    return _token_hashes[token]


def get_hub_short_id(hub: HasToken) -> str:
    return hub.token[:8]


def get_device_overrides(config_entry: ConfigEntry) -> dict[str, str]:
    return cast(
        dict[str, str],
        config_entry.options.get(H_CONF_DEVICE_TYPE_OVERRIDES, {}),
    )


def get_hsm_arm_modes(config_entry: ConfigEntry) -> list[HsmArmMode]:
    """Return the HSM arming modes the alarm panel should offer.

    Every mode is offered unless the user has chosen otherwise, since Maker API
    doesn't say which modes are set up in HSM.
    """
    modes = cast(list[str] | None, config_entry.options.get(H_CONF_HSM_ARM_MODES))
    if modes is None:
        return list(HsmArmMode)
    return [mode for mode in HsmArmMode if mode in modes]


def uses_legacy_light_name_heuristic(config_entry: ConfigEntry) -> bool:
    """Return True if switches with "light" in their label count as lights."""
    return bool(config_entry.data.get(H_CONF_LEGACY_LIGHT_NAME_HEURISTIC, True))


class HasId(Protocol):
    @property
    def id(self) -> str: ...


def get_hub_device_id(hub: HasId, device: str | Device) -> str:
    """Return the hub-relative ID for a device"""
    device_id = device if isinstance(device, str) else device.id
    return f"{hub.id}::{device_id}"


def get_hubitat_device_id(device: DeviceEntry) -> str:
    for id_set in device.identifiers:
        if id_set[0] == DOMAIN:
            # The second identifier is hub_id:device_id
            if ":" in id_set[1]:
                return id_set[1].split(":")[1]
            return id_set[1]
    raise DeviceError(f"No Hubitat entry for device {device.id}")


def to_display_name(identifier: str) -> str:
    try:
        if "_" in identifier:
            parts = identifier.split("_")
        else:
            matches = re.finditer(
                ".+?(?:(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|$)",
                identifier,
            )
            parts = [m.group(0) for m in matches]
        return " ".join(parts).capitalize()
    except Exception:
        return identifier


def _name_words(name: str | None) -> list[str]:
    """Split a label or identifier into lowercase words.

    A missing label (the hub may not send one) has no words.
    """
    if not isinstance(name, str):
        return []
    return re.findall(r"[a-z0-9]+", to_display_name(name).lower())


def label_suffix_length(label: str | None, name: str) -> int:
    """Return how many words of a label a name matches at its end.

    The match is case-insensitive and on whole words, so "Family Room Motion"
    ends with "motion" (1 word) but not with "tion". An identifier such as
    "carbonDioxide" matches as "carbon dioxide". Returns 0 for no match.
    """
    name_words = _name_words(name)
    label_words = _name_words(label)
    if not name_words or len(name_words) > len(label_words):
        return 0
    if label_words[-len(name_words) :] != name_words:
        return 0
    return len(name_words)


def get_device_identifiers(hub_id: str, device_id: str) -> set[tuple[str, str]]:
    """Return the device identifiers."""
    dev_identifier = device_id
    if hub_id != device_id:
        dev_identifier = f"{hub_id}:{device_id}"

    return {(DOMAIN, dev_identifier)}
