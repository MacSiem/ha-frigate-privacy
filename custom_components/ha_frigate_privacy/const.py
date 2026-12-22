"""Constants for Frigate Privacy."""

from __future__ import annotations

DOMAIN = "ha_frigate_privacy"
VERSION = "6.11.0"
CARD_FILENAME = "ha-frigate-privacy-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILENAME}"
STATIC_URL_BASE = f"/{DOMAIN}"
CARD_ELEMENT = "ha-frigate-privacy"
PANEL_URL_PATH = "ha-frigate-privacy"
PANEL_TITLE = "Frigate Privacy"
PANEL_ICON = "mdi:cctv-off"

EVENT_STATE_CHANGED = f"{DOMAIN}_state_changed"

DATA_CHANNELS = "channels"
DATA_DEFAULT_SCOPES = "default_scopes"
DATA_ENTITY_HUB = "_entity_hub"
DATA_FRONTEND_REGISTERED = "_frontend_registered"
DATA_HARD_STOP = "hard_stop"
DATA_PANEL_REGISTERED = "_panel_registered"
DATA_COMMANDS = "commands"
DATA_RECOVERY_READY = "recovery_ready"
DATA_SCHEDULER = "scheduler"
DATA_SERVICES_REGISTERED = "_services_registered"
DATA_STORAGE = "storage"
DATA_WS_REGISTERED = "_ws_registered"

SERVICE_EXTEND_PRIVACY = "extend_privacy"

SERVICE_GET_STATUS = "get_status"
SERVICE_PAUSE_CAMERA = "pause_camera"
SERVICE_RESUME_CAMERA = "resume_camera"
SERVICE_START_FRIGATE = "start_frigate"
SERVICE_STOP_FRIGATE = "stop_frigate"

# Admin opt-in: active non-admin users may pause and resume privacy (only).
OPTION_HOUSEHOLD_CAN_PAUSE = "household_can_pause"
# Explicit administrator opt-in: also cut restreams whose source has a password
# written in plain text (restoring them puts it in Frigate's access log).
OPTION_RESTREAM_LITERAL_CREDENTIALS = "restream_literal_credentials"

# Opt-in hard stop of the whole Frigate add-on (Supervisor installs only).
OPTION_HARD_STOP_ENABLED = "hard_stop_enabled"
OPTION_HARD_STOP_ADDON = "hard_stop_addon"

STORAGE_KEY = DOMAIN
STORAGE_VERSION = 1

FEATURE_SCOPES = ("recordings", "snapshots", "detect", "motion", "audio_detection", "review_alerts", "review_detections", "camera")
STREAM_TYPES = ("all", "main", "sub", "live_view", *FEATURE_SCOPES)

# Extra Frigate per-camera controls handled only in the "all" scope or when
# requested explicitly through ``features``. Descriptions use the Frigate HA
# switches when those (disabled-by-default) entities are enabled, otherwise MQTT.
EXTRA_CHANNELS = ("object_descriptions", "review_descriptions", "birdseye", "notifications", "audio_transcription")
SWITCH_CHANNELS = ("object_descriptions", "review_descriptions")
# Frigate does not persist these runtime toggles across its own restarts.
NON_PERSISTENT_CHANNELS = ("notifications", "audio_transcription")
FEATURES = (*FEATURE_SCOPES, *EXTRA_CHANNELS, "live_view")
CUSTOM_SCOPE = "custom"

PRIVACY_STATES = ("active", "pausing", "paused", "partial", "resuming", "error", "overridden")

# Public, documented events. EVENT_STATE_CHANGED stays internal.
EVENT_PAUSED = f"{DOMAIN}_paused"
EVENT_RESUMED = f"{DOMAIN}_resumed"
EVENT_PARTIAL = f"{DOMAIN}_partial"
EVENT_FAILED = f"{DOMAIN}_failed"
EVENT_OVERRIDDEN = f"{DOMAIN}_overridden"
PUBLIC_EVENTS = {
    "paused": EVENT_PAUSED,
    "resumed": EVENT_RESUMED,
    "partial": EVENT_PARTIAL,
    "failed": EVENT_FAILED,
    "overridden": EVENT_OVERRIDDEN,
}

# Public, documented hard-stop events (not per camera, so no device triggers).
EVENT_FRIGATE_STOPPED = f"{DOMAIN}_frigate_stopped"
EVENT_FRIGATE_STARTED = f"{DOMAIN}_frigate_started"
EVENT_HARD_STOP_FAILED = f"{DOMAIN}_frigate_hard_stop_failed"
HARD_STOP_EVENTS = {
    "stopped": EVENT_FRIGATE_STOPPED,
    "started": EVENT_FRIGATE_STARTED,
    "failed": EVENT_HARD_STOP_FAILED,
}
