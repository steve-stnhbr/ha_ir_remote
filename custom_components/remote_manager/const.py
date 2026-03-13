"""Constants for Remote Manager."""

DOMAIN = "remote_manager"

# Config entry data keys
CONF_BACKING_REMOTE = "backing_remote"  # entity_id of the backing remote.*
CONF_ENTRY_NAME = "entry_name"  # friendly name for this config entry

# Options keys
CONF_VIRTUAL_REMOTES = "virtual_remotes"  # list of virtual remote dicts

# Virtual remote dict keys
CONF_VR_ID = "id"  # uuid string
CONF_VR_NAME = "name"  # user-given name, used as HA Device name
CONF_VR_COMMANDS = "commands"  # list of command dicts

# Command dict keys
CONF_CMD_ID = "id"  # uuid string
CONF_CMD_NAME = "name"  # user-given button label
CONF_CMD_MODE = "mode"  # "learned" | "manual"
CONF_CMD_DEVICE = "device"  # for learned: device arg passed to learn_command
CONF_CMD_COMMAND = "command"  # for learned: command arg passed to learn_command
CONF_CMD_RAW_CODE = "raw_code"  # for manual: raw IR code string
CONF_CMD_NUM_REPEATS = "num_repeats"  # int, default 1
CONF_CMD_DELAY_SECS = "delay_secs"  # float, default 0

# Learn flow
LEARN_TIMEOUT_SECONDS = 30
LOCALTUYA_RC_NOTIFICATION_PREFIX = "localtuya_rc"  # used to identify success notifications

# Remote services
REMOTE_DOMAIN = "remote"
SERVICE_LEARN_COMMAND = "learn_command"
SERVICE_SEND_COMMAND = "send_command"

# Event names
EVENT_PERSISTENT_NOTIFICATIONS_UPDATED = "persistent_notifications_updated"

# Command modes
CMD_MODE_LEARNED = "learned"
CMD_MODE_MANUAL = "manual"

# Config/option flow field keys
CONF_VR_FORM_NAME = "vr_name"
CONF_CMD_FORM_NAME = "cmd_name"
CONF_CMD_FORM_MODE = "cmd_mode"
CONF_LEARN_FAIL_ACTION = "action"
CONF_ADD_ANOTHER = "add_another"
CONF_SELECT_VR = "virtual_remote"
CONF_SELECT_CMD = "command"
CONF_CONFIRM = "confirm"

# Learn failed actions
ACTION_RETRY = "retry"
ACTION_SKIP = "skip"
