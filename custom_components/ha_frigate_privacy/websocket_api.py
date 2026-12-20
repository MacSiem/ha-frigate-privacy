"""WebSocket API for Frigate Privacy."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .const import (
    DATA_HARD_STOP,
    DATA_SCHEDULER,
    DATA_RECOVERY_READY,
    DATA_STORAGE,
    DOMAIN,
    EVENT_STATE_CHANGED,
    FEATURES,
    STREAM_TYPES,
)
from .control import (
    async_extend_privacy,
    async_pause_cameras,
    async_resume_cameras,
    discover_frigate_cameras,
    project_camera_records,
)
from .hard_stop import MAX_DURATION_MINUTES, HardStopError, refuses_camera_requests
from .replay import ReplayFilterSaturatedError
from .storage import (
    FrigatePrivacyStorage,
    ReplayIntegrityError,
    ScheduleValidationError,
    StorageWriteError,
)

_LOGGER = logging.getLogger(__name__)

_CAMERA_REF = vol.All(str, vol.Length(min=1, max=255))
_CAMERA_REFS = vol.All([_CAMERA_REF], vol.Length(min=1, max=64))
_CAMERA_FIELD = vol.Any(_CAMERA_REF, _CAMERA_REFS)
_OPERATION_ID = vol.All(str, vol.Length(min=1, max=128))
_SCHEDULE_ID = vol.All(str, vol.Length(min=1, max=128))
_SCHEDULES = vol.All([dict], vol.Length(max=256))


def _send_recovery_pending(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> bool:
    """Reject mutations while exact persisted targets await reconciliation."""
    if hass.data.get(DOMAIN, {}).get(DATA_RECOVERY_READY, False):
        return False
    connection.send_error(
        msg["id"],
        "recovery_pending",
        "Frigate Privacy is still reconciling persisted privacy state",
    )
    return True


def _send_hard_stopped(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> bool:
    """Refuse per-camera changes while Frigate Privacy has stopped Frigate."""
    if not refuses_camera_requests(hass):
        return False
    connection.send_error(
        msg["id"],
        "frigate_hard_stopped",
        "Frigate was stopped by Frigate Privacy; start Frigate first",
    )
    return True


def _storage(hass: HomeAssistant) -> FrigatePrivacyStorage:
    return hass.data[DOMAIN][DATA_STORAGE]


# Camera topology, privacy schedules, and paused-state evidence reveal household
# routines. Keep every command admin-only rather than bypassing HA entity-level
# visibility through a custom aggregate endpoint.
def _cameras_with_channels(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Discovered cameras plus per-channel capability (no topics or entity ids)."""
    cameras = discover_frigate_cameras(hass)
    for camera in cameras:
        try:
            from .control import public_camera_channels  # noqa: PLC0415
            camera["channels"] = public_camera_channels(hass, camera["camera_id"])
        except Exception:  # noqa: BLE001 - capability is optional UI detail
            camera["channels"] = {}
    return cameras


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/list_cameras"})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_list_cameras(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return Frigate cameras discovered from switch.<cam>_detect/_recordings."""
    connection.send_result(msg["id"], {"cameras": _cameras_with_channels(hass)})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/get_schedules"})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_get_schedules(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return persisted privacy schedules."""
    connection.send_result(msg["id"], {"schedules": await _storage(hass).async_get_schedules()})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/set_schedule",
        vol.Optional("action", default="upsert"): vol.In(
            ["upsert", "delete", "replace_all", "clear"]
        ),
        vol.Optional("schedule"): dict,
        vol.Optional("schedule_id"): _SCHEDULE_ID,
        vol.Optional("schedules"): _SCHEDULES,
        vol.Optional("operation_id"): _OPERATION_ID,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_set_schedule(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Create, update, delete, replace, or clear schedules."""
    if _send_recovery_pending(hass, connection, msg):
        return
    storage = _storage(hass)
    action = msg["action"]
    try:
        result = await storage.async_apply_schedule_operation(
            operation_id=msg.get("operation_id"),
            action=action,
            schedule=msg.get("schedule"),
            schedule_id=msg.get("schedule_id"),
            schedules=msg.get("schedules"),
            request_user_id=getattr(connection.context(msg), "user_id", None),
        )
    except ReplayFilterSaturatedError:
        connection.send_error(
            msg["id"],
            "replay_saturated",
            "Replay protection is full; no schedule change was applied",
        )
        return
    except ReplayIntegrityError:
        connection.send_error(
            msg["id"],
            "replay_integrity",
            "Replay protection could not be verified; schedule changes are blocked",
        )
        return
    except StorageWriteError:
        connection.send_error(
            msg["id"],
            "storage_failed",
            "The schedule was not durably saved",
        )
        return
    except ScheduleValidationError as err:
        connection.send_error(msg["id"], err.code, str(err))
        return
    except ValueError:
        connection.send_error(
            msg["id"], "invalid_payload", "Invalid schedule payload"
        )
        return
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("set_schedule failed (%s)", type(err).__name__)
        connection.send_error(
            msg["id"], "set_schedule_failed", "Could not update the schedule"
        )
        return

    hass.bus.async_fire(EVENT_STATE_CHANGED, {"schedules": True})
    if scheduler := hass.data[DOMAIN].get(DATA_SCHEDULER):
        scheduler.async_request_tick()
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/pause_camera",
        vol.Optional("camera"): _CAMERA_FIELD,
        vol.Optional("camera_entity_id"): _CAMERA_FIELD,
        vol.Optional("cameras"): _CAMERA_REFS,
        vol.Optional("duration_minutes"): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=1440)
        ),
        vol.Optional("stream_type"): vol.In(STREAM_TYPES),
        vol.Optional("features"): vol.All([vol.In(FEATURES)], vol.Length(min=1, max=len(FEATURES))),
        vol.Optional("operation_id"): _OPERATION_ID,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_pause_camera(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Pause one or more Frigate cameras."""
    if _send_hard_stopped(hass, connection, msg):
        return
    if _send_recovery_pending(hass, connection, msg):
        return
    if msg.get("features") and msg.get("stream_type"):
        connection.send_error(msg["id"], "invalid_payload", "Choose stream_type or features")
        return
    try:
        result = await async_pause_cameras(
            hass,
            _storage(hass),
            _camera_refs(msg),
            duration_minutes=msg.get("duration_minutes"),
            stream_type=msg.get("stream_type", "all"),
            features=msg.get("features"),
            source="manual",
            context=connection.context(msg),
            operation_id=msg.get("operation_id"),
        )
    except ReplayFilterSaturatedError:
        connection.send_error(
            msg["id"],
            "replay_saturated",
            "Replay protection is full; no camera change was applied",
        )
        return
    except ReplayIntegrityError:
        connection.send_error(
            msg["id"],
            "replay_integrity",
            "Replay protection could not be verified; camera changes are blocked",
        )
        return
    except StorageWriteError:
        connection.send_error(
            msg["id"],
            "storage_failed",
            "The privacy intent was not durably saved",
        )
        return
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("pause_camera failed (%s)", type(err).__name__)
        connection.send_error(
            msg["id"], "pause_failed", "Could not complete the privacy pause"
        )
        return
    _kick_scheduler_watch(hass)
    result["state"] = project_camera_records(hass, await _storage(hass).async_get_state())
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/extend_privacy",
        vol.Optional("camera"): _CAMERA_FIELD,
        vol.Optional("camera_entity_id"): _CAMERA_FIELD,
        vol.Optional("cameras"): _CAMERA_REFS,
        vol.Required("duration_minutes"): vol.All(
            int, vol.Range(min=1, max=1440)
        ),
        vol.Optional("operation_id"): _OPERATION_ID,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_extend_privacy(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Extend finite privacy without changing the original targets."""
    if _send_hard_stopped(hass, connection, msg):
        return
    if _send_recovery_pending(hass, connection, msg):
        return
    try:
        result = await async_extend_privacy(
            hass,
            _storage(hass),
            _camera_refs(msg),
            duration_minutes=msg.get("duration_minutes"),
            context=connection.context(msg),
            operation_id=msg.get("operation_id"),
        )
    except ReplayFilterSaturatedError:
        connection.send_error(
            msg["id"],
            "replay_saturated",
            "Replay protection is full; no camera change was applied",
        )
        return
    except ReplayIntegrityError:
        connection.send_error(
            msg["id"],
            "replay_integrity",
            "Replay protection could not be verified; camera changes are blocked",
        )
        return
    except StorageWriteError:
        connection.send_error(
            msg["id"],
            "storage_failed",
            "The privacy intent was not durably saved",
        )
        return
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("extend_privacy failed (%s)", type(err).__name__)
        connection.send_error(
            msg["id"], "extend_failed", "Could not extend the privacy deadline"
        )
        return
    _kick_scheduler_watch(hass)
    result["state"] = project_camera_records(hass, await _storage(hass).async_get_state())
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/resume_camera",
        vol.Optional("camera"): _CAMERA_FIELD,
        vol.Optional("camera_entity_id"): _CAMERA_FIELD,
        vol.Optional("cameras"): _CAMERA_REFS,
        vol.Optional("operation_id"): _OPERATION_ID,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_resume_camera(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Resume one or more paused cameras."""
    if _send_hard_stopped(hass, connection, msg):
        return
    if _send_recovery_pending(hass, connection, msg):
        return
    try:
        result = await async_resume_cameras(
            hass,
            _storage(hass),
            _camera_refs(msg),
            context=connection.context(msg),
            operation_id=msg.get("operation_id"),
        )
    except ReplayFilterSaturatedError:
        connection.send_error(
            msg["id"],
            "replay_saturated",
            "Replay protection is full; no camera change was applied",
        )
        return
    except ReplayIntegrityError:
        connection.send_error(
            msg["id"],
            "replay_integrity",
            "Replay protection could not be verified; camera changes are blocked",
        )
        return
    except StorageWriteError:
        connection.send_error(
            msg["id"],
            "storage_failed",
            "The privacy state was not durably saved",
        )
        return
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("resume_camera failed (%s)", type(err).__name__)
        connection.send_error(
            msg["id"], "resume_failed", "Could not complete the privacy resume"
        )
        return
    _kick_scheduler_watch(hass)
    result["state"] = project_camera_records(hass, await _storage(hass).async_get_state())
    connection.send_result(msg["id"], result)


def _kick_scheduler_watch(hass: HomeAssistant) -> None:
    """Reconcile scheduler watches/deadlines after pause or resume.

    Keeps manual-override detection armed from the moment a pause starts
    instead of waiting for the next minute tick.
    """
    scheduler = hass.data.get(DOMAIN, {}).get(DATA_SCHEDULER)
    if scheduler is not None:
        scheduler.async_request_tick()


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/get_state"})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_get_state(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return persisted state plus current Frigate camera discovery."""
    if not _notification_authorized(connection, msg):
        connection.send_error(msg["id"], "unauthorized", "Administrator required")
        return
    bucket = hass.data.get(DOMAIN, {})
    storage, notifier = bucket.get(DATA_STORAGE), bucket.get("notifications")
    if storage is None or notifier is None:
        connection.send_error(msg["id"], "integration_unavailable", "Integration unavailable")
        return
    user = connection.user
    user_id = user.id
    state = dict(await storage.async_get_state())
    if not _notification_authorized(connection, msg) or connection.user is not user or connection.user.id != user_id:
        connection.send_error(msg["id"], "unauthorized", "Administrator required")
        return
    bucket = hass.data.get(DOMAIN, {})
    if bucket.get(DATA_STORAGE) is not storage or bucket.get("notifications") is not notifier:
        connection.send_error(msg["id"], "integration_unavailable", "Integration unavailable")
        return
    state = project_camera_records(hass, state)
    state["recovery_ready"] = bucket.get(DATA_RECOVERY_READY, False)
    state["cameras"] = _cameras_with_channels(hass)
    state["notifications"] = notifier.snapshot()
    manager = bucket.get(DATA_HARD_STOP)
    state["hard_stop"] = manager.status() if manager is not None else None
    connection.send_result(msg["id"], state)


def _hard_stop_result(hass: HomeAssistant, result: dict[str, Any]) -> dict[str, Any]:
    manager = hass.data.get(DOMAIN, {}).get(DATA_HARD_STOP)
    return {**result, "hard_stop": manager.status() if manager is not None else None}


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/stop_frigate",
    vol.Optional("duration_minutes"): vol.All(int, vol.Range(min=1, max=MAX_DURATION_MINUTES)),
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_stop_frigate(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Stop the whole Frigate add-on (opt-in, Supervisor installs only)."""
    manager = hass.data.get(DOMAIN, {}).get(DATA_HARD_STOP)
    if manager is None:
        connection.send_error(msg["id"], "hard_stop_unavailable", "Stopping Frigate is not available")
        return
    try:
        result = await manager.async_stop(
            msg.get("duration_minutes"), context=connection.context(msg), source="manual"
        )
    except HardStopError as err:
        connection.send_error(msg["id"], "hard_stop_unavailable" if err.code != "busy" else "hard_stop_busy",
                              f"Stopping Frigate is not available ({err.code})")
        return
    except StorageWriteError:
        connection.send_error(msg["id"], "storage_failed", "The hard-stop intent was not durably saved")
        return
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("stop_frigate failed (%s)", type(err).__name__)
        connection.send_error(msg["id"], "hard_stop_failed", "Could not stop Frigate")
        return
    connection.send_result(msg["id"], _hard_stop_result(hass, result))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/start_frigate"})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_start_frigate(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Start the Frigate add-on again and confirm it from the Supervisor."""
    manager = hass.data.get(DOMAIN, {}).get(DATA_HARD_STOP)
    if manager is None:
        connection.send_error(msg["id"], "hard_stop_unavailable", "Starting Frigate is not available")
        return
    try:
        result = await manager.async_start(
            context=connection.context(msg), source="manual", user_request=True
        )
    except HardStopError as err:
        connection.send_error(msg["id"], "hard_stop_unavailable" if err.code != "busy" else "hard_stop_busy",
                              f"Starting Frigate is not available ({err.code})")
        return
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("start_frigate failed (%s)", type(err).__name__)
        connection.send_error(msg["id"], "hard_stop_failed", "Could not start Frigate")
        return
    connection.send_result(msg["id"], _hard_stop_result(hass, result))


def _notification_authorized(connection, msg):
    """Only an active human admin session; trusted system actions do not apply."""
    user = getattr(connection, "user", None)
    return bool(
        user and user.is_admin and getattr(user, "is_active", False)
        and not getattr(user, "system_generated", False)
        and getattr(user, "id", None)
        and getattr(connection.context(msg), "user_id", None) == user.id
    )


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/test_notification"})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_test_notification(hass, connection, msg):
    """Send one explicit test to the saved destination, never to client input."""
    if not _notification_authorized(connection, msg):
        connection.send_error(msg["id"], "unauthorized", "Administrator required")
        return
    notifier = hass.data.get(DOMAIN, {}).get("notifications")
    if notifier is None:
        connection.send_error(msg["id"], "integration_unavailable", "Integration unavailable")
        return
    user = connection.user
    user_id = user.id
    try:
        result = await notifier.async_test()
    except Exception:
        result = {"status": "error"}
    if not _notification_authorized(connection, msg) or connection.user is not user or connection.user.id != user_id:
        connection.send_error(msg["id"], "unauthorized", "Administrator required")
        return
    if hass.data.get(DOMAIN, {}).get("notifications") is not notifier:
        connection.send_error(msg["id"], "integration_unavailable", "Integration unavailable")
        return
    connection.send_result(msg["id"], result)


def _period_read_authorized(connection: websocket_api.ActiveConnection) -> bool:
    user = getattr(connection, "user", None)
    return bool(user and user.is_admin and getattr(user, "is_active", True))


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/get_periods",
    vol.Optional("days", default=30): vol.In([7, 30]),
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_get_periods(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Admin-only memory read. No retention save, discovery or control."""
    if not _period_read_authorized(connection):
        connection.send_error(msg["id"], "unauthorized", "Administrator required")
        return
    storage = hass.data.get(DOMAIN, {}).get(DATA_STORAGE)
    if storage is None:
        connection.send_error(msg["id"], "history_unavailable", "History unavailable")
        return
    user_id = getattr(connection.user, "id", None)
    try:
        result = await storage.async_get_periods(days=msg.get("days", 30))
    except Exception:  # fixed safe code; never send arbitrary exception text
        connection.send_error(msg["id"], "history_unavailable", "History unavailable")
        return
    if not _period_read_authorized(connection) or getattr(connection.user, "id", None) != user_id:
        connection.send_error(msg["id"], "unauthorized", "Administrator required")
        return
    if hass.data.get(DOMAIN, {}).get(DATA_STORAGE) is not storage:
        connection.send_error(msg["id"], "history_unavailable", "History unavailable")
        return
    connection.send_result(msg["id"], result)


def async_register_commands(hass: HomeAssistant) -> None:
    """Register all websocket commands."""
    for handler in (
        _ws_list_cameras,
        _ws_get_schedules,
        _ws_set_schedule,
        _ws_pause_camera,
        _ws_resume_camera,
        _ws_extend_privacy,
        _ws_get_state,
        _ws_get_periods,
        _ws_test_notification,
        _ws_stop_frigate,
        _ws_start_frigate,
    ):
        websocket_api.async_register_command(hass, handler)


def _camera_refs(msg: dict[str, Any]) -> list[str] | None:
    refs: list[str] = []
    for key in ("cameras", "camera", "camera_entity_id"):
        value = msg.get(key)
        if isinstance(value, list):
            refs.extend(str(item) for item in value if item)
        elif value:
            refs.append(str(value))
    return refs or None
