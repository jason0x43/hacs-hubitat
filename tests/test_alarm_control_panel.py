from typing import Any, Literal, cast
from unittest.mock import AsyncMock, Mock, patch

import pytest

from custom_components.hubitat.alarm_control_panel import (
    HubitatHsmAlarmPanel,
    HubitatSecurityKeypad,
    async_setup_entry,
    is_security_keypad,
)
from custom_components.hubitat.const import HsmArmMode
from custom_components.hubitat.hubitatmaker import (
    DeviceAttribute,
    DeviceCapability,
    DeviceCommand,
    DeviceState,
)
from custom_components.hubitat.hubitatmaker.const import HsmCommand
from custom_components.hubitat.hubitatmaker.types import Attribute, AttributeData
from homeassistant.components.alarm_control_panel.const import (
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)


def attr(
    name: DeviceAttribute,
    value: str,
    data_type: Literal["STRING", "JSON_OBJECT"] = "STRING",
) -> Attribute:
    return Attribute(
        {
            "name": name,
            "currentValue": value,
            "dataType": data_type,
            "unit": None,
        }
    )


def create_keypad() -> tuple[HubitatSecurityKeypad, Mock]:
    hub = Mock(id="hub", send_command=AsyncMock())
    device = Mock(
        id="keypad",
        name="Keypad",
        label="Keypad",
        commands={DeviceCommand.ARM_NIGHT},
        capabilities={DeviceCapability.SECURITY_KEYPAD, DeviceCapability.ALARM},
        attributes={
            DeviceAttribute.SECURITY_KEYPAD: attr(
                DeviceAttribute.SECURITY_KEYPAD, DeviceState.ARMED_HOME
            ),
            DeviceAttribute.CODE_LENGTH: attr(DeviceAttribute.CODE_LENGTH, "4"),
            DeviceAttribute.MAX_CODES: attr(DeviceAttribute.MAX_CODES, "10"),
            DeviceAttribute.ENTRY_DELAY: attr(DeviceAttribute.ENTRY_DELAY, "15"),
            DeviceAttribute.EXIT_DELAY: attr(DeviceAttribute.EXIT_DELAY, "30"),
            DeviceAttribute.ALARM: attr(DeviceAttribute.ALARM, "off"),
            DeviceAttribute.CODE_CHANGED: attr(DeviceAttribute.CODE_CHANGED, "Alice"),
            DeviceAttribute.LOCK_CODES: attr(
                DeviceAttribute.LOCK_CODES, '{"1":{"name":"Alice"}}', "JSON_OBJECT"
            ),
        },
    )
    return HubitatSecurityKeypad(hub=hub, device=device), hub


@pytest.mark.asyncio
async def test_keypad_state_and_commands() -> None:
    keypad, hub = create_keypad()
    assert keypad.alarm_state == AlarmControlPanelState.ARMED_HOME
    assert keypad.code_format == CodeFormat.NUMBER
    assert keypad.changed_by == "Alice"
    assert keypad.code_length == 4
    assert keypad.max_codes == 10
    assert keypad.entry_delay == 15
    assert keypad.exit_delay == 30
    assert keypad.codes == {"1": {"name": "Alice"}}
    assert keypad.supported_features & AlarmControlPanelEntityFeature.ARM_NIGHT
    assert keypad.supported_features & AlarmControlPanelEntityFeature.TRIGGER

    await keypad.async_alarm_disarm()
    await keypad.async_alarm_arm_away()
    await keypad.async_alarm_arm_home()
    await keypad.async_alarm_arm_night()
    hub.send_command.assert_awaited_with("keypad", DeviceCommand.ARM_NIGHT, None)
    await keypad.async_alarm_trigger()
    await keypad.set_entry_delay(5)
    await keypad.set_exit_delay(10)
    await keypad.clear_code(1)
    await keypad.set_code(2, "1234", "Bob")
    await keypad.set_code(3, "5678", None)
    await keypad.set_code_length(6)

    assert hub.send_command.await_count == 11


def test_keypad_detection_and_setup() -> None:
    assert is_security_keypad(Mock(capabilities={DeviceCapability.SECURITY_KEYPAD}))
    assert not is_security_keypad(Mock(capabilities=set()))


@pytest.mark.asyncio
async def test_keypad_setup_entry() -> None:
    hub = Mock(hsm_supported=False, add_entities=Mock())
    add_entities = Mock()
    with (
        patch(
            "custom_components.hubitat.alarm_control_panel.create_and_add_entities"
        ) as create,
        patch(
            "custom_components.hubitat.alarm_control_panel.get_hub", return_value=hub
        ),
    ):
        await async_setup_entry(Mock(), Mock(entry_id="entry"), add_entities)
    create.assert_called_once()
    hub.add_entities.assert_not_called()
    add_entities.assert_not_called()


