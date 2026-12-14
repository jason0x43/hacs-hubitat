from typing import Any

import pytest

from custom_components.hubitat.hubitatmaker.types import Event
from custom_components.hubitat.lock_operation import (
    CODE_NAME_WINDOW,
    LockMethod,
    LockOperation,
    LockOperationTracker,
)


class Clock:
    def __init__(self) -> None:
        self.now: float = 100.0

    def __call__(self) -> float:
        return self.now


def lock_event(value: str, **props: Any) -> Event:
    return Event({"deviceId": "1", "name": "lock", "value": value, **props})


def code_name_event(name: str) -> Event:
    return Event(
        {
            "deviceId": "1",
            "name": "lastCodeName",
            "value": name,
            "descriptionText": f"Front Door was unlocked by {name}",
            "type": None,
        }
    )


@pytest.mark.parametrize(
    ("value", "props", "expected"),
    [
        # Events from a Yale lock with Hubitat's built-in driver (issue #97)
        (
            "unlocked",
            {
                "descriptionText": "Front Door was manually unlocked [physical]",
                "type": "physical",
            },
            LockOperation(
                type="unlocked",
                method=LockMethod.MANUAL,
                hubitat_type="physical",
                description="Front Door was manually unlocked [physical]",
            ),
        ),
        (
            "locked",
            {
                "descriptionText": "Front Door was locked via command [digital]",
                "type": "digital",
            },
            LockOperation(
                type="locked",
                method=LockMethod.REMOTE,
                hubitat_type="digital",
                description="Front Door was locked via command [digital]",
            ),
        ),
        (
            "locked",
            {
                "descriptionText": "Front Door was auto locked [physical]",
                "type": "physical",
            },
            LockOperation(
                type="locked",
                method=LockMethod.AUTO,
                hubitat_type="physical",
                description="Front Door was auto locked [physical]",
            ),
        ),
        (
            "locked",
            {"descriptionText": "Front Door was locked by keypad [physical]"},
            LockOperation(
                type="locked",
                method=LockMethod.KEYPAD,
                description="Front Door was locked by keypad [physical]",
            ),
        ),
        (
            "unlocked with timeout",
            {},
            LockOperation(type="unlocked", method=LockMethod.UNKNOWN),
        ),
    ],
)
def test_lock_operation_method(
    value: str, props: dict[str, Any], expected: LockOperation
) -> None:
    tracker = LockOperationTracker()
    assert tracker.handle_event(lock_event(value, **props)) == expected


def test_keypad_unlock_pairs_code_name_and_hides_code() -> None:
    clock = Clock()
    tracker = LockOperationTracker(clock=clock)

    assert tracker.handle_event(code_name_event("Quinn")) is None
    clock.now += 0.05
    operation = tracker.handle_event(
        lock_event(
            "unlocked",
            descriptionText="Front Door was unlocked by Quinn",
            type="physical",
            data='{"6":{"name":"Quinn","code":"1234"}}',
        )
    )

    assert operation == LockOperation(
        type="unlocked",
        method=LockMethod.KEYPAD,
        code_name="Quinn",
        code_slot=6,
        hubitat_type="physical",
        description="Front Door was unlocked by Quinn",
    )
    assert operation.changed_by == "keypad - Quinn"
    assert "1234" not in repr(operation)


def test_code_name_applies_to_one_operation_only() -> None:
    clock = Clock()
    tracker = LockOperationTracker(clock=clock)

    _ = tracker.handle_event(code_name_event("Quinn"))
    first = tracker.handle_event(lock_event("unlocked", type="physical"))
    second = tracker.handle_event(lock_event("locked", type="physical"))

    assert first is not None and first.code_name == "Quinn"
    assert second is not None
    assert second.code_name is None
    assert second.method == LockMethod.MANUAL
    assert second.changed_by == "manual"


def test_stale_code_name_is_ignored() -> None:
    clock = Clock()
    tracker = LockOperationTracker(clock=clock)

    _ = tracker.handle_event(code_name_event("Quinn"))
    clock.now += CODE_NAME_WINDOW + 1
    operation = tracker.handle_event(lock_event("unlocked", type="physical"))

    assert operation is not None
    assert operation.code_name is None
    assert operation.method == LockMethod.MANUAL


def test_code_name_from_description_without_last_code_name() -> None:
    tracker = LockOperationTracker()
    operation = tracker.handle_event(
        lock_event(
            "unlocked",
            descriptionText="Front Door was unlocked by Quinn [physical]",
            type="physical",
        )
    )

    assert operation is not None
    assert operation.method == LockMethod.KEYPAD
    assert operation.code_name == "Quinn"


