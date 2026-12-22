"""Pure privacy status projection and public automation events."""

from __future__ import annotations

from typing import Any

from .const import (
    CUSTOM_SCOPE,
    DATA_DEFAULT_SCOPES,
    DOMAIN,
    EVENT_STATE_CHANGED,
    PUBLIC_EVENTS,
    STREAM_TYPES,
)

DEFAULT_SCOPE = "all"

# Target outcomes that prove the target is in its private state.
CONFIRMED_OUTCOMES = {"paused", "preexisting_off", "missing"}
# An unknown channel (no Frigate state seen) may still be running, so it keeps
# privacy_enforced off. An unsupported channel does not exist on that Frigate.
CHANNEL_CONFIRMED = {"paused", "preexisting_off", "unsupported"}
EVENT_SOURCES = {"manual", "schedule", "automation"}


def privacy_state(record: dict[str, Any] | None) -> str:
    """Project one durable record onto the public privacy_state enum."""
    if not record:
        return "active"
    if record.get("overridden") and not record.get("active", True):
        return "overridden"
    if not record.get("active", True):
        return "active"
    if record.get("resume_blocked"):
        return "error"  # it could not be turned off, although it is kept like any other
    phase = record.get("phase") or "paused"
    return phase if phase in {"pausing", "paused", "partial", "resuming", "error"} else "error"


def privacy_enforced(record: dict[str, Any] | None) -> bool:
    """On only while paused and every target the integration controls is confirmed.

    Unsupported or unknown extra channels are never reported as stopped. An
    unsupported channel does not exist on that Frigate; an unknown channel may
    still be running, so it keeps enforced off.
    """
    if (privacy_state(record) != "paused" or record.get("interruption")
            or record.get("interrupted_from") or record.get("resume_blocked")):
        return False
    outcomes = record.get("target_outcomes") or {}
    if not isinstance(outcomes, dict) or any(value not in CONFIRMED_OUTCOMES for value in outcomes.values()):
        return False
    channel_outcomes = record.get("channel_outcomes") or {}
    if not isinstance(channel_outcomes, dict):
        return False
    return all(value in CHANNEL_CONFIRMED for value in channel_outcomes.values())


def record_scope(record: dict[str, Any] | None) -> str | None:
    if not record:
        return None
    return CUSTOM_SCOPE if record.get("features") else record.get("stream_type")


def record_source(record: dict[str, Any] | None) -> str:
    """Return manual, schedule or automation for a pause record."""
    if not record:
        return "manual"
    if record.get("source") == "schedule":
        return "schedule"
    initiator = record.get("initiator")
    return initiator if initiator in EVENT_SOURCES else "manual"


def context_source(context: Any | None) -> str:
    """A service call without a user is an automation or script action."""
    if context is not None and getattr(context, "user_id", None) is None:
        return "automation"
    return "manual"


def fire_public_event(
    hass: Any,
    kind: str,
    camera_id: str,
    record: dict[str, Any] | None,
    *,
    phase: str | None = None,
    source: str | None = None,
    reason: str | None = None,
    operation_id: str | None = None,
) -> None:
    """Fire one documented event for automations and device triggers."""
    event_type = PUBLIC_EVENTS.get(kind)
    bus = getattr(hass, "bus", None)
    if event_type is None or bus is None:
        return
    record = record or {}
    # A schedule or a full request widened this pause: it covers everything.
    widened = bool(record.get("extension"))
    data = {
        "camera_id": camera_id,
        "scope": "all" if widened else record_scope(record),
        "phase": phase or privacy_state(record),
        "source": source if source in EVENT_SOURCES else record_source(record),
        "ends_at": record.get("ends_at"),
        "operation_id": operation_id or record.get("operation_id"),
    }
    if record.get("features") and not widened:
        data["features"] = list(record["features"])
    if reason:
        data["reason"] = reason
    # Audit: who started (or ended) this privacy window. The HA context makes
    # the logbook show the user; automations and schedules have no user.
    user_id = record.get("resume_request_user_id") if kind == "resumed" else record.get("request_user_id")
    if isinstance(user_id, str) and user_id:
        data["user_id"] = user_id
        try:
            from homeassistant.core import Context  # noqa: PLC0415

            bus.async_fire(event_type, data, context=Context(user_id=user_id))
            return
        except (ImportError, TypeError):
            pass
    bus.async_fire(event_type, data)


def notify_record_changed(hass: Any, camera_id: str) -> None:
    """Ask this integration's own entities to re-read one durable record."""
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})


def default_scope(hass: Any, camera_id: str) -> str:
    """Return the persisted default scope for one camera (``all`` until chosen)."""
    scopes = (getattr(hass, "data", {}) or {}).get(DOMAIN, {}).get(DATA_DEFAULT_SCOPES) or {}
    value = scopes.get(camera_id)
    return value if value in STREAM_TYPES else DEFAULT_SCOPE
