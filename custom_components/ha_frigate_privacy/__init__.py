"""Frigate Privacy integration entry points."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized

from .const import (
    DATA_CHANNELS,
    DATA_FRONTEND_REGISTERED,
    DATA_HARD_STOP,
    DATA_PANEL_REGISTERED,
    DATA_RECOVERY_READY,
    DATA_SCHEDULER,
    DATA_SERVICES_REGISTERED,
    DATA_STORAGE,
    DATA_WS_REGISTERED,
    DOMAIN,
    OPTION_HOUSEHOLD_CAN_PAUSE,
    FEATURES,
    SERVICE_GET_STATUS,
    SERVICE_PAUSE_CAMERA,
    SERVICE_EXTEND_PRIVACY,
    SERVICE_RESUME_CAMERA,
    SERVICE_START_FRIGATE,
    SERVICE_STOP_FRIGATE,
    STREAM_TYPES,
    VERSION,
)
from .control import async_extend_privacy, async_pause_cameras, async_resume_cameras
from .frontend import (
    async_register_card, async_register_panel, async_register_static,
    async_remove_card_resources, async_remove_ownership_if_empty,
    async_unregister_card, async_unregister_panel,
)
from .hard_stop import HardStopError, HardStopManager, refuses_camera_requests
from .scheduler import FrigatePrivacyScheduler
from .storage import FrigatePrivacyStorage
from .websocket_api import async_register_commands

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SWITCH, Platform.BUTTON, Platform.SENSOR, Platform.SELECT]

_CAMERA_REF = vol.All(str, vol.Length(min=1, max=255))
_CAMERA_FIELD = vol.Any(
    _CAMERA_REF,
    vol.All([_CAMERA_REF], vol.Length(min=1, max=64)),
)
_SERVICE_PAUSE_SCHEMA = vol.Schema(
    {
        vol.Optional("cameras"): vol.All([_CAMERA_REF], vol.Length(min=1, max=64)),
        vol.Optional("camera"): _CAMERA_FIELD,
        vol.Optional("camera_entity_id"): _CAMERA_FIELD,
        vol.Optional("duration_minutes"): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=1440)
        ),
        # No schema default: ``features`` is an alternative to ``stream_type``.
        vol.Optional("stream_type"): vol.In(STREAM_TYPES),
        vol.Optional("features"): vol.All([vol.In(FEATURES)], vol.Length(min=1, max=len(FEATURES))),
        vol.Optional("operation_id"): vol.All(
            str, vol.Length(min=1, max=128)
        ),
    }
)
_SERVICE_STATUS_SCHEMA = vol.Schema(
    {
        vol.Optional("cameras"): vol.All([_CAMERA_REF], vol.Length(min=1, max=64)),
        vol.Optional("camera"): _CAMERA_FIELD,
        vol.Optional("camera_entity_id"): _CAMERA_FIELD,
    }
)
_SERVICE_RESUME_SCHEMA = vol.Schema(
    {
        vol.Optional("cameras"): vol.All([_CAMERA_REF], vol.Length(min=1, max=64)),
        vol.Optional("camera"): _CAMERA_FIELD,
        vol.Optional("camera_entity_id"): _CAMERA_FIELD,
        vol.Optional("operation_id"): vol.All(
            str, vol.Length(min=1, max=128)
        ),
    }
)


_SERVICE_EXTEND_SCHEMA = vol.Schema({
    vol.Optional("camera"): _CAMERA_FIELD,
    vol.Optional("camera_entity_id"): _CAMERA_FIELD,
    vol.Optional("cameras"): vol.All([_CAMERA_REF], vol.Length(min=1, max=64)),
    vol.Required("duration_minutes"): vol.All(int, vol.Range(min=1, max=1440)),
    vol.Optional("operation_id"): vol.All(str, vol.Length(min=1, max=128)),
})

_SERVICE_STOP_FRIGATE_SCHEMA = vol.Schema({
    vol.Optional("duration_minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
})
_SERVICE_START_FRIGATE_SCHEMA = vol.Schema({})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Frigate Privacy from a config entry."""
    # First: the stored card resource must load also when the rest fails to start.
    await async_register_static(hass)
    bucket = hass.data.setdefault(DOMAIN, {})
    bucket["config_entry"] = entry
    storage = FrigatePrivacyStorage(hass)
    await storage.async_load()
    bucket[DATA_STORAGE] = storage
    bucket[DATA_RECOVERY_READY] = False

    scheduler = FrigatePrivacyScheduler(hass, storage)
    bucket[DATA_SCHEDULER] = scheduler

    # Opt-in hard stop of the Frigate add-on. Its record is loaded before the
    # scheduler runs, so schedules and deadlines wait while Frigate is stopped.
    hard_stop = HardStopManager(hass, storage, entry)
    bucket[DATA_HARD_STOP] = hard_stop
    await hard_stop.async_setup()

    # Optional MQTT bridge for extra Frigate channels; without MQTT those
    # channels are reported as unsupported and never as stopped. The first
    # tick may already finish what a reload cut short, so it is here before.
    from .channels import ChannelBridge
    from .resilience import FrigateRestartGuard
    bridge = ChannelBridge(hass)
    bucket[DATA_CHANNELS] = bridge
    guard = FrigateRestartGuard(hass, storage, bridge)

    # Frigate entities can appear after config entries are loaded. Never run
    # authoritative recovery before HA has started, because treating a load-
    # order absence as target removal would destroy exact-target evidence.
    # When HA is already running, finish a full schedule/deadline reconcile
    # before exposing mutation endpoints.
    if hass.is_running:
        await scheduler.async_tick()

    if not bucket.get(DATA_WS_REGISTERED):
        async_register_commands(hass)
        bucket[DATA_WS_REGISTERED] = True

    if not bucket.get(DATA_FRONTEND_REGISTERED):
        # One card source, settled now and after every resource change: the newer of
        # the integration's copy and an old Dashboard (HACS plugin) download serves it.
        await async_register_card(hass)
        bucket[DATA_FRONTEND_REGISTERED] = True
    if not bucket.get(DATA_PANEL_REGISTERED):
        bucket[DATA_PANEL_REGISTERED] = await async_register_panel(hass)
    _async_register_services(hass)

    scheduler.async_start()

    bucket["restart_guard"] = guard
    guard.async_start_restream_watch()
    try:
        await bridge.async_start()
    except Exception as err:  # noqa: BLE001 - channels stay unsupported
        _LOGGER.warning("Frigate MQTT channels unavailable (%s)", type(err).__name__)

    from .notifications import FrigatePrivacyNotifications
    notifier = FrigatePrivacyNotifications(hass, entry, storage)
    bucket["notifications"] = notifier
    notifier.async_start()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    _LOGGER.debug("Frigate Privacy set up (entry_id=%s)", entry.entry_id)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False
    bucket = hass.data.get(DOMAIN, {})
    if notifier := bucket.pop("notifications", None):
        await notifier.async_stop()
    bucket.pop("config_entry", None)
    if scheduler := bucket.pop(DATA_SCHEDULER, None):
        await scheduler.async_stop()
    if guard := bucket.pop("restart_guard", None):
        await guard.async_stop()
    if hard_stop := bucket.pop(DATA_HARD_STOP, None):
        await hard_stop.async_unload()
    if storage := bucket.get(DATA_STORAGE):
        from .control import async_finish_running
        await async_finish_running(storage)
    if bridge := bucket.pop(DATA_CHANNELS, None):
        await bridge.async_stop()
    bucket.pop(DATA_STORAGE, None)
    if bucket.pop(DATA_PANEL_REGISTERED, False):
        async_unregister_panel(hass)
    if bucket.pop(DATA_FRONTEND_REGISTERED, False):
        try:
            # Disabled: hand the card back to the Dashboard download (if any), as on removal.
            await async_unregister_card(hass, hand_back=entry.disabled_by is not None)
        except Exception:  # noqa: BLE001 - the platforms are unloaded; the next setup settles it
            _LOGGER.warning("Frigate Privacy resource cleanup deferred until the next setup", exc_info=True)
    if bucket.pop(DATA_SERVICES_REGISTERED, None):
        hass.services.async_remove(DOMAIN, SERVICE_PAUSE_CAMERA)
        hass.services.async_remove(DOMAIN, SERVICE_RESUME_CAMERA)
        hass.services.async_remove(DOMAIN, SERVICE_EXTEND_PRIVACY)
        hass.services.async_remove(DOMAIN, SERVICE_GET_STATUS)
        hass.services.async_remove(DOMAIN, SERVICE_STOP_FRIGATE)
        hass.services.async_remove(DOMAIN, SERVICE_START_FRIGATE)
    _LOGGER.debug("Frigate Privacy unloaded (entry_id=%s)", entry.entry_id)
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Finish an end that was under way, then give the card resource back."""
    try:
        await _async_finish_ends(hass)
    except Exception:  # noqa: BLE001 - the card must still be handed back
        _LOGGER.exception("Frigate Privacy could not finish turning privacy off while it was removed")
    bucket = hass.data.get(DOMAIN, {})
    # Still set only when the setup failed, so that nothing was unloaded.
    bucket.pop(DATA_FRONTEND_REGISTERED, None)
    if bucket.pop(DATA_PANEL_REGISTERED, False):
        async_unregister_panel(hass)
    try:
        await async_remove_card_resources(hass)
    except Exception:  # noqa: BLE001 - removal must not fail on a storage error
        _LOGGER.warning("Frigate Privacy resource could not be handed back", exc_info=True)
    await async_remove_ownership_if_empty(hass)


async def _async_finish_ends(hass: HomeAssistant) -> None:
    """Send what is still missing of an end that was under way; nobody finishes it later."""
    from .channels import ChannelBridge
    from .control import async_finish_ends_on_removal
    bridge = ChannelBridge(hass)
    try:
        await async_finish_ends_on_removal(hass, FrigatePrivacyStorage(hass), bridge)
    finally:
        await bridge.async_stop()


def _async_register_services(hass: HomeAssistant) -> None:
    """Register integration services once per HA process."""
    bucket = hass.data.setdefault(DOMAIN, {})
    if bucket.get(DATA_SERVICES_REGISTERED):
        return

    async def _handle_pause(call: ServiceCall):
        actor = await async_require_privacy_actor(hass, call)
        household = actor == "household"
        if household:
            _require_household_control(hass)
        _require_frigate_running(hass)
        _require_recovery_ready(hass)
        features = call.data.get("features")
        if features and call.data.get("stream_type"):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="stream_type_and_features",
            )
        # A household member (directly or through a trusted automation) never
        # stays with the part an administrator paused. An administrator's own
        # request leaves an existing pause as it is.
        complete = (household or actor == "automation") and not features and call.data.get("stream_type") in {None, "all"}
        storage = hass.data[DOMAIN][DATA_STORAGE]
        result = await async_pause_cameras(
            hass,
            storage,
            _service_camera_refs(call),
            duration_minutes=call.data.get("duration_minutes"),
            stream_type=call.data.get("stream_type") or "all",
            source="manual",
            context=call.context,
            operation_id=call.data.get("operation_id"),
            **({"features": list(features)} if features else {}),
            **({"complete": True} if complete else {}),
        )
        if household:
            from .household import async_all_on  # noqa: PLC0415 - avoid import cycle
            result["ok"] = await async_all_on(hass, storage, result)
        from .websocket_api import _kick_scheduler_watch
        _kick_scheduler_watch(hass)
        if getattr(call, "return_response", False):
            return _pause_response(result)
        if household and not result["ok"]:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="household_pause_incomplete",
            )
        return None

    async def _handle_status(call: ServiceCall):
        await _async_require_admin(hass, call)
        from .control import async_status
        result = await async_status(hass, hass.data[DOMAIN][DATA_STORAGE], _service_camera_refs(call))
        manager = hass.data[DOMAIN].get(DATA_HARD_STOP)
        if manager is not None:
            hard_stop = manager.status()
            result["hard_stop"] = hard_stop
            # While Frigate is stopped on purpose its entities are unavailable:
            # say so per camera instead of leaving it to look like an error.
            for camera in (result.get("cameras") or {}).values():
                if isinstance(camera, dict):
                    camera["frigate_stopped"] = bool(hard_stop["frigate_stopped"])
        return result

    async def _handle_stop_frigate(call: ServiceCall):
        await _async_require_admin(hass, call)
        manager = _hard_stop_manager(hass)
        try:
            result = await manager.async_stop(
                call.data.get("duration_minutes"), context=call.context,
                source=_call_source(call),
            )
        except HardStopError as err:
            raise _hard_stop_refusal(err) from err
        if not result.get("ok"):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="hard_stop_stop_not_confirmed",
            )
        if getattr(call, "return_response", False):
            return result
        return None

    async def _handle_start_frigate(call: ServiceCall):
        await _async_require_admin(hass, call)
        manager = _hard_stop_manager(hass)
        try:
            result = await manager.async_start(
                context=call.context, source=_call_source(call), user_request=True,
            )
        except HardStopError as err:
            raise _hard_stop_refusal(err) from err
        if not result.get("ok"):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="hard_stop_start_not_confirmed",
            )
        if getattr(call, "return_response", False):
            return result
        return None

    async def _handle_resume(call: ServiceCall) -> None:
        actor = await async_require_privacy_actor(hass, call)
        if actor == "household":
            _require_household_control(hass)
        _require_frigate_running(hass)
        _require_recovery_ready(hass)
        if actor == "household":
            await _refuse_household_schedule_resume(hass, _service_camera_refs(call))
        result = await async_resume_cameras(
            hass,
            hass.data[DOMAIN][DATA_STORAGE],
            _service_camera_refs(call),
            context=call.context,
            operation_id=call.data.get("operation_id"),
        )
        from .websocket_api import _kick_scheduler_watch
        _kick_scheduler_watch(hass)
        if actor == "household" and isinstance(result, dict) and not result.get("ok"):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="household_resume_incomplete",
            )

    async def _handle_extend(call: ServiceCall) -> None:
        await _async_require_admin(hass, call)
        _require_frigate_running(hass)
        _require_recovery_ready(hass)
        await async_extend_privacy(
            hass, hass.data[DOMAIN][DATA_STORAGE], _service_camera_refs(call),
            duration_minutes=call.data["duration_minutes"], context=call.context,
            operation_id=call.data.get("operation_id"),
        )
        from .websocket_api import _kick_scheduler_watch
        _kick_scheduler_watch(hass)

    hass.services.async_register(
        DOMAIN, SERVICE_EXTEND_PRIVACY, _handle_extend, schema=_SERVICE_EXTEND_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_PAUSE_CAMERA, _handle_pause, schema=_SERVICE_PAUSE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_GET_STATUS, _handle_status, schema=_SERVICE_STATUS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RESUME_CAMERA, _handle_resume, schema=_SERVICE_RESUME_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_STOP_FRIGATE, _handle_stop_frigate, schema=_SERVICE_STOP_FRIGATE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_START_FRIGATE, _handle_start_frigate, schema=_SERVICE_START_FRIGATE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    bucket[DATA_SERVICES_REGISTERED] = True


async def _async_require_admin(
    hass: HomeAssistant, call: ServiceCall
) -> None:
    """Reject service calls that cannot be attributed to an administrator."""
    user_id = call.context.user_id
    user = await hass.auth.async_get_user(user_id) if user_id else None
    if user is not None and user.is_admin:
        return
    # System-triggered HA actions have no user. Only an explicitly selected,
    # currently running registered automation/script may use this authority.
    # State-only entities, parent contexts and client-supplied names cannot.
    if user_id is None:
        entry = hass.data.get(DOMAIN, {}).get("config_entry")
        context_id = getattr(call.context, "id", None)
        for entity_id in (entry.options.get("trusted_actions", []) if entry else []):
            domain = entity_id.split(".", 1)[0]
            if domain not in {"automation", "script"}:
                continue
            component = hass.data.get(domain)
            entity = component.get_entity(entity_id) if component and hasattr(component, "get_entity") else None
            script = getattr(entity, "action_script" if domain == "automation" else "script", None)
            running = bool(getattr(entity, "is_on", False)) and bool(getattr(script, "is_running", False))
            # The entity context is only its latest trigger. Running single,
            # queued and parallel executions retain their own HA context.
            if running and context_id and any(
                getattr(getattr(run, "_context", None), "id", None) == context_id
                for run in getattr(script, "_runs", ())
            ):
                return
    raise Unauthorized()


def household_allowed(hass: HomeAssistant) -> bool:
    """The administrator's opt-in for household privacy control (off by default)."""
    entry = hass.data.get(DOMAIN, {}).get("config_entry")
    return bool(entry and entry.options.get(OPTION_HOUSEHOLD_CAN_PAUSE, False))


