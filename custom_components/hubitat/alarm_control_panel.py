"""Support for Hubitat security keypads and Hubitat Safety Monitor."""

from collections.abc import Iterable
from logging import getLogger
from typing import TYPE_CHECKING, Any, Unpack, override

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
)
from homeassistant.components.alarm_control_panel.const import (
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import HassStateAttribute, HsmArmMode
from .device import HubitatEntity, HubitatEntityArgs
from .entities import create_and_add_entities
from .hub import get_hub
from .hubitatmaker.const import (
    DeviceAttribute,
    DeviceCapability,
    DeviceCommand,
    DeviceState,
    HsmAlert,
    HsmCommand,
    HsmStatus,
)
from .hubitatmaker.types import Device
from .util import get_hsm_arm_modes

_LOGGER = getLogger(__name__)

_device_attrs = (
    DeviceAttribute.ALARM,
    DeviceAttribute.CODE_CHANGED,
    DeviceAttribute.CODE_LENGTH,
    DeviceAttribute.ENTRY_DELAY,
    DeviceAttribute.EXIT_DELAY,
    DeviceAttribute.LOCK_CODES,
    DeviceAttribute.MAX_CODES,
    DeviceAttribute.SECURITY_KEYPAD,
)


class HubitatSecurityKeypad(AlarmControlPanelEntity, HubitatEntity):
    """Representation of a Hubitat security keypad."""

    _attr_supported_features: AlarmControlPanelEntityFeature

    def __init__(self, **kwargs: Unpack[HubitatEntityArgs]):
        """Initialize a Hubitat security keypad."""
        HubitatEntity.__init__(self, **kwargs)
        AlarmControlPanelEntity.__init__(self)
        self._attr_unique_id: str | None = f"{super().unique_id}::alarm_control_panel"
        self._attr_code_arm_required: bool = False
        self._attr_extra_state_attributes: dict[str, Any] = {
            HassStateAttribute.ALARM: self.alarm,
            HassStateAttribute.CODES: self.codes,
            HassStateAttribute.CODE_LENGTH: self.code_length,
            HassStateAttribute.ENTRY_DELAY: self.entry_delay,
            HassStateAttribute.EXIT_DELAY: self.exit_delay,
            HassStateAttribute.MAX_CODES: self.max_codes,
        }

        self._attr_supported_features = (
            AlarmControlPanelEntityFeature.ARM_AWAY
            | AlarmControlPanelEntityFeature.ARM_HOME
        )
        if DeviceCommand.ARM_NIGHT in self._device.commands:
            self._attr_supported_features |= AlarmControlPanelEntityFeature.ARM_NIGHT
        if DeviceCapability.ALARM in self._device.capabilities:
            self._attr_supported_features |= AlarmControlPanelEntityFeature.TRIGGER

        self.load_state()

    @override
    def load_state(self):
        self._attr_changed_by: str | None = self._get_changed_by()
        self._attr_code_format: CodeFormat | None = self._get_code_format()
        self._attr_alarm_state: AlarmControlPanelState | None = self._get_alarm_state()

    def _get_changed_by(self) -> str | None:
        """Last change triggered by."""
        return self.get_str_attr(DeviceAttribute.CODE_CHANGED)

    def _get_code_format(self) -> CodeFormat | None:
        """Regex for code format or None if no code is required."""
        code_length = self.code_length
        if code_length is not None:
            return CodeFormat.NUMBER
        return None

    def _get_alarm_state(self) -> AlarmControlPanelState | None:
        """Return the maximum number of codes the keypad supports."""
        state = self.get_attr(DeviceAttribute.SECURITY_KEYPAD)
        if state == DeviceState.ARMED_AWAY:
            return AlarmControlPanelState.ARMED_AWAY
        if state == DeviceState.ARMED_HOME:
            return AlarmControlPanelState.ARMED_HOME
        if state == DeviceState.ARMED_NIGHT:
            return AlarmControlPanelState.ARMED_NIGHT
        if state == DeviceState.DISARMED:
            return AlarmControlPanelState.DISARMED
        return None

    @property
    @override
    def device_attrs(self) -> tuple[DeviceAttribute, ...] | None:
        """Return this entity's associated attributes"""
        return _device_attrs

    @property
    def alarm(self) -> str | None:
        """Alarm status."""
        return self.get_str_attr(DeviceAttribute.ALARM)

    @property
    def code_length(self) -> int | None:
        """Return the length of codes for this keypad."""
        return self.get_int_attr(DeviceAttribute.CODE_LENGTH)

    @property
    def codes(self) -> dict[str, dict[str, str]] | None:
        return self.get_dict_attr(DeviceAttribute.LOCK_CODES)

    @property
    def entry_delay(self) -> int | None:
        """Return the entry delay."""
        return self.get_int_attr(DeviceAttribute.ENTRY_DELAY)

    @property
    def exit_delay(self) -> int | None:
        """Return the exit delay."""
        return self.get_int_attr(DeviceAttribute.EXIT_DELAY)

    @property
    def max_codes(self) -> int | None:
        """Return the maximum number of codes the keypad supports."""
        return self.get_int_attr(DeviceAttribute.MAX_CODES)

    @override
    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Send disarm command."""
        _LOGGER.debug("Disarming %s", self._device.label)
        await self.send_command(DeviceCommand.DISARM)

    @override
    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Send arm away command."""
        _LOGGER.debug("Setting armed to 'Away' for %s", self._device.label)
        await self.send_command(DeviceCommand.ARM_AWAY)

    @override
    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Send arm home command."""
        _LOGGER.debug("Setting armed to 'Home' for %s", self._device.label)
        await self.send_command(DeviceCommand.ARM_HOME)

    @override
    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        """Send arm night command."""
        _LOGGER.debug("Setting armed to 'Night' for %s", self._device.label)
        await self.send_command(DeviceCommand.ARM_NIGHT)

    @override
    async def async_alarm_trigger(self, code: str | None = None) -> None:
        """Send alarm trigger command."""
        _LOGGER.debug("Triggering alarm %s", self._device.label)
        await self.send_command(DeviceCommand.BOTH)

    async def set_entry_delay(self, delay: int) -> None:
        """Set the entry delay in seconds."""
        _LOGGER.debug("Setting entry delay for %s to %d", self._device.label, delay)
        await self.send_command(DeviceCommand.SET_ENTRY_DELAY, delay)

    async def set_exit_delay(self, delay: int) -> None:
        """Set the entry delay in seconds."""
        _LOGGER.debug("Setting exit delay for %s to %d", self._device.label, delay)
        await self.send_command(DeviceCommand.SET_EXIT_DELAY, delay)

    async def clear_code(self, position: int) -> None:
        """Clear the user code at an index."""
        await self.send_command(DeviceCommand.DELETE_CODE, position)

    async def set_code(self, position: int, code: str, name: str | None) -> None:
        """Set a user code at an index."""
        arg = f"{position},{code}"
        if name is not None:
            arg = f"{arg},{name}"
        await self.send_command(DeviceCommand.SET_CODE, arg)

    async def set_code_length(self, length: int) -> None:
        """Set the acceptable code length."""
        await self.send_command(DeviceCommand.SET_CODE_LENGTH, length)


_HSM_STATES: dict[str, AlarmControlPanelState] = {
    HsmStatus.ARMED_AWAY: AlarmControlPanelState.ARMED_AWAY,
    HsmStatus.ARMED_HOME: AlarmControlPanelState.ARMED_HOME,
    HsmStatus.ARMED_NIGHT: AlarmControlPanelState.ARMED_NIGHT,
    HsmStatus.ARMING_AWAY: AlarmControlPanelState.ARMING,
    HsmStatus.ARMING_HOME: AlarmControlPanelState.ARMING,
    HsmStatus.ARMING_NIGHT: AlarmControlPanelState.ARMING,
    HsmStatus.DISARMED: AlarmControlPanelState.DISARMED,
    HsmStatus.ALL_DISARMED: AlarmControlPanelState.DISARMED,
}

_HSM_INTRUSION_ALERTS = (
    HsmAlert.INTRUSION,
    HsmAlert.INTRUSION_HOME,
    HsmAlert.INTRUSION_NIGHT,
)

_HSM_ARM_FEATURES = {
    HsmArmMode.AWAY: AlarmControlPanelEntityFeature.ARM_AWAY,
    HsmArmMode.HOME: AlarmControlPanelEntityFeature.ARM_HOME,
    HsmArmMode.NIGHT: AlarmControlPanelEntityFeature.ARM_NIGHT,
}


class HubitatHsmAlarmPanel(AlarmControlPanelEntity, HubitatEntity):
    """An alarm control panel for a hub's Hubitat Safety Monitor."""

    def __init__(
        self,
        arm_modes: Iterable[HsmArmMode] = tuple(HsmArmMode),
        **kwargs: Unpack[HubitatEntityArgs],
    ):
        """Initialize an HSM alarm control panel.

        arm_modes are the arming modes to offer. HSM ignores a request to arm a
        mode that isn't set up on the hub.
        """
        HubitatEntity.__init__(self, **kwargs)
        AlarmControlPanelEntity.__init__(self)
        # "HSM" is kept as is rather than title-cased by _entity_name()
        self._attr_name: str | None = "HSM"
        self._attr_unique_id: str | None = (
            f"{super().unique_id}::alarm_control_panel::hsm"
        )
        self._attr_code_arm_required: bool = False
        self._attr_code_format: CodeFormat | None = None
        self._attr_supported_features: AlarmControlPanelEntityFeature = (
            AlarmControlPanelEntityFeature(0)
        )
        for mode in arm_modes:
            self._attr_supported_features |= _HSM_ARM_FEATURES[mode]
        self.load_state()

    @override
    def load_state(self):
        status = self.get_str_attr(DeviceAttribute.HSM_STATUS)
        alert = self.get_str_attr(DeviceAttribute.HSM_ALERT) or None
        self._attr_extra_state_attributes: dict[str, Any] = {
            HassStateAttribute.HSM_STATUS: status,
            HassStateAttribute.HSM_ALERT: alert,
        }
        if alert in _HSM_INTRUSION_ALERTS:
            self._attr_alarm_state: AlarmControlPanelState | None = (
                AlarmControlPanelState.TRIGGERED
            )
        else:
            # Unrecognized values, such as a command name briefly stored as
            # the status after a set_hsm call, leave the state unknown
            self._attr_alarm_state = _HSM_STATES.get(status or "")

    @property
    @override
    def device_attrs(self) -> tuple[DeviceAttribute, ...] | None:
        """Return this entity's associated attributes"""
        return (DeviceAttribute.HSM_STATUS, DeviceAttribute.HSM_ALERT)

    @override
    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Disarm HSM intrusion monitoring."""
        _LOGGER.debug("Disarming HSM on %s", self._hub.id)
        await self._hub.set_hsm(HsmCommand.DISARM)

    @override
    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Arm HSM for Away."""
        _LOGGER.debug("Arming HSM for Away on %s", self._hub.id)
        await self._hub.set_hsm(HsmCommand.ARM_AWAY)

    @override
    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Arm HSM for Home."""
        _LOGGER.debug("Arming HSM for Home on %s", self._hub.id)
        await self._hub.set_hsm(HsmCommand.ARM_HOME)

    @override
    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        """Arm HSM for Night."""
        _LOGGER.debug("Arming HSM for Night on %s", self._hub.id)
        await self._hub.set_hsm(HsmCommand.ARM_NIGHT)


def is_security_keypad(
    device: Device, _overrides: dict[str, str] | None = None
) -> bool:
    """Return True if device looks like a security keypad."""
    return DeviceCapability.SECURITY_KEYPAD in device.capabilities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Initialize security keypad devices."""
    _ = create_and_add_entities(
        hass,
        entry,
        async_add_entities,
        "alarm_control_panel",
        HubitatSecurityKeypad,
        is_security_keypad,
    )

    hub = get_hub(hass, entry.entry_id)
    if hub.hsm_supported:
        hsm_panel = HubitatHsmAlarmPanel(
            arm_modes=get_hsm_arm_modes(entry), hub=hub, device=hub.device
        )
        hub.add_entities([hsm_panel])
        async_add_entities([hsm_panel])


if TYPE_CHECKING:
    from .hub import DEVICE_TYPECHECK, HUB_TYPECHECK

    test_alarm = HubitatSecurityKeypad(hub=HUB_TYPECHECK, device=DEVICE_TYPECHECK)
    test_hsm = HubitatHsmAlarmPanel(hub=HUB_TYPECHECK, device=DEVICE_TYPECHECK)