@pytest.mark.parametrize("data", ["not json", '{"a": 1, "b": 2}', "[1]", "{}"])
def test_unusable_code_data_is_ignored(data: str) -> None:
    tracker = LockOperationTracker()
    operation = tracker.handle_event(lock_event("locked", type="digital", data=data))

    assert operation is not None
    assert operation.code_slot is None
    assert operation.method == LockMethod.REMOTE


@pytest.mark.parametrize(
    "event",
    [
        lock_event("unknown"),
        Event({"deviceId": "1", "name": "battery", "value": "50"}),
    ],
)
def test_non_operation_events(event: Event) -> None:
    assert LockOperationTracker().handle_event(event) is None


def test_code_slot_without_name_is_keypad() -> None:
    tracker = LockOperationTracker()
    operation = tracker.handle_event(
        lock_event("unlocked", type="physical", data='{"6":{"code":"1234"}}')
    )

    assert operation is not None
    assert operation.method == LockMethod.KEYPAD
    assert operation.code_slot == 6
    assert operation.code_name is None
    assert operation.changed_by == "keypad"


@pytest.mark.parametrize(
    ("description", "hubitat_type", "method", "code_name"),
    [
        ("Auto Lock was manually unlocked [physical]", "physical", "manual", None),
        ("Auto Lock was locked via command [digital]", "digital", "remote", None),
        ("Auto Lock was auto locked [physical]", "physical", "auto", None),
        ("Locked By Pat was manually locked [physical]", "physical", "manual", None),
        ("Locked By Pat was unlocked by Quinn", "physical", "keypad", "Quinn"),
    ],
)
def test_device_label_is_not_operation_wording(
    description: str, hubitat_type: str, method: str, code_name: str | None
) -> None:
    label = description.split(" was ")[0]
    tracker = LockOperationTracker()
    operation = tracker.handle_event(
        lock_event(
            "locked" if " locked" in description else "unlocked",
            displayName=label,
            descriptionText=description,
            type=hubitat_type,
        )
    )

    assert operation is not None
    assert operation.method == method
    assert operation.code_name == code_name
    assert operation.description == description


def test_digital_operation_is_never_keypad() -> None:
    clock = Clock()
    tracker = LockOperationTracker(clock=clock)

    _ = tracker.handle_event(code_name_event("Quinn"))
    operation = tracker.handle_event(
        lock_event(
            "unlocked",
            descriptionText="Front Door was unlocked by Rule Machine [digital]",
            type="digital",
        )
    )

    assert operation is not None
    assert operation.method == LockMethod.REMOTE
    assert operation.code_name is None


def test_code_name_without_lock_event_is_not_credited_to_a_lock() -> None:
    # A code entered while the lock is already unlocked gives a lastCodeName
    # event but no lock event. The next lock must not use it.
    clock = Clock()
    tracker = LockOperationTracker(clock=clock)

    _ = tracker.handle_event(code_name_event("Quinn"))
    clock.now += 0.5
    operation = tracker.handle_event(
        lock_event(
            "locked",
            descriptionText="Front Door was manually locked [physical]",
            type="physical",
        )
    )

    assert operation is not None
    assert operation.method == LockMethod.MANUAL
    assert operation.code_name is None


def test_late_code_name_is_not_credited_to_next_operation() -> None:
    clock = Clock()
    tracker = LockOperationTracker(clock=clock)

    first = tracker.handle_event(
        lock_event(
            "unlocked",
            descriptionText="Front Door was unlocked by Quinn",
            type="physical",
            data='{"6":{"name":"Quinn","code":"1234"}}',
        )
    )
    clock.now += 0.05
    _ = tracker.handle_event(code_name_event("Quinn"))
    clock.now += 0.5
    second = tracker.handle_event(lock_event("unlocked", type="physical"))

    assert first is not None and first.code_name == "Quinn"
    assert second is not None
    assert second.code_name is None
    assert second.method == LockMethod.MANUAL


def test_automatically_locked_is_auto() -> None:
    operation = LockOperationTracker().handle_event(
        lock_event(
            "locked",
            displayName="Front Door",
            descriptionText="Front Door was automatically locked [physical]",
            type="physical",
        )
    )
    assert operation is not None
    assert operation.method == LockMethod.AUTO


def test_data_without_a_slot_is_ignored() -> None:
    operation = LockOperationTracker().handle_event(
        lock_event("unlocked", type="digital", data='{"source":{"name":"app"}}')
    )
    assert operation is not None
    assert operation.method == LockMethod.REMOTE
    assert operation.code_name is None