async def async_household_user(hass: HomeAssistant, user_id: str | None) -> Any | None:
    """Return the active, non-admin human user allowed by the household option."""
    if not user_id or not household_allowed(hass):
        return None
    user = await hass.auth.async_get_user(user_id)
    if user is None or not user.is_active or user.system_generated or user.is_admin:
        return None
    return user


async def async_require_privacy_actor(hass: HomeAssistant, call: ServiceCall) -> str:
    """Admin/trusted action, or a household member for pause and resume only.

    Returns ``admin``, ``automation`` or ``household``. A household member
    always gets the full scope: a narrower ``stream_type`` or a ``features``
    combination is refused. Everything else that is not pause or resume stays
    admin-only.
    """
    try:
        await _async_require_admin(hass, call)
    except Unauthorized:
        user = await async_household_user(hass, getattr(call.context, "user_id", None))
        partial = call.data.get("features") or call.data.get("stream_type") not in {None, "all"}
        if user is None or partial:
            raise
        return "household"
    return "admin" if getattr(call.context, "user_id", None) else "automation"


async def _refuse_household_schedule_resume(hass: HomeAssistant, refs: list[str] | None) -> None:
    """A household member does not end privacy that an active schedule holds."""
    storage = hass.data[DOMAIN][DATA_STORAGE]
    records = await storage.async_get_paused(None) or {}
    from .control import _resolve_camera_ref  # noqa: PLC0415
    from .scope import schedule_holds  # noqa: PLC0415

    wanted = {_resolve_camera_ref(hass, ref) for ref in refs} if refs else set(records)
    for camera_id, record in records.items():
        if (camera_id in wanted or (refs and camera_id in refs)) and (
            schedule_holds(record)
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="household_schedule_active",
            )