def create_hsm_panel(
    status: str | None, alert: str = "", **kwargs: Any
) -> tuple[HubitatHsmAlarmPanel, Mock]:
    hub = Mock(id="hub", set_hsm=AsyncMock(), hsm_supported=True)
    hub.device = Mock(
        id="hub",
        name="Hub",
        label="Hub",
        attributes={
            DeviceAttribute.HSM_STATUS: Attribute(
                cast(
                    AttributeData,
                    {
                        "name": DeviceAttribute.HSM_STATUS,
                        "currentValue": status,
                        "dataType": "ENUM",
                        "unit": None,
                    },
                )
            ),
            DeviceAttribute.HSM_ALERT: attr(DeviceAttribute.HSM_ALERT, alert),
        },
    )
    return HubitatHsmAlarmPanel(hub=hub, device=hub.device, **kwargs), hub


@pytest.mark.parametrize(
    ("status", "alert", "expected"),
    [
        ("armedAway", "", AlarmControlPanelState.ARMED_AWAY),
        ("armedHome", "", AlarmControlPanelState.ARMED_HOME),
        ("armedNight", "", AlarmControlPanelState.ARMED_NIGHT),
        ("armingAway", "", AlarmControlPanelState.ARMING),
        ("armingHome", "", AlarmControlPanelState.ARMING),
        ("armingNight", "", AlarmControlPanelState.ARMING),
        ("disarmed", "", AlarmControlPanelState.DISARMED),
        ("allDisarmed", "", AlarmControlPanelState.DISARMED),
        ("armedAway", "intrusion", AlarmControlPanelState.TRIGGERED),
        ("armedHome", "intrusion-home", AlarmControlPanelState.TRIGGERED),
        ("armedNight", "intrusion-night", AlarmControlPanelState.TRIGGERED),
        ("armedAway", "smoke", AlarmControlPanelState.ARMED_AWAY),
        ("disarmed", "arming", AlarmControlPanelState.DISARMED),
        ("armAway", "", None),
        (None, "", None),
    ],
)
def test_hsm_panel_state(
    status: str | None, alert: str, expected: AlarmControlPanelState | None
) -> None:
    panel, _ = create_hsm_panel(status, alert)
    assert panel.alarm_state == expected
    assert panel.extra_state_attributes == {
        "hsm_status": status,
        "hsm_alert": alert or None,
    }


@pytest.mark.asyncio
async def test_hsm_panel_commands() -> None:
    panel, hub = create_hsm_panel("disarmed")
    assert panel.name == "HSM"
    assert panel.unique_id is not None
    assert panel.unique_id.endswith("::alarm_control_panel::hsm")
    assert panel.code_format is None
    assert panel.code_arm_required is False
    assert panel.supported_features == (
        AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_NIGHT
    )
    assert panel.device_attrs == (
        DeviceAttribute.HSM_STATUS,
        DeviceAttribute.HSM_ALERT,
    )

    await panel.async_alarm_arm_away()
    await panel.async_alarm_arm_home()
    await panel.async_alarm_arm_night()
    await panel.async_alarm_disarm()
    assert [c.args[0] for c in hub.set_hsm.await_args_list] == [
        HsmCommand.ARM_AWAY,
        HsmCommand.ARM_HOME,
        HsmCommand.ARM_NIGHT,
        HsmCommand.DISARM,
    ]


@pytest.mark.asyncio
async def test_hsm_panel_setup_entry() -> None:
    _, hub = create_hsm_panel("disarmed")
    hub.add_entities = Mock()
    add_entities = Mock()
    with (
        patch("custom_components.hubitat.alarm_control_panel.create_and_add_entities"),
        patch(
            "custom_components.hubitat.alarm_control_panel.get_hub", return_value=hub
        ),
    ):
        await async_setup_entry(
            Mock(),
            Mock(entry_id="entry", options={"hsm_arm_modes": ["away", "night"]}),
            add_entities,
        )
    hub.add_entities.assert_called_once()
    add_entities.assert_called_once()
    (entities,) = add_entities.call_args.args
    assert isinstance(entities[0], HubitatHsmAlarmPanel)
    assert entities[0].supported_features == (
        AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_NIGHT
    )


@pytest.mark.parametrize(
    ("arm_modes", "expected"),
    [
        ([], AlarmControlPanelEntityFeature(0)),
        ([HsmArmMode.HOME], AlarmControlPanelEntityFeature.ARM_HOME),
        (
            [HsmArmMode.AWAY, HsmArmMode.NIGHT],
            AlarmControlPanelEntityFeature.ARM_AWAY
            | AlarmControlPanelEntityFeature.ARM_NIGHT,
        ),
    ],
)
def test_hsm_panel_offers_only_chosen_arm_modes(
    arm_modes: list[HsmArmMode], expected: AlarmControlPanelEntityFeature
) -> None:
    panel, _ = create_hsm_panel("disarmed", arm_modes=arm_modes)
    assert panel.supported_features == expected
