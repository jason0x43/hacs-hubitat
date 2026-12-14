"""Work out how a lock was locked or unlocked from Hubitat events."""

import re
from dataclasses import dataclass
from enum import StrEnum
from json import JSONDecodeError, loads
from time import monotonic
from typing import Callable, Literal

from .hubitatmaker import DeviceAttribute, DeviceState, Event

# Hubitat sends lastCodeName just before the lock event for the same keypad
# unlock (about 15 ms apart in practice). A code name older than this belongs
# to an earlier operation.
CODE_NAME_WINDOW = 2.0

# Matches phrases such as "auto locked", "auto-lock", "autolocked", "auto
# relocked", and "automatically locked" in a driver's description text.
_AUTO_LOCK_RE = re.compile(r"\bauto(matically)?[\s-]?(re)?lock", re.IGNORECASE)

# Matches "was unlocked by Quinn" or "was locked by Quinn [physical]" in a
# driver's description text.
_BY_NAME_RE = re.compile(r"\b(?:un)?locked by (.+?)(?:\s*\[\w+\])?\s*$", re.IGNORECASE)

# Words that drivers put after "locked by" that aren't a code name
_NOT_CODE_NAMES = {"command", "digital", "keypad", "manual", "physical"}


class LockMethod(StrEnum):
    """How a lock was operated."""

    AUTO = "auto"
    KEYPAD = "keypad"
    MANUAL = "manual"
    REMOTE = "remote"
    UNKNOWN = "unknown"


LockOperationType = Literal["locked", "unlocked"]


@dataclass(frozen=True)
class LockOperation:
    """A lock or unlock operation, and how it happened."""

    type: LockOperationType
    method: LockMethod
    code_name: str | None = None
    code_slot: int | None = None
    hubitat_type: str | None = None
    description: str | None = None

    @property
    def changed_by(self) -> str:
        """Describe who or what operated the lock, such as "keypad - Quinn"."""
        if self.code_name:
            return f"{self.method} - {self.code_name}"
        return str(self.method)


class LockOperationTracker:
    """Turn a lock's Hubitat events into lock operations.

    Each entity that needs operations keeps its own tracker and passes it every
    event for its device, in order.
    """

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock: Callable[[], float] = clock
        self._code_name: str | None = None
        self._code_name_time: float = 0.0
        self._code_name_type: LockOperationType | None = None
        self._last_code_name: str | None = None
        self._last_code_name_time: float = 0.0

    def handle_event(self, event: Event) -> LockOperation | None:
        """Return the operation for a lock event, or None for other events."""
        if event.attribute == DeviceAttribute.LAST_CODE_NAME:
            self._handle_code_name(event)
            return None

        if event.attribute != DeviceAttribute.LOCK:
            return None

        op_type: LockOperationType
        if event.value == DeviceState.LOCKED:
            op_type = "locked"
        elif event.value in (DeviceState.UNLOCKED, DeviceState.UNLOCKED_WITH_TIMEOUT):
            op_type = "unlocked"
        else:
            return None

        description = event.description
        hubitat_type = event.type
        code_slot, data_name = _parse_code_data(event.data)
        # A code is entered at the lock, so a digital (command) operation is
        # never a keypad operation, whatever a pending code name or the
        # description says.
        from_keypad = hubitat_type != "digital"
        paired_name = self._take_code_name(op_type)

        # Look only at the operation wording, so a device label such as "Auto
        # Lock" isn't mistaken for it.
        operation_text = _strip_device_name(description, event.device_name)

        description_name = None
        by_keypad = False
        if (
            from_keypad
            and operation_text
            and (match := _BY_NAME_RE.search(operation_text))
        ):
            name = match.group(1).strip()
            if name.lower() == "keypad":
                by_keypad = True
            elif name.lower() not in _NOT_CODE_NAMES:
                description_name = name

        if not from_keypad:
            paired_name = None
        code_name = data_name or paired_name or description_name
        if code_name:
            self._last_code_name = code_name
            self._last_code_name_time = self._clock()

        if code_name or code_slot is not None or by_keypad:
            method = LockMethod.KEYPAD
        elif operation_text and _AUTO_LOCK_RE.search(operation_text):
            method = LockMethod.AUTO
        elif hubitat_type == "digital":
            method = LockMethod.REMOTE
        elif hubitat_type == "physical":
            method = LockMethod.MANUAL
        else:
            method = LockMethod.UNKNOWN

        return LockOperation(
            type=op_type,
            method=method,
            code_name=code_name,
            code_slot=code_slot,
            hubitat_type=hubitat_type,
            description=description,
        )

    def _handle_code_name(self, event: Event) -> None:
        """Remember a code name until the lock event it belongs to arrives."""
        code_name = _clean_name(event.value)
        now = self._clock()

        # Events can arrive out of order. If the lock event already named this
        # code, this event belongs to it rather than to the next operation.
        if (
            code_name is not None
            and code_name == self._last_code_name
            and now - self._last_code_name_time <= CODE_NAME_WINDOW
        ):
            self._code_name = None
            return

        self._code_name = code_name
        self._code_name_time = now
        self._code_name_type = _operation_type_from_text(
            _strip_device_name(event.description, event.device_name)
        )

    def _take_code_name(self, op_type: LockOperationType) -> str | None:
        """Return the code name sent just before a lock event, and forget it.

        A code name is only used for a recent operation of the kind its
        description reports, so a code entered while the lock was already
        unlocked (when Hubitat sends no lock event) isn't credited to the next
        operation.
        """
        code_name = self._code_name
        code_name_type = self._code_name_type
        self._code_name = None
        self._code_name_type = None
        if not code_name or self._clock() - self._code_name_time > CODE_NAME_WINDOW:
            return None
        if code_name_type is not None and code_name_type != op_type:
            return None
        return code_name


def _strip_device_name(description: str | None, device_name: str | None) -> str | None:
    """Return a description without the device name that drivers start it with."""
    if description and device_name:
        if description.lower().startswith(device_name.lower()):
            return description[len(device_name) :]
    return description


def _operation_type_from_text(text: str | None) -> LockOperationType | None:
    """Return the operation a description reports, such as "was unlocked by"."""
    if not text:
        return None
    lowered = text.lower()
    if "unlocked" in lowered:
        return "unlocked"
    if "locked" in lowered:
        return "locked"
    return None


def _clean_name(value: object) -> str | None:
    if value is None:
        return None
    name = str(value).strip()
    return name or None


def _parse_code_data(data: str | None) -> tuple[int | None, str | None]:
    """Return the code slot and name from a lock event's data.

    Hubitat drivers send the code used as JSON, such as
    {"6": {"name": "Quinn", "code": "1234"}}. Only the slot and name are
    returned; the code itself is never kept.
    """
    if not isinstance(data, str) or not data:
        return None, None
    try:
        parsed = loads(data)
    except JSONDecodeError:
        return None, None
    if not isinstance(parsed, dict) or len(parsed) != 1:
        return None, None

    slot_key, info = next(iter(parsed.items()))
    try:
        slot = int(slot_key)
    except ValueError:
        # Not a code slot, so this isn't code data
        return None, None

    name = None
    if isinstance(info, dict):
        name = _clean_name(info.get("name"))

    return slot, name