def _require_household_control(hass: HomeAssistant) -> None:
    """The two checks below, in words for someone who does not run Home Assistant."""
    from .hard_stop import refuses_camera_requests  # noqa: PLC0415

    if refuses_camera_requests(hass):
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="household_frigate_stopped")
    if not hass.data.get(DOMAIN, {}).get(DATA_RECOVERY_READY, False):
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="household_not_ready")


def _require_recovery_ready(hass: HomeAssistant) -> None:
    """Reject mutations until startup recovery has reliable Frigate inputs."""
    if not hass.data.get(DOMAIN, {}).get(DATA_RECOVERY_READY, False):
        raise HomeAssistantError(
            "Frigate Privacy is still reconciling persisted privacy state"
        )


def _require_frigate_running(hass: HomeAssistant) -> None:
    """Per-camera changes wait while Frigate Privacy has stopped Frigate.

    Frigate's entities are unavailable then, so a pause or resume could not be
    applied or verified. Start Frigate first; existing pauses are re-applied
    and read back when Frigate is back.
    """
    if refuses_camera_requests(hass):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="frigate_hard_stopped",
        )


def _hard_stop_manager(hass: HomeAssistant) -> HardStopManager:
    manager = hass.data.get(DOMAIN, {}).get(DATA_HARD_STOP)
    if manager is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="hard_stop_not_supervisor",
        )
    return manager


