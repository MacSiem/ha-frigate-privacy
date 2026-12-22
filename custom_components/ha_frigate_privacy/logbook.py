"""Logbook descriptions for public Frigate Privacy events."""

from __future__ import annotations

from homeassistant.core import callback

from .const import DOMAIN, HARD_STOP_EVENTS, PUBLIC_EVENTS

_MESSAGES = {
    "paused": "privacy pause confirmed",
    "resumed": "privacy pause ended",
    "partial": "privacy pause is incomplete",
    "failed": "privacy action failed",
    "overridden": "privacy pause was overridden outside Frigate Privacy",
}


_HARD_STOP_MESSAGES = {
    "stopped": "Frigate add-on stopped by Frigate Privacy",
    "started": "Frigate add-on started again",
    "failed": "Frigate add-on stop or start was not confirmed",
}


def describe_event(event_type: str, data: dict) -> dict[str, str]:
    """Return a logbook entry without private details."""
    hard_stop = next((key for key, value in HARD_STOP_EVENTS.items() if value == event_type), None)
    if hard_stop is not None:
        message = _HARD_STOP_MESSAGES[hard_stop]
        if hard_stop == "failed" and data.get("action"):
            message = f"{message} ({data['action']})"
        return {"name": "Frigate Privacy", "message": message}
    kind = next((key for key, value in PUBLIC_EVENTS.items() if value == event_type), "")
    message = _MESSAGES.get(kind, "privacy state changed")
    scope = data.get("scope")
    if kind == "paused" and scope and scope != "all":
        message = f"only part of the camera functions paused (scope: {scope}); the camera may still record"
    elif scope and kind in {"paused", "partial"}:
        message = f"{message} (scope: {scope})"
    reason = data.get("reason")
    if reason and kind in {"partial", "failed", "resumed"}:
        message = f"{message}: {reason}"
    return {"name": f"Frigate Privacy {data.get('camera_id') or ''}".strip(), "message": message}


@callback
def async_describe_events(hass, async_describe_event) -> None:
    @callback
    def _describe(event):
        return describe_event(event.event_type, dict(event.data))

    for event_type in (*PUBLIC_EVENTS.values(), *HARD_STOP_EVENTS.values()):
        async_describe_event(DOMAIN, event_type, _describe)
