"""Constants for Tuya Vacuum Local."""

DOMAIN = "tuya_vacuum"

CONF_DEVICE_ID = "device_id"
CONF_DEVICE_IP = "device_ip"
CONF_DEVICE_KEY = "device_key"
CONF_DEVICE_VERSION = "device_version"
CONF_CLIENT_ID = "tuya_client_id"
CONF_CLIENT_SECRET = "tuya_client_secret"
CONF_REGION = "tuya_region"
# Models that follow the standard Tuya laser-vacuum protocol (e.g. Liectroux X6)
CONF_STANDARD_PROTOCOL = "standard_protocol"
CONF_P2P_PASSWORD = "p2p_password"  # enables the live map (Tuya P2P over LAN)

REGIONS = {
    "eu": "https://openapi.tuyaeu.com",
    "us": "https://openapi.tuyaus.com",
    "cn": "https://openapi.tuyacn.com",
    "in": "https://openapi.tuyain.com",
}

# Datapoints (verified on XU3100, product wmxapn5hrbtuaw36)
DP_POWER_GO = "1"
DP_PAUSE = "2"
DP_MODE = "4"  # smart / zone / pose / part / chargego (selectroom is device-set)
DP_STATUS = "5"
DP_CLEAN_TIME = "6"
DP_CLEAN_AREA = "7"
DP_BATTERY = "8"
DP_SUCTION = "9"
DP_WATER = "10"
DP_SEEK = "11"
DP_COMMAND = "15"
DP_EDGE_BRUSH = "17"
DP_ROLL_BRUSH = "19"
DP_FILTER = "21"
DP_MOP = "23"
DP_FAULT = "28"
DP_TOTAL_AREA = "29"
DP_TOTAL_COUNT = "30"
DP_TOTAL_TIME = "31"

SUCTION_OPTIONS = ["gentle", "normal", "strong", "strong_plus"]  # DP9 values
# HA fan_speed names, chosen so Matter bridges map them to Quiet/Auto/Max.
FAN_SPEEDS = {"quiet": "gentle", "normal": "normal", "strong": "strong", "max": "strong_plus"}
FAN_SPEED_FROM_DP = {v: k for k, v in FAN_SPEEDS.items()}
# Cleaning modes (select). "auto" = use each room's stored preferences.
CLEANING_MODES = ["auto", "vacuum", "mop", "vacuum_and_mop"]
WATER_OPTIONS = ["closed", "low", "middle", "high"]

STATUS_CLEANING = {
    "cleaning", "smart", "select_room", "selectroom", "zone_clean", "part_clean",
    "goto_pos", "pos_arrived", "pos_unarrive", "repositing",
}
STATUS_DOCKED = {"charging", "charge_done", "amicro_collect_dust"}
STATUS_RETURNING = {"goto_charge"}
STATUS_PAUSED = {"paused", "pause"}
STATUS_ERROR = {"fault"}

MAP_REFRESH_IDLE = 1800  # s
MAP_REFRESH_CLEANING = 30  # s
