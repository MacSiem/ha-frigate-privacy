"""What a household member is told about one camera's privacy.

The rule: privacy is called "on" only when the whole scope is paused and the
camera is proven not to record. Everything else gets its own name.
"""

from __future__ import annotations

from typing import Any

from .const import DATA_SCHEDULER, DOMAIN
from .scope import can_complete, full_scope


def _recording_stopped(hass: Any, camera_id: str, record: dict[str, Any]) -> bool:
    """The camera itself or its recording was seen off by this pause, and
    neither was turned on again since."""
    from .control import _camera_is_enabled, _switches_for_base  # noqa: PLC0415 - avoid import cycle

    recordings = [item["entity_id"] for item in _switches_for_base(hass, camera_id, ("_recordings",))]
    camera = record.get("camera_entity_id")
    if (camera and _camera_is_enabled(hass, camera)) or any(
        (state := hass.states.get(entity_id)) is not None and state.state == "on" for entity_id in recordings
    ):
        return False
    off = {*(record.get("switches") or []), *(record.get("preexisting_off") or [])}
    return bool(record.get("camera_toggled") or record.get("camera_preexisting_off") or off.intersection(recordings))


def _restoring(hass: Any, camera_id: str, record: dict[str, Any]) -> bool:
    """The pause is being applied again (Home Assistant restart) and not confirmed yet."""
    scheduler = ((getattr(hass, "data", None) or {}).get(DOMAIN) or {}).get(DATA_SCHEDULER)
    restoring = getattr(scheduler, "restoring", None)
    return bool(callable(restoring) and restoring(camera_id, record))


def household_status(hass: Any, camera_id: str, record: dict[str, Any] | None) -> str:
    """``off``, ``starting``, ``on``, ``limited``, ``incomplete`` or ``ending``."""
    if not record or not record.get("active", True):
        return "off"
    phase = record.get("phase") or "paused"
    if phase in {"pausing", "resuming"}:
        return "starting" if phase == "pausing" else "ending"
    if phase == "paused" and not full_scope(record):
        return "limited"
    if (phase != "paused" or not can_complete(record) or not _recording_stopped(hass, camera_id, record)
            or _restoring(hass, camera_id, record)):
        return "incomplete"
    return "on"


def _live_view_may_work(record: dict[str, Any]) -> bool:
    """The camera is private, but its stream was not proven cut (only yes or no for the household)."""
    return (record.get("restream") or {}).get("status") not in {"detached", "not_applicable"}


def household_camera(hass: Any, camera: dict[str, Any], record: dict[str, Any] | None) -> dict[str, Any]:
    """Only what a household member needs: no topology, targets or history."""
    record = record or {}
    camera_id = camera["camera_id"]
    phase = record.get("phase") if record else "active"
    status = household_status(hass, camera_id, record)
    return {
        "camera_id": camera_id,
        "name": str(camera.get("name") or camera_id)[:100],
        # Some privacy record exists; ``status`` says whether it is complete.
        "private": bool(record) and phase in {"paused", "partial", "pausing", "error"},
        "partial_scope": bool(record) and status != "off" and not full_scope(record),
        "status": status,
        "can_turn_on": status == "off" or (status in {"limited", "incomplete"} and can_complete(record)),
        "live_view_may_work": status == "on" and _live_view_may_work(record),
        "phase": phase,
        "ends_at": record.get("ends_at") if record else None,
        "schedule": bool(record) and (record.get("source") == "schedule" or bool(record.get("active_schedule_ids"))),
    }


async def async_all_on(hass: Any, storage: Any, result: dict[str, Any]) -> bool:
    """Whether every camera of a pause result is now in complete, confirmed privacy."""
    if not result.get("ok"):
        return False
    for item in result.get("results") or []:
        camera_id = str(item.get("camera_id") or "")
        if household_status(hass, camera_id, await storage.async_get_paused(camera_id)) != "on":
            return False
    return True
