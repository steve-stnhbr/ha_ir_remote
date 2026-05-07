"""Config and options flow for Remote Manager."""

from __future__ import annotations

from copy import deepcopy
from inspect import isawaitable
from typing import Any
from uuid import uuid4

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components import persistent_notification
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector
from homeassistant.helpers.event import async_call_later

from .const import (
    ACTION_RETRY,
    ACTION_SKIP,
    CMD_MODE_LEARNED,
    CMD_MODE_MANUAL,
    CONF_ADD_ANOTHER,
    CONF_BACKING_REMOTE,
    CONF_CMD_COMMAND,
    CONF_CMD_DELAY_SECS,
    CONF_CMD_DEVICE,
    CONF_CMD_FORM_NAME,
    CONF_CMD_FORM_MODE,
    CONF_CMD_ID,
    CONF_CMD_MODE,
    CONF_CMD_NAME,
    CONF_CMD_NUM_REPEATS,
    CONF_CMD_RAW_CODE,
    CONF_CONFIRM,
    CONF_ENTRY_NAME,
    CONF_LEARN_FAIL_ACTION,
    CONF_SELECT_CMD,
    CONF_SELECT_VR,
    CONF_VIRTUAL_REMOTES,
    CONF_VR_COMMANDS,
    CONF_VR_FORM_NAME,
    CONF_VR_ID,
    CONF_VR_NAME,
    DOMAIN,
    EVENT_PERSISTENT_NOTIFICATIONS_UPDATED,
    LEARN_TIMEOUT_SECONDS,
    LOCALTUYA_RC_NOTIFICATION_PREFIX,
    REMOTE_DOMAIN,
    SERVICE_LEARN_COMMAND,
)

LEARN_STATUS_IDLE = "idle"
LEARN_STATUS_WAITING = "waiting"
LEARN_STATUS_SUCCESS = "success"
LEARN_STATUS_TIMEOUT = "timeout"


def _build_add_command_schema(
    *,
    show_raw_code: bool,
    defaults: dict[str, Any] | None = None,
) -> vol.Schema:
    """Build schema for add command step."""
    values = defaults or {}

    schema: dict[Any, Any] = {
        vol.Required(
            CONF_CMD_FORM_NAME,
            default=values.get(CONF_CMD_FORM_NAME, ""),
        ): selector.TextSelector(),
        vol.Required(
            CONF_CMD_FORM_MODE,
            default=values.get(CONF_CMD_FORM_MODE, CMD_MODE_LEARNED),
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[CMD_MODE_LEARNED, CMD_MODE_MANUAL],
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        ),
        vol.Required(
            CONF_CMD_NUM_REPEATS,
            default=values.get(CONF_CMD_NUM_REPEATS, 1),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(min=1, max=20, step=1)
        ),
        vol.Required(
            CONF_CMD_DELAY_SECS,
            default=values.get(CONF_CMD_DELAY_SECS, 0),
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, max=5, step=0.1)
        ),
    }

    if show_raw_code:
        schema[
            vol.Required(
                CONF_CMD_RAW_CODE,
                default=values.get(CONF_CMD_RAW_CODE, ""),
            )
        ] = selector.TextSelector()

    return vol.Schema(schema)


