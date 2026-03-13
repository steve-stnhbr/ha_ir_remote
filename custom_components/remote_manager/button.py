"""Button platform for Remote Manager."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CMD_MODE_LEARNED,
    CONF_BACKING_REMOTE,
    CONF_CMD_COMMAND,
    CONF_CMD_DELAY_SECS,
    CONF_CMD_DEVICE,
    CONF_CMD_ID,
    CONF_CMD_MODE,
    CONF_CMD_NAME,
    CONF_CMD_NUM_REPEATS,
    CONF_CMD_RAW_CODE,
    CONF_VIRTUAL_REMOTES,
    CONF_VR_COMMANDS,
    CONF_VR_ID,
    CONF_VR_NAME,
    DOMAIN,
    REMOTE_DOMAIN,
    SERVICE_SEND_COMMAND,
)


class RemoteCommandButton(ButtonEntity):
    """Button entity for a single IR command."""

    def __init__(self, entry: ConfigEntry, virtual_remote: dict, command: dict) -> None:
        self._entry = entry
        self._vr = virtual_remote
        self._cmd = command

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_{self._vr[CONF_VR_ID]}_{self._cmd[CONF_CMD_ID]}"

    @property
    def name(self) -> str:
        return self._cmd[CONF_CMD_NAME]

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self._entry.entry_id}_{self._vr[CONF_VR_ID]}")},
            name=self._vr[CONF_VR_NAME],
            manufacturer="Remote Manager",
            via_device=(DOMAIN, self._entry.entry_id),
        )

    async def async_press(self) -> None:
        """Send the configured IR command through the backing remote."""
        backing_remote = self._entry.data[CONF_BACKING_REMOTE]
        state = self.hass.states.get(backing_remote)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            raise HomeAssistantError("The backing remote entity is unavailable")

        cmd = self._cmd

        if cmd[CONF_CMD_MODE] == CMD_MODE_LEARNED:
            service_data = {
                "entity_id": backing_remote,
                "device": cmd[CONF_CMD_DEVICE],
                "command": cmd[CONF_CMD_COMMAND],
                "num_repeats": cmd[CONF_CMD_NUM_REPEATS],
                "delay_secs": cmd[CONF_CMD_DELAY_SECS],
            }
        else:  # manual
            service_data = {
                "entity_id": backing_remote,
                "command": cmd[CONF_CMD_RAW_CODE],
                "num_repeats": cmd[CONF_CMD_NUM_REPEATS],
                "delay_secs": cmd[CONF_CMD_DELAY_SECS],
            }

        await self.hass.services.async_call(
            REMOTE_DOMAIN,
            SERVICE_SEND_COMMAND,
            service_data,
            blocking=True,
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up button entities from config entry data."""
    entities: list[RemoteCommandButton] = []
    for virtual_remote in entry.options.get(CONF_VIRTUAL_REMOTES, []):
        for command in virtual_remote.get(CONF_VR_COMMANDS, []):
            entities.append(RemoteCommandButton(entry, virtual_remote, command))

    async_add_entities(entities)
