"""Frigate camera discovery and privacy switch control."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine, Iterable
from contextlib import asynccontextmanager, suppress
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from . import channels as channel_control
from .commands import async_command, async_turn_off, commands
from .orders import Order, full_waits, take_place
from .scope import (  # noqa: F401 - partly re-exported
    CONFIRMED_OFF, RETURNING_FOR, adopt_unknown_targets, after_reapply, can_complete, cut_untried, enforced_targets,
    full_scope, kept_after_failed_end, never_off, not_supported, returning_targets, schedule_holds, take_over_known_on,
    told_off, wants_cut, asked_again, asked_at, channels_unread, channels_untried, config_missing, covers,
    person_asked_again, require_open, restore_cut_short, severity,
)
from . import restream as restream_control
from .const import (
    DATA_SCHEDULER,
    NON_PERSISTENT_CHANNELS,
    CUSTOM_SCOPE,
    DOMAIN,
    EVENT_STATE_CHANGED,
    EXTRA_CHANNELS,
    FEATURE_SCOPES,
    FEATURES,
    STREAM_TYPES,
    SWITCH_CHANNELS,
)
from .failsafe import decide_resume_exit
from .status import (
    context_source,
    default_scope,
    fire_public_event,
    notify_record_changed,
    privacy_enforced,
    privacy_state,
    record_scope,
    record_source,
)
from .storage import FrigatePrivacyStorage
from .stream_coverage import stream_coverage

_LOGGER = logging.getLogger(__name__)

LEGACY_SUFFIXES = (
    "_enabled",
    "_detect",
    "_recordings",
    "_snapshots",
    "_motion",
    "_audio",
)
CURRENT_SUFFIXES = (
    "_detect",
    "_recordings",
    "_snapshots",
    "_motion",
    "_audio_detection",
    "_review_alerts",
    "_review_detections",
)
ALL_SUFFIXES = tuple(dict.fromkeys((*LEGACY_SUFFIXES, *CURRENT_SUFFIXES)))
DISCOVERY_SUFFIXES = ("_detect", "_recordings")
UNAVAILABLE_STATES = {"unavailable", "unknown"}
# Frigate implements camera.turn_on/turn_off through MQTT but advertises only
# STREAM while on, and no features while off. Its HA state is streaming/idle.
CAMERA_FEATURE_ON_OFF = 1
MAX_OPERATION_HISTORY = 16
# 0.1 s steps: about 2 s normally, about 20 s while the camera is unavailable.
CAMERA_ENABLE_ATTEMPTS = 201
# Frigate obeys one command after another, sometimes many seconds later. The end
# of a pause waits this long for "on" before it says that something failed.
TURN_ON_WAIT = 30.0
# How long an unload waits for commands that are under way.
CLOSING_WAIT = 60.0
# How long a command right after a start waits for Frigate's entities. Counted, not read from the clock.
ENTITIES_WAIT = 30.0


async def _confirm_state(hass: HomeAssistant, entity_id: str, expected: str) -> bool:
    """Allow Frigate's state event to follow a completed HA service call."""
    for attempt in range(21):
        state = hass.states.get(entity_id)
        if state is not None and state.state == expected:
            return True
        if attempt < 20:
            await asyncio.sleep(0.1)
    return False


def _camera_enabled_topic(hass: HomeAssistant, base: str, prefix: str | None = None) -> str | None:
    """Return Frigate's ``<prefix>/<camera>/enabled/state`` topic for a camera id."""
    try:
        info = frigate_instance(hass, base)
    except Exception:  # noqa: BLE001 - the HA entity state remains the fallback proof
        return None
    prefix = prefix or info.get("prefix")
    camera = info.get("camera")
    return f"{prefix}/{camera}/enabled/state" if prefix and camera else None


def _fresh_mqtt_value(
    hass: HomeAssistant, topic: str | None, since: int, bridge: Any = None
) -> str | None:
    """Return ``on``/``off`` from a Frigate MQTT message newer than ``since``."""
    if not topic:
        return None
    bridge = bridge or channel_control.get_bridge(hass)
    sequence = getattr(bridge, "sequence", None)
    if sequence is None or sequence(topic) <= since:
        return None
    return channel_control.normalize(bridge.current(topic))


class _Overruled(Exception):
    """Someone asked for privacy while its end was still waiting for Frigate."""


_Covers = Callable[[dict[str, Any]], bool]
_Wish = Callable[[dict[str, Any]], dict[str, Any]]


def _privacy_requests(storage: FrigatePrivacyStorage) -> dict[str, dict[object, _Covers]]:
    """Requests for privacy that wait for a camera which is being changed right now.

    Each says whether it asks for at least as much privacy as a record has.
    """
    requests = getattr(storage, "_waiting_privacy", None)
    if requests is None:
        requests = {}
        setattr(storage, "_waiting_privacy", requests)
    return requests


def _wanted_again(storage: FrigatePrivacyStorage, base: str, record: dict[str, Any]) -> bool:
    """Whether the end of ``record`` has to give way to someone who waits."""
    return any(covers_it(record) for covers_it in _privacy_requests(storage).get(base, {}).values())


def _restore_gives_way(storage: FrigatePrivacyStorage, base: str, record: dict[str, Any], less_is_next: bool) -> bool:
    """Whether what comes back after a manual change stays off for whoever is next.

    Not for someone further back when the next one asks for less or for more
    time: nobody would turn the rest on again. ``less_is_next``: that one holds
    the lock already.
    """
    waiting = list(_privacy_requests(storage).get(base, {}).values())
    return bool(waiting) and (not less_is_next and waiting[0](record) or full_waits(storage, base))


class _AnsweredLater(Exception):
    """The integration is loaded again: the new one carries out the stored request."""


async def _note_asked_again(
    storage: FrigatePrivacyStorage, base: str, covers_it: _Covers, wish: _Wish
) -> dict[str, Any] | None:
    """A stop of Home Assistant cuts short both an end and the request that waits for it.

    While it stops nothing can be stored any more, so the last word is stored before.
    """
    with suppress(Exception):  # only for a restart at this very moment
        record = await storage.async_get_record(base)
        if record and (record.get("phase") == "resuming" or restore_cut_short(record)) and covers_it(record):
            note = {"at": datetime.now(timezone.utc).isoformat(), **wish(record)}
            if getattr(storage, "_live_notes", None) is None:
                setattr(storage, "_live_notes", {})
            storage._live_notes.setdefault(base, []).append(note)
            await storage.async_update_record(base, asked_again=note)
            return note
    return None


def still_waits(storage: FrigatePrivacyStorage, base: str, note: dict[str, Any]) -> bool:
    """Whether the stored request was made since the integration was loaded and is being carried out."""
    return note in getattr(storage, "_live_notes", {}).get(base, [])


async def _forget_asked_again(
    storage: FrigatePrivacyStorage, base: str, only: dict[str, Any] | None = None
) -> None:
    """Drop the stored request: it was answered, or someone said something newer.

    ``only``: unless another one has taken its place. While Home Assistant stops
    this is refused, and what is stored stays the last word.
    """
    if getattr(storage, "closing", False):
        return
    with suppress(Exception):
        note = (await storage.async_get_record(base) or {}).get("asked_again")
        if note and only in (None, note):
            await storage.async_update_record(base, asked_again=None)


async def async_note_user_on(hass: HomeAssistant, storage: FrigatePrivacyStorage, entity_ids: set[str]) -> None:
    """Someone turned a part of a camera on: that is newer than a stored request for privacy."""
    for camera_id, record in (await storage.async_get_paused(None, include_inactive=True) or {}).items():
        if not record.get("asked_again"):
            continue
        switches, camera = enforced_targets(record)
        channels = [item.get("entity_id") for item in (record.get("channel_set") or {}).values()
                    if isinstance(item, dict)]
        if entity_ids & {*switches, *(record.get("switches") or []), camera, record.get("camera_entity_id"), *channels}:
            await _forget_asked_again(storage, camera_id)


@asynccontextmanager
async def _privacy_request(
    storage: FrigatePrivacyStorage, base: str, covers_it: _Covers, wish: _Wish, by_person: bool = True
) -> AsyncIterator[None]:
    """Hold the camera lock for a request for privacy; an end that waits for Frigate gives way.

    ``wish``: what to store about the request, so that it can be carried out after a restart.
    """
    lock, waiting = _camera_lock(storage, base), _privacy_requests(storage).setdefault(base, {})
    request, note = object(), None
    waiting[request] = covers_it
    try:
        try:
            if lock.locked():
                note = await _note_asked_again(storage, base, covers_it, wish)
            await lock.acquire()
        finally:
            del waiting[request]
        try:
            if note is not None and getattr(storage, "closing", False):
                raise _AnsweredLater
            try:
                yield
            finally:
                # Answered now. A person's request also replaces an older one, not one that still waits.
                stored = (await storage.async_get_record(base) or {}).get("asked_again") if by_person else None
                if stored and not still_waits(storage, base, stored):
                    await _forget_asked_again(storage, base, stored)
        finally:
            lock.release()
    finally:
        if note is not None:  # answered, or given up by whoever asked
            await _forget_asked_again(storage, base, note)
            storage._live_notes[base] = [item for item in storage._live_notes[base] if item is not note]


async def async_answer_asked_again(hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str) -> None:
    """Carry out the request for privacy that a restart cut short, for the time that is left of it.

    All of it is one hold of the lock: something newer comes either before,
    and then the request is gone, or after it, and then it has the last word.
    """
    # Asked without the lock first: an end that goes on must not hold up who asks for more time.
    seen = person_asked_again(await storage.async_get_record(base) or {})
    if (seen is None or still_waits(storage, base, seen)
            or _resolve_camera_ref(hass, base) not in _discovered_camera_ids(hass)):
        return
    async with _camera_lock(storage, base):
        record = await storage.async_get_record(base) or {}
        asked = person_asked_again(record)
        if asked is None or still_waits(storage, base, asked):
            return
        from homeassistant.core import Context  # noqa: PLC0415
        try:
            minutes = asked["ends_at"] and (
                datetime.fromisoformat(asked["ends_at"]) - datetime.now(timezone.utc)).total_seconds() / 60
            if minutes is not None and minutes <= 0:
                return
            await _async_pause_camera_locked(
                hass, storage, base, duration_minutes=minutes, stream_type=asked["stream_type"], source="manual",
                schedule_id=None, context=Context(user_id=asked["user_id"]), operation_id=None,
                features=asked["features"], complete=asked["complete"],
                # What someone turned on after they asked is a manual change.
                asked=datetime.fromisoformat(asked["at"]))
        finally:
            await _forget_asked_again(storage, base, asked)


async def _older_request_first(hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str) -> None:
    """Answer a request that a restart left waiting before a newer one that asks for less, or for more time."""
    seen = person_asked_again(await storage.async_get_record(base) or {})
    if seen and not still_waits(storage, base, seen):
        await _wait_for_entities_after_start(hass, storage, base)
        await async_answer_asked_again(hass, storage, base)


async def _finish_manual_change(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str, record: dict[str, Any], gives_way: bool
) -> None:
    """Before new privacy: the rest was coming back after a manual change when a restart cut that short.

    It is turned on again, or gives way to a request for at least as much, as
    without the restart. Either way it is known that the rest was on.
    """
    waiting, request = _privacy_requests(storage).setdefault(base, {}), object()
    if gives_way:
        waiting[request] = lambda _record: True
    try:
        await async_restore_after_override(
            hass, storage, base, keep_on=record.get("overridden_switches") or [],
            keep_channels=record.get("overridden_channels") or [], less_is_next=not gives_way)
    finally:
        waiting.pop(request, None)


async def _finish_cut_short(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str, record: dict[str, Any] | None, gives_way: bool
) -> dict[str, Any] | None:
    """Before what a person asks for now: a restart cut something short that has not gone on yet.

    As without the restart, it gives way to a request for at least as much
    privacy and is finished before one for less. The camera lock is held.
    """
    if restore_cut_short(record):
        await _finish_manual_change(hass, storage, base, record, gives_way)
    elif record and record.get("active", True) and record.get("phase") == "resuming":
        if gives_way:
            await _cut_end_gives_way(storage, base, record)
        else:
            await _async_resume_camera_locked(
                hass, storage, base, authority=ResumeAuthority.RECOVERY, reason="restart_recovery", context=None,
                operation_id=record.get("resume_operation_id"))
    else:
        return record
    return await _latest_record(storage, base)