_HARD_STOP_REFUSALS = {
    "not_supervisor", "no_frigate_addon", "disabled", "addon_not_selected", "busy", "invalid_duration",
}


def _hard_stop_refusal(err: HardStopError) -> ServiceValidationError:
    code = err.code if err.code in _HARD_STOP_REFUSALS else "disabled"
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=f"hard_stop_{code}",
    )


def _call_source(call: ServiceCall) -> str:
    """A service call without a user is an automation or script action."""
    return "automation" if getattr(call.context, "user_id", None) is None else "manual"


def _pause_response(result) -> dict:
    """Per-camera, per-target pause results for service responses."""
    result = result if isinstance(result, dict) else {}
    cameras = []
    for item in result.get("results") or []:
        if not isinstance(item, dict):
            continue
        cameras.append({
            "camera_id": item.get("camera_id"),
            "phase": item.get("phase"),
            "paused": bool(item.get("paused")),
            "reason": item.get("reason"),
            "operation_id": item.get("operation_id"),
            "targets": dict(item.get("target_outcomes") or {}),
            "channels": dict(item.get("channel_outcomes") or {}),
        })
    return {"ok": bool(result.get("ok")), "phase": result.get("phase"), "results": cameras}


def _service_camera_refs(call: ServiceCall) -> list[str] | None:
    refs: list[str] = []
    for key in ("cameras", "camera", "camera_entity_id"):
        value = call.data.get(key)
        if isinstance(value, list):
            refs.extend(str(item) for item in value if item)
        elif value:
            refs.append(str(value))
    return refs or None
