"""Constants for the Simyo integration."""

from datetime import timedelta

DOMAIN = "simyo"

CONF_PHONE_NUMBER = "phone_number"
CONF_DEVICE_ID = "device_id"
CONF_SESSION_TOKEN = "session_token"
CONF_RELOGIN_BLOCKED = "relogin_blocked"
CONF_VERIFICATION_CODE = "verification_code"

DEFAULT_SCAN_INTERVAL = timedelta(hours=5)

API_BASE = "https://appapi.simyo.nl/webapi/api"

# Identifies the Android app, not an account; it is the same for every user.
CLIENT_TOKEN = "e77b7e2f43db41bb95b17a2a11581a38"
CLIENT_PLATFORM = "android"
CLIENT_VERSION = "4.31.2"
USER_AGENT = f"MijnSimyoFT/{CLIENT_VERSION} (Android)"