class _LearnCommandMixin:
    """Shared learn command flow behavior."""

    def __init__(self) -> None:
        self._learn_status = LEARN_STATUS_IDLE
        self._learn_unsub: CALLBACK_TYPE | None = None
        self._learn_timeout_unsub: CALLBACK_TYPE | None = None

    def _get_backing_remote_entity_id(self) -> str:
        raise NotImplementedError

    def _get_current_virtual_remote_name(self) -> str:
        raise NotImplementedError

    def _append_learned_command(self) -> None:
        raise NotImplementedError

    async def _async_resume_this_flow(self) -> None:
        raise NotImplementedError

    def _get_learn_service_data(self) -> dict[str, Any]:
        """Build service payload used for learning a command."""
        current_cmd = self._current_cmd
        if current_cmd is None:
            return {}

        return {
            "entity_id": self._get_backing_remote_entity_id(),
            "device": self._get_current_virtual_remote_name(),
            "command": current_cmd[CONF_CMD_NAME],
        }

    @callback
    def _async_cleanup_learn_handlers(self) -> None:
        """Cleanup learn event listener and timeout callback."""
        if self._learn_unsub is not None:
            self._learn_unsub()
            self._learn_unsub = None

        if self._learn_timeout_unsub is not None:
            self._learn_timeout_unsub()
            self._learn_timeout_unsub = None

    @callback
    def _async_schedule_resume(self) -> None:
        """Trigger re-entry into the current flow step."""
        self.hass.async_create_task(self._async_resume_this_flow())

    @callback
    def _async_handle_notifications_updated(self, _event: Any) -> None:
        """Handle persistent notification update events."""
        if self._learn_status != LEARN_STATUS_WAITING:
            return

        self.hass.async_create_task(self._async_check_notifications_for_success())

    @callback
    def _async_handle_learn_timeout(self, _now: Any) -> None:
        """Handle learn timeout."""
        if self._learn_status != LEARN_STATUS_WAITING:
            return

        self._learn_status = LEARN_STATUS_TIMEOUT
        self._async_cleanup_learn_handlers()
        self._async_schedule_resume()

    async def _async_check_notifications_for_success(self) -> None:
        """Check persistent notifications for LocalTuya learn success."""
        if self._learn_status != LEARN_STATUS_WAITING:
            return

        notifications = persistent_notification.async_get_notifications(self.hass)
        if isawaitable(notifications):
            notifications = await notifications

        if not isinstance(notifications, dict):
            return

        for notification_key, notification in notifications.items():
            if not isinstance(notification, dict):
                continue

            notification_id = str(notification.get("notification_id", notification_key))
            message = str(notification.get("message", ""))

            has_prefix = notification_id.startswith(
                LOCALTUYA_RC_NOTIFICATION_PREFIX
            ) or LOCALTUYA_RC_NOTIFICATION_PREFIX in message
            is_prompt = "press" in message.lower()

            if has_prefix and not is_prompt:
                self._learn_status = LEARN_STATUS_SUCCESS
                self._async_cleanup_learn_handlers()
                self._append_learned_command()
                self._async_schedule_resume()
                return

    async def _async_start_learning(self) -> None:
        """Start learn command process."""
        self._learn_status = LEARN_STATUS_WAITING
        self._learn_unsub = self.hass.bus.async_listen(
            EVENT_PERSISTENT_NOTIFICATIONS_UPDATED,
            self._async_handle_notifications_updated,
        )
        self._learn_timeout_unsub = async_call_later(
            self.hass,
            LEARN_TIMEOUT_SECONDS,
            self._async_handle_learn_timeout,
        )

        try:
            await self.hass.services.async_call(
                REMOTE_DOMAIN,
                SERVICE_LEARN_COMMAND,
                self._get_learn_service_data(),
                blocking=False,
            )
        except HomeAssistantError:
            self._learn_status = LEARN_STATUS_TIMEOUT
            self._async_cleanup_learn_handlers()
            self._async_schedule_resume()

    async def async_step_learn_command(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Wait for LocalTuya learn result notification."""
        del user_input

        if self._learn_status == LEARN_STATUS_SUCCESS:
            self._learn_status = LEARN_STATUS_IDLE
            return self.async_show_progress_done(next_step_id="more_commands")

        if self._learn_status == LEARN_STATUS_TIMEOUT:
            self._learn_status = LEARN_STATUS_IDLE
            return self.async_show_progress_done(next_step_id="learn_failed")

        if self._learn_status != LEARN_STATUS_WAITING:
            await self._async_start_learning()

            if self._learn_status == LEARN_STATUS_TIMEOUT:
                self._learn_status = LEARN_STATUS_IDLE
                return self.async_show_progress_done(next_step_id="learn_failed")

        return self.async_show_progress(
            step_id="learn_command",
            progress_action="waiting",
        )

    async def async_step_learn_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Handle learn failure with retry/skip options."""
        if user_input is not None:
            if user_input[CONF_LEARN_FAIL_ACTION] == ACTION_RETRY:
                return await self.async_step_learn_command()

            self._current_cmd = None
            return await self.async_step_more_commands()

        return self.async_show_form(
            step_id="learn_failed",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LEARN_FAIL_ACTION): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[ACTION_RETRY, ACTION_SKIP],
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )


