"""Button platform for Remote Manager."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers import entity_registry as er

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
        return f"{self._vr[CONF_VR_NAME]} {self._cmd[CONF_CMD_NAME]}"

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
    expected_names_by_unique_id: dict[str, str] = {}
    legacy_names_by_unique_id: dict[str, str] = {}
    for virtual_remote in entry.options.get(CONF_VIRTUAL_REMOTES, []):
        for command in virtual_remote.get(CONF_VR_COMMANDS, []):
            button = RemoteCommandButton(entry, virtual_remote, command)
            entities.append(button)
            expected_names_by_unique_id[button.unique_id] = button.name
            legacy_names_by_unique_id[button.unique_id] = command[CONF_CMD_NAME]

    entity_registry = er.async_get(hass)
    for unique_id, expected_name in expected_names_by_unique_id.items():
        entity_id = entity_registry.async_get_entity_id("button", DOMAIN, unique_id)
        if entity_id is None:
            continue

        registry_entry = entity_registry.async_get(entity_id)
        if registry_entry is None:
            continue

        legacy_name = legacy_names_by_unique_id[unique_id]
        update_data: dict[str, str] = {}

        if registry_entry.original_name == legacy_name:
            update_data["original_name"] = expected_name

        # If an old explicit name was set to the unprefixed label, migrate it too.
        if registry_entry.name == legacy_name:
            update_data["name"] = expected_name

        if update_data:
            entity_registry.async_update_entity(entity_id, **update_data)

    async_add_entities(entities)
