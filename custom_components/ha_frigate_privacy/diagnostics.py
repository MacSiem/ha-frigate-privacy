"""Diagnostics for Frigate Privacy: counts, versions and option flags only.

No camera names, IDs, entity IDs, URLs, credentials, IP addresses, schedule
labels or notification targets leave Home Assistant through this file.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    DATA_CHANNELS, DATA_HARD_STOP, DATA_RECOVERY_READY, DATA_STORAGE, DOMAIN,
    OPTION_HARD_STOP_ADDON, OPTION_HARD_STOP_ENABLED, VERSION,
)
from .control import discover_frigate_cameras
from .status import privacy_enforced, privacy_state, record_scope, record_source

_BOOLEAN_OPTIONS = ("notify_errors", "notify_paused", "notify_resumed", "notify_scheduled", OPTION_HARD_STOP_ENABLED)


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Return a redacted summary of the integration state."""
    bucket = hass.data.get(DOMAIN, {})
    storage = bucket.get(DATA_STORAGE)
    state = await storage.async_get_state() if storage is not None else {}
    records = [record for record in (state.get("paused") or {}).values() if isinstance(record, dict)]
    schedules = [item for item in (state.get("schedules") or []) if isinstance(item, dict)]
    options = entry.options or {}
    manager = bucket.get(DATA_HARD_STOP)
    hard_stop = manager.status() if manager is not None else None
    return {
        "version": VERSION,
        "entry_version": entry.version,
        "recovery_ready": bool(bucket.get(DATA_RECOVERY_READY, False)),
        "options": {
            **{key: bool(options.get(key, False)) for key in _BOOLEAN_OPTIONS},
            "notifications_configured": bool(options.get("notify_destination")),
            "trusted_actions": len(options.get("trusted_actions") or []),
            "hard_stop_addon_selected": bool(options.get(OPTION_HARD_STOP_ADDON)),
        },
        "cameras": {
            "discovered": len(discover_frigate_cameras(hass)),
            "active_records": len(records),
            "by_state": dict(Counter(privacy_state(record) for record in records)),
            "by_scope": dict(Counter(str(record_scope(record)) for record in records)),
            "by_source": dict(Counter(record_source(record) for record in records)),
            "enforced": sum(1 for record in records if privacy_enforced(record)),
            "resume_blocked": sum(1 for record in records if record.get("resume_blocked")),
            "timed": sum(1 for record in records if record.get("ends_at")),
        },
        "schedules": {
            "total": len(schedules),
            "enabled": sum(1 for item in schedules if item.get("enabled", True)),
        },
        "last_outcome": state.get("last_outcome"),
        "mqtt_channels": bucket.get(DATA_CHANNELS) is not None,
        "hard_stop": None if hard_stop is None else {
            key: hard_stop.get(key) for key in ("phase", "active", "problem", "available", "allowed")
        },
    }