class RemoteManagerConfigFlow(_LearnCommandMixin, config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for Remote Manager."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize config flow state."""
        _LearnCommandMixin.__init__(self)
        self._data: dict[str, Any] = {}
        self._virtual_remotes: list[dict[str, Any]] = []
        self._current_vr: dict[str, Any] | None = None
        self._current_cmd: dict[str, Any] | None = None
        self._show_raw_code_field = False
        self._add_command_defaults: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return options flow handler."""
        return RemoteManagerOptionsFlow(config_entry)

    def _get_backing_remote_entity_id(self) -> str:
        return self._data[CONF_BACKING_REMOTE]

    def _get_current_virtual_remote_name(self) -> str:
        if self._current_vr is None:
            return ""
        return self._current_vr[CONF_VR_NAME]

    async def _async_resume_this_flow(self) -> None:
        await self.hass.config_entries.flow.async_configure(
            self.flow_id,
            user_input=None,
        )

    def _append_learned_command(self) -> None:
        """Append learned command to current virtual remote."""
        if self._current_vr is None or self._current_cmd is None:
            return

        self._current_vr[CONF_VR_COMMANDS].append(
            {
                CONF_CMD_ID: self._current_cmd[CONF_CMD_ID],
                CONF_CMD_NAME: self._current_cmd[CONF_CMD_NAME],
                CONF_CMD_MODE: CMD_MODE_LEARNED,
                CONF_CMD_DEVICE: self._current_vr[CONF_VR_NAME],
                CONF_CMD_COMMAND: self._current_cmd[CONF_CMD_NAME],
                CONF_CMD_NUM_REPEATS: self._current_cmd[CONF_CMD_NUM_REPEATS],
                CONF_CMD_DELAY_SECS: self._current_cmd[CONF_CMD_DELAY_SECS],
            }
        )
        self._current_cmd = None

    @callback
    def _reset_add_command_form_state(self) -> None:
        self._show_raw_code_field = False
        self._add_command_defaults = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Entry point for config flow."""
        if user_input is not None:
            self._data = {
                CONF_BACKING_REMOTE: user_input[CONF_BACKING_REMOTE],
                CONF_ENTRY_NAME: user_input[CONF_ENTRY_NAME],
            }
            return await self.async_step_add_virtual_remote()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_BACKING_REMOTE): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain=REMOTE_DOMAIN)
                    ),
                    vol.Required(CONF_ENTRY_NAME): selector.TextSelector(),
                }
            ),
        )

    async def async_step_add_virtual_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Create a virtual remote and begin adding commands."""
        if user_input is not None:
            self._current_vr = {
                CONF_VR_ID: str(uuid4()),
                CONF_VR_NAME: user_input[CONF_VR_FORM_NAME],
                CONF_VR_COMMANDS: [],
            }
            return await self.async_step_add_command()

        return self.async_show_form(
            step_id="add_virtual_remote",
            data_schema=vol.Schema(
                {vol.Required(CONF_VR_FORM_NAME): selector.TextSelector()}
            ),
        )

    async def async_step_add_command(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Add a command to the current virtual remote."""
        errors: dict[str, str] = {}

        if user_input is not None:
            mode = user_input[CONF_CMD_FORM_MODE]
            if mode == CMD_MODE_MANUAL and CONF_CMD_RAW_CODE not in user_input:
                self._show_raw_code_field = True
                self._add_command_defaults = user_input
                return self.async_show_form(
                    step_id="add_command",
                    data_schema=_build_add_command_schema(
                        show_raw_code=True,
                        defaults=user_input,
                    ),
                )

            if mode == CMD_MODE_MANUAL and not user_input[CONF_CMD_RAW_CODE].strip():
                errors[CONF_CMD_RAW_CODE] = "required"

            if not errors:
                self._current_cmd = {
                    CONF_CMD_ID: str(uuid4()),
                    CONF_CMD_NAME: user_input[CONF_CMD_FORM_NAME],
                    CONF_CMD_MODE: mode,
                    CONF_CMD_NUM_REPEATS: int(user_input[CONF_CMD_NUM_REPEATS]),
                    CONF_CMD_DELAY_SECS: float(user_input[CONF_CMD_DELAY_SECS]),
                }

                if mode == CMD_MODE_MANUAL:
                    if self._current_vr is not None:
                        self._current_vr[CONF_VR_COMMANDS].append(
                            {
                                **self._current_cmd,
                                CONF_CMD_RAW_CODE: user_input[CONF_CMD_RAW_CODE].strip(),
                            }
                        )
                    self._current_cmd = None
                    self._reset_add_command_form_state()
                    return await self.async_step_more_commands()

                self._reset_add_command_form_state()
                return await self.async_step_learn_command()

            self._show_raw_code_field = mode == CMD_MODE_MANUAL
            self._add_command_defaults = user_input

        return self.async_show_form(
            step_id="add_command",
            data_schema=_build_add_command_schema(
                show_raw_code=self._show_raw_code_field,
                defaults=self._add_command_defaults,
            ),
            errors=errors,
        )

    async def async_step_more_commands(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Loop gate for adding additional commands."""
        if user_input is not None:
            if user_input[CONF_ADD_ANOTHER]:
                return await self.async_step_add_command()

            if self._current_vr is not None:
                self._virtual_remotes.append(self._current_vr)
            return await self.async_step_finish()

        return self.async_show_form(
            step_id="more_commands",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADD_ANOTHER, default=False): selector.BooleanSelector()
                }
            ),
        )

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Finalize config flow and create entry."""
        del user_input
        return self.async_create_entry(
            title=self._data[CONF_ENTRY_NAME],
            data=self._data,
            options={CONF_VIRTUAL_REMOTES: self._virtual_remotes},
        )


class RemoteManagerOptionsFlow(_LearnCommandMixin, config_entries.OptionsFlow):
    """Options flow for Remote Manager."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize options flow state."""
        _LearnCommandMixin.__init__(self)
        self._config_entry = config_entry
        self._options: dict[str, Any] = deepcopy(dict(config_entry.options))
        self._options.setdefault(CONF_VIRTUAL_REMOTES, [])

        self._selected_vr_id: str | None = None
        self._selected_cmd_id: str | None = None

        self._current_vr: dict[str, Any] | None = None
        self._current_cmd: dict[str, Any] | None = None
        self._adding_new_vr = False
        self._relearning_existing_command = False

        self._show_raw_code_field = False
        self._add_command_defaults: dict[str, Any] = {}

    def _get_backing_remote_entity_id(self) -> str:
        return self._config_entry.data[CONF_BACKING_REMOTE]

    def _get_current_virtual_remote_name(self) -> str:
        if self._current_vr is None:
            return ""
        return self._current_vr[CONF_VR_NAME]

    async def _async_resume_this_flow(self) -> None:
        await self.hass.config_entries.options.async_configure(
            self.flow_id,
            user_input=None,
        )

    def _get_learn_service_data(self) -> dict[str, Any]:
        """Build learning service data for add/relearn operations."""
        if self._current_cmd is None:
            return {}

        if self._relearning_existing_command:
            return {
                "entity_id": self._get_backing_remote_entity_id(),
                "device": self._current_cmd.get(
                    CONF_CMD_DEVICE,
                    self._get_current_virtual_remote_name(),
                ),
                "command": self._current_cmd.get(
                    CONF_CMD_COMMAND,
                    self._current_cmd[CONF_CMD_NAME],
                ),
            }

        return super()._get_learn_service_data()

    def _append_learned_command(self) -> None:
        """Append learned command for add flow, or keep existing for relearn."""
        if self._current_vr is None or self._current_cmd is None:
            return

        if self._relearning_existing_command:
            self._current_cmd[CONF_CMD_MODE] = CMD_MODE_LEARNED
            self._current_cmd.setdefault(
                CONF_CMD_DEVICE,
                self._current_vr[CONF_VR_NAME],
            )
            self._current_cmd.setdefault(
                CONF_CMD_COMMAND,
                self._current_cmd[CONF_CMD_NAME],
            )
            return

        self._current_vr[CONF_VR_COMMANDS].append(
            {
                CONF_CMD_ID: self._current_cmd[CONF_CMD_ID],
                CONF_CMD_NAME: self._current_cmd[CONF_CMD_NAME],
                CONF_CMD_MODE: CMD_MODE_LEARNED,
                CONF_CMD_DEVICE: self._current_vr[CONF_VR_NAME],
                CONF_CMD_COMMAND: self._current_cmd[CONF_CMD_NAME],
                CONF_CMD_NUM_REPEATS: self._current_cmd[CONF_CMD_NUM_REPEATS],
                CONF_CMD_DELAY_SECS: self._current_cmd[CONF_CMD_DELAY_SECS],
            }
        )
        self._current_cmd = None

    @callback
    def _reset_add_command_form_state(self) -> None:
        self._show_raw_code_field = False
        self._add_command_defaults = {}

    def _find_virtual_remote(self, vr_id: str) -> dict[str, Any] | None:
        for virtual_remote in self._options[CONF_VIRTUAL_REMOTES]:
            if virtual_remote[CONF_VR_ID] == vr_id:
                return virtual_remote
        return None

    def _find_command(
        self,
        virtual_remote: dict[str, Any],
        command_id: str,
    ) -> dict[str, Any] | None:
        for command in virtual_remote[CONF_VR_COMMANDS]:
            if command[CONF_CMD_ID] == command_id:
                return command
        return None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Show top-level options menu."""
        del user_input
        menu_options = ["change_backing_remote", "add_virtual_remote"]
        if self._options[CONF_VIRTUAL_REMOTES]:
            menu_options.append("manage_virtual_remote")

        self._selected_vr_id = None
        self._selected_cmd_id = None

        return self.async_show_menu(step_id="init", menu_options=menu_options)

    async def async_step_change_backing_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Change the backing remote entity for this config entry."""
        if user_input is not None:
            updated_data = {
                **self._config_entry.data,
                CONF_BACKING_REMOTE: user_input[CONF_BACKING_REMOTE],
            }
            self.hass.config_entries.async_update_entry(
                self._config_entry,
                data=updated_data,
            )
            return self.async_create_entry(title="", data=self._options)

        return self.async_show_form(
            step_id="change_backing_remote",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_BACKING_REMOTE,
                        default=self._config_entry.data.get(CONF_BACKING_REMOTE, ""),
                    ): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain=REMOTE_DOMAIN)
                    )
                }
            ),
        )

    async def async_step_add_virtual_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Add a virtual remote through options flow."""
        if user_input is not None:
            self._current_vr = {
                CONF_VR_ID: str(uuid4()),
                CONF_VR_NAME: user_input[CONF_VR_FORM_NAME],
                CONF_VR_COMMANDS: [],
            }
            self._adding_new_vr = True
            self._relearning_existing_command = False
            return await self.async_step_add_command()

        return self.async_show_form(
            step_id="add_virtual_remote",
            data_schema=vol.Schema(
                {vol.Required(CONF_VR_FORM_NAME): selector.TextSelector()}
            ),
        )

    async def async_step_select_virtual_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Select a virtual remote to manage."""
        virtual_remotes = self._options[CONF_VIRTUAL_REMOTES]
        if not virtual_remotes:
            return await self.async_step_init()

        if user_input is not None:
            self._selected_vr_id = user_input[CONF_SELECT_VR]
            self._selected_cmd_id = None
            return await self.async_step_manage_virtual_remote()

        select_options = [
            selector.SelectOptionDict(
                value=virtual_remote[CONF_VR_ID],
                label=virtual_remote[CONF_VR_NAME],
            )
            for virtual_remote in virtual_remotes
        ]

        return self.async_show_form(
            step_id="select_virtual_remote",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SELECT_VR): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=select_options,
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_manage_virtual_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Manage a selected virtual remote."""
        del user_input
        if self._selected_vr_id is None:
            return await self.async_step_select_virtual_remote()

        virtual_remote = self._find_virtual_remote(self._selected_vr_id)
        if virtual_remote is None:
            return await self.async_step_select_virtual_remote()

        menu_options = ["add_command", "delete_virtual_remote"]
        if virtual_remote[CONF_VR_COMMANDS]:
            menu_options.insert(1, "manage_command")

        return self.async_show_menu(
            step_id="manage_virtual_remote",
            menu_options=menu_options,
        )

    async def async_step_add_command(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Add a command (new VR flow or existing VR flow)."""
        if self._current_vr is None:
            if self._selected_vr_id is None:
                return await self.async_step_select_virtual_remote()

            selected_vr = self._find_virtual_remote(self._selected_vr_id)
            if selected_vr is None:
                return await self.async_step_select_virtual_remote()

            self._current_vr = selected_vr
            self._adding_new_vr = False
            self._relearning_existing_command = False

        errors: dict[str, str] = {}

        if user_input is not None:
            mode = user_input[CONF_CMD_FORM_MODE]
            if mode == CMD_MODE_MANUAL and CONF_CMD_RAW_CODE not in user_input:
                self._show_raw_code_field = True
                self._add_command_defaults = user_input
                return self.async_show_form(
                    step_id="add_command",
                    data_schema=_build_add_command_schema(
                        show_raw_code=True,
                        defaults=user_input,
                    ),
                )

            if mode == CMD_MODE_MANUAL and not user_input[CONF_CMD_RAW_CODE].strip():
                errors[CONF_CMD_RAW_CODE] = "required"

            if not errors:
                self._current_cmd = {
                    CONF_CMD_ID: str(uuid4()),
                    CONF_CMD_NAME: user_input[CONF_CMD_FORM_NAME],
                    CONF_CMD_MODE: mode,
                    CONF_CMD_NUM_REPEATS: int(user_input[CONF_CMD_NUM_REPEATS]),
                    CONF_CMD_DELAY_SECS: float(user_input[CONF_CMD_DELAY_SECS]),
                }

                if mode == CMD_MODE_MANUAL:
                    self._current_vr[CONF_VR_COMMANDS].append(
                        {
                            **self._current_cmd,
                            CONF_CMD_RAW_CODE: user_input[CONF_CMD_RAW_CODE].strip(),
                        }
                    )
                    self._current_cmd = None
                    self._reset_add_command_form_state()
                    return await self.async_step_more_commands()

                self._reset_add_command_form_state()
                return await self.async_step_learn_command()

            self._show_raw_code_field = mode == CMD_MODE_MANUAL
            self._add_command_defaults = user_input

        return self.async_show_form(
            step_id="add_command",
            data_schema=_build_add_command_schema(
                show_raw_code=self._show_raw_code_field,
                defaults=self._add_command_defaults,
            ),
            errors=errors,
        )

    async def async_step_more_commands(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Loop gate for adding commands in options flow."""
        if self._relearning_existing_command:
            self._relearning_existing_command = False
            self._current_cmd = None
            self._current_vr = None
            return self.async_create_entry(title="", data=self._options)

        if user_input is not None:
            if user_input[CONF_ADD_ANOTHER]:
                return await self.async_step_add_command()

            if self._adding_new_vr and self._current_vr is not None:
                self._options[CONF_VIRTUAL_REMOTES].append(self._current_vr)

            self._adding_new_vr = False
            self._current_vr = None
            self._current_cmd = None
            return self.async_create_entry(title="", data=self._options)

        return self.async_show_form(
            step_id="more_commands",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADD_ANOTHER, default=False): selector.BooleanSelector()
                }
            ),
        )

    async def async_step_select_command(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Select command from selected virtual remote."""
        if self._selected_vr_id is None:
            return await self.async_step_select_virtual_remote()

        virtual_remote = self._find_virtual_remote(self._selected_vr_id)
        if virtual_remote is None:
            return await self.async_step_select_virtual_remote()

        commands = virtual_remote[CONF_VR_COMMANDS]
        if not commands:
            return await self.async_step_manage_virtual_remote()

        if user_input is not None:
            self._selected_cmd_id = user_input[CONF_SELECT_CMD]
            return await self.async_step_manage_command()

        select_options = [
            selector.SelectOptionDict(
                value=command[CONF_CMD_ID],
                label=command[CONF_CMD_NAME],
            )
            for command in commands
        ]

        return self.async_show_form(
            step_id="select_command",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SELECT_CMD): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=select_options,
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_manage_command(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Manage a selected command."""
        del user_input
        if self._selected_vr_id is None:
            return await self.async_step_select_virtual_remote()

        virtual_remote = self._find_virtual_remote(self._selected_vr_id)
        if virtual_remote is None:
            return await self.async_step_select_virtual_remote()

        if self._selected_cmd_id is None:
            return await self.async_step_select_command()

        command = self._find_command(virtual_remote, self._selected_cmd_id)
        if command is None:
            return await self.async_step_select_command()

        menu_options = ["rename_command", "edit_command_params", "delete_command"]
        if command.get(CONF_CMD_MODE) == CMD_MODE_LEARNED:
            menu_options.insert(0, "relearn_command")

        return self.async_show_menu(step_id="manage_command", menu_options=menu_options)

    async def async_step_relearn_command(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Trigger relearn for an existing learned command."""
        del user_input
        if self._selected_vr_id is None or self._selected_cmd_id is None:
            return await self.async_step_manage_virtual_remote()

        virtual_remote = self._find_virtual_remote(self._selected_vr_id)
        if virtual_remote is None:
            return await self.async_step_select_virtual_remote()

        command = self._find_command(virtual_remote, self._selected_cmd_id)
        if command is None:
            return await self.async_step_select_command()

        self._current_vr = virtual_remote
        self._current_cmd = command
        self._relearning_existing_command = True
        return await self.async_step_learn_command()

    async def async_step_rename_command(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Rename selected command."""
        if self._selected_vr_id is None or self._selected_cmd_id is None:
            return await self.async_step_manage_virtual_remote()

        virtual_remote = self._find_virtual_remote(self._selected_vr_id)
        if virtual_remote is None:
            return await self.async_step_select_virtual_remote()

        command = self._find_command(virtual_remote, self._selected_cmd_id)
        if command is None:
            return await self.async_step_select_command()

        if user_input is not None:
            command[CONF_CMD_NAME] = user_input[CONF_CMD_FORM_NAME]
            return self.async_create_entry(title="", data=self._options)

        return self.async_show_form(
            step_id="rename_command",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CMD_FORM_NAME,
                        default=command[CONF_CMD_NAME],
                    ): selector.TextSelector()
                }
            ),
        )

    async def async_step_edit_command_params(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Edit repeat and delay parameters for selected command."""
        if self._selected_vr_id is None or self._selected_cmd_id is None:
            return await self.async_step_manage_virtual_remote()

        virtual_remote = self._find_virtual_remote(self._selected_vr_id)
        if virtual_remote is None:
            return await self.async_step_select_virtual_remote()

        command = self._find_command(virtual_remote, self._selected_cmd_id)
        if command is None:
            return await self.async_step_select_command()

        if user_input is not None:
            command[CONF_CMD_NUM_REPEATS] = int(user_input[CONF_CMD_NUM_REPEATS])
            command[CONF_CMD_DELAY_SECS] = float(user_input[CONF_CMD_DELAY_SECS])
            return self.async_create_entry(title="", data=self._options)

        return self.async_show_form(
            step_id="edit_command_params",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CMD_NUM_REPEATS,
                        default=command.get(CONF_CMD_NUM_REPEATS, 1),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=1, max=20, step=1)
                    ),
                    vol.Required(
                        CONF_CMD_DELAY_SECS,
                        default=command.get(CONF_CMD_DELAY_SECS, 0),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=5, step=0.1)
                    ),
                }
            ),
        )

    async def async_step_delete_command(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Delete selected command."""
        if self._selected_vr_id is None or self._selected_cmd_id is None:
            return await self.async_step_manage_virtual_remote()

        virtual_remote = self._find_virtual_remote(self._selected_vr_id)
        if virtual_remote is None:
            return await self.async_step_select_virtual_remote()

        if user_input is not None:
            if user_input[CONF_CONFIRM]:
                virtual_remote[CONF_VR_COMMANDS] = [
                    command
                    for command in virtual_remote[CONF_VR_COMMANDS]
                    if command[CONF_CMD_ID] != self._selected_cmd_id
                ]

                if not virtual_remote[CONF_VR_COMMANDS]:
                    self._options[CONF_VIRTUAL_REMOTES] = [
                        candidate
                        for candidate in self._options[CONF_VIRTUAL_REMOTES]
                        if candidate[CONF_VR_ID] != self._selected_vr_id
                    ]
                    self._selected_vr_id = None

                self._selected_cmd_id = None
                return self.async_create_entry(title="", data=self._options)

            return await self.async_step_manage_command()

        return self.async_show_form(
            step_id="delete_command",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CONFIRM, default=False): selector.BooleanSelector()
                }
            ),
        )

    async def async_step_delete_virtual_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Delete selected virtual remote."""
        if self._selected_vr_id is None:
            return await self.async_step_select_virtual_remote()

        if user_input is not None:
            if user_input[CONF_CONFIRM]:
                self._options[CONF_VIRTUAL_REMOTES] = [
                    virtual_remote
                    for virtual_remote in self._options[CONF_VIRTUAL_REMOTES]
                    if virtual_remote[CONF_VR_ID] != self._selected_vr_id
                ]
                self._selected_vr_id = None
                self._selected_cmd_id = None
                return self.async_create_entry(title="", data=self._options)

            return await self.async_step_manage_virtual_remote()

        return self.async_show_form(
            step_id="delete_virtual_remote",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CONFIRM, default=False): selector.BooleanSelector()
                }
            ),
        )