async def _manual_change_first(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str, record: dict[str, Any] | None,
    wish: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Before privacy for less than there is: someone has just turned a part on and Frigate has not answered yet.

    Once it is on, that ends the privacy there was, exactly as it does when
    Frigate answers at once. Otherwise the new request would renew all of it and
    turn the part off again (6.11.0 S80). ``wish``: what a restart meanwhile has
    to carry out. The camera lock is held.
    """
    if not record or not record.get("active", True) or record.get("phase") not in {None, "paused", "partial"}:
        return record
    since = asked_at(record)
    told = [target for target in _entities_of(record)
            if commands(hass).told_on(target, since) and not _state_unavailable(hass, target)]
    if not told:
        return record
    await _wait_until_on(
        hass, told, give_up=lambda: getattr(storage, "closing", False) or full_waits(storage, base))
    told = [target for target in told if _reads(hass, record, target) == "on"]
    if not told or full_waits(storage, base):
        return record
    switches, camera = enforced_targets(record)
    turned_on = [target for target in [*switches, *([camera] if camera else [])] if target in told]
    channels = [name for name, item in (record.get("channel_set") or {}).items()
                if isinstance(item, dict) and item.get("entity_id") in told]
    hass.bus.async_fire(f"{DOMAIN}_pause_interrupted", {
        "reason": "managed_target_reenabled", "affected_target_count": len(turned_on) + len(channels)})
    ended = await storage.async_mark_overridden(
        base, on_switches=turned_on, restore=True, **({"on_channels": channels} if channels else {}))
    note = await _note_asked_again(storage, base, lambda _record: True, lambda _record: wish) if wish else None
    try:
        await async_restore_after_override(
            hass, storage, base, keep_on=turned_on, keep_channels=channels, less_is_next=True)
        if note is not None and getattr(storage, "closing", False):
            raise _AnsweredLater
    finally:
        if note is not None:
            await _forget_asked_again(storage, base, note)
            storage._live_notes[base] = [item for item in storage._live_notes[base] if item is not note]
    notify_record_changed(hass, base)
    fire_public_event(hass, "overridden", base, ended or record, phase="overridden", reason="managed_target_reenabled")
    if record.get("resume_blocked") or record.get("ran_unnoticed"):
        await async_dismiss(hass, "resume-failed", base)
    await async_notify_override(hass, base, record, [*turned_on, *(f"channel:{name}" for name in channels)])
    return await _latest_record(storage, base)


async def _cut_end_gives_way(
    storage: FrigatePrivacyStorage, base: str, record: dict[str, Any], **updates: Any
) -> None:
    """An end that a restart cut short is not finished: privacy was asked for since then."""
    await storage.async_mark_resume_blocked(base, reason=OVERRULED, failed=[], unavailable=[])
    channels = [name for name, item in (record.get("channel_set") or {}).items() if isinstance(item, dict)]
    await _transition(storage, base, "partial", **{"active_schedule_ids": [], **updates, **kept_after_failed_end(
        record, dict.fromkeys(_recovery_targets(record), OVERRULED), channels)})


async def _older_end_first(storage: FrigatePrivacyStorage, base: str, order: Order) -> None:
    """Privacy for less than there is does not stop an end that was asked for before: that one goes first."""
    while order.older_end() and not getattr(storage, "closing", False):
        record = await storage.async_get_record(base)
        if (not record or not (record.get("active", True) or restore_cut_short(record)) or order.covers(record)
                or any(newer.is_end for newer in order.newer())):
            return
        await asyncio.sleep(0.1)


def _overruled_by_newer(
    hass: HomeAssistant, base: str, order: Order, suffixes: tuple[str, ...] | None = None, camera: bool = True
) -> bool:
    """Whether someone ended privacy, or turned on a part of it, after this request for it.

    ``suffixes`` and ``camera``: the parts it asks for (default: all of them).
    """
    asked = None if suffixes is None else {
        *(item["entity_id"] for item in _switches_for_base(hass, base, suffixes)),
        *([camera_entity_id(hass, base)] if camera else [])}
    return any(newer.is_end or newer.part and (
        newer.part in asked if asked is not None else _resolve_camera_ref(hass, newer.part) == base)
        for newer in order.newer())


def _still_wanted(hass: HomeAssistant, camera: str, order: Order | None, covers_it: _Covers, *scope: Any) -> _Covers:
    """``covers_it`` while nobody has said the opposite since: only then an end gives way to it."""
    return lambda record: covers_it(record) and (order is None or not _overruled_by_newer(hass, camera, order, *scope))


async def _wait_until_on(hass: HomeAssistant, targets: list[str], give_up: Callable[[], bool] = bool) -> None:
    """Give Frigate time to carry out "on"; the callers read every target back themselves."""
    for _ in range(int(TURN_ON_WAIT / 0.1)):
        if give_up() or all(
            # A camera without frames is unavailable; its MQTT state tells the rest.
            _camera_is_enabled(hass, target) or _state_unavailable(hass, target) if target.startswith("camera.")
            else (state := hass.states.get(target)) is not None and state.state == "on"
            for target in targets
        ):
            return
        await asyncio.sleep(0.1)


async def _offer_on(hass: HomeAssistant, target: str, context: Any | None) -> None:
    """Tell a target to go on without expecting that it does; it is looked at after the end."""
    try:
        await async_command(hass, target, True, context)
    except Exception as err:  # noqa: BLE001 - named a minute after the end when it is still off
        _LOGGER.log(severity(err), "Could not turn on a managed target (%s)", type(err).__name__)


async def _confirm_camera_enabled(
    hass: HomeAssistant, entity_id: str, *, topic: str | None = None, since: int | None = None,
    give_up: Callable[[], bool] = bool,
) -> bool:
    """Wait for Frigate's enabled state to reach Home Assistant.

    After a Frigate restart the HA Frigate camera stays unavailable until
    Frigate reports frames again. A fresh Frigate MQTT ``enabled/state`` ON
    (newer than ``since``) then confirms the camera, and the wait is extended
    to about 20 seconds while the entity is unavailable.
    """
    for attempt in range(CAMERA_ENABLE_ATTEMPTS):
        if _camera_is_enabled(hass, entity_id):
            return True
        if since is not None and _fresh_mqtt_value(hass, topic, since) == "on":
            return True
        state = hass.states.get(entity_id)
        unavailable = state is None or state.state in UNAVAILABLE_STATES
        if give_up() or attempt >= 20 and not unavailable:
            return False
        if attempt < CAMERA_ENABLE_ATTEMPTS - 1:
            await asyncio.sleep(0.1)
    return False


async def _confirm_camera_disabled(hass: HomeAssistant, entity_id: str) -> bool:
    """Wait for Frigate's idle/featureless state after camera.turn_off."""
    for attempt in range(21):
        state = hass.states.get(entity_id)
        if state is not None and (
            state.state == "off"
            or (
                state.state == "idle"
                and not int(state.attributes.get("supported_features") or 0)
                & CAMERA_FEATURE_ON_OFF
            )
        ):
            return True
        if attempt < 20:
            await asyncio.sleep(0.1)
    return False


class ResumeAuthority(StrEnum):
    """Explicit authority classes allowed to end a privacy pause."""

    ADMIN = "admin"
    DEADLINE = "deadline"
    RECOVERY = "recovery"
    SCHEDULE = "schedule"


def _camera_lock(storage: FrigatePrivacyStorage, camera_id: str) -> asyncio.Lock:
    """Return the per-storage, per-camera transition lock."""
    locks = getattr(storage, "_transition_locks", None)
    if locks is None:
        locks = {}
        setattr(storage, "_transition_locks", locks)
    return locks.setdefault(camera_id, asyncio.Lock())


async def async_finish_running(storage: FrigatePrivacyStorage) -> None:
    """Wait until everything this closing instance still does has come to its end.

    The next instance reads the same file: it may do so only after the last
    write of this one. Nothing new is sent or stored once ``closing`` is set, so
    this takes no longer than the answer Home Assistant or Frigate still owes.
    """
    try:
        async with asyncio.timeout(CLOSING_WAIT):
            for lock in list(getattr(storage, "_transition_locks", {}).values()):
                async with lock:
                    pass
    except TimeoutError:
        _LOGGER.warning("A command did not end before Frigate Privacy was unloaded; nothing more is stored for it")


def _discovered_camera_ids(hass: HomeAssistant) -> set[str]:
    """Return the exact current camera allowlist."""
    return {item["camera_id"] for item in discover_frigate_cameras(hass)}


def _is_frigate_entity(hass: HomeAssistant, entity_id: str) -> bool:
    """Return whether an entity registry entry belongs to Frigate."""
    entry = er.async_get(hass).async_get(entity_id)
    return bool(entry and entry.platform == "frigate")


def _new_operation_id(action: str, camera_id: str) -> str:
    """Return an opaque operation identifier safe to expose in state."""
    return f"{action}-{camera_id}-{uuid.uuid4().hex}"


def _scoped_operation_id(operation_id: str | None, camera_ref: str) -> str | None:
    """Scope a client operation id to one camera without exceeding the API cap."""
    if not operation_id:
        return None
    camera_digest = uuid.uuid5(
        uuid.NAMESPACE_URL, camera_base(camera_ref)
    ).hex[:12]
    suffix = f":{camera_digest}"
    return f"{operation_id[: 128 - len(suffix)]}{suffix}"


async def _latest_record(
    storage: FrigatePrivacyStorage, camera_id: str
) -> dict[str, Any] | None:
    """Return active or terminal evidence for idempotency checks."""
    getter = getattr(storage, "async_get_record", None)
    if getter is not None:
        return await getter(camera_id)
    try:
        return await storage.async_get_paused(camera_id, include_inactive=True)
    except TypeError:
        return await storage.async_get_paused(camera_id)


async def _reserve_camera_operation(
    storage: FrigatePrivacyStorage,
    camera_id: str,
    action: str,
    operation_id: str,
    history: list[dict[str, Any]],
) -> bool:
    """Reserve an operation before side effects, including for test doubles."""
    reserve = getattr(storage, "async_reserve_camera_operation", None)
    if reserve is not None:
        return await reserve(
            camera_id,
            action,
            operation_id,
            history=history,
        )

    # Legacy storage doubles do not have the durable filter. Keep a monotonic
    # in-memory tombstone so unit-level callers still fail closed on replays.
    seen = getattr(storage, "_camera_operation_tombstones", None)
    if seen is None:
        seen = {
            (
                camera_id,
                str(item.get("action")),
                str(item.get("id")),
            )
            for item in history
            if item.get("action") and item.get("id")
        }
        setattr(storage, "_camera_operation_tombstones", seen)
    key = (camera_id, action, operation_id)
    if key in seen:
        return False
    seen.add(key)
    return True


def _expired_operation_result(
    camera_id: str,
    *,
    action: str,
    operation_id: str,
    current_generation: int,
) -> dict[str, Any]:
    """Return a privacy-safe result when exact replay evidence was evicted."""
    result = _stale_operation_result(
        camera_id,
        action=action,
        operation_id=operation_id,
        current_generation=current_generation,
    )
    result["reason"] = "operation_history_expired"
    decision = result.get("decision")
    if isinstance(decision, dict):
        decision["reason"] = "operation_history_expired"
    return result


def _operation_history(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return a bounded, validated copy of the per-camera operation ledger."""
    if not record:
        return []
    history = record.get("operation_history") or []
    return [deepcopy(item) for item in history if isinstance(item, dict)][
        -MAX_OPERATION_HISTORY:
    ]


def _find_operation(
    record: dict[str, Any] | None,
    operation_id: str | None,
    action: str,
) -> dict[str, Any] | None:
    """Find one prior operation with the same id and action."""
    if not operation_id:
        return None
    for item in reversed(_operation_history(record)):
        if item.get("id") == operation_id and item.get("action") == action:
            return item
    # Backward-compatible migration path for records written before the
    # bounded operation ledger existed.
    if record and action in {"pause", "resume"}:
        legacy_id = (
            record.get("operation_id")
            if action == "pause"
            else record.get("resume_operation_id")
        )
        if legacy_id == operation_id:
            return {
                "id": operation_id,
                "action": action,
                "generation": int(record.get("generation") or 0),
                "result": (
                    _pause_result_from_record(record)
                    if action == "pause"
                    else _resume_result_from_record(record)
                ),
            }
    return None


def _pause_result_from_record(record: dict[str, Any]) -> dict[str, Any]:
    """Build the historical pause result stored in one state record."""
    phase = record.get("phase") or "paused"
    return {
        "camera_id": record.get("camera_id"),
        "camera_entity_id": record.get("camera_entity_id"),
        "paused": phase == "paused" and record.get("active", True),
        "phase": phase,
        "reason": record.get("reason"),
        "operation_id": record.get("operation_id"),
        "switches": list(record.get("switches") or []),
        "skipped": list(record.get("skipped") or []),
        "unavailable": list(record.get("unavailable") or []),
        "failed": list(record.get("failed") or []),
        "camera_toggled": bool(record.get("camera_toggled")),
        "camera_failed": bool(record.get("camera_failed")),
    }


def _resume_result_from_record(record: dict[str, Any]) -> dict[str, Any]:
    """Build the historical resume result stored in one state record."""
    resumed = record.get("phase") == "active" and not record.get("active", True)
    decision = {
        "clear_paused": resumed,
        "keep_paused": not resumed,
        "notification_required": False,
        "reason": record.get("reason"),
        "failed": list(record.get("resume_failed") or []),
        "unavailable": list(record.get("resume_unavailable") or []),
    }
    return _resume_result(
        str(record.get("camera_id") or ""),
        resumed,
        decision,
        False,
        phase="active" if resumed else str(record.get("phase") or "error"),
        operation_id=record.get("resume_operation_id"),
    )


def _upsert_operation(
    history: list[dict[str, Any]],
    *,
    operation_id: str,
    action: str,
    generation: int,
    result: dict[str, Any],
    request_fingerprint: str | None = None,
) -> list[dict[str, Any]]:
    """Append or update one operation while keeping the ledger bounded."""
    clean = [
        deepcopy(item)
        for item in history
        if not (item.get("id") == operation_id and item.get("action") == action)
    ]
    item = {
        "id": operation_id,
        "action": action,
        "generation": generation,
        "result": deepcopy(result),
    }
    if request_fingerprint:
        item["request_fingerprint"] = request_fingerprint
    clean.append(item)
    return clean[-MAX_OPERATION_HISTORY:]


def _request_fingerprint(payload: dict[str, Any]) -> str:
    """Return a stable digest without retaining user-controlled raw payload."""
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def _replayed_result(entry: dict[str, Any]) -> dict[str, Any]:
    """Return a stored result for a retry of the current operation."""
    result = deepcopy(entry.get("result") or {})
    result["reason"] = "idempotent_replay"
    result["replayed"] = True
    return result


def _stale_operation_result(
    camera_id: str,
    *,
    action: str,
    operation_id: str,
    current_generation: int,
) -> dict[str, Any]:
    """Reject a delayed request from an older camera generation."""
    common = {
        "camera_id": camera_id,
        "phase": "error",
        "reason": "stale_operation",
        "operation_id": operation_id,
        "current_generation": current_generation,
        "stale": True,
    }
    if action == "pause":
        return {
            **common,
            "paused": False,
            "switches": [],
            "skipped": [],
            "unavailable": [],
            "failed": [],
            "camera_toggled": False,
            "camera_failed": False,
        }
    return {
        **common,
        "resumed": False,
        "automatic": False,
        "fail_safe": True,
        "decision": {
            "clear_paused": False,
            "keep_paused": True,
            "notification_required": False,
            "reason": "stale_operation",
            "failed": [],
            "unavailable": [],
        },
    }


async def _transition(
    storage: FrigatePrivacyStorage,
    camera_id: str,
    phase: str,
    **updates: Any,
) -> dict[str, Any] | None:
    """Persist a state-machine transition through new or legacy storage."""
    transition = getattr(storage, "async_transition_paused", None)
    if transition is not None:
        return await transition(camera_id, phase, **updates)
    current = await storage.async_get_paused(camera_id)
    if not current:
        return None
    current.update(updates)
    current["phase"] = phase
    current["active"] = phase != "active"
    return await storage.async_set_paused(camera_id, current)


def _scope_suffixes(stream_type: str | None, features: list[str] | None) -> tuple[tuple[str, ...], bool]:
    """Switch suffixes and whether the camera belongs to a pause's scope."""
    if features:
        switch_features = [item for item in features if item in FEATURE_SCOPES and item != "camera"]
        suffixes = tuple(dict.fromkeys(
            suffix for item in switch_features for suffix in suffixes_for_stream_type(item)
        ))
        return suffixes, "camera" in features
    return suffixes_for_stream_type(stream_type), stream_type in {"all", "camera"}


def complete_scope(hass: HomeAssistant, base: str, record: dict[str, Any]) -> dict[str, Any]:
    """Updates that extend an older pause record to its whole scope.

    Records written before 6.11.0 D7 kept only the targets the pause turned
    off. Nothing is turned on here: targets of the scope that the record does
    not know are taken over as "state before the pause unknown". Only a settled
    pause is completed: while one is being turned on or off its record is not
    finished, and what is missing there is not unknown.
    """
    if (not record.get("active", True) or record.get("overridden")
            or (record.get("phase") or "paused") not in {"paused", "partial"}):
        return {}
    updates = take_over_known_on(record)
    record = {**record, **updates}
    suffixes, want_camera = _scope_suffixes(record.get("stream_type") or "all", record.get("features"))
    known = {*(record.get("switches") or []), *(record.get("preexisting_off") or []),
             *(record.get("unknown_prepause") or [])}
    extra = [item["entity_id"] for item in _switches_for_base(hass, base, suffixes)
             if item["entity_id"] not in known]
    if extra:
        updates["unknown_prepause"] = [*(record.get("unknown_prepause") or []), *extra]
        updates["migrated_unknown"] = [*(record.get("migrated_unknown") or []), *extra]
    camera = record.get("camera_entity_id")
    if want_camera and camera and not (record.get("camera_toggled") or record.get("camera_preexisting_off")
                                       or record.get("camera_unknown_prepause")):
        if (record.get("target_outcomes") or {}).get(camera) == "preexisting_off":
            updates["camera_preexisting_off"] = True
        else:
            updates["camera_unknown_prepause"] = True
            updates["camera_migrated_unknown"] = True
    return updates


def seen_off(hass: HomeAssistant, record: dict[str, Any], bridge: Any = None) -> dict[str, Any]:
    """Updates for what the pause never saw off and that reads back off now.

    Recorded at once, not at the next attempt: from now on, finding it on
    means that someone turned it on.
    """
    if (record.get("phase") or "paused") not in {"paused", "partial"} or record.get("overridden"):
        return {}
    waiting = never_off(record) | set(record.get("unavailable") or [])
    switches, camera = enforced_targets({**record, **take_over_known_on(record)})
    off = [entity_id for entity_id in switches if entity_id in waiting
           and (state := hass.states.get(entity_id)) is not None and state.state == "off"]
    if camera in waiting and not _state_unavailable(hass, camera) and not _camera_is_enabled(hass, camera):
        off.append(camera)
    # A channel Frigate forgets on its own restart may still show an old "off".
    channels = {
        name: item for name, item in (record.get("channel_set") or {}).items()
        if f"channel:{name}" in waiting and name not in NON_PERSISTENT_CHANNELS and isinstance(item, dict)
        and channel_control.current_value(hass, item, bridge) == item.get("set")
    }
    updates = after_reapply(record, dict.fromkeys(off, "verified")) if off else {}
    if channels:
        updates["channel_outcomes"] = {**(record.get("channel_outcomes") or {}), **dict.fromkeys(channels, "paused")}
        updates["channel_set"] = {**record["channel_set"], **{
            name: {**item, "confirmed": True} for name, item in channels.items()}}
    return updates


def unknown_left_off(hass: HomeAssistant, record: dict[str, Any]) -> list[str]:
    """Targets whose state before the pause is unknown and that are off now."""
    left = []
    for entity_id in record.get("unknown_prepause") or []:
        state = hass.states.get(entity_id)
        if state is not None and state.state == "off":
            left.append(entity_id)
    camera = record.get("camera_entity_id")
    if (record.get("camera_unknown_prepause") and camera and hass.states.get(camera) is not None
            and hass.states.get(camera).state not in UNAVAILABLE_STATES and not _camera_is_enabled(hass, camera)):
        left.append(camera)
    return left


def _polish(hass: HomeAssistant) -> bool:
    return str(getattr(getattr(hass, "config", None), "language", "") or "").lower().startswith("pl")


_CHANNEL_NAMES = {  # as on the card
    "object_descriptions": ("Object descriptions (GenAI)", "Opisy obiektów (GenAI)"),
    "review_descriptions": ("Review descriptions (GenAI)", "Opisy przeglądu (GenAI)"),
    "birdseye": ("Birdseye", "Birdseye"),
    "notifications": ("Frigate notifications", "Powiadomienia Frigate"),
    "audio_transcription": ("Audio transcription", "Transkrypcja dźwięku"),
    restream_control.TARGET: ("camera stream", "strumień kamery"),
}


def _target_label(hass: HomeAssistant, target: str) -> str:
    """The name a person knows a target by, in Home Assistant's language."""
    names = _CHANNEL_NAMES.get(target.removeprefix("channel:"))
    if names:
        return names[_polish(hass)]
    state = hass.states.get(target)
    return str((getattr(state, "attributes", None) or {}).get("friendly_name") or target)


def _notification_id(kind: str, camera_id: str) -> str:
    reference = hashlib.sha256(f"{kind}\0{camera_id}".encode()).hexdigest()[:16]
    return f"{DOMAIN}_{kind.replace('-', '_')}_{reference}"


async def async_dismiss(hass: HomeAssistant, kind: str, camera_id: str) -> None:
    """Take a notification back once it is no longer true."""
    try:
        await hass.services.async_call(
            "persistent_notification", "dismiss", {"notification_id": _notification_id(kind, camera_id)},
            blocking=False,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("Could not dismiss a notification (%s)", type(err).__name__)


async def _async_notify(
    hass: HomeAssistant, kind: str, camera_id: str, title: tuple[str, str], message: tuple[str, str],
) -> None:
    """One Home Assistant notification per kind and camera, in English or Polish."""
    polish = _polish(hass)
    try:
        await hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "notification_id": _notification_id(kind, camera_id),
                "title": f"Frigate Privacy: {title[polish]}",
                "message": message[polish],
            },
            blocking=False,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("Could not create a notification (%s)", type(err).__name__)


def _record_name(hass: HomeAssistant, camera_id: str, record: dict[str, Any]) -> str:
    return str(record.get("name") or _camera_name(hass, record.get("camera_entity_id"), camera_id))


async def async_notify_override(
    hass: HomeAssistant, camera_id: str, record: dict[str, Any], turned_on: list[str]
) -> None:
    """Privacy ended because someone turned the camera or one of its functions on."""
    name, targets = _record_name(hass, camera_id, record), ", ".join(_target_label(hass, item) for item in turned_on)
    await _async_notify(hass, "override", camera_id, ("privacy ended", "prywatność się skończyła"), (
        f"Privacy for {name} ended because someone turned on: {targets}. This stays on, and the rest returns to "
        "how it was before privacy. To hide the camera again, turn privacy on in the Frigate Privacy card.",
        f"Prywatność kamery {name} się skończyła, bo ktoś włączył: {targets}. To zostaje włączone, a reszta wraca "
        "do stanu sprzed prywatności. Aby znów ukryć kamerę, włącz prywatność na karcie Frigate Privacy.",
    ))


# Frigate can carry out a command many seconds late. What must be on again
# after a pause is looked at once, this long after its end.
# Why an end stopped: someone asked for privacy meanwhile.
OVERRULED = "overruled"
CHECK_AFTER_END = timedelta(seconds=60)
CHECK_GIVES_UP = timedelta(minutes=10)


def _check_after_end(
    record: dict[str, Any], late: set[str], owned: list[str]
) -> dict[str, Any] | None:
    """What to look at shortly after the end of a pause: targets that may still go
    off, and those of the pause before it that this one did not cover."""
    earlier = record.get("check_after_end") or {}
    targets = [target for target in owned if target in late]
    targets += [target for target in earlier.get("targets") or [] if target not in targets]
    return {
        **earlier, "at": (datetime.now(timezone.utc) + CHECK_AFTER_END).isoformat(),
        "targets": targets,
    } if targets else None


def _reads(hass: HomeAssistant, record: dict[str, Any], target: str) -> str | None:
    """``off``, ``on`` or None (cannot be read) for a target of ``check_after_end`` or ``returning``."""
    if target == restream_control.TARGET:
        return "on"  # looked at separately
    if target.startswith("channel:"):
        name = target.removeprefix("channel:")
        item = ((record.get("check_after_end") or {}).get("channels") or {}).get(name) \
            or (record.get("channel_set") or {}).get(name) or {}
        value = channel_control.current_value(hass, item, channel_control.get_bridge(hass))
        return None if value is None else "off" if value == item.get("set") else "on"
    if _state_unavailable(hass, target):
        return None
    if target.startswith("camera."):
        return "on" if _camera_is_enabled(hass, target) else "off"
    return "off" if hass.states.get(target).state == "off" else "on"


def seen_on(hass: HomeAssistant, record: dict[str, Any], came_on: set[str]) -> dict[str, Any]:
    """Record updates for a ``maybe_on`` target that did go on during the pause: it was on, so its end waits for it.

    ``came_on``: entities seen on since the last check; they may be off again by now.
    """
    maybe = record.get("maybe_on") or []
    left = [target for target in maybe if target not in _named(record, came_on) and _reads(hass, record, target) != "on"]
    return {"maybe_on": left} if len(left) != len(maybe) else {}


def _named(record: dict[str, Any], entity_ids: set[str]) -> set[str]:
    """These entities as a record names them after its end: switches of channels as the channel."""
    channels = {**(record.get("channel_set") or {}), **((record.get("check_after_end") or {}).get("channels") or {})}
    return {*entity_ids, *(f"channel:{name}" for name, item in channels.items()
                           if isinstance(item, dict) and item.get("entity_id") in entity_ids)}


async def async_note_user_off(hass: HomeAssistant, storage: FrigatePrivacyStorage, entity_ids: set[str]) -> None:
    """Someone turned something off after a pause ended: that is theirs from now on.

    Remembered from the command itself. The state may follow much later, and
    Home Assistant soon writes it again without the user (a new camera token).
    """
    for camera_id, seen in (await storage.async_get_paused(None, include_inactive=True) or {}).items():
        if not set((seen.get("check_after_end") or {}).get("targets") or []) & _named(seen, entity_ids):
            continue
        async with _camera_lock(storage, camera_id):
            record = await storage.async_get_record(camera_id) or {}
            check = record.get("check_after_end")
            if not check:
                continue
            theirs = _named(record, entity_ids)
            left = [target for target in check["targets"] if target not in theirs]
            if left != check["targets"]:
                await storage.async_update_record(
                    camera_id, check_after_end={**check, "targets": left} if left else None)


def _coming_back(record: dict[str, Any] | None) -> list[str]:
    """Targets that the end of the last pause told to go on and that may not have obeyed yet.

    They were on before that pause, whatever they read now.
    """
    if not record:
        return []
    return list(dict.fromkeys([
        *returning_targets(record), *((record.get("check_after_end") or {}).get("targets") or [])]))


def _maybe_on(
    hass: HomeAssistant, record: dict[str, Any] | None, coming: list[str], asked: list[str], known: list[str]
) -> list[str]:
    """Of ``coming``, those that read as off and that only an unanswered command calls on.

    Frigate may have refused that command. They are told to go on again at the
    end, but an end does not depend on their answer. ``known``: on for another reason.
    """
    earlier = set((record or {}).get("maybe_on") or [])
    return [target for target in coming if (target in earlier or target in asked and target not in known)
            and _reads(hass, {}, target) != "on"]


def _carry_over(
    record: dict[str, Any] | None, coming: list[str], scope: set[str], asked: list[str], *, same_pause: bool = False
) -> dict[str, Any]:
    """Record fields that take ``coming`` over from the last pause into a new or wider one.

    ``returning``: in the scope of the pause now. ``check_after_end``: outside
    of it, so still to be looked at, with what is needed to do so.
    ``asked``: those that someone else told to go on just now.
    """
    record = record or {}
    check = record.get("check_after_end") or {}
    inside = [target for target in coming if target in scope]
    outside = [target for target in coming if target not in scope]
    until = (record.get("returning") or {}).get("until")
    if not same_pause or set(inside) & {*(check.get("targets") or []), *asked}:
        until = (datetime.now(timezone.utc) + RETURNING_FOR).isoformat()
    left = None
    if outside:
        items = {**(record.get("channel_set") or {}), **(check.get("channels") or {})}
        left = {
            **check, "targets": outside,
            "channels": {name: item for name, item in items.items() if f"channel:{name}" in outside},
            "restream": (check.get("restream") or record.get("restream"))
            if restream_control.TARGET in outside else None,
        }
    return {
        "returning": {"targets": inside, "until": until} if inside else None,
        "check_after_end": left,
    }


def _last_cut(record: dict[str, Any] | None, *, cutting: bool = True) -> dict[str, Any] | None:
    """The stream cut of the last pause. One that may land only now is still ours to restore.

    So is one that was restored moments ago, when the stream is to be cut again
    (``cutting``): if it is missing now, that is still our doing.
    """
    check = (record or {}).get("check_after_end") or {}
    cut = check.get("restream") or (record or {}).get("restream")
    moments_ago = cutting and (at := (cut or {}).get("verified_at")) and (
        datetime.now(timezone.utc) - datetime.fromisoformat(at) < RETURNING_FOR)
    if (cut or {}).get("status") == "restored" and (
            moments_ago or restream_control.TARGET in (check.get("targets") or [])):
        return {**cut, "status": "pending"}
    return cut if isinstance(cut, dict) else None


async def async_check_after_end(hass: HomeAssistant, storage: FrigatePrivacyStorage, camera_id: str) -> None:
    """Name what did not come back on after a pause ended; bring a late-cut stream back.

    "On" was already sent after every "off", so nothing is switched here: that
    could fight someone who turned the target off. When a pause of other
    functions is on by now, what is still off is named after its end.
    """
    if _camera_lock(storage, camera_id).locked():
        return  # being changed right now: the next tick looks
    async with _camera_lock(storage, camera_id):
        record = await storage.async_get_record(camera_id)
        check = (record or {}).get("check_after_end")
        active = bool(record and record.get("active", True))
        if not check or (active and record.get("phase") not in {"paused", "partial"}):
            return
        now = datetime.now(timezone.utc)
        due = datetime.fromisoformat(check["at"])
        if now < due:
            return
        targets = check["targets"]
        unread: list[str] = []
        left = [target for target in targets if _reads(hass, record, target) == "off"]
        unavailable = [target for target in targets if _reads(hass, record, target) is None]
        if unavailable and not active and now < due + CHECK_GIVES_UP:
            return
        if not active:
            # Home Assistant shows an entity that is away; nothing but this shows a channel.
            unread = [target for target in unavailable if target.startswith("channel:")]
            left += unread
        updates: dict[str, Any] = {"check_after_end": None}
        waiting = {**check, "targets": [*left, *unavailable]}
        restream = check.get("restream") or record.get("restream")
        if (restream_control.TARGET in check["targets"]
                and (restream or {}).get("status") in {"restored", "restore_failed"}):
            restored = await restream_control.async_restore(hass, {**restream, "status": "pending"})
            if not active:
                # A failed attempt stays owned, so the stream guard tries again.
                updates["restream"] = restored
            elif restored.get("status") != "restored":
                waiting["targets"].append(restream_control.TARGET)
                waiting["at"] = (now + CHECK_AFTER_END).isoformat()
        if active and waiting["targets"]:
            updates["check_after_end"] = waiting
        if left and not active:
            updates["still_off"] = left
        if any(record.get(key) != value for key, value in updates.items()):
            await storage.async_update_record(camera_id, **updates)
    if left and not active:
        name = _record_name(hass, camera_id, record)
        targets, cele = (", ".join(
            _target_label(hass, item) + (note if item in unread else "") for item in left
        ) for note in (" (its state cannot be read)", " (nie można odczytać stanu)"))
        await _async_notify(hass, "still-off", camera_id, ("check the camera", "sprawdź kamerę"), (
            f"Privacy for {name} is off, but this did not turn on again: {targets}. Turn it on manually if needed.",
            f"Prywatność kamery {name} jest wyłączona, ale nie włączyło się ponownie: {cele}. "
            "Włącz ręcznie, jeśli trzeba.",
        ))


async def async_report_unknown_left_off(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str, record: dict[str, Any],
    unavailable: list[str] | None = None,
) -> list[str]:
    """At the end of a pause, leave targets of unknown earlier state off and say so.

    Owner decision 21.12 (6.11.0): nothing is turned on without knowing it was
    on before the pause; one notification and a note in the card name them.
    The notification also names what did not go off and is ``unavailable`` now.
    """
    left = unknown_left_off(hass, record)
    if not left and not unavailable:
        return []

    # The card shows the same names as the notification (6.11.0 QA, O4).
    labels = [_target_label(hass, entity_id) for entity_id in left]
    if left:
        await storage.async_update_record(base, unknown_left_off=left, unknown_left_off_names=labels)
    names, missing = ", ".join(labels), ", ".join(_target_label(hass, item) for item in unavailable or [])
    name = _record_name(hass, base, record)
    english, polish = [f"Privacy for {name} is off."], [f"Prywatność kamery {name} jest wyłączona."]
    if left:
        english.append(f"State before the pause unknown. Left off: {names}. Turn on manually if needed.")
        polish.append(f"Stan sprzed pauzy nieznany. Pozostawiono wyłączone: {names}. Włącz ręcznie, jeśli trzeba.")
    if missing:
        english.append(f"Now unavailable: {missing}. When it is back, check that it is on.")
        polish.append(f"Teraz niedostępne: {missing}. Gdy znów się pojawi, sprawdź, czy jest włączone.")
    await _async_notify(
        hass, "unknown-left-off", base,
        ("left off", "pozostawiono wyłączone") if left else ("check the camera", "sprawdź kamerę"),
        (" ".join(english), " ".join(polish)),
    )
    return left


async def async_restore_after_override(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str, keep_on: list[str], keep_channels: list[str],
    less_is_next: bool = False,
) -> dict[str, str]:
    """After a manual override, return the other targets to their state before the pause.

    The target someone turned on stays on; targets that were off before the
    pause stay off; everything the pause turned off is turned on again, so a
    manual override never leaves features off for good (owner decision 21.12,
    6.11.0 D7). The camera lock is held since the pause was marked as ended.
    """
    record = await storage.async_get_record(base)
    if not record or record.get("active", True):
        return {}
    record = {**record, **take_over_known_on(record)}

    def overruled() -> bool:
        return getattr(storage, "closing", False) or _restore_gives_way(storage, base, record, less_is_next)

    async def turn_on(entity_id: str) -> str | None:
        """Tell it to go on, unless someone asked for privacy again meanwhile."""
        if overruled():
            return OVERRULED
        try:
            await async_command(hass, entity_id, True)
        except Exception as err:  # noqa: BLE001 - reported per target
            _LOGGER.log(severity(err), "Could not restore a target after a manual override (%s)", type(err).__name__)
            return "service_failed"
        told_on.append(entity_id)
        return None

    # First every command, then the answers: Frigate is waited for once.
    told_on: list[str] = []
    results: dict[str, str] = {}
    late = told_off(record)
    for entity_id in record.get("switches") or []:
        if entity_id in keep_on and entity_id not in late:
            continue
        state = hass.states.get(entity_id)
        if state is None or state.state in UNAVAILABLE_STATES:
            results[entity_id] = "unavailable"
            continue
        if state.state == "on" and entity_id not in late:
            results[entity_id] = "restored"
            continue
        if problem := await turn_on(entity_id):
            results[entity_id] = problem
    camera = record.get("camera_entity_id")
    if record.get("camera_toggled") and camera and (camera not in keep_on or camera in late):
        if _camera_is_enabled(hass, camera) and camera not in late:
            results[camera] = "restored"
        elif problem := await turn_on(camera):
            results[camera] = problem
    for entity_id in told_on:
        on = (await _confirm_camera_enabled(hass, entity_id, give_up=overruled) if entity_id == camera
              else await _confirm_state(hass, entity_id, "on"))
        results[entity_id] = "restored" if on else "readback_failed"
    bridge = channel_control.get_bridge(hass)
    await channel_control.async_read((record.get("channel_set") or {}).values(), bridge)
    for name, item in (record.get("channel_set") or {}).items():
        target = f"channel:{name}"
        if not isinstance(item, dict) or item.get("previous") is None:
            continue
        if target not in late and (
            name in keep_channels
            # Also one that went off only after the pause gave up waiting for it.
            or channel_control.current_value(hass, item, bridge) == item["previous"]
        ):
            continue
        outcome = OVERRULED if overruled() else await _async_restore_channel(hass, item, bridge)
        results[target] = "restored" if outcome == "confirmed" else str(outcome)
    owned = [
        *(record.get("switches") or []), *([camera] if record.get("camera_toggled") and camera else []),
        *_returning_channels(record), restream_control.TARGET,
    ]
    # Also what was told to go on and has not answered yet.
    late |= {target for target, result in results.items() if result != "restored"}
    await storage.async_update_record(
        base, check_after_end=_check_after_end(record, late, owned), returning=None)
    await storage.async_update_record(base, override_restore=results)
    await async_report_unknown_left_off(hass, storage, base, record)
    return results


def camera_base(value: str) -> str:
    """Return the Frigate camera base id for a camera/switch/base value."""
    item = str(value or "").strip()
    if item.startswith("camera."):
        return item.split(".", 1)[1]
    if item.startswith("switch."):
        item = item.split(".", 1)[1]
        for suffix in sorted(ALL_SUFFIXES, key=len, reverse=True):
            if item.endswith(suffix):
                return item[: -len(suffix)]
    return item


def _base_ownership_valid(hass: HomeAssistant, base: str) -> bool:
    """Reject cross-entry/device or inconsistent upstream identities for a base.

    Older registry fixtures and legacy entries without identity metadata retain the
    existing exact-entity behavior; partial metadata cannot prove common ownership.
    """
    registry = er.async_get(hass)
    entries = []
    for entity_id in [f"camera.{base}", *(f"switch.{base}{suffix}" for suffix in ALL_SUFFIXES)]:
        if hass.states.get(entity_id) is None:
            continue
        entry = registry.async_get(entity_id)
        if not entry or entry.platform != "frigate":
            continue
        entries.append((entity_id, entry))
    if not entries:
        return True
    metadata = [(getattr(e, "config_entry_id", None), getattr(e, "device_id", None), getattr(e, "unique_id", None)) for _, e in entries]
    if not any(any(row) for row in metadata):
        return True
    # Upstream's unique IDs identify the logical camera even when HA slugs collide.
    owners = set()
    devices = set()
    for (entity_id, _), (entry_id, device_id, unique_id) in zip(entries, metadata):
        if not entry_id or not isinstance(unique_id, str):
            return False
        domain, slug = entity_id.split(".", 1)
        prefix = f"{entry_id}:{domain}:"
        if not unique_id.startswith(prefix):
            return False
        logical = unique_id[len(prefix):]
        if domain == "switch":
            suffix = next((item for item in sorted(ALL_SUFFIXES, key=len, reverse=True) if slug.endswith(item)), None)
            if not suffix:
                return False
            # Upstream exposes descriptive "audio_detection" in HA while its
            # unique ID and MQTT switch name use "audio".
            unique_suffixes = ("_audio_detection", "_audio") if suffix == "_audio_detection" else (suffix,)
            unique_suffix = next((item for item in unique_suffixes if logical.endswith(item)), None)
            if not unique_suffix:
                return False
            logical = logical[:-len(unique_suffix)]
        if not logical:
            return False
        if domain == "camera":
            camera_name = hass.states.get(entity_id).attributes.get("camera_name")
            if camera_name is not None and camera_name != logical:
                return False
        owners.add((entry_id, logical))
        if device_id:
            devices.add(device_id)
    return len(owners) == 1 and len(devices) <= 1


def _identity_qualifier(entry_id: str) -> str:
    """Encode non-slug HA entry IDs without losing or exposing their identity."""
    if re.fullmatch(r"[a-z0-9_]+", entry_id):
        return entry_id
    return "entry_" + hashlib.sha256(entry_id.encode()).hexdigest()


def _logical_camera_token(logical: str) -> str:
    """Keep existing slugs and encode other legal upstream camera names."""
    if re.fullmatch(r"[a-z0-9_]{1,255}", logical):
        return logical
    return "camera_" + hashlib.sha256(logical.encode()).hexdigest()


def _identity_groups(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """Group registered targets by upstream entry and logical camera identity."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    slug_owners: dict[str, set[tuple[str, str]]] = {}
    for domain in ("camera", "switch"):
        for entity_id in hass.states.async_entity_ids(domain):
            entry = er.async_get(hass).async_get(entity_id)
            if not entry or entry.platform != "frigate":
                continue
            entry_id = getattr(entry, "config_entry_id", None)
            unique = getattr(entry, "unique_id", None)
            prefix = f"{entry_id}:{domain}:"
            if not entry_id or not isinstance(unique, str) or not unique.startswith(prefix):
                continue
            logical = unique[len(prefix):]
            suffix = None
            if domain == "switch":
                suffix = next((v for v in sorted(ALL_SUFFIXES, key=len, reverse=True) if logical.endswith(v)), None)
                if not suffix:
                    continue
                logical = logical[:-len(suffix)]
                if suffix == "_audio":
                    suffix = "_audio_detection"
            if not logical or not re.fullmatch(r"[a-zA-Z0-9_-]+", logical):
                continue
            key = (entry_id, logical)
            group = groups.setdefault(key, {"entry": entry_id, "logical": logical, "camera": None, "switches": {}, "devices": set(), "invalid": False})
            device = getattr(entry, "device_id", None)
            if device:
                group["devices"].add(device)
            state = hass.states.get(entity_id)
            if domain == "camera":
                camera_name = state.attributes.get("camera_name") if state else None
                if group["camera"] or (camera_name is not None and camera_name != logical):
                    group["invalid"] = True
                group["camera"] = entity_id
            else:
                if suffix in group["switches"]:
                    group["invalid"] = True
                group["switches"][suffix] = entity_id
            slug_owners.setdefault(camera_base(entity_id), set()).add(key)
    counts: dict[str, int] = {}
    for entry_id, logical in groups:
        counts[logical] = counts.get(logical, 0) + 1
    result = {}
    collisions = set()
    for key, group in groups.items():
        if group["invalid"] or len(group["devices"]) > 1 or not any(s in group["switches"] for s in DISCOVERY_SUFFIXES):
            continue
        if any(len(slug_owners.get(camera_base(e), set())) > 1 for e in [*group["switches"].values(), *([group["camera"]] if group["camera"] else [])]):
            continue
        token = _logical_camera_token(group["logical"])
        identity = token if counts[group["logical"]] == 1 else f'{_identity_qualifier(group["entry"])}:{token}'
        if len(identity) <= 255 and identity not in collisions:
            if identity in result:
                result.pop(identity)
                collisions.add(identity)
            else:
                result[identity] = group
    return result


def _resolve_camera_ref(hass: HomeAssistant, ref: str) -> str:
    groups = _identity_groups(hass)
    if ref in groups:
        return ref
    raw_matches = [key for key, group in groups.items() if group["logical"] == ref]
    if len(raw_matches) == 1:
        return raw_matches[0]
    if len(raw_matches) > 1:
        return camera_base(ref)
    matches = [key for key, group in groups.items() if ref in [group["camera"], *group["switches"].values()] or camera_base(ref) in {camera_base(e) for e in [*group["switches"].values(), *([group["camera"]] if group["camera"] else [])]}]
    return matches[0] if len(matches) == 1 else camera_base(ref)


def _record_matches_group(hass: HomeAssistant, record: dict[str, Any], group: dict[str, Any]) -> bool:
    identities = record.get("target_identities")
    if not identities:
        switches = [*(record.get("switches") or []), *(record.get("preexisting_off") or [])]
        camera = record.get("camera_entity_id")
        targets = set(group["switches"].values())
        return bool((switches or camera) and all(target in targets for target in switches) and (not camera or camera == group["camera"]))
    if not isinstance(identities, dict):
        return False
    entities = [*group["switches"].values(), *([group["camera"]] if group["camera"] else [])]
    current = list(_target_identities(hass, entities).values())
    return any(value in current for value in identities.values())


async def _existing_camera_record_key(hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str) -> str:
    """Keep an active legacy record when discovery gains an instance qualifier."""
    records = await storage.async_get_paused(None) or {}
    if base in records:
        return base
    group = _identity_groups(hass).get(base)
    if not group:
        return base
    entities = [*group["switches"].values(), *([group["camera"]] if group["camera"] else [])]
    current = list(_target_identities(hass, entities).values())
    aliases = {camera_base(entity) for entity in entities}
    matches = [key for key, record in records.items() if (any(value in current for value in (record.get("target_identities") or {}).values()) or (not record.get("target_identities") and key in aliases and _persisted_targets_are_valid(hass, key, record.get("switches") or [], record.get("camera_entity_id"), bool(record.get("camera_toggled")))))]
    return matches[0] if len(matches) == 1 else base


def camera_entity_id(
    hass: HomeAssistant, base: str, groups: dict[str, dict[str, Any]] | None = None
) -> str | None:
    """Return the matching camera entity id when Home Assistant has one.

    ``groups``: the identity groups, when the caller has them already.
    """
    group = (_identity_groups(hass) if groups is None else groups).get(base)
    if group:
        return group["camera"]
    entity_id = f"camera.{base}"
    return (
        entity_id
        if hass.states.get(entity_id) is not None
        and _is_frigate_entity(hass, entity_id)
        and _base_ownership_valid(hass, base)
        else None
    )


def suffixes_for_stream_type(stream_type: str | None) -> tuple[str, ...]:
    """Return Frigate switch suffixes for all/main/sub privacy modes."""
    if stream_type == "main":
        return ("_recordings", "_snapshots")
    if stream_type == "sub":
        return ("_detect", "_motion", "_audio", "_audio_detection")
    if stream_type in {"camera", "live_view"}:
        return ()
    if stream_type == "audio_detection":
        return ("_audio_detection", "_audio")
    if stream_type in FEATURE_SCOPES:
        return (f"_{stream_type}",)
    return ALL_SUFFIXES


def wants_restream_cut(stream_type: str | None, features: list[str] | None = None) -> bool:
    """The camera scopes (``all``, ``camera``) also cut the go2rtc restream."""
    if features:
        return "camera" in features
    return stream_type in {"all", "camera"}


RESTREAM_TARGET = restream_control.TARGET


def normalize_features(features: Any) -> list[str] | None:
    """Return a de-duplicated valid feature list, or None when invalid/empty."""
    if not isinstance(features, (list, tuple)) or not features:
        return None
    clean = list(dict.fromkeys(str(item) for item in features))
    return clean if all(item in FEATURES for item in clean) else None


def frigate_instance(hass: HomeAssistant, base: str) -> dict[str, Any]:
    """Return the Frigate entry, logical camera name and config for a camera id."""
    group = _identity_groups(hass).get(base)
    if group:
        return channel_control.instance_info(hass, group["entry"], group["logical"])
    entry_id = None
    cam = camera_entity_id(hass, base)
    for entity_id in [cam, *(f"switch.{base}{suffix}" for suffix in DISCOVERY_SUFFIXES)]:
        entry = er.async_get(hass).async_get(entity_id) if entity_id else None
        if entry and entry.platform == "frigate" and getattr(entry, "config_entry_id", None):
            entry_id = entry.config_entry_id
            break
    state = hass.states.get(cam) if cam else None
    logical = state.attributes.get("camera_name") if state is not None else None
    return channel_control.instance_info(hass, entry_id, logical)


def _channel_switch_entity(hass: HomeAssistant, base: str, channel: str) -> str | None:
    """Return the Frigate HA switch for a description channel when it belongs to base."""
    group = _identity_groups(hass).get(base)
    expected_uid = None
    slug = base
    if group:
        anchor = next((group["switches"].get(suffix) for suffix in DISCOVERY_SUFFIXES if group["switches"].get(suffix)), None)
        slug = camera_base(anchor) if anchor else None
        expected_uid = f'{group["entry"]}:switch:{group["logical"]}_{channel}'
    if not slug:
        return None
    entity_id = f"switch.{slug}_{channel}"
    entry = er.async_get(hass).async_get(entity_id)
    if not entry or entry.platform != "frigate":
        return None
    unique_id = getattr(entry, "unique_id", None)
    if expected_uid and isinstance(unique_id, str) and unique_id != expected_uid:
        return None
    return entity_id


def camera_channels(hass: HomeAssistant, base: str) -> dict[str, dict[str, Any]]:
    """Return per-channel capability for one discovered camera."""
    instance = frigate_instance(hass, base)
    bridge = channel_control.get_bridge(hass)
    return {
        channel: channel_control.channel_capability(
            hass, instance, channel,
            _channel_switch_entity(hass, base, channel) if channel in SWITCH_CHANNELS else None,
            bridge,
        )
        for channel in EXTRA_CHANNELS
    }


def public_camera_channels(hass: HomeAssistant, base: str) -> dict[str, dict[str, Any]]:
    return {name: channel_control.public_capability(spec) for name, spec in camera_channels(hass, base).items()}


async def _plan_channels(
    hass: HomeAssistant,
    base: str,
    names: list[str],
    existing: dict[str, Any] | None = None,
    off_before: set[str] | frozenset[str] = frozenset(),
    coming_back: list[str] | tuple[str, ...] = (),
) -> tuple[dict[str, str], dict[str, dict[str, Any]], dict[str, dict[str, Any]], str | None]:
    """Decide which extra channels to switch off; unknown values are never touched.

    ``off_before``: channels known to be off before the pause. One that is on
    now was turned on during it, so it goes off and stays off at the end.
    ``coming_back``: targets of the last pause whose "on" is still on its way.
    """
    outcomes: dict[str, str] = {}
    planned: dict[str, dict[str, Any]] = {}
    capabilities: dict[str, dict[str, Any]] = {}
    if not names:
        return outcomes, planned, capabilities, None
    instance = frigate_instance(hass, base)
    bridge = channel_control.get_bridge(hass)
    if bridge is not None and instance.get("prefix"):
        await bridge.async_ensure(instance["prefix"])
    await channel_control.async_read(
        (spec for name, spec in camera_channels(hass, base).items() if name in names and spec.get("state") is None),
        bridge)
    specs = camera_channels(hass, base)
    for name in names:
        if existing and name in existing:
            continue
        spec = specs[name]
        capabilities[name] = channel_control.public_capability(spec)
        if spec["status"] != "supported":
            outcomes[name] = spec["status"]
        elif spec.get("state") == "off" and f"channel:{name}" not in coming_back:
            outcomes[name] = "preexisting_off"
        elif spec.get("state") not in {"on", "off"}:
            outcomes[name] = "unknown"
        else:
            outcomes[name] = "pending"
            planned[name] = {
                "via": spec["via"], "entity_id": spec.get("entity_id"),
                "topic": spec.get("topic"), "set": "off",
                "previous": "off" if name in off_before else "on",
                "confirmed": False,
            }
    return outcomes, planned, capabilities, instance.get("prefix")


async def _apply_channels(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    base: str,
    channel_set: dict[str, dict[str, Any]],
    outcomes: dict[str, str],
    names: list[str],
    *,
    context: Any | None,
) -> None:
    """Switch planned channels off and persist each read-back outcome."""
    bridge = channel_control.get_bridge(hass)
    for name in names:
        item = channel_set[name]
        outcome = await channel_control.async_set_channel(hass, item, "off", bridge=bridge, context=context, storage=storage)
        item["confirmed"] = outcome == "confirmed"
        outcomes[name] = "paused" if outcome == "confirmed" else outcome
        await _transition(
            storage, base, "pausing",
            channel_set=deepcopy(channel_set), channel_outcomes=dict(outcomes),
            updated_at=datetime.now(timezone.utc).isoformat(),
        )


def _returning_channels(record: dict[str, Any]) -> list[str]:
    """Channels of a pause that are on again after it."""
    return [
        f"channel:{name}" for name, item in (record.get("channel_set") or {}).items()
        if isinstance(item, dict) and item.get("previous") not in {None, item.get("set")}
    ]


async def _async_restore_channel(
    hass: HomeAssistant, item: dict[str, Any], bridge: Any, context: Any | None = None
) -> str:
    """Set a channel back. One that already reads so needs no fresh answer: a
    late one is looked at shortly after the end."""
    previous = str(item.get("previous"))
    already = channel_control.current_value(hass, item, bridge) == previous
    outcome = await channel_control.async_set_channel(hass, item, previous, bridge=bridge, context=context)
    if already and outcome == "readback_failed":
        return "confirmed"
    return str(outcome)


async def _restore_channels(
    hass: HomeAssistant,
    channel_set: dict[str, Any],
    late: set[str],
    *,
    context: Any | None,
) -> dict[str, str]:
    """Restore only values this integration changed and nobody changed since.

    ``late``: channels told to go off that may still do so (``channel:<name>``).
    """
    bridge = channel_control.get_bridge(hass)
    await channel_control.async_read(channel_set.values(), bridge)
    outcomes: dict[str, str] = {}
    for name, item in channel_set.items():
        if not isinstance(item, dict):
            continue
        current = channel_control.current_value(hass, item, bridge)
        returns = f"channel:{name}" in late and item.get("previous") != item.get("set")
        if current == item.get("previous") and not returns:
            # Back at its pre-pause value: changed by someone else.
            outcomes[name] = "overridden" if item.get("confirmed") and current != item.get("set") else "not_changed"
        elif item.get("previous") is None:
            outcomes[name] = "unknown"
        else:
            # Also one that cannot be read now: this pause turned it off.
            outcome = await _async_restore_channel(hass, item, bridge, context)
            outcomes[name] = "restored" if outcome == "confirmed" else f"restore_{outcome}"
    return outcomes


CHANNEL_FAILURES = {"readback_failed", "service_failed", "unavailable"}


def discover_frigate_cameras(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Discover Frigate cameras from switch.<cam>_detect/_recordings entities."""
    bases: set[str] = set()
    for entity_id in hass.states.async_entity_ids("switch"):
        if not _is_frigate_entity(hass, entity_id):
            continue
        name = entity_id.split(".", 1)[1]
        for suffix in DISCOVERY_SUFFIXES:
            if name.endswith(suffix):
                bases.add(name[: -len(suffix)])
                break

    groups = _identity_groups(hass)
    managed_entities = {e for g in groups.values() for e in [*g["switches"].values(), *([g["camera"]] if g["camera"] else [])]}
    bases = {base for base in bases if not any(camera_base(e) == base for e in managed_entities)} | set(groups)
    cameras: list[dict[str, Any]] = []
    for base in sorted(bases):
        if base not in groups and not _base_ownership_valid(hass, base):
            continue
        cam_entity = camera_entity_id(hass, base, groups)
        state = hass.states.get(cam_entity) if cam_entity else None
        switches = _switches_for_base(hass, base, ALL_SUFFIXES, groups)
        registry_entry = er.async_get(hass).async_get(cam_entity) if cam_entity else None
        entry_id = getattr(registry_entry, "config_entry_id", None)
        camera_name = groups[base]["logical"] if base in groups else state.attributes.get("camera_name") if state is not None else None
        frigate_data = getattr(hass, "data", {}).get("frigate", {})
        entry_data = frigate_data.get(entry_id, {}) if isinstance(frigate_data, dict) and entry_id else {}
        config = entry_data.get("config") if isinstance(entry_data, dict) else None
        cameras.append(
            {
                "camera_id": base,
                "stream_coverage": stream_coverage(config, camera_name),
                "entity_id": cam_entity,
                "name": (
                    state.attributes.get("friendly_name")
                    if state is not None
                    else base.replace("_", " ").title()
                ),
                "camera_state": state.state if state is not None else None,
                "camera_can_toggle": bool(
                    state is not None and _is_frigate_entity(hass, cam_entity)
                ),
                "feature_scopes": [scope for scope in FEATURE_SCOPES if (cam_entity if scope == "camera" else any(item["suffix"] in suffixes_for_stream_type(scope) for item in switches))],
                "switches": switches,
                "available_switches": [item["entity_id"] for item in switches],
                "missing_switches": [
                    f"switch.{base}{suffix}"
                    for suffix in ALL_SUFFIXES
                    if hass.states.get(f"switch.{base}{suffix}") is None
                ],
            }
        )
    return cameras


def project_camera_records(hass: HomeAssistant, state: dict[str, Any]) -> dict[str, Any]:
    """Present records under current camera IDs; restream details only as counts."""
    projected = _project_camera_records(hass, state)
    for field in ("paused", "last_operations"):
        records = projected.get(field)
        if not isinstance(records, dict):
            continue
        clean = {}
        for key, record in records.items():
            if isinstance(record, dict) and "restream" in record:
                record = {**record, "restream": restream_control.public(record.get("restream"))}
            clean[key] = record
        projected[field] = clean
    return projected


def _project_camera_records(hass: HomeAssistant, state: dict[str, Any]) -> dict[str, Any]:
    """Present durable record keys under the uniquely matching current camera ID."""
    if not any(state.get(field) for field in ("paused", "last_operations")):
        return dict(state)
    groups = _identity_groups(hass)
    projected = dict(state)
    for field in ("paused", "last_operations"):
        records = state.get(field)
        if not isinstance(records, dict):
            continue
        destinations: dict[str, str] = {}
        for key, record in records.items():
            if not isinstance(record, dict):
                continue
            identities = record.get("target_identities") or {}
            if not isinstance(identities, dict):
                continue
            if not identities:
                matching = [camera_id for camera_id, group in groups.items() if _record_matches_group(hass, record, group)]
                if len(matching) == 1:
                    destinations[key] = matching[0]
                continue
            values = list(identities.values())
            matching = []
            for camera_id, group in groups.items():
                entities = [*group["switches"].values(), *([group["camera"]] if group["camera"] else [])]
                current = list(_target_identities(hass, entities).values())
                if any(value in current for value in values):
                    matching.append(camera_id)
            if len(matching) == 1:
                destinations[key] = matching[0]
        counts = {target: list(destinations.values()).count(target) for target in destinations.values()}
        result = {}
        for key, record in records.items():
            target = destinations.get(key, key)
            if key in groups and key not in destinations and isinstance(record, dict) and not _record_matches_group(hass, record, groups[key]):
                target = f"unmatched:{key}"
            if counts.get(target, 0) > 1 or (target != key and target in records):
                target = key
            result[target] = record
        projected[field] = result
    return projected


async def _publish_outcome(hass, storage, result):
    """Persist aggregate action results before notifying entities."""
    recorder = getattr(storage, "async_record_outcome", None)
    # While the integration closes, the next instance says how it ended.
    if recorder is not None and not getattr(storage, "closing", False):
        values = result.get("results") or []
        successes = sum(bool(item.get("extended") or item.get("paused") or item.get("resumed"))
                        and item.get("phase") not in {"partial", "error"} for item in values)
        incomplete = any(item.get("phase") == "partial" or item.get("channel_restore_failed") for item in values)
        outcome = "confirmed" if result.get("ok") and not incomplete else "partial" if successes or incomplete else "error"
        await recorder(outcome)
        hass.bus.async_fire(EVENT_STATE_CHANGED, {})
    return result


async def _all_at_once(requests: Iterable[Coroutine[Any, Any, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Change several cameras side by side.

    In turn, a camera without an answer would hold up the others, and an end
    could reach a camera after someone had already asked for privacy again.
    """
    results = await asyncio.gather(*requests, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


async def async_pause_cameras(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_refs: list[str] | None,
    *,
    duration_minutes: int | None = None,
    stream_type: str = "all",
    source: str = "manual",
    schedule_id: str | None = None,
    context: Any | None = None,
    operation_id: str | None = None,
    features: list[str] | None = None,
    complete: bool = False,
) -> dict[str, Any]:
    """Pause selected or all discovered Frigate cameras.

    ``complete``: a camera that is already paused with a narrower scope, or not
    completely, is taken to the full scope instead of being left as it is.
    """
    refs = camera_refs or [item["camera_id"] for item in discover_frigate_cameras(hass)]
    results = await _all_at_once(
        async_pause_camera(
            hass,
            storage,
            ref,
            duration_minutes=duration_minutes,
            stream_type=stream_type,
            source=source,
            schedule_id=schedule_id,
            context=context,
            operation_id=_scoped_operation_id(operation_id, ref),
            features=features,
            **({"complete": True} if complete else {}),
        )
        for ref in refs
    )
    ok = bool(results) and all(item["paused"] for item in results)
    return await _publish_outcome(hass, storage, {
        "results": results,
        "ok": ok,
        "phase": "paused" if ok else "partial" if results else "error",
    })


async def async_status(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_refs: list[str] | None,
) -> dict[str, Any]:
    """Read-only per-camera privacy status for the get_status service."""
    discovered = [item["camera_id"] for item in discover_frigate_cameras(hass)]
    bases = list(dict.fromkeys(_resolve_camera_ref(hass, ref) for ref in camera_refs)) if camera_refs else discovered
    cameras: dict[str, Any] = {}
    for base in bases:
        key = await _existing_camera_record_key(hass, storage, base)
        # Inactive records are read too, so a manual override is reported as
        # overridden like privacy_state, not as active.
        record = await storage.async_get_paused(key, include_inactive=True)
        state = privacy_state(record)
        channels = public_camera_channels(hass, base) if base in discovered else {}
        outcomes = (record or {}).get("channel_outcomes") or {}
        cameras[base] = {
            "known": base in discovered,
            "state": state,
            "enforced": privacy_enforced(record),
            "scope": record_scope(record) if state != "active" else None,
            "features": list((record or {}).get("features") or []) or None,
            "source": record_source(record) if state != "active" else None,
            "ends_at": (record or {}).get("ends_at") if state != "active" else None,
            "operation_id": (record or {}).get("operation_id") if state != "active" else None,
            "reason": (record or {}).get("reason") if state != "active" else None,
            "default_scope": default_scope(hass, base),
            "targets": dict((record or {}).get("target_outcomes") or {}) if state != "active" else {},
            "channels": {
                name: {**capability, "outcome": outcomes.get(name) if state != "active" else None}
                for name, capability in channels.items()
            },
        }
    return {"cameras": cameras}


async def async_extend_privacy(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_refs: list[str] | None,
    *,
    duration_minutes: int,
    context: Any | None = None,
    operation_id: str | None = None,
) -> dict[str, Any]:
    """Add time to finite manual privacy. Nothing is switched, unless privacy was ending: then it goes on."""
    if isinstance(duration_minutes, bool) or not isinstance(duration_minutes, int) or not 1 <= duration_minutes <= 1440:
        raise ValueError("duration_minutes must be an integer from 1 to 1440")
    if operation_id is not None and (not isinstance(operation_id, str) or not 1 <= len(operation_id) <= 128):
        raise ValueError("invalid operation_id")
    refs = camera_refs or [item["camera_id"] for item in discover_frigate_cameras(hass)]
    # Every camera takes its place at once, before anything is waited for.
    # Aliases in the same request must not add time twice.
    places = {camera: take_place(storage, camera, _more_time_helps)
              for camera in dict.fromkeys(_resolve_camera_ref(hass, ref) for ref in refs)}
    try:
        return await _async_extend_cameras(
            hass, storage, places, duration_minutes=duration_minutes, context=context, operation_id=operation_id)
    finally:
        for order in places.values():
            order.finish(counts=False)


async def _async_extend_cameras(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    places: dict[str, Order],
    *,
    duration_minutes: int,
    context: Any | None,
    operation_id: str | None,
) -> dict[str, Any]:
    bases: dict[str, str] = {}
    for resolved in places:
        key = await _existing_camera_record_key(hass, storage, resolved)
        group = _identity_groups(hass).get(resolved)
        existing = await storage.async_get_paused(key)
        if group and existing and not _record_matches_group(hass, existing, group):
            key = "identity-conflict:" + resolved
        bases.setdefault(key, resolved)
    results = []
    for base, camera in bases.items():
        result = await _async_extend_one(
            hass, storage, base, camera, places[camera], duration_minutes, context,
            _scoped_operation_id(operation_id, base))
        places[camera].finish(counts=bool(result.get("extended")) and not result.get("replayed"))
        results.append(result)
    ok = bool(results) and all(item.get("extended") and item.get("phase") == "paused" for item in results)
    return await _publish_outcome(hass, storage, {"results": results, "ok": ok,
            "phase": "paused" if ok else "partial" if any(item.get("extended") for item in results) else "error"})


async def _async_extend_one(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    base: str,
    camera: str,
    order: Order,
    duration_minutes: int,
    context: Any | None,
    operation_id: str | None,
) -> dict[str, Any]:
    # An end that this does not stop goes first; so does privacy that a restart left waiting.
    await _older_end_first(storage, base, order)
    await _older_request_first(hass, storage, base)
    ending = await storage.async_get_paused(base) or {}
    ending = ending if ending.get("phase") == "resuming" and _more_time_helps(ending) else None
    asked = datetime.now(timezone.utc)

    def longer(record: dict[str, Any]) -> dict[str, Any]:
        until = max(datetime.fromisoformat(record["ends_at"]), asked) + timedelta(minutes=duration_minutes)
        return {"ends_at": until.isoformat(), "stream_type": "all" if record.get("features")
                else record.get("stream_type") or "all", "features": record.get("features"),
                "complete": False, "user_id": getattr(context, "user_id", None)}

    try:
        async with _privacy_request(storage, base, _still_wanted(hass, camera, order, _more_time_helps), longer):
            record = await storage.async_get_paused(base) or {}
            if _overruled_by_newer(hass, camera, order):
                return {"camera_id": base, "extended": False, "phase": record.get("phase") or "active",
                        "reason": OVERRULED}
            if (record.get("phase") == "resuming" and _more_time_helps(record)
                    and not _find_operation(record, operation_id, "extend")):
                await _finish_cut_short(hass, storage, base, record, gives_way=True)
            result = await _async_extend_privacy_locked(
                hass, storage, base, duration_minutes, operation_id, context=context, asked=asked)
    except _AnsweredLater:
        return {"camera_id": base, "extended": False, "phase": "partial", "reason": "integration_reloaded"}
    if ending and result.get("reason") == "privacy_inactive":
        # It ended a moment too early to give way: privacy starts again.
        again = await async_pause_camera(
            hass, storage, base, duration_minutes=duration_minutes, context=context, order=order,
            stream_type="all" if ending.get("features") else ending.get("stream_type") or "all",
            features=ending.get("features"))
        result.update(extended=again.get("phase") in {"paused", "partial"}, phase=again.get("phase"),
                      paused=again.get("paused"), reason=again.get("reason"),
                      ends_at=(await storage.async_get_record(base) or {}).get("ends_at"))
    return result


def _more_time_helps(record: dict[str, Any]) -> bool:
    """Whether privacy has an end of its own that can be moved (a schedule's cannot)."""
    try:
        finite = datetime.fromisoformat(record.get("ends_at") or "").tzinfo is not None
    except (ValueError, TypeError):
        return False
    # Privacy that a manual change ended is over: more time does not bring it back.
    return finite and record.get("active", True) and record.get("source") != "schedule" and not record.get("active_schedule_ids")


async def _async_extend_privacy_locked(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    base: str,
    duration_minutes: int,
    operation_id: str | None,
    *,
    context: Any | None,
    asked: datetime,
) -> dict[str, Any]:
    record = await _latest_record(storage, base)
    generation = int((record or {}).get("generation") or 0)
    fingerprint = _request_fingerprint({"camera_id": base, "duration_minutes": duration_minutes})
    result = {"camera_id": base, "extended": False, "phase": "error", "operation_id": operation_id}
    prior = _find_operation(record, operation_id, "extend")
    if prior:
        if prior.get("request_fingerprint") != fingerprint:
            return {**result, "reason": "operation_payload_mismatch"}
        if int(prior.get("generation") or 0) != generation:
            return {**result, "reason": "stale_operation"}
        return _replayed_result(prior)
    discovered_keys = [await _existing_camera_record_key(hass, storage, camera_id) for camera_id in _discovered_camera_ids(hass)]
    if base not in discovered_keys:
        return {**result, "reason": "camera_not_discovered"}
    operation_id = operation_id or _new_operation_id("extend", base)
    result["operation_id"] = operation_id
    history = _operation_history(record)
    # Consume admitted requests even when their current state cannot be extended.
    # A delayed retry must not start applying after a later privacy window begins.
    if not await _reserve_camera_operation(storage, base, "extend", operation_id, history):
        return {**result, "reason": "operation_history_expired"}
    if not record or not record.get("active", True):
        return {**result, "reason": "privacy_inactive"}
    # Its end has just given way to this request.
    ending = bool(record.get("resume_blocked")) and record.get("resume_blocked_reason") == OVERRULED
    if record.get("phase") not in {"paused", "partial"} or record.get("resume_blocked") and not ending:
        return {**result, "reason": "privacy_not_extendable"}
    # Schedule windows are owned by the schedule reconciler, not this timer.
    if record.get("source") == "schedule" or record.get("active_schedule_ids"):
        return {**result, "reason": "schedule_owned"}
    try:
        deadline = datetime.fromisoformat(record.get("ends_at") or "")
        if deadline.tzinfo is None:
            raise ValueError("naive deadline")
        if ending:
            deadline = max(deadline, datetime.now(timezone.utc))
        elif deadline <= datetime.now(timezone.utc):
            return {**result, "reason": "deadline_elapsed"}
        ends_at = (deadline + timedelta(minutes=duration_minutes)).isoformat()
    except (ValueError, TypeError, OverflowError):
        return {**result, "reason": "finite_deadline_required"}
    generation += 1
    result.update(extended=True, paused=record.get("phase") == "paused",
                  phase=record["phase"], ends_at=ends_at, reason=None)
    if ending:
        return await _async_extend_scope_locked(
            hass, storage, base, record, context=context, asked=asked, request={
                "action": "extend", "operation_id": operation_id, "operation_history": history,
                "request_fingerprint": fingerprint, "generation": generation, "duration_minutes": duration_minutes,
                "ends_at": ends_at, "end_failed": True, "widen": False,
                "result": {"extended": True, "ends_at": ends_at},
            })
    history = _upsert_operation(history, operation_id=operation_id, action="extend",
                                generation=generation, result=result, request_fingerprint=fingerprint)
    # One durable record update preserves all original target/snapshot/scope fields.
    await _transition(storage, base, record["phase"], ends_at=ends_at,
                      generation=generation, operation_history=history,
                      updated_at=datetime.now(timezone.utc).isoformat())
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": base})
    return result


async def async_pause_camera(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_ref: str,
    *,
    duration_minutes: int | None = None,
    stream_type: str = "all",
    source: str = "manual",
    schedule_id: str | None = None,
    context: Any | None = None,
    operation_id: str | None = None,
    features: list[str] | None = None,
    complete: bool = False,
    order: Order | None = None,
) -> dict[str, Any]:
    """Pause one allowlisted camera and persist truthful transition evidence.

    ``order``: the place of a person's command, when it was taken already.
    """
    base = _resolve_camera_ref(hass, camera_ref)
    if order is None and source != "schedule":
        order = take_place(storage, base, lambda record: covers(
            CUSTOM_SCOPE if features else stream_type, normalize_features(features) if features else None, record),
            full=not features and full_scope({"stream_type": stream_type}))
    counts = False
    try:
        result = await _async_pause_one(
            hass, storage, base, order, duration_minutes=duration_minutes, stream_type=stream_type, source=source,
            schedule_id=schedule_id, context=context, operation_id=operation_id, features=features, complete=complete)
        counts = not result.get("replayed") and result.get("reason") != OVERRULED and (
            bool(result.get("paused")) or result.get("phase") == "partial")
        return result
    finally:
        if order is not None:
            order.finish(counts)


async def _async_pause_one(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    base: str,
    order: Order | None,
    *,
    duration_minutes: int | None,
    stream_type: str,
    source: str,
    schedule_id: str | None,
    context: Any | None,
    operation_id: str | None,
    features: list[str] | None,
    complete: bool,
) -> dict[str, Any]:
    camera = base
    if stream_type not in STREAM_TYPES:
        return {"camera_id": base, "paused": False, "phase": "error", "reason": "invalid_stream_type"}
    if features is not None:
        features = normalize_features(features)
        if features is None:
            return {"camera_id": base, "paused": False, "phase": "error", "reason": "invalid_features"}
        stream_type = CUSTOM_SCOPE
    if base not in _discovered_camera_ids(hass):
        return {
            "camera_id": base,
            "paused": False,
            "phase": "error",
            "reason": "camera_not_discovered",
            "switches": [],
            "skipped": [],
            "failed": [],
            "camera_toggled": False,
            "camera_failed": False,
        }

    group = _identity_groups(hass).get(base)
    existing_at_key = await storage.async_get_paused(base)
    if group and existing_at_key and not _record_matches_group(hass, existing_at_key, group):
        return {"camera_id": base, "paused": False, "phase": "error", "reason": "identity_conflict"}
    base = await _existing_camera_record_key(hass, storage, base)
    asked = datetime.now(timezone.utc)
    wish = {
        "ends_at": (asked + timedelta(minutes=duration_minutes)).isoformat() if duration_minutes is not None else None,
        "stream_type": stream_type, "features": features, "complete": complete,
        "user_id": getattr(context, "user_id", None), "schedule": source == "schedule",
    }
    if order is not None:
        await _older_end_first(storage, base, order)
    left = await storage.async_get_record(base) or {}
    older = person_asked_again(left)
    if older and not covers(stream_type, features, older):
        await _older_request_first(hass, storage, base)
    elif source != "schedule" and (restore_cut_short(left) or left.get("active", True) and left.get("phase") == "resuming"
                                   ) and not covers(stream_type, features, left):
        await _wait_for_entities_after_start(hass, storage, base)
    scope = () if full_scope(wish) else _scope_suffixes(stream_type, features)
    try:
        async with _privacy_request(
            storage, base, _still_wanted(
                hass, camera, order, lambda record: source == "schedule" or covers(stream_type, features, record), *scope),
            lambda _record: wish, by_person=source != "schedule",
        ):
            if order is not None and (
                    _overruled_by_newer(hass, camera, order, *scope) or not order.full and full_waits(storage, camera)):
                return await _overruled_result(storage, base)
            return await _async_pause_camera_locked(
                hass,
                storage,
                base,
                duration_minutes=duration_minutes,
                stream_type=stream_type,
                source=source,
                schedule_id=schedule_id,
                context=context,
                operation_id=operation_id,
                features=features,
                complete=complete,
                asked=asked,
                wish=wish,
            )
    except _AnsweredLater:
        return {"camera_id": base, "paused": False, "phase": "partial", "reason": "integration_reloaded"}


async def _overruled_result(storage: FrigatePrivacyStorage, base: str) -> dict[str, Any]:
    record = await storage.async_get_paused(base) or {}
    return {"camera_id": base, "paused": False, "phase": record.get("phase") or "active", "reason": OVERRULED}


async def _async_pause_camera_locked(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    base: str,
    *,
    duration_minutes: int | None,
    stream_type: str,
    source: str,
    schedule_id: str | None,
    context: Any | None,
    operation_id: str | None,
    asked: datetime,
    features: list[str] | None = None,
    complete: bool = False,
    wish: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a pause while the camera transition lock is held."""
    record = await _latest_record(storage, base)
    if (source != "schedule" or restore_cut_short(record)) and not _find_operation(record, operation_id, "pause"):
        record = await _finish_cut_short(
            hass, storage, base, record, gives_way=covers(stream_type, features, record or {}))
        if source != "schedule" and not covers(stream_type, features, record or {}):
            record = await _manual_change_first(hass, storage, base, record, wish)
            if full_waits(storage, base):  # it came meanwhile, and what is still off waits for it
                return await _overruled_result(storage, base)
    current_generation = int((record or {}).get("generation") or 0)
    fingerprint_payload = {
        "camera_id": base,
        "duration_minutes": duration_minutes,
        "stream_type": stream_type,
        "source": source,
        "schedule_id": schedule_id,
    }
    if features:
        fingerprint_payload["features"] = list(features)
    request_fingerprint = _request_fingerprint(fingerprint_payload)
    prior_operation = _find_operation(record, operation_id, "pause")
    if prior_operation:
        if prior_operation.get("request_fingerprint") not in {
            None,
            request_fingerprint,
        }:
            mismatch = _stale_operation_result(
                base,
                action="pause",
                operation_id=str(operation_id),
                current_generation=current_generation,
            )
            mismatch["reason"] = "operation_payload_mismatch"
            mismatch["stale"] = False
            return mismatch
        if int(prior_operation.get("generation") or 0) == current_generation:
            return _replayed_result(prior_operation)
        return _stale_operation_result(
            base,
            action="pause",
            operation_id=str(operation_id),
            current_generation=current_generation,
        )

    operation_id = operation_id or _new_operation_id("pause", base)
    operation_history = _operation_history(record)
    if not await _reserve_camera_operation(
        storage,
        base,
        "pause",
        operation_id,
        operation_history,
    ):
        return _expired_operation_result(
            base,
            action="pause",
            operation_id=operation_id,
            current_generation=current_generation,
        )

    existing = await storage.async_get_paused(base)
    if existing:
        existing = await async_supervise_again(hass, storage, base, existing, asked=True)
        if source != "schedule" and isinstance(existing.get("ran_unnoticed"), bool):
            # Whoever turns it on now hears about this request, not about the time before.
            existing = await storage.async_update_record(base, ran_unnoticed=None) or existing
        if (
            source == "schedule"
            and schedule_id
            and (existing.get("phase") or "paused") in {"paused", "partial"}
        ):
            return await _async_extend_scope_locked(
                hass,
                storage,
                base,
                existing,
                schedule_id=schedule_id,
                context=context,
                asked=asked,
            )
        existing_phase = existing.get("phase") or "paused"
        complete = complete and stream_type == "all" and not features
        narrower = complete and not full_scope(existing)
        # "Not complete" is judged by the same rule the household member sees,
        # so "Try again" always does something. After an end that failed, any
        # request for privacy is a new one and sends its commands at once.
        end_failed = bool(existing.get("resume_blocked")) and source != "schedule"
        # The same when a part was turned on since then: this is newer.
        overrules = bool(existing.get("verifying_targets")) or any(
            commands(hass).told_on(target, asked_at(existing)) for target in _entities_of(existing))
        wider = end_failed and not covers(stream_type, features, existing)
        if wider and not overrules:
            # Not a way to end the rest: all of it stays private until its end works.
            return {
                "camera_id": base,
                "camera_entity_id": existing.get("camera_entity_id"),
                "paused": False,
                "phase": existing_phase,
                "reason": "wider_privacy_not_ended",
                "operation_id": operation_id,
            }
        if can_complete(existing) and (
                end_failed or overrules or complete and not _household_on(hass, base, existing)):
            return await _async_extend_scope_locked(
                hass,
                storage,
                base,
                existing,
                request={
                    "operation_id": operation_id,
                    "operation_history": operation_history,
                    "request_fingerprint": request_fingerprint,
                    "generation": current_generation + 1,
                    "duration_minutes": duration_minutes,
                    "end_failed": end_failed and not wider,
                    "widen": (complete or end_failed) and stream_type == "all" and not features,
                },
                context=context,
                asked=asked,
            )
        return {
            "camera_id": base,
            "camera_entity_id": existing.get("camera_entity_id"),
            "paused": existing_phase == "paused" and not narrower,
            "phase": existing_phase,
            "reason": (
                "scope_not_full"
                if narrower
                else "idempotent_replay"
                if operation_id and existing.get("operation_id") == operation_id
                else "already_paused"
            ),
            "operation_id": existing.get("operation_id"),
            "switches": list(existing.get("switches") or []),
            "skipped": list(existing.get("skipped") or []),
            "unavailable": list(existing.get("unavailable") or []),
            "failed": list(existing.get("failed") or []),
            "camera_toggled": bool(existing.get("camera_toggled")),
            "camera_failed": bool(existing.get("camera_failed")),
        }
    cam_entity = camera_entity_id(hass, base)
    if features:
        switch_features = [item for item in features if item in FEATURE_SCOPES and item != "camera"]
        suffixes = tuple(dict.fromkeys(
            suffix for item in switch_features for suffix in suffixes_for_stream_type(item)
        ))
        want_camera = "camera" in features
        explicit = True
    else:
        switch_features = []
        suffixes = suffixes_for_stream_type(stream_type)
        want_camera = stream_type in {"all", "camera"}
        explicit = stream_type in FEATURE_SCOPES
    switches = _switches_for_base(hass, base, suffixes)
    missing = [
        f"switch.{base}{suffix}"
        for suffix in suffixes
        if hass.states.get(f"switch.{base}{suffix}") is None
    ]
    if stream_type == "audio_detection" and switches:
        missing = []
        if len(switches) > 1:
            switches = []
            missing = [f"switch.{base}_audio_detection"]
    if stream_type == "camera" and not cam_entity:
        missing = [f"camera.{base}"]
    if stream_type != "camera" and _identity_groups(hass).get(base):
        available_suffixes = {item["suffix"] for item in switches}
        missing = [f"switch.{base}{suffix}" for suffix in suffixes if ("_audio_detection" if suffix == "_audio" else suffix) not in available_suffixes]
    if features:
        available_suffixes = {item["suffix"] for item in switches}
        missing = [
            f"switch.{base}_{item}" for item in switch_features
            if not any(suffix in available_suffixes or ("_audio_detection" if suffix == "_audio" else suffix) in available_suffixes
                       for suffix in suffixes_for_stream_type(item))
        ]
        if want_camera and not cam_entity:
            missing.append(f"camera.{base}")
    skipped: list[str] = list(missing)
    failed: list[str] = []
    toggled: list[str] = []
    planned_switches: list[str] = []
    preexisting_off: list[str] = []
    unavailable: list[str] = []
    camera_toggled = False
    camera_failed = False
    # The last pause ended moments ago and its "on" may still be on its way: on.
    on_its_way = commands(hass).on_its_way(
        hass, [*(item["entity_id"] for item in switches), *([cam_entity] if want_camera and cam_entity else [])])
    coming_back = list(dict.fromkeys([*_coming_back(record), *on_its_way]))

    for item in switches:
        entity_id = item["entity_id"]
        state = hass.states.get(entity_id)
        if state is None or state.state in UNAVAILABLE_STATES:
            unavailable.append(entity_id)
        elif state.state == "off" and entity_id not in coming_back:
            preexisting_off.append(entity_id)
        else:
            planned_switches.append(entity_id)

    camera_planned = bool(
        want_camera
        and cam_entity
        and _is_frigate_entity(hass, cam_entity)
        and _camera_is_enabled(hass, cam_entity)
    ) or bool(want_camera and cam_entity in coming_back and not _state_unavailable(hass, cam_entity))
    if want_camera and cam_entity:
        camera_state = hass.states.get(cam_entity)
        if camera_state is None or camera_state.state in UNAVAILABLE_STATES:
            unavailable.append(cam_entity)
    # Cannot be told to go off now, but known to have been on.
    unreachable_on = [entity_id for entity_id in unavailable if entity_id in coming_back]

    target_outcomes: dict[str, str] = {
        **{entity_id: "missing" for entity_id in missing},
        **{entity_id: "unavailable" for entity_id in unavailable},
        **{entity_id: "preexisting_off" for entity_id in preexisting_off},
        **{entity_id: "pending" for entity_id in planned_switches},
    }
    if camera_planned and cam_entity:
        target_outcomes[cam_entity] = "pending"
    elif explicit and want_camera and cam_entity and cam_entity not in unavailable:
        target_outcomes[cam_entity] = "preexisting_off"

    channel_names = list(EXTRA_CHANNELS) if stream_type == "all" else [
        item for item in (features or []) if item in EXTRA_CHANNELS
    ]
    channel_outcomes, channel_set, channel_capabilities, frigate_prefix = await _plan_channels(
        hass, base, channel_names, coming_back=coming_back
    )
    initiator = "schedule" if source == "schedule" else context_source(context)

    maybe_on = _maybe_on(hass, record, coming_back, on_its_way, _coming_back(record))
    carried = _carry_over(record, coming_back, {
        *planned_switches, *unreachable_on, *([cam_entity] if camera_planned else []),
        *(f"channel:{name}" for name in channel_set),
        *([RESTREAM_TARGET] if wants_restream_cut(stream_type, features) else []),
    }, on_its_way)
    # A stream that an earlier pause removed and nobody has brought back yet stays
    # ours from the first moment; the pause itself comes to the stream last.
    cutting = wants_restream_cut(stream_type, features)
    last_cut = _last_cut(record, cutting=cutting)
    if restream_control.owns_streams(last_cut):
        if cutting:
            carried["restream"] = {**last_cut, "status": "pending"}
        else:
            check = carried["check_after_end"] or {"at": datetime.now(timezone.utc).isoformat(), "channels": {}}
            carried["check_after_end"] = {
                **check, "targets": list(dict.fromkeys([*(check.get("targets") or []), RESTREAM_TARGET])),
                "restream": {**last_cut, "status": "restore_failed"}}
    target_identities = _target_identities(hass, [*planned_switches, *preexisting_off, *unreachable_on, *([cam_entity] if cam_entity else [])])
    now = datetime.now(timezone.utc)
    ends_at = (
        now + timedelta(minutes=duration_minutes)
        if duration_minutes is not None
        else None
    )
    generation = current_generation + 1
    operation_history = _upsert_operation(
        operation_history,
        operation_id=operation_id,
        action="pause",
        generation=generation,
        result={
            "camera_id": base,
            "camera_entity_id": cam_entity,
            "paused": False,
            "phase": "pausing",
            "reason": None,
            "operation_id": operation_id,
            "switches": [],
            "skipped": skipped,
            "unavailable": unavailable,
            "failed": [],
            "camera_toggled": False,
            "camera_failed": False,
        },
        request_fingerprint=request_fingerprint,
    )
    await storage.async_set_paused(
        base,
        {
            "camera_entity_id": cam_entity,
            "name": _camera_name(hass, cam_entity, base),
            "phase": "pausing",
            "desired_state": "paused",
            "operation_id": operation_id,
            "generation": generation,
            "period_generation": generation,
            "operation_history": operation_history,
            "request_user_id": getattr(context, "user_id", None),
            "stream_type": stream_type,
            "features": list(features) if features else None,
            "source": source,
            "initiator": initiator,
            "schedule_id": schedule_id,
            "frigate_prefix": frigate_prefix,
            "channel_capabilities": channel_capabilities,
            "channel_outcomes": dict(channel_outcomes),
            "channel_set": deepcopy(channel_set),
            "target_identities": target_identities,
            **carried,
            "maybe_on": maybe_on,
            "planned_switches": [*planned_switches, *(item for item in unreachable_on if item != cam_entity)],
            "switches": [],
            "preexisting_off": preexisting_off,
            # The pause owns its whole scope (owner decision 21.12, 6.11.0 D7):
            # targets that were already off stay off until it ends, targets
            # whose state was unknown (unavailable) are taken over once seen.
            "unknown_prepause": [entity_id for entity_id in unavailable
                                 if entity_id != cam_entity and entity_id not in unreachable_on],
            "camera_preexisting_off": bool(want_camera and cam_entity and not camera_planned
                                           and cam_entity not in unavailable),
            "camera_unknown_prepause": bool(want_camera and cam_entity and cam_entity in unavailable
                                            and cam_entity not in unreachable_on),
            "skipped": skipped,
            "unavailable": unavailable,
            "failed": [],
            "camera_planned": camera_planned or cam_entity in unreachable_on,
            "camera_toggled": False,
            "camera_failed": False,
            "target_outcomes": target_outcomes,
            "started_at": now.isoformat(),
            "asked_at": asked.isoformat(),
            "period_started_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "ends_at": ends_at.isoformat() if ends_at else None,
            "resume_blocked": False,
        },
    )

    if (record or {}).get("still_off"):
        await async_dismiss(hass, "still-off", base)
    if record:  # it says that privacy is off
        await async_dismiss(hass, "unknown-left-off", base)

    # Notify open panels as soon as the durable pause intent exists.
    preview_blocked = stream_type in {"all", "camera", "live_view"} or bool(features and ({"camera", "live_view"} & set(features)))
    hint = {"camera_id": base}
    if preview_blocked and cam_entity:
        hint.update(preview_blocked=True, preview_entity_id=cam_entity)
    hass.bus.async_fire(EVENT_STATE_CHANGED, hint)

    for entity_id in planned_switches:
        try:
            await async_turn_off(hass, storage, entity_id, context)
        except Exception as err:  # noqa: BLE001 - surface in result
            _LOGGER.log(severity(err), "Failed to pause a managed target (%s)", type(err).__name__)
            failed.append(entity_id)
            target_outcomes[entity_id] = "service_failed"
        else:
            if await _confirm_state(hass, entity_id, "off"):
                toggled.append(entity_id)
                target_outcomes[entity_id] = "paused"
            else:
                failed.append(entity_id)
                target_outcomes[entity_id] = "readback_failed"
        await _transition(
            storage,
            base,
            "pausing",
            switches=list(toggled),
            failed=list(failed),
            target_outcomes=dict(target_outcomes),
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    # Channels first, camera last: Frigate drops per-camera commands for a
    # camera that is already disabled.
    await _apply_channels(hass, storage, base, channel_set, channel_outcomes, list(channel_set), context=context)

    if camera_planned and cam_entity:
        try:
            await async_turn_off(hass, storage, cam_entity, context)
            camera_toggled = await _confirm_camera_disabled(hass, cam_entity)
            camera_failed = not camera_toggled
            if camera_toggled:
                target_outcomes[cam_entity] = "paused"
            else:
                target_outcomes[cam_entity] = "readback_failed"
        except Exception as err:  # noqa: BLE001
            _LOGGER.log(severity(err), "Failed to stop a managed camera (%s)", type(err).__name__)
            camera_failed = True
            target_outcomes[cam_entity] = "service_failed"
        await _transition(
            storage,
            base,
            "pausing",
            switches=list(toggled),
            failed=list(failed),
            camera_toggled=camera_toggled,
            camera_failed=camera_failed,
            target_outcomes=dict(target_outcomes),
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    # Restream last: Frigate has released its own restream input by now.
    restream_record = None
    if wants_restream_cut(stream_type, features):
        instance = frigate_instance(hass, base)
        intent = restream_control.pending(instance, last_cut)
        if intent.get("status") == "pending":
            await _transition(storage, base, "pausing", restream=intent,
                              updated_at=datetime.now(timezone.utc).isoformat())
        restream_record = await restream_control.async_detach(hass, storage, instance, last_cut)
        await _transition(storage, base, "pausing", restream=restream_record,
                          updated_at=datetime.now(timezone.utc).isoformat())
    restream_failed = bool(restream_record and restream_record.get("status") in {"failed", "unavailable"})
    unseen = config_missing({
        "stream_type": stream_type, "features": features, "restream": restream_record,
        "channel_capabilities": channel_capabilities, "channel_outcomes": channel_outcomes})

    channel_failed = any(value in CHANNEL_FAILURES for value in channel_outcomes.values())
    channel_unconfirmed = explicit and any(value in {"unsupported", "unknown"} for value in channel_outcomes.values())
    phase = "partial" if failed or unavailable or camera_failed or (explicit and missing) or channel_failed or channel_unconfirmed or restream_failed or unseen else "paused"
    paused = phase == "paused"
    observed_at = datetime.now(timezone.utc).isoformat()
    observed_targets = list(
        dict.fromkeys(
            [
                *planned_switches,
                *preexisting_off,
                *unavailable,
                *([cam_entity] if cam_entity else []),
            ]
        )
    )
    result = {
        "camera_id": base,
        "camera_entity_id": cam_entity,
        "paused": paused,
        "phase": phase,
        "reason": "pause_incomplete" if phase == "partial" else None,
        "operation_id": operation_id,
        "switches": toggled,
        "skipped": skipped,
        "unavailable": unavailable,
        "failed": failed,
        "camera_toggled": camera_toggled,
        "camera_failed": camera_failed,
        "target_outcomes": dict(target_outcomes),
        "channel_outcomes": dict(channel_outcomes),
    }
    if restream_record is not None:
        result["restream"] = restream_control.public(restream_record)
    operation_history = _upsert_operation(
        operation_history,
        operation_id=operation_id,
        action="pause",
        generation=generation,
        result=result,
        request_fingerprint=request_fingerprint,
    )
    await _transition(
        storage,
        base,
        phase,
        **await _with_known_on(storage, base, {
            "switches": toggled,
            "failed": failed,
            "camera_toggled": camera_toggled,
            "camera_failed": camera_failed,
            "target_outcomes": target_outcomes,
        }),
        unavailable=unavailable,
        reason="pause_incomplete" if phase == "partial" else None,
        observed_at=observed_at,
        updated_at=observed_at,
        last_verified_state=phase,
        last_verified_actual_state=_actual_state_snapshot(hass, observed_targets),
        operation_history=operation_history,
        channel_outcomes=dict(channel_outcomes),
        channel_set=deepcopy(channel_set),
    )
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": base})
    confirmed_any = bool(toggled or camera_toggled or "paused" in channel_outcomes.values()
                         or (restream_record or {}).get("status") in {"detached", "partial"})
    planned_any = bool(planned_switches or camera_planned or channel_set or (restream_record or {}).get("roots"))
    kind = "paused" if paused else "failed" if planned_any and not confirmed_any else "partial"
    fire_public_event(
        hass, kind, base, await _latest_record(storage, base),
        phase=phase, operation_id=operation_id,
        reason=None if paused else "pause_incomplete",
    )
    return result


def _entities_of(record: dict[str, Any]) -> list[str]:
    """The switches and the camera of a pause, with the switches of its channels."""
    switches, camera = enforced_targets(record)
    channels = [item["entity_id"] for item in (record.get("channel_set") or {}).values()
                if isinstance(item, dict) and item.get("entity_id")]
    return [*switches, *([camera] if camera else []), *channels]


def _household_on(hass: HomeAssistant, base: str, record: dict[str, Any]) -> bool:
    from .household import household_status  # noqa: PLC0415 - avoid import cycle

    return household_status(hass, base, record) == "on"


async def _with_known_on(storage: FrigatePrivacyStorage, base: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Final record updates of a pause, including what was on but did not obey."""
    record = await storage.async_get_paused(base) or {}
    return {**updates, **take_over_known_on({**record, **updates})}


def _later_end(existing: dict[str, Any], duration_minutes: int | None) -> str | None:
    """The later of two ends; a widened pause never ends before the old one."""
    if duration_minutes is None or not existing.get("ends_at"):
        return None
    requested = datetime.now(timezone.utc) + timedelta(minutes=duration_minutes)
    try:
        current = datetime.fromisoformat(existing["ends_at"])
        return max(current, requested).isoformat()
    except (ValueError, TypeError):
        return None


def _end_after_failed_end(existing: dict[str, Any], duration_minutes: int | None) -> str | None:
    now = datetime.now(timezone.utc)
    if duration_minutes is not None:
        return (now + timedelta(minutes=duration_minutes)).isoformat()
    try:
        return existing["ends_at"] if datetime.fromisoformat(existing["ends_at"]) > now else None
    except (KeyError, ValueError, TypeError):
        return None


async def _async_extend_scope_locked(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    base: str,
    existing: dict[str, Any],
    *,
    schedule_id: str | None = None,
    request: dict[str, Any] | None = None,
    context: Any | None,
    asked: datetime,
) -> dict[str, Any]:
    """Take an existing pause to the full scope without a privacy gap.

    Nothing is turned on: what is already paused stays paused and only the rest
    is added. Used by a schedule (``schedule_id``) and by a request for full
    privacy on a camera that is paused only in part (``request``). A request for
    a part (not ``widen``) after an end that failed keeps the scope there is.
    """
    # ``extension`` below marks the record as covering everything. A schedule
    # keeps the scope that was asked for first, for the administrator's card.
    # Every target is read back below, so an earlier check of an echo is over.
    existing = {**existing, **take_over_known_on(existing)}
    scope: dict[str, Any] = {"verifying_targets": None, "verify_from": None, "reason_before_verify": None,
                             "asked_at": asked.isoformat()}
    if not existing.get("interruption"):
        scope.update(interrupted_from=None, reason_before_interruption=None)
    if schedule_id:
        coverage = sorted({*(existing.get("active_schedule_ids") or []), schedule_id})
        scope.update(schedule_id=coverage[0], active_schedule_ids=coverage)
    source = existing.get("source") or "manual"
    if schedule_id and existing.get("resume_blocked_reason") == OVERRULED and existing.get("resume_blocked"):
        # Its end was under way when this window began: only the schedule holds it now.
        source = "schedule"
        scope.update(resume_blocked=False, resume_blocked_reason=None, resume_failed=[], desired_state="paused",
                     ends_at=None, request_user_id=None, initiator="schedule")
    widen = not request or request["widen"] or full_scope(existing)
    suffixes, want_camera = (ALL_SUFFIXES, True) if widen else _scope_suffixes(
        existing.get("stream_type"), existing.get("features"))
    end_failed = bool(request and request["end_failed"])
    if request:
        scope.update(generation=request["generation"])
        if widen:
            scope.update(stream_type="all", features=None)
        if existing.get("source") != "schedule":
            scope.update(
                request_user_id=getattr(context, "user_id", None),
                initiator=context_source(context),
            )
            # Only widening the pause may move its end. Finishing one that
            # already covers everything keeps the end it has, whatever time the
            # repeated request names, exactly like repeating a complete pause.
            if widen and not full_scope(existing):
                scope["ends_at"] = _later_end(existing, request["duration_minutes"])
    if end_failed:
        # Someone wants privacy after all: from now on it can end by itself
        # again, at the time asked for now or at the old one, if still ahead.
        scope.update(resume_blocked=False, resume_blocked_reason=None, resume_failed=[], resume_unavailable=[],
                     desired_state="paused", ends_at=request.get("ends_at") or _end_after_failed_end(
                         existing, request["duration_minutes"]))
        if not schedule_holds(existing):
            # The schedule that began it is over.
            source = "manual"
            scope.update(schedule_id=None, active_schedule_ids=[], initiator=context_source(context),
                         request_user_id=getattr(context, "user_id", None))
    existing_switches = list(existing.get("switches") or [])
    preexisting_off = list(existing.get("preexisting_off") or [])
    unknown_prepause = list(existing.get("unknown_prepause") or [])
    unavailable = list(existing.get("unavailable") or [])
    # Moments ago another pause ended; its "on" for what this one adds may still be on its way.
    sent, names = commands(hass), {
        item["entity_id"]: f"channel:{name}" for name, item in (existing.get("channel_set") or {}).items()
        if isinstance(item, dict) and item.get("entity_id")}
    reachable = [*(item["entity_id"] for item in _switches_for_base(hass, base, suffixes)), *_entities_of(existing)]
    if want_camera and (camera := existing.get("camera_entity_id") or camera_entity_id(hass, base)):
        reachable.append(camera)
    on_its_way = [names.get(target, target) for target in dict.fromkeys(sent.on_its_way(hass, reachable))]
    coming_back = list(dict.fromkeys([*_coming_back(existing), *on_its_way]))
    # These get an "off" also when they read as off: an "on" is still ahead of it.
    again = {*on_its_way, *(  # Also when the first request that did so was cut short itself.
        returning_targets(existing) if existing.get("resume_blocked") or existing.get("phase") != "paused" else [])}
    scope.update(_carry_over(existing, coming_back, set(coming_back), on_its_way, same_pause=True))
    scope["maybe_on"] = _maybe_on(hass, existing, coming_back, on_its_way, [
        *_coming_back(existing), *_entities_of(existing)])
    unreachable_on: list[str] = []
    not_seen_off, confirmed_off = never_off(existing), []
    failed: list[str] = []
    outcomes = dict(existing.get("target_outcomes") or {})
    # Judge every target that can be seen now afresh. One of unknown earlier
    # state counts as what it is now; one from an older record's migration
    # keeps its unknown earlier state, but goes off with the rest.
    migrated = set(existing.get("migrated_unknown") or [])
    hidden = {entity_id for entity_id in [*unavailable, *unknown_prepause] if _state_unavailable(hass, entity_id)}
    unavailable = [entity_id for entity_id in unavailable if entity_id in hidden]
    unknown_prepause = [entity_id for entity_id in unknown_prepause if entity_id in hidden or entity_id in migrated]
    scope["migrated_unknown"] = [entity_id for entity_id in unknown_prepause if entity_id in migrated]
    extension_planned: list[str] = []
    for entity_id in dict.fromkeys([*existing_switches, *preexisting_off, *unknown_prepause]):
        state = hass.states.get(entity_id)
        if state is None or state.state in UNAVAILABLE_STATES:
            # Paused earlier but not visible now: not proof that it is still off,
            # but that it was seen off is not forgotten.
            unavailable.append(entity_id)
            outcomes[entity_id] = "unavailable"
            if entity_id not in not_seen_off and entity_id not in unknown_prepause:
                confirmed_off.append(entity_id)
        elif state.state == "on" or entity_id in again:
            # What the pause owns but something turned on again goes off with it.
            extension_planned.append(entity_id)
            outcomes[entity_id] = "pending"
        elif outcomes.get(entity_id) not in CONFIRMED_OFF:
            outcomes[entity_id] = "preexisting_off" if entity_id in preexisting_off else "paused"

    for item in _switches_for_base(hass, base, suffixes):
        entity_id = item["entity_id"]
        if entity_id in existing_switches or entity_id in preexisting_off or entity_id in unknown_prepause:
            continue
        state = hass.states.get(entity_id)
        if state is None or state.state in UNAVAILABLE_STATES:
            unavailable.append(entity_id)
            (unreachable_on if entity_id in coming_back else unknown_prepause).append(entity_id)
            outcomes[entity_id] = "unavailable"
        elif state.state == "off" and entity_id not in coming_back:
            preexisting_off.append(entity_id)
            outcomes[entity_id] = "preexisting_off"
        else:
            extension_planned.append(entity_id)
            outcomes[entity_id] = "pending"

    cam_entity = (existing.get("camera_entity_id") or camera_entity_id(hass, base)) if want_camera else None
    camera_toggled = bool(existing.get("camera_toggled"))
    camera_migrated = bool(existing.get("camera_unknown_prepause") and existing.get("camera_migrated_unknown"))
    # Like the switches in ``keep_off`` below: stays off when the pause ends.
    camera_keep_off = not camera_toggled and bool(existing.get("camera_preexisting_off") or camera_migrated)
    camera_returns = cam_entity in coming_back and not camera_toggled and not camera_keep_off
    camera_planned = bool(cam_entity and (
        _camera_is_enabled(hass, cam_entity)
        or (camera_returns or cam_entity in again) and not _state_unavailable(hass, cam_entity)))
    # The extended scope owns the camera even when it is already off (6.11.0 D7).
    camera_scope: dict[str, bool] = {}
    if camera_planned:
        outcomes[cam_entity] = "pending"
        if not camera_keep_off:
            camera_scope["camera_unknown_prepause"] = False
    elif cam_entity and _state_unavailable(hass, cam_entity):
        # Not seen: the camera may still be running.
        unavailable.append(cam_entity)
        outcomes[cam_entity] = "unavailable"
        if not camera_toggled and not camera_keep_off:
            camera_scope["camera_unknown_prepause"] = not camera_returns
        elif cam_entity not in not_seen_off and not camera_migrated:
            confirmed_off.append(cam_entity)
    elif cam_entity and (camera_toggled or camera_migrated):
        outcomes[cam_entity] = "paused"
    elif cam_entity:
        camera_scope.update(camera_preexisting_off=True, camera_unknown_prepause=False)
        outcomes[cam_entity] = "preexisting_off"

    channel_set = deepcopy(existing.get("channel_set") or {})
    channel_outcomes = dict(existing.get("channel_outcomes") or {})
    channels_off_before = {*(existing.get("channels_off_before") or []), *(
        name for name, outcome in channel_outcomes.items() if outcome == "preexisting_off")}
    new_outcomes, new_set, new_capabilities, frigate_prefix = await _plan_channels(
        hass, base, list(EXTRA_CHANNELS) if widen else [
            name for name in EXTRA_CHANNELS if name in (existing.get("features") or ())],
        channel_set, channels_off_before, coming_back
    )
    channel_outcomes.update(new_outcomes)
    channel_set.update(new_set)
    bridge = channel_control.get_bridge(hass)
    apply_channels = [
        name for name, item in channel_set.items()
        if name in new_set or channel_outcomes.get(name) != "paused" or f"channel:{name}" in again
        or channel_control.current_value(hass, item, bridge) not in {None, item.get("set")}
    ]
    channel_outcomes.update({name: "pending" for name in apply_channels})

    # These stay off when the pause ends.
    keep_off = {*preexisting_off, *unknown_prepause}
    await _transition(
        storage,
        base,
        "pausing",
        channel_set=deepcopy(channel_set),
        channel_outcomes=dict(channel_outcomes),
        channels_off_before=sorted(channels_off_before),
        channel_capabilities={**(existing.get("channel_capabilities") or {}), **new_capabilities},
        frigate_prefix=existing.get("frigate_prefix") or frigate_prefix,
        source=source,
        **scope,
        **({"extension": True} if widen else {}),
        target_identities={**(existing.get("target_identities") or {}), **_target_identities(hass, [*extension_planned, *preexisting_off, *([cam_entity] if cam_entity else [])])},
        extension_base_switches=existing_switches,
        extension_planned_switches=[*(item for item in extension_planned if item not in keep_off), *unreachable_on],
        camera_planned=(camera_planned or camera_returns) and not camera_keep_off,
        confirmed_off=confirmed_off,
        switches=existing_switches,
        camera_toggled=camera_toggled,
        preexisting_off=list(dict.fromkeys(preexisting_off)),
        unknown_prepause=list(dict.fromkeys(unknown_prepause)),
        **camera_scope,
        unavailable=list(dict.fromkeys(unavailable)),
        target_outcomes=outcomes,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )

    if end_failed:
        await async_dismiss(hass, "resume-failed", base)

    # The all scope also closes the preview, even if the original scope was narrow.
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": base, **(
        {"preview_blocked": True, "preview_entity_id": cam_entity} if cam_entity else {})})

    toggled = list(existing_switches)
    for entity_id in extension_planned:
        try:
            await async_turn_off(hass, storage, entity_id, context)
        except Exception as err:  # noqa: BLE001
            _LOGGER.log(
                severity(err),
                "Failed to extend a managed privacy target (%s)",
                type(err).__name__,
            )
            failed.append(entity_id)
            outcomes[entity_id] = "service_failed"
        else:
            if await _confirm_state(hass, entity_id, "off"):
                if entity_id not in keep_off:
                    toggled.append(entity_id)
                outcomes[entity_id] = "paused"
            else:
                failed.append(entity_id)
                outcomes[entity_id] = "readback_failed"
        await _transition(
            storage,
            base,
            "pausing",
            switches=list(dict.fromkeys(toggled)),
            failed=list(failed),
            target_outcomes=outcomes,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    await _apply_channels(hass, storage, base, channel_set, channel_outcomes, apply_channels, context=context)

    if camera_planned and cam_entity:
        try:
            await async_turn_off(hass, storage, cam_entity, context)
            camera_off = await _confirm_camera_disabled(hass, cam_entity)
            camera_toggled = camera_toggled or (camera_off and not camera_keep_off)
            outcomes[cam_entity] = (
                "paused" if camera_off else "readback_failed"
            )
            if not camera_off:
                failed.append(cam_entity)
        except Exception as err:  # noqa: BLE001
            _LOGGER.log(
                severity(err),
                "Failed to extend managed camera privacy (%s)",
                type(err).__name__,
            )
            failed.append(cam_entity)
            outcomes[cam_entity] = "service_failed"

    # The full scope includes the restream cut.
    restream_state = existing.get("restream")
    restream_extra: dict[str, Any] = {}
    if wants_cut({**existing, "extension": widen}) and not (
            isinstance(restream_state, dict) and restream_state.get("requested")
            and restream_state.get("status") in {"detached", "partial"}):
        previous_cut = _last_cut(existing)
        instance = frigate_instance(hass, base)
        intent = restream_control.pending(instance, previous_cut)
        if intent.get("status") == "pending":
            await _transition(storage, base, "pausing", restream=intent,
                              updated_at=datetime.now(timezone.utc).isoformat())
        restream_record = await restream_control.async_detach(hass, storage, instance, previous_cut)
        restream_extra["restream"] = restream_record
        if restream_record.get("status") in {"failed", "unavailable"}:
            failed.append(RESTREAM_TARGET)

    channel_failed = any(value in CHANNEL_FAILURES for value in channel_outcomes.values())
    unsupported = not widen and not_supported({**existing, "channel_outcomes": channel_outcomes})
    unseen = config_missing({
        **existing, "extension": widen, "restream": restream_extra.get("restream", restream_state),
        "channel_outcomes": channel_outcomes,
        "channel_capabilities": {**(existing.get("channel_capabilities") or {}), **new_capabilities}})
    phase = "partial" if failed or unavailable or channel_failed or unsupported or unseen else "paused"
    observed_at = datetime.now(timezone.utc).isoformat()
    targets = [
        *list(dict.fromkeys(toggled)),
        *([cam_entity] if cam_entity else []),
    ]
    result = {
        "camera_id": base,
        "camera_entity_id": cam_entity,
        "paused": phase == "paused",
        "phase": phase,
        "reason": "pause_incomplete" if phase == "partial" else None,
        "operation_id": request["operation_id"] if request else existing.get("operation_id"),
        "switches": [item for item in dict.fromkeys(toggled) if item not in failed and item not in unavailable],
        "skipped": list(existing.get("skipped") or []),
        "unavailable": list(dict.fromkeys(unavailable)),
        "failed": list(dict.fromkeys(failed)),
        "camera_toggled": camera_toggled,
        "camera_failed": cam_entity in failed if cam_entity else False,
        "target_outcomes": dict(outcomes),
        "channel_outcomes": dict(channel_outcomes),
        **((request or {}).get("result") or {}),
    }
    if request:
        restream_extra.update(
            # The record now asks for everything itself (no schedule added it).
            extension=False,
            operation_history=_upsert_operation(
                request["operation_history"],
                operation_id=request["operation_id"],
                action=request.get("action", "pause"),
                generation=request["generation"],
                result=result,
                request_fingerprint=request["request_fingerprint"],
            ),
        )
    await _transition(
        storage,
        base,
        phase,
        **restream_extra,
        **await _with_known_on(storage, base, {
            "switches": list(dict.fromkeys(toggled)),
            "failed": list(dict.fromkeys(failed)),
            "camera_toggled": camera_toggled,
            "camera_failed": result["camera_failed"],
            "target_outcomes": outcomes,
        }),
        unavailable=list(dict.fromkeys(unavailable)),
        # Every target was read back here.
        last_verified_state=phase,
        reason="pause_incomplete" if phase == "partial" else None,
        last_verified_actual_state=_actual_state_snapshot(hass, targets),
        observed_at=observed_at,
        updated_at=observed_at,
        channel_set=deepcopy(channel_set),
        channel_outcomes=dict(channel_outcomes),
    )
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": base})
    fire_public_event(
        hass, "paused" if phase == "paused" else "partial", base,
        await _latest_record(storage, base), phase=phase,
        source="schedule" if schedule_id else None,
        reason=None if phase == "paused" else "pause_incomplete",
    )
    return result


async def async_resume_cameras(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_refs: list[str] | None,
    *,
    authority: ResumeAuthority = ResumeAuthority.ADMIN,
    reason: str = "admin_request",
    context: Any | None = None,
    operation_id: str | None = None,
) -> dict[str, Any]:
    """Resume selected or all paused cameras."""
    orders: dict[str, Order] = {}
    if authority is ResumeAuthority.ADMIN:
        # Every camera at once, before anything is waited for.
        for ref in camera_refs or [
                *((getattr(storage, "_data", None) or {}).get("paused") or {}),
                *(item["camera_id"] for item in discover_frigate_cameras(hass))]:
            camera = _resolve_camera_ref(hass, ref)
            if camera not in orders:
                orders[camera] = take_place(storage, camera)
    try:
        return await _async_resume_cameras(
            hass, storage, camera_refs, orders, authority=authority, reason=reason, context=context,
            operation_id=operation_id)
    finally:
        for order in orders.values():
            order.finish(counts=False)  # no camera with privacy, or it failed


async def _async_resume_cameras(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_refs: list[str] | None,
    orders: dict[str, Order],
    *,
    authority: ResumeAuthority,
    reason: str,
    context: Any | None,
    operation_id: str | None,
) -> dict[str, Any]:
    paused_all = await storage.async_get_paused(None)
    if not camera_refs and authority is ResumeAuthority.ADMIN:
        # Also for a camera whose privacy has ended and was asked for again.
        for camera_id in await storage.async_get_paused(None, include_inactive=True) or {}:
            await _forget_asked_again(storage, camera_id)
    refs = camera_refs or list((paused_all or {}).keys())
    if not refs:
        refs = [item["camera_id"] for item in discover_frigate_cameras(hass)]
    elif not camera_refs:
        # Also a camera without privacy for which someone has asked for it and still waits.
        there = {_resolve_camera_ref(hass, ref) for ref in refs}
        refs += [camera for camera, order in orders.items() if camera not in there and order.older_privacy()]
    results = await _all_at_once(
        async_resume_camera(
            hass,
            storage,
            ref,
            authority=authority,
            reason=reason,
            context=context,
            operation_id=_scoped_operation_id(operation_id, ref),
            **({"order": order} if (order := orders.get(_resolve_camera_ref(hass, ref))) else {}),
        )
        for ref in refs
    )
    ok = bool(results) and all(item["resumed"] for item in results)
    return await _publish_outcome(hass, storage, {
        "results": results,
        "ok": ok,
        "phase": "active" if ok else "error",
    })


async def _wait_for_entities_after_start(hass: HomeAssistant, storage: FrigatePrivacyStorage, base: str) -> None:
    """Right after a start Frigate's entities are not there yet: an end waits for them, as every other work does."""
    scheduler = (getattr(hass, "data", None) or {}).get(DOMAIN, {}).get(DATA_SCHEDULER)
    can_go_on = getattr(scheduler, "can_go_on", None)
    for _ in range(int(ENTITIES_WAIT / 0.1)):
        if not can_go_on or getattr(storage, "closing", False):
            return
        record = await storage.async_get_record(base)
        # Privacy that a manual change ended is over, but the rest still has to come back.
        if not record or not (record.get("active", True) or restore_cut_short(record)) or can_go_on(record):
            return
        await asyncio.sleep(0.1)


async def async_resume_camera(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_ref: str,
    *,
    authority: ResumeAuthority = ResumeAuthority.ADMIN,
    reason: str = "admin_request",
    context: Any | None = None,
    operation_id: str | None = None,
    order: Order | None = None,
) -> dict[str, Any]:
    """Resume one camera once, with privacy-first fail-safe semantics.

    ``order``: the place of a person's command, when it was taken already.
    """
    base = _resolve_camera_ref(hass, camera_ref)
    if authority is not ResumeAuthority.ADMIN:
        return await _async_resume_one(
            hass, storage, camera_ref, base, None, authority=authority, reason=reason, context=context,
            operation_id=operation_id)
    order = order or take_place(storage, base)
    counts = False
    try:
        result = await _async_resume_one(
            hass, storage, camera_ref, base, order, authority=authority, reason=reason, context=context,
            operation_id=operation_id)
        counts = (result.get("decision") or {}).get("reason") != OVERRULED
        return result
    finally:
        order.finish(counts)


async def _async_resume_one(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_ref: str,
    base: str,
    order: Order | None,
    *,
    authority: ResumeAuthority,
    reason: str,
    context: Any | None,
    operation_id: str | None,
) -> dict[str, Any]:
    all_paused = await storage.async_get_paused(None) or {}
    if camera_base(camera_ref) in all_paused:
        legacy_key = camera_base(camera_ref)
        group = _identity_groups(hass).get(base)
        if group and not _record_matches_group(hass, all_paused[legacy_key], group):
            decision = {"clear_paused": False, "keep_paused": True, "notification_required": False, "reason": "identity_conflict", "failed": [], "unavailable": []}
            return _resume_result(base, False, decision, authority is not ResumeAuthority.ADMIN, phase="error")
        base = legacy_key
    else:
        base = await _existing_camera_record_key(hass, storage, base)
    if order is not None:
        await _forget_asked_again(storage, base)
        await _wait_for_entities_after_start(hass, storage, base)
    async with _camera_lock(storage, base):
        if order is not None:
            record = await storage.async_get_paused(base)
            if record and any(newer.covers and newer.covers(record) for newer in order.newer()):
                # Someone asked for privacy while this end waited: theirs is the last word.
                decision = {"clear_paused": False, "keep_paused": True, "notification_required": False,
                            "reason": OVERRULED, "failed": [], "unavailable": []}
                return _resume_result(base, False, decision, False, phase=record["phase"], operation_id=operation_id)
        return await _async_resume_camera_locked(
            hass,
            storage,
            base,
            authority=authority,
            reason=reason,
            context=context,
            operation_id=operation_id,
        )


async def _async_resume_camera_locked(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    base: str,
    *,
    authority: ResumeAuthority,
    reason: str,
    context: Any | None,
    operation_id: str | None,
) -> dict[str, Any]:
    """Execute a resume while the camera transition lock is held."""
    if not isinstance(authority, ResumeAuthority):
        raise ValueError("resume authority must be explicit")
    automatic = authority is not ResumeAuthority.ADMIN
    record = await _latest_record(storage, base)
    current_generation = int((record or {}).get("generation") or 0)
    # An end by itself may have read an older record before another request
    # acquired this lock. Revalidate what it is based on before any reservation
    # or device action, including after restart.
    if authority in {ResumeAuthority.DEADLINE, ResumeAuthority.SCHEDULE} and record and record.get("active", True):
        try:
            deadline = datetime.fromisoformat(record.get("ends_at") or "")
            due = deadline.tzinfo is not None and deadline <= datetime.now(timezone.utc)
        except (ValueError, TypeError):
            due = False
        if authority is ResumeAuthority.SCHEDULE:
            due = schedule_holds(record)
        due = due and not record.get("resume_blocked")  # tried already: a person decides
        if not due:
            return {"camera_id": base, "resumed": False, "phase": record.get("phase"),
                    "reason": "deadline_not_due", "automatic": True, "fail_safe": True}
    recovery_continuation = bool(
        authority is ResumeAuthority.RECOVERY
        and record
        and (record.get("phase") or "paused") == "resuming"
        and operation_id
        and record.get("resume_operation_id") == operation_id
    )
    prior_operation = _find_operation(record, operation_id, "resume")
    if prior_operation and not recovery_continuation:
        if int(prior_operation.get("generation") or 0) == current_generation:
            return _replayed_result(prior_operation)
        return _stale_operation_result(
            base,
            action="resume",
            operation_id=str(operation_id),
            current_generation=current_generation,
        )

    operation_id = operation_id or _new_operation_id("resume", base)
    operation_history = _operation_history(record)
    if not recovery_continuation and not await _reserve_camera_operation(
        storage,
        base,
        "resume",
        operation_id,
        operation_history,
    ):
        return _expired_operation_result(
            base,
            action="resume",
            operation_id=operation_id,
            current_generation=current_generation,
        )

    paused = await storage.async_get_paused(base)
    if not paused:
        return {
            "camera_id": base,
            "resumed": True,
            "phase": "active",
            "nothing_to_resume": True,
            "fail_safe": False,
        }
    remapped = _remap_identity_snapshot(hass, paused)
    if remapped is None:
        await storage.async_mark_resume_blocked(base, reason="invalid_persisted_targets", failed=[], unavailable=[])
        return _resume_result(base, False, {"clear_paused": False, "keep_paused": True, "notification_required": False, "reason": "invalid_persisted_targets", "failed": [], "unavailable": []}, automatic, phase="error")
    if remapped and any(paused.get(key) != value for key, value in remapped.items()):
        await _transition(storage, base, paused.get("phase") or "paused", **remapped)
        paused = await storage.async_get_paused(base)
    if (paused.get("phase") or "paused") in {
        "pausing",
        "resuming",
    } and not _recovery_inputs_ready(hass, paused):
        return {
            "camera_id": base,
            "resumed": False,
            "phase": "recovering",
            "reason": "recovery_pending",
            "automatic": automatic,
            "fail_safe": True,
            "decision": {
                "clear_paused": False,
                "keep_paused": True,
                "notification_required": False,
                "reason": "recovery_pending",
                "failed": [],
                "unavailable": [],
            },
        }

    # What did not obey at first, or was cut short by a restart, was on before.
    known_on, unproven, late = take_over_known_on(paused), never_off(paused), told_off(paused)
    # Maybe never on at all, so without an answer they hold nothing up.
    maybe_on = set(paused.get("maybe_on") or [])
    paused = {**paused, **known_on}
    event_source = _resume_source(authority, context, paused)
    expected_raw = paused.get("switches") or []
    cam_entity = paused.get("camera_entity_id") or camera_entity_id(hass, base)
    if not _persisted_targets_are_valid(
        hass,
        base,
        expected_raw,
        cam_entity,
        bool(paused.get("camera_toggled")),
    ) or not _identities_match(hass, paused.get("target_identities")):
        decision = {
            "clear_paused": False,
            "keep_paused": True,
            "notification_required": False,
            "reason": "invalid_persisted_targets",
            "failed": [],
            "unavailable": [],
        }
        await storage.async_mark_resume_blocked(
            base,
            reason=decision["reason"],
            failed=[],
            unavailable=[],
        )
        hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": base})
        fire_public_event(hass, "failed", base, paused, phase="error",
                          source=event_source, reason=decision["reason"])
        return _resume_result(base, False, decision, automatic, phase="error")
    generation = (
        current_generation if recovery_continuation else current_generation + 1
    )
    attempt_count = int(paused.get("resume_attempt_count") or 0) + 1
    attempt_at = datetime.now(timezone.utc).isoformat()
    failed_before = bool(paused.get("resume_blocked"))
    operation_history = _upsert_operation(
        operation_history,
        operation_id=operation_id,
        action="resume",
        generation=generation,
        result=_resume_result(
            base,
            False,
            {
                "clear_paused": False,
                "keep_paused": True,
                "notification_required": False,
                "reason": "resume_in_progress",
                "failed": [],
                "unavailable": [],
            },
            automatic,
            phase="resuming",
            operation_id=operation_id,
        ),
    )
    await _transition(
        storage,
        base,
        "resuming",
        **known_on,
        # Stored before the first "on" is sent: whatever cuts this end short, one that
        # arrives only during the next pause is known to be ours.
        returning={
            "targets": [*expected_raw, *([cam_entity] if paused.get("camera_toggled") and cam_entity else []),
                        *_returning_channels(paused)],
            "until": (datetime.now(timezone.utc) + RETURNING_FOR).isoformat(),
        },
        desired_state="active",
        generation=generation,
        operation_history=operation_history,
        resume_operation_id=operation_id,
        resume_request_user_id=getattr(context, "user_id", None),
        resume_authority=authority.value,
        resume_reason=reason,
        resume_started_at=attempt_at,
        resume_attempt_count=attempt_count,
        last_attempt_at=attempt_at,
        last_attempt_operation_id=operation_id,
        resume_blocked=False,
        reason=None,
    )
    # Every open card learns now that the end has begun, not only the one that asked for it.
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": base})

    # What this pause never saw off and that is unavailable now cannot be
    # turned on, but it does not keep everything else private either.
    unreachable = [
        entity_id
        for entity_id in [*expected_raw, *([cam_entity] if paused.get("camera_toggled") and cam_entity else [])]
        if entity_id in unproven | maybe_on and _state_unavailable(hass, entity_id)
    ]
    if cam_entity in unreachable:
        paused = {**paused, "camera_toggled": False}
    expected = list(expected_raw)
    if unreachable:
        expected = [entity_id for entity_id in expected if entity_id not in unreachable]
    unavailable = [
        entity_id
        for entity_id in expected
        if _state_unavailable(hass, entity_id)
    ]
    if paused.get("camera_toggled") and cam_entity and _state_unavailable(
        hass, cam_entity
    ):
        unavailable.append(cam_entity)

    preflight = decide_resume_exit(
        attempted=expected,
        unavailable=unavailable,
        failed=[],
    )
    if not preflight["clear_paused"]:
        result = _resume_result(
            base,
            False,
            preflight,
            automatic,
            phase="error",
            operation_id=operation_id,
        )
        operation_history = _upsert_operation(
            operation_history,
            operation_id=operation_id,
            action="resume",
            generation=generation,
            result=result,
        )
        await _hold_fail_safe(
            hass,
            storage,
            base,
            paused,
            preflight,
            source=event_source,
            evidence={"operation_history": operation_history},
        )
        return result

    failed: list[str] = []
    camera_turned_on = False
    # Told to go on: if the end fails, also what has not answered yet goes off again.
    told_on: list[str] = []
    resume_completed: list[str] = []
    reenabled_switches: list[str] = []
    camera_reenabled = False
    # A switch that was already off before the pause and that someone turned
    # on during the pause is theirs: resume leaves it on. Only switches still
    # off now are turned off again if Frigate switches them on as a side effect.
    preexisting_off = list(paused.get("preexisting_off") or [])
    preexisting_changed = [
        target for target in preexisting_off
        if (state := hass.states.get(target)) is not None and state.state == "on"
    ]
    preexisting_guarded = [target for target in preexisting_off if target not in preexisting_changed]
    restream_orphan = False

    def overruled() -> bool:
        return getattr(storage, "closing", False) or _wanted_again(storage, base, paused)

    try:
        # Restream first: Frigate reads its own restream once the camera is on.
        restream_state = paused.get("restream")
        if restream_control.owns_streams(restream_state):
            restored_stream = await restream_control.async_restore(hass, restream_state, wait=TURN_ON_WAIT, give_up=overruled)
            await _transition(
                storage, base, "resuming", restream=restored_stream,
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
            if restream_control.held_orphan(restored_stream):
                # Owner decision 21.12 (6.11.0, D2): a literal camera password
                # may only go to go2rtc's own API. When that API is unreachable
                # the pause still ends as designed (camera and switches on);
                # the cut stays owned as an orphan that the restream guard
                # restores once go2rtc answers or Frigate restarts. Frigate's
                # logged API is never used for it.
                restream_orphan = True
            elif (restored_stream or {}).get("status") != "restored":
                failed.append(RESTREAM_TARGET)
        if overruled():
            raise _Overruled
        if not failed and paused.get("camera_toggled") and cam_entity:
            if _camera_is_enabled(hass, cam_entity):
                if cam_entity in late:
                    # The "off" may still be on its way: "on" goes after it.
                    await async_command(hass, cam_entity, True, context)
                camera_reenabled = True
                resume_completed.append(cam_entity)
            elif cam_entity in maybe_on:
                told_on.append(cam_entity)
                await _offer_on(hass, cam_entity, context)
            else:
                enabled_topic = _camera_enabled_topic(hass, base, paused.get("frigate_prefix"))
                bridge = channel_control.get_bridge(hass)
                enabled_since = (
                    bridge.sequence(enabled_topic)
                    if enabled_topic and hasattr(bridge, "sequence") else None
                )
                told_on.append(cam_entity)
                await async_command(hass, cam_entity, True, context)
                await _wait_until_on(hass, [cam_entity], overruled)
                camera_turned_on = await _confirm_camera_enabled(
                    hass, cam_entity, topic=enabled_topic, since=enabled_since, give_up=overruled
                )
                if overruled():
                    raise _Overruled
                camera_reenabled = camera_turned_on
                if not camera_turned_on:
                    failed.append(cam_entity)
                else:
                    resume_completed.append(cam_entity)
                    await _transition(
                        storage,
                        base,
                        "resuming",
                        resume_completed=list(resume_completed),
                        updated_at=datetime.now(timezone.utc).isoformat(),
                    )
        # First every command, then the answers: Frigate is waited for once.
        for entity_id in expected if not failed else []:
            require_open(hass, storage)
            if hass.states.get(entity_id).state == "on" and entity_id not in late:
                resume_completed.append(entity_id)
                reenabled_switches.append(entity_id)
                continue
            told_on.append(entity_id)
            if entity_id in maybe_on:
                await _offer_on(hass, entity_id, context)
            else:
                await async_command(hass, entity_id, True, context)
        awaited = [target for target in told_on if target not in maybe_on]
        if not failed:
            await _wait_until_on(hass, awaited, overruled)
            if overruled():
                raise _Overruled
        for entity_id in [item for item in awaited if item != cam_entity] if not failed else []:
            if await _confirm_state(hass, entity_id, "on"):
                reenabled_switches.append(entity_id)
                resume_completed.append(entity_id)
                await _transition(
                    storage,
                    base,
                    "resuming",
                    resume_completed=list(resume_completed),
                    updated_at=datetime.now(timezone.utc).isoformat(),
                )
            else:
                failed.append(entity_id)
        # Frigate may turn on a related switch as a side effect of resuming
        # detection. Preserve the complete pre-pause off baseline as well.
        if preexisting_guarded:
            await asyncio.sleep(0.2)
        for entity_id in preexisting_guarded:
            state = hass.states.get(entity_id)
            if state is None or state.state in UNAVAILABLE_STATES:
                failed.append(entity_id)
                continue
            if state.state == "off":
                continue
            await async_turn_off(hass, storage, entity_id, context)
            if not await _confirm_state(hass, entity_id, "off"):
                failed.append(entity_id)
    except _Overruled:
        # The request that waits turns everything off again itself. Until then
        # this is a pause like after an end that failed.
        decision = {"clear_paused": False, "keep_paused": True, "notification_required": False,
                    "reason": OVERRULED, "failed": [], "unavailable": []}
        result = _resume_result(base, False, decision, automatic, phase="partial", operation_id=operation_id)
        await _hold_fail_safe(
            hass, storage, base, paused, decision, source=event_source,
            evidence={
                "resume_target_outcomes": dict.fromkeys([*resume_completed, *told_on], OVERRULED),
                # Its window is over, so the schedule does not hold the new privacy.
                **({"active_schedule_ids": []} if authority is ResumeAuthority.SCHEDULE else {}),
                "operation_history": _upsert_operation(
                    operation_history, operation_id=operation_id, action="resume", generation=generation, result=result),
            },
        )
        return result
    except asyncio.CancelledError:
        if getattr(storage, "closing", False) or getattr(hass, "is_stopping", False):
            # Home Assistant stops: the end is finished after the next start.
            raise
        # A service call can have completed before the caller observes task
        # cancellation. Re-read every exact persisted target and restore the
        # privacy/off state in a shielded task before propagating cancellation.
        restore_switches = [
            target
            for target in [*expected, *preexisting_guarded]
            if (state := hass.states.get(target)) is not None
            and (state.state == "on" or target in told_on)
        ]
        restore_camera = (
            cam_entity
            if paused.get("camera_toggled")
            and cam_entity
            and (_camera_is_enabled(hass, cam_entity) or cam_entity in told_on)
            else None
        )
        restored = await _await_cleanup(
            _restore_pause_after_failed_resume(
                hass,
                storage,
                restore_switches,
                restore_camera,
                context=context,
            )
        )
        await _await_cleanup(async_reclaim_restream(hass, storage, base))
        cancellation_decision = {
            "clear_paused": False,
            "keep_paused": True,
            "notification_required": True,
            "reason": "resume_cancelled",
            "failed": list(restored["failed"]),
            "unavailable": [],
        }
        cancellation_result = _resume_result(
            base,
            False,
            cancellation_decision,
            automatic,
            phase="error",
            operation_id=operation_id,
        )
        cancellation_history = _upsert_operation(
            operation_history,
            operation_id=operation_id,
            action="resume",
            generation=generation,
            result=cancellation_result,
        )
        await _await_cleanup(
            _hold_fail_safe(
                hass,
                storage,
                base,
                paused,
                cancellation_decision,
                source=event_source,
                evidence={
                    "resume_target_outcomes": restored["outcomes"],
                    "fail_safe_failed": restored["failed"],
                    "last_verified_actual_state": restored["actual"],
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                    "operation_history": cancellation_history,
                },
            )
        )
        raise
    except Exception as err:  # noqa: BLE001 - fail-safe branch
        failed.append(entity_id if "entity_id" in locals() else cam_entity or base)
        _LOGGER.log(severity(err), "Resume target failed (%s)", type(err).__name__)

    # Order: camera, Frigate switches, then extra channels. A channel that stays
    # off is privacy-safe, so it is reported instead of re-pausing the camera.
    channel_resume: dict[str, str] = {}
    if not failed and paused.get("channel_set"):
        channel_resume = await _restore_channels(hass, paused.get("channel_set"), late, context=context)
    unanswered = {f"channel:{name}" for name, value in channel_resume.items() if value.startswith("restore_")}
    channel_restore_failed = bool(unanswered)

    decision = decide_resume_exit(
        attempted=expected,
        unavailable=[],
        failed=failed,
    )
    if decision["clear_paused"]:
        targets = [
            *([cam_entity] if paused.get("camera_toggled") and cam_entity else []),
            *expected,
            *(paused.get("preexisting_off") or []),
        ]
        unanswered |= maybe_on & {*targets}
        observed_at = datetime.now(timezone.utc).isoformat()
        actual = _actual_state_snapshot(hass, targets)
        result = _resume_result(
            base,
            True,
            decision,
            automatic,
            phase="active",
            operation_id=operation_id,
        )
        result["channel_outcomes"] = dict(channel_resume)
        if channel_restore_failed:
            result["channel_restore_failed"] = True
        if restream_orphan:
            result["restream"] = restream_control.public(restored_stream)
        operation_history = _upsert_operation(
            operation_history,
            operation_id=operation_id,
            action="resume",
            generation=generation,
            result=result,
        )
        try:
            await storage.async_mark_active(
                base,
                resume_operation_id=operation_id,
                resume_completed=list(resume_completed),
                resume_target_outcomes={
                    entity_id: "active" for entity_id in targets if entity_id not in unanswered
                },
                # Existing per-target readback is the sole terminal proof.
                # Camera control evidence does not prove microphone/live feed.
                period_camera_restore_confirmed=camera_reenabled,
                period_restore_proof={
                    **{target: "on" for target in expected if target not in unanswered},
                    **{target: "off" for target in preexisting_guarded},
                    **({cam_entity: actual.get(cam_entity)}
                       if paused.get("camera_toggled") and cam_entity and cam_entity not in unanswered else {}),
                },
                last_verified_actual_state=actual,
                observed_at=observed_at,
                updated_at=observed_at,
                resume_blocked=False,
                reason=None,
                operation_history=operation_history,
                channel_resume_outcomes=dict(channel_resume),
                preexisting_changed_externally=list(preexisting_changed),
                returning=None,
                # Also what was told to go on and has not answered yet.
                check_after_end=_check_after_end(paused, late | unanswered, [
                    *expected, *([cam_entity] if paused.get("camera_toggled") and cam_entity else []),
                    *_returning_channels(paused), restream_control.TARGET,
                ]),
                interruption=None,
            )
        except Exception as err:  # noqa: BLE001 - restore privacy on uncertainty
            _LOGGER.log(
                severity(err, logging.ERROR),
                "Could not persist terminal active state (%s)",
                type(err).__name__,
            )
            restored = await _restore_pause_after_failed_resume(
                hass,
                storage,
                list(dict.fromkeys([*reenabled_switches, *preexisting_guarded])),
                cam_entity if camera_reenabled else None,
                context=context,
            )
            await async_reclaim_restream(hass, storage, base)
            persistence_decision = {
                "clear_paused": False,
                "keep_paused": True,
                "notification_required": True,
                "reason": "state_persistence_failed",
                "failed": list(restored["failed"]),
                "unavailable": [],
            }
            await _hold_fail_safe(
                hass,
                storage,
                base,
                paused,
                persistence_decision,
                source=event_source,
                channels=[name for name, outcome in channel_resume.items()
                          if outcome == "restored" or outcome.startswith("restore_")],
                evidence={
                    "resume_target_outcomes": restored["outcomes"],
                    "last_verified_actual_state": restored["actual"],
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            result = _resume_result(
                base,
                False,
                persistence_decision,
                automatic,
                phase="error",
                operation_id=operation_id,
            )
            failed_history = _upsert_operation(
                operation_history,
                operation_id=operation_id,
                action="resume",
                generation=generation,
                result=result,
            )
            await _transition(
                storage,
                base,
                "partial",
                operation_history=failed_history,
            )
            return result
        if failed_before or paused.get("ran_unnoticed"):
            await async_dismiss(hass, "resume-failed", base)
        await async_report_unknown_left_off(hass, storage, base, paused, unreachable)
        hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": base})
        fire_public_event(
            hass, "resumed", base, await _latest_record(storage, base),
            phase="active", source=event_source, operation_id=operation_id,
            reason=("restream_not_restored" if restream_orphan
                    else "channel_restore_incomplete" if channel_restore_failed else None),
        )
        return result

    # Explicit fail-safe: if a resume call fails after any successful turn_on,
    # immediately try to restore the paused/off state, keep storage active, and
    # notify. We never clear paused state on uncertainty.
    restored = await _restore_pause_after_failed_resume(
        hass,
        storage,
        list(dict.fromkeys([
            *reenabled_switches, *(item for item in told_on if item != cam_entity), *preexisting_guarded])),
        cam_entity if camera_reenabled or cam_entity in told_on else None,
        context=context,
    )
    await async_reclaim_restream(hass, storage, base)
    result = _resume_result(
        base,
        False,
        decision,
        automatic,
        phase="error",
        operation_id=operation_id,
    )
    operation_history = _upsert_operation(
        operation_history,
        operation_id=operation_id,
        action="resume",
        generation=generation,
        result=result,
    )
    await _hold_fail_safe(
        hass,
        storage,
        base,
        paused,
        decision,
        source=event_source,
        evidence={
            "resume_target_outcomes": restored["outcomes"],
            "fail_safe_failed": restored["failed"],
            "last_verified_actual_state": restored["actual"],
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "operation_history": operation_history,
        },
    )
    return result


async def async_reclaim_restream(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, camera_id: str
) -> str:
    """Cut the restream again for a pause that stays active.

    Used when a resume failed after the restream was already restored, and by
    the restream guard. A pause without any cut on record is cut now, once;
    a try before Frigate's configuration was loaded does not count. Returns the
    restream outcome (``none`` when the record does not ask for a restream cut).
    """
    try:
        record = await storage.async_get_paused(camera_id)
    except Exception:  # noqa: BLE001 - nothing reliable to act on
        return "none"
    state = (record or {}).get("restream")
    if record and record.get("phase") in {"paused", "partial"} and cut_untried(record):
        # Cut short before the stream's turn, or stored by a version without the cut.
        instance = frigate_instance(hass, camera_id)
        last_cut = _last_cut(record)
        intent = restream_control.pending(instance, last_cut)
        if intent.get("status") == "pending":
            await storage.async_update_record(camera_id, restream=intent)
        updated = await restream_control.async_detach(hass, storage, instance, last_cut)
        outcome = "reapplied" if updated.get("status") in {"detached", "partial"} else str(updated.get("status"))
    elif not record or not isinstance(state, dict) or not state.get("requested"):
        return "none"
    elif restream_control.owns_streams(state):
        outcome, updated = await restream_control.async_enforce(hass, storage, state)
    elif state.get("status") in {"restored", "restore_failed"}:
        instance = frigate_instance(hass, camera_id)
        intent = restream_control.pending(instance, state)
        if intent.get("status") == "pending":
            await storage.async_update_record(camera_id, restream=intent)
        updated = await restream_control.async_detach(hass, storage, instance, state)
        outcome = "reapplied" if updated.get("status") in {"detached", "partial"} else updated.get("status") or "failed"
    else:
        return "none"
    if updated is not None and updated != state:
        try:
            await storage.async_transition_paused(
                camera_id, record.get("phase") or "paused", restream=updated,
            )
        except Exception as err:  # noqa: BLE001 - next guard cycle retries
            _LOGGER.log(severity(err), "Could not persist restream state (%s)", type(err).__name__)
    return outcome


async def async_recover_transitions(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    finish_end: Callable[[str, dict[str, Any]], bool] | None = None,
) -> dict[str, list[str]]:
    """Reconcile persisted nonterminal transitions after startup.

    ``finish_end``: goes on with an end that was cut short, on its own time.
    """
    recovered: list[str] = []
    held: list[str] = []
    pending: list[str] = []
    for camera_id in list(await storage.async_get_paused(None) or {}):
        lock = _camera_lock(storage, camera_id)
        if lock.locked():
            # This camera is being changed right now: nothing was cut short.
            continue
        async with lock:
            state = await storage.async_get_paused(camera_id)
            if not state:
                continue
            phase = state.get("phase") or "paused"
            remapped = _remap_identity_snapshot(hass, state)
            if remapped and any(state.get(key) != value for key, value in remapped.items()):
                await _transition(storage, camera_id, phase, **remapped)
                state = await storage.async_get_paused(camera_id)
            if phase in {"pausing", "resuming"} and not _recovery_inputs_ready(
                hass, state
            ):
                # Frigate can finish entity registration after this integration
                # loads. Never rewrite exact-target evidence merely because the
                # dependency is not visible yet; a later owned scheduler tick
                # will retry recovery when the entities arrive.
                pending.append(camera_id)
                continue
            if phase == "pausing":
                await _transition(
                    storage,
                    camera_id,
                    "partial",
                    reason="restart_during_pause",
                    **take_over_known_on(state),
                    updated_at=datetime.now(timezone.utc).isoformat(),
                )
                held.append(camera_id)
            elif phase == "resuming" and asked_again(state):
                # Someone asked for privacy while it ended, and the restart cut both short: it stays on,
                # and the scheduler carries out the request next.
                await _cut_end_gives_way(storage, camera_id, state, **(
                    # The schedule asks again by itself.
                    {"asked_again": None} if state["asked_again"].get("schedule") else {}))
                held.append(camera_id)
                continue
        if phase == "resuming" and finish_end is not None:
            finish_end(camera_id, state)
            held.append(camera_id)
        elif phase == "resuming":
            # Takes the camera lock itself and is safe to repeat (same operation).
            result = await async_resume_camera(
                hass,
                storage,
                camera_id,
                authority=ResumeAuthority.RECOVERY,
                reason="restart_recovery",
                operation_id=state.get("resume_operation_id"),
            )
            (recovered if result.get("resumed") else held).append(camera_id)
    return {"recovered": recovered, "held": held, "pending": pending}


async def async_finish_without_config(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, camera_id: str, state: dict[str, Any]
) -> None:
    """Stop what needs Frigate's configuration as soon as that is there; until then
    the pause is not complete. The camera lock is held."""
    instance = frigate_instance(hass, camera_id)
    if instance.get("config") is None:
        if instance.get("entry_id") and (state.get("phase") or "paused") == "paused":
            await _transition(
                storage, camera_id, "partial", reason="pause_incomplete", last_verified_state="partial",
                restream=state.get("restream") or restream_control.pending(instance))
        return
    names = channels_untried(state)
    if unread := channels_unread(state):
        if (bridge := channel_control.get_bridge(hass)) is not None:
            await bridge.async_ensure(instance.get("prefix"))
        specs = camera_channels(hass, camera_id)
        names += [name for name in unread if specs[name].get("state")]
        if not names and not cut_untried(state):
            if (state.get("phase") or "paused") == "paused":
                await _transition(
                    storage, camera_id, "partial", reason="pause_incomplete", last_verified_state="partial")
            return
    if names:
        outcomes, planned, capabilities, prefix = await _plan_channels(
            hass, camera_id, names, coming_back=_coming_back(state))
        bridge = channel_control.get_bridge(hass)
        updates: dict[str, Any] = {
            "channel_capabilities": {**(state.get("channel_capabilities") or {}), **capabilities},
            "frigate_prefix": state.get("frigate_prefix") or prefix,
        }
        if planned and state.get("phase") == "paused":
            await _transition(storage, camera_id, "partial", reason="pause_incomplete", last_verified_state="partial")
        # Stored first: what is told to go off now is turned on again at the end.
        for name in (None, *planned):
            if name:
                outcome = await channel_control.async_set_channel(hass, planned[name], "off", bridge=bridge, storage=storage)
                planned[name]["confirmed"] = outcome == "confirmed"
                outcomes[name] = "paused" if outcome == "confirmed" else outcome
            await storage.async_update_record(
                camera_id, **updates,
                channel_outcomes={**(state.get("channel_outcomes") or {}), **outcomes},
                channel_set={**(state.get("channel_set") or {}), **deepcopy(planned)})
    await async_reclaim_restream(hass, storage, camera_id)


async def async_finish_ends_on_removal(hass: HomeAssistant, storage: FrigatePrivacyStorage, bridge: Any) -> None:
    """The integration is being removed while privacy ends: nobody is there to finish it later.

    Every "on" that is still missing is sent now. Frigate carries it out in its own time.
    """
    for camera_id, record in (await storage.async_get_paused(None, include_inactive=True) or {}).items():
        manual = restore_cut_short(record)
        if person_asked_again(record) or not manual and record.get("phase") != "resuming":
            continue
        record = {**record, **take_over_known_on(record)}
        with suppress(Exception):  # the camera itself matters more than its stream
            await restream_control.async_restore(hass, record.get("restream"))
        camera = record.get("camera_entity_id")
        for target in [*([camera] if camera and record.get("camera_toggled") else []), *(record.get("switches") or [])]:
            if not _state_unavailable(hass, target):
                await _offer_on(hass, target, None)
        kept = record.get("overridden_channels") or [] if manual else []
        for name, item in (record.get("channel_set") or {}).items():
            if isinstance(item, dict) and item.get("previous") not in {None, item.get("set")} and name not in kept:
                await channel_control.async_set_channel(hass, item, str(item["previous"]), bridge=bridge, timeout=0)


def _recovery_targets(state: dict[str, Any]) -> list[str]:
    """The exact targets an interrupted transition has to find again."""
    if (state.get("phase") or "paused") == "resuming":
        targets = list(state.get("switches") or [])
        camera_expected = state.get("camera_toggled")
    elif state.get("extension"):
        targets = [*(state.get("extension_base_switches") or []), *(state.get("extension_planned_switches") or [])]
        camera_expected = state.get("camera_planned")
    else:
        targets = list(state.get("planned_switches") or [])
        camera_expected = state.get("camera_planned")
    if camera_expected and state.get("camera_entity_id"):
        targets.append(state["camera_entity_id"])
    return list(dict.fromkeys(targets))


def _recovery_inputs_ready(
    hass: HomeAssistant, state: dict[str, Any]
) -> bool:
    """Return whether exact persisted targets are registered and observable."""
    return all(
        hass.states.get(entity_id) is not None
        and _is_frigate_entity(hass, entity_id)
        for entity_id in _recovery_targets(state)
    )


async def _async_settle_old_failed_end(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, camera_id: str, record: dict[str, Any]
) -> dict[str, Any] | None:
    """An end that failed before 6.11.0: what runs now stays on, the update itself turns nothing off.

    That version left the camera alone, so people may have turned it on by hand
    long ago. Everything on: that was the end. A part on: the pause keeps only
    what is still off. Returns None when nothing runs, so all of it is still private.
    """
    owned = list(record.get("switches") or [])
    if record.get("camera_toggled") and record.get("camera_entity_id"):
        owned.append(record["camera_entity_id"])
    owned += _returning_channels(record)
    switches, camera = enforced_targets(record)
    reads = {target: _reads(hass, record, target) for target in dict.fromkeys(
        [*owned, *switches, *([camera] if camera else [])])}
    if None in reads.values():
        return record  # wait until all of it can be read
    # Also what that version did not know as a part of the scope.
    switches, camera = enforced_targets({**record, **complete_scope(hass, camera_id, {**record, "phase": "partial"})})
    reads.update((target, _reads(hass, record, target)) for target in [*switches, *([camera] if camera else [])])
    running = [target for target, value in reads.items() if value == "on"]
    off = [target for target in owned if reads[target] == "off"]
    if not running:
        return None
    if not off:
        await async_dismiss(hass, "resume-failed", camera_id)
        ended = await storage.async_mark_overridden(
            camera_id, on_switches=[target for target in running if not target.startswith("channel:")],
            on_channels=[target.removeprefix("channel:") for target in running if target.startswith("channel:")])
        hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
        fire_public_event(hass, "overridden", camera_id, ended or record, phase="overridden",
                          reason="managed_target_reenabled")
        return ended or record
    suffixes = {item["entity_id"]: item["suffix"].removeprefix("_") for item in _switches_for_base(
        hass, camera_id, ALL_SUFFIXES)}
    names = [target.removeprefix("channel:") for target in off if target.startswith("channel:")]
    camera = record.get("camera_entity_id") if record.get("camera_entity_id") in off else None
    parts = [*(suffixes.get(target) for target in off if target.startswith("switch.")), *names]
    kept = await _transition(
        storage, camera_id, "partial", reason="pause_incomplete", kept_private=True, resume_blocked=True,
        target_identities=record.get("target_identities"), camera_entity_id=record.get("camera_entity_id"),
        stream_type=CUSTOM_SCOPE, extension=False,
        features=[item for item in FEATURES if item in {*parts, *(["audio_detection"] if "audio" in parts else []),
                                                         *(["camera"] if camera else [])}],
        switches=[target for target in off if target.startswith("switch.")], camera_toggled=bool(camera),
        **dict.fromkeys(("preexisting_off", "unknown_prepause", "migrated_unknown", "planned_switches", "failed",
                         "extension_base_switches", "extension_planned_switches", "unavailable", "skipped",
                         "confirmed_off"), []),
        **dict.fromkeys(("camera_preexisting_off", "camera_unknown_prepause", "camera_migrated_unknown",
                         "camera_planned", "camera_failed"), False),
        target_outcomes={target: "paused" for target in off if not target.startswith("channel:")},
        channel_set={name: {**record["channel_set"][name], "confirmed": True} for name in names},
        channel_outcomes=dict.fromkeys(names, "paused"),
        channel_capabilities={name: item for name, item in (record.get("channel_capabilities") or {}).items()
                              if name in names},
        # The stream runs, and it keeps running.
        restream=record.get("restream") if restream_control.owns_streams(record.get("restream")) else {
            "requested": False, "status": "not_applicable", "reason": "left_on"},
    )
    name, left = _record_name(hass, camera_id, record), ", ".join(_target_label(hass, target) for target in off)
    await _async_notify(hass, "resume-failed", camera_id, ("check the camera", "sprawdź kamerę"), (
        f"Turning privacy off for {name} failed before the update. Some of it was turned on since then and stays on. "
        f"This is still off: {left}. To turn it on, turn privacy off once more in the Frigate Privacy card.",
        f"Przed aktualizacją nie udało się wyłączyć prywatności kamery {name}. Część została od tamtej pory włączona "
        f"i zostaje włączona. Nadal wyłączone: {left}. Aby to włączyć, wyłącz prywatność jeszcze raz na karcie "
        "Frigate Privacy.",
    ))
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
    return kept or record


async def async_report_stopped_end(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, camera_id: str, record: dict[str, Any]
) -> None:
    """An end gave way to a request for privacy that never came: it failed like any other.

    The camera lock is held, so nobody is about to take the camera over.
    """
    if (record.get("resume_blocked_reason") != OVERRULED or not record.get("resume_blocked")
            or _wanted_again(storage, camera_id, record) or asked_again(record)):
        return
    await storage.async_update_record(camera_id, resume_blocked_reason="resume_cancelled")
    await _notify_resume_failed(hass, record, {})
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
    fire_public_event(hass, "failed", camera_id, record, phase="error", reason="resume_cancelled")


async def async_supervise_again(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, camera_id: str, state: dict[str, Any], *,
    asked: bool = False, time_is_over: bool = False,
) -> dict[str, Any]:
    """Keep a pause private again that was left alone after a failed end or restart.

    Only when Home Assistant has exactly its stored targets (again): nothing is
    guessed. Records of earlier versions, which left the camera alone, are
    first compared with what is on now, unless someone ``asked`` for privacy
    just now or nobody ever ended it. With ``time_is_over`` such a pause only
    ends, once all of it can be read. The camera lock is held.
    """
    if state.get("phase") != "error" or not state.get("resume_blocked"):
        return state
    remapped = _remap_identity_snapshot(hass, state)
    if remapped is None:
        return state
    found = {**state, **remapped}
    switches, camera = enforced_targets(found)
    if not (switches or camera) or not _persisted_targets_are_valid(
        hass, camera_id, switches, found.get("camera_entity_id"), bool(camera)
    ) or not _identities_match(hass, found.get("target_identities")):
        return state
    # A pause that a restart cut short: nobody asked for its end, so the last word is still "private".
    never_ended = state.get("reason") == "recovery_targets_missing" and state.get("desired_state") == "paused"
    old_failed_end = False
    earlier_version = not (asked or state.get("kept_private"))
    if earlier_version and not never_ended:
        settled = await _async_settle_old_failed_end(hass, storage, camera_id, {**found, **take_over_known_on(found)})
        if settled is not None:
            return settled
        old_failed_end = True
    if never_ended and time_is_over and None in _reads_of(hass, found):
        return state
    outcomes = found.get("target_outcomes") or {}
    kept = await _transition(
        storage, camera_id, "partial", **{
            **remapped, "reason": "pause_incomplete", "resume_blocked": not never_ended, "kept_private": True,
            "target_outcomes": {target: "readback_failed" if outcome == "missing_after_startup" else outcome
                                for target, outcome in outcomes.items()},
            # Said by async_report_private_again once it is true.
            **({"ran_unnoticed": False} if earlier_version and never_ended else {}),
        })
    if old_failed_end:
        # Someone wanted it off, and that version may never have said that it stayed on.
        await _notify_resume_failed(hass, found, {})
        hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
    return kept or state


def _reads_of(hass: HomeAssistant, record: dict[str, Any]) -> list[str | None]:
    """What every entity and channel that a pause keeps off reads as."""
    switches, camera = enforced_targets(record)
    return [_reads(hass, record, target) for target in (
        *switches, *([camera] if camera else []), *(f"channel:{name}" for name in record.get("channel_set") or {}))]


def something_runs(hass: HomeAssistant, record: dict[str, Any]) -> bool:
    return "on" in _reads_of(hass, record)


async def async_report_private_again(
    hass: HomeAssistant, storage: FrigatePrivacyStorage, camera_id: str, record: dict[str, Any]
) -> None:
    """A pause that an earlier version left alone after a restart is complete again: say so if something ran.

    ``ran_unnoticed``: False until something of it was found on, then True, then "said".
    """
    ran = record.get("ran_unnoticed")
    if not isinstance(ran, bool) or record.get("phase") != "paused" or record.get("overridden"):
        return
    await storage.async_update_record(camera_id, ran_unnoticed="said" if ran else None)
    if not ran:
        return
    name = _record_name(hass, camera_id, record)
    await _async_notify(hass, "resume-failed", camera_id, ("privacy is on again", "prywatność znowu włączona"), (
        f"After a restart of Home Assistant, privacy for {name} was not fully on: part of the camera was running. "
        "It is fully on again now. To turn it off, use the Frigate Privacy card.",
        f"Po restarcie Home Assistant prywatność kamery {name} nie działała w pełni: część kamery była włączona. "
        "Prywatność teraz znowu działa w pełni. Aby ją wyłączyć, użyj karty Frigate Privacy.",
    ))


async def async_finalize_recovery_pending(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_ids: list[str],
) -> list[str]:
    """End startup grace without losing exact evidence for missing targets."""
    finalized: list[str] = []
    for camera_id in camera_ids:
        async with _camera_lock(storage, camera_id):
            state = await storage.async_get_paused(camera_id)
            if not state or (state.get("phase") or "paused") not in {
                "pausing",
                "resuming",
            }:
                continue
            missing = [
                entity_id
                for entity_id in _recovery_targets(state)
                if hass.states.get(entity_id) is None
                or not _is_frigate_entity(hass, entity_id)
            ]
            outcomes = dict(state.get("target_outcomes") or {})
            outcomes.update({entity_id: "missing_after_startup" for entity_id in missing})
            await _transition(
                storage,
                camera_id,
                "error",
                reason="recovery_targets_missing",
                recovery_missing_targets=missing,
                # Also the missing ones: they were on, so they are turned on
                # again once they are back and the pause ends.
                **take_over_known_on(state),
                target_outcomes=outcomes,
                resume_blocked=True,
                kept_private=True,
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
            finalized.append(camera_id)
    return finalized


def _switches_for_base(
    hass: HomeAssistant, base: str, suffixes: tuple[str, ...], groups: dict[str, dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    switches = []
    group = (_identity_groups(hass) if groups is None else groups).get(base)
    if group:
        for suffix in suffixes:
            normalized = "_audio_detection" if suffix == "_audio" else suffix
            entity_id = group["switches"].get(normalized)
            if not entity_id or any(item["entity_id"] == entity_id for item in switches):
                continue
            state = hass.states.get(entity_id)
            if state:
                switches.append({"entity_id": entity_id, "suffix": normalized, "state": state.state, "name": state.attributes.get("friendly_name") or entity_id})
        return switches
    if not _base_ownership_valid(hass, base):
        return switches
    for suffix in suffixes:
        entity_id = f"switch.{base}{suffix}"
        state = hass.states.get(entity_id)
        if state is None or not _is_frigate_entity(hass, entity_id):
            continue
        switches.append(
            {
                "entity_id": entity_id,
                "suffix": suffix,
                "state": state.state,
                "name": state.attributes.get("friendly_name") or entity_id,
            }
        )
    return switches


def _camera_name(hass: HomeAssistant, cam_entity: str | None, base: str) -> str:
    state = hass.states.get(cam_entity) if cam_entity else None
    if state is not None:
        return state.attributes.get("friendly_name") or cam_entity or base
    return base.replace("_", " ").title()


def _state_unavailable(hass: HomeAssistant, entity_id: str) -> bool:
    state = hass.states.get(entity_id)
    return state is None or state.state in UNAVAILABLE_STATES


def _actual_state_snapshot(
    hass: HomeAssistant, entity_ids: list[str]
) -> dict[str, str | None]:
    """Return a redaction-safe current state snapshot for exact targets."""
    return {
        entity_id: (state.state if (state := hass.states.get(entity_id)) else None)
        for entity_id in entity_ids
    }


def _target_identities(hass: HomeAssistant, targets: list[str]) -> dict[str, list[str]]:
    """Persist registry identity to prevent restoration to replacement entities."""
    identities = {}
    for entity_id in targets:
        entry = er.async_get(hass).async_get(entity_id)
        if entry:
            values = [getattr(entry, key, None) for key in ("config_entry_id", "unique_id", "device_id")]
            if any(values):
                identities[entity_id] = values
    return identities


def _remap_identity_snapshot(hass: HomeAssistant, state: dict[str, Any]) -> dict[str, Any] | None:
    """Resolve only uniquely matching registry identities; never accept replacement."""
    identities = state.get("target_identities")
    if not identities:
        return {} if identities is None or identities == {} else None
    if not isinstance(identities, dict):
        return None
    available = [*hass.states.async_entity_ids("switch"), *hass.states.async_entity_ids("camera")]
    mapping = {}
    for old, identity in identities.items():
        if not isinstance(old, str) or not isinstance(identity, list) or len(identity) != 3:
            return None
        if _is_frigate_entity(hass, old) and _target_identities(hass, [old]).get(old) != identity:
            return None
        matches = [entity for entity in available if _is_frigate_entity(hass, entity) and _target_identities(hass, [entity]).get(entity) == identity]
        if len(matches) != 1 or matches[0].split(".", 1)[0] != old.split(".", 1)[0]:
            return None
        mapping[old] = matches[0]
    if len(set(mapping.values())) != len(mapping):
        return None
    fields = ("camera_entity_id", "switches", "planned_switches", "preexisting_off", "unknown_prepause", "migrated_unknown", "unknown_left_off", "unavailable", "failed", "skipped", "extension_base_switches", "extension_planned_switches", "overridden_switches", "check_after_end", "returning", "confirmed_off", "maybe_on", "target_outcomes", "resume_target_outcomes", "last_verified_actual_state")
    def replace(value):
        if isinstance(value, str):
            return mapping.get(value, value)
        if isinstance(value, list):
            return [replace(item) for item in value]
        if isinstance(value, dict):
            return {mapping.get(key, key): replace(item) for key, item in value.items()}
        return value
    updates = {field: replace(state[field]) for field in fields if field in state}
    updates["target_identities"] = {mapping[old]: identity for old, identity in identities.items()}
    return updates


def _identities_match(hass: HomeAssistant, identities: Any) -> bool:
    if identities is None:  # Records predating identity snapshots.
        return True
    if not isinstance(identities, dict):
        return False
    return all(_target_identities(hass, [entity_id]).get(entity_id) == identity
               for entity_id, identity in identities.items())


def _persisted_targets_are_valid(
    hass: HomeAssistant,
    camera_id: str,
    switches: Any,
    camera_entity: Any,
    camera_toggled: bool,
) -> bool:
    """Fail closed when persisted control evidence contains unrelated targets."""
    if not isinstance(switches, list) or not all(isinstance(entity, str) for entity in switches):
        return False
    groups = _identity_groups(hass)
    matching = [group for key, group in groups.items() if (key == camera_id or _logical_camera_token(group["logical"]) == camera_id or f'{_identity_qualifier(group["entry"])}:{_logical_camera_token(group["logical"])}' == camera_id or camera_id in {camera_base(entity) for entity in [*group["switches"].values(), *([group["camera"]] if group["camera"] else [])]}) and set(switches or []).issubset(set(group["switches"].values())) and (not camera_entity or camera_entity == group["camera"])]
    if len(matching) == 1:
        return bool(isinstance(switches, list) and len(set(switches)) == len(switches) and all(_is_frigate_entity(hass, entity) for entity in switches) and (not camera_toggled or camera_entity and _is_frigate_entity(hass, camera_entity)))
    if not _base_ownership_valid(hass, camera_id):
        return False
    if not isinstance(switches, list) or not all(
        isinstance(entity_id, str) for entity_id in switches
    ):
        return False
    allowed = {f"switch.{camera_id}{suffix}" for suffix in ALL_SUFFIXES}
    if len(set(switches)) != len(switches):
        return False
    if any(
        entity_id not in allowed or not _is_frigate_entity(hass, entity_id)
        for entity_id in switches
    ):
        return False
    if not camera_toggled:
        return camera_entity is None or camera_entity == f"camera.{camera_id}"
    return bool(
        camera_entity == f"camera.{camera_id}"
        and _is_frigate_entity(hass, camera_entity)
    )


def _camera_is_enabled(hass: HomeAssistant, entity_id: str) -> bool:
    """Frigate off=idle/features 0, on=streaming; honor ON_OFF cameras too."""
    state = hass.states.get(entity_id)
    if state is None or state.state in {*UNAVAILABLE_STATES, "off"}:
        return False
    if state.state in {"streaming", "recording", "on"}:
        return True
    return bool(
        state.state == "idle"
        and int(state.attributes.get("supported_features") or 0)
        & CAMERA_FEATURE_ON_OFF
    )


async def _restore_pause_after_failed_resume(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    switches: list[str],
    camera_entity: str | None,
    *,
    context: Any | None,
) -> dict[str, Any]:
    failed: list[str] = []
    outcomes: dict[str, str] = {}
    for entity_id in switches:
        try:
            await async_turn_off(hass, storage, entity_id, context)
            state = hass.states.get(entity_id)
            if state is not None and state.state == "off":
                outcomes[entity_id] = "repaused"
            else:
                outcomes[entity_id] = "re_pause_readback_failed"
                failed.append(entity_id)
        except asyncio.CancelledError:
            outcomes[entity_id] = "re_pause_cancelled"
            failed.append(entity_id)
        except Exception as err:  # noqa: BLE001
            _LOGGER.log(severity(err), "Fail-safe re-pause failed (%s)", type(err).__name__)
            outcomes[entity_id] = "re_pause_service_failed"
            failed.append(entity_id)
    if camera_entity:
        try:
            await async_turn_off(hass, storage, camera_entity, context)
            if await _confirm_camera_disabled(hass, camera_entity):
                outcomes[camera_entity] = "repaused"
            else:
                outcomes[camera_entity] = "re_pause_readback_failed"
                failed.append(camera_entity)
        except asyncio.CancelledError:
            outcomes[camera_entity] = "re_pause_cancelled"
            failed.append(camera_entity)
        except Exception as err:  # noqa: BLE001
            _LOGGER.log(
                severity(err),
                "Fail-safe camera stream re-pause failed (%s)",
                type(err).__name__,
            )
            outcomes[camera_entity] = "re_pause_service_failed"
            failed.append(camera_entity)
    targets = [*switches, *([camera_entity] if camera_entity else [])]
    return {
        "failed": list(dict.fromkeys(failed)),
        "outcomes": outcomes,
        "actual": _actual_state_snapshot(hass, targets),
    }


async def _await_cleanup(coro: Any) -> Any:
    """Finish a fail-safe cleanup despite repeated caller cancellation."""
    task = asyncio.create_task(coro)
    while True:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done():
                return task.result()
            continue


async def _hold_fail_safe(
    hass: HomeAssistant,
    storage: FrigatePrivacyStorage,
    camera_id: str,
    paused: dict[str, Any],
    decision: dict[str, Any],
    *,
    evidence: dict[str, Any],
    channels: list[str] | None = None,
    source: str | None = None,
) -> None:
    """The end failed: say so, and keep the camera private like any pause that is not complete."""
    try:
        record = await storage.async_get_paused(camera_id) or paused
        await storage.async_mark_resume_blocked(
            camera_id,
            reason=str(decision["reason"]),
            failed=decision["failed"],
            unavailable=decision["unavailable"],
        )
        await _transition(storage, camera_id, "partial", **evidence, **kept_after_failed_end(
            record, evidence.get("resume_target_outcomes") or {}, channels or []))
    except Exception as err:  # noqa: BLE001 - persisted resuming intent remains
        _LOGGER.log(severity(err, logging.ERROR), "Could not persist fail-safe evidence (%s)", type(err).__name__)
    if decision["reason"] == OVERRULED:
        return  # privacy is about to be complete again
    await _notify_resume_failed(hass, paused, decision)
    hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
    fire_public_event(hass, "failed", camera_id, paused, phase="error",
                      source=source, reason=str(decision.get("reason")))


async def _notify_resume_failed(
    hass: HomeAssistant, paused: dict[str, Any], decision: dict[str, Any]
) -> None:
    camera_id = str(paused.get("camera_id") or "unknown")
    name = _record_name(hass, camera_id, paused)
    targets = ", ".join(_target_label(hass, item) for item in dict.fromkeys(
        [*(decision.get("failed") or []), *(decision.get("unavailable") or [])]))
    english, polish = f" No answer from: {targets}." if targets else "", f" Brak odpowiedzi: {targets}." if targets else ""
    await _async_notify(hass, "resume-failed", camera_id, ("privacy did not end", "prywatność nadal trwa"), (
        f"Privacy for {name} could not be turned off.{english} Check the camera in the Frigate Privacy card and "
        "try again.",
        f"Nie udało się wyłączyć prywatności kamery {name}.{polish} Sprawdź kamerę na karcie Frigate Privacy i "
        "spróbuj ponownie.",
    ))


def _resume_source(authority: ResumeAuthority, context: Any | None, record: dict[str, Any] | None) -> str:
    """Who ended privacy: the schedule, the calling user/automation, or the pause owner."""
    if authority is ResumeAuthority.SCHEDULE:
        return "schedule"
    if authority is ResumeAuthority.ADMIN:
        return context_source(context)
    return record_source(record)


def _resume_result(
    camera_id: str,
    resumed: bool,
    decision: dict[str, Any],
    automatic: bool,
    *,
    phase: str,
    operation_id: str | None = None,
) -> dict[str, Any]:
    return {
        "camera_id": camera_id,
        "resumed": resumed,
        "phase": phase,
        "operation_id": operation_id,
        "automatic": automatic,
        "fail_safe": not resumed,
        "decision": decision,
    }
