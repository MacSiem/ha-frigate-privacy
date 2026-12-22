"""Keep an active pause honest across Frigate restarts and profile changes.

Frigate does not persist runtime notifications or live audio transcription
across its own restart, and a Frigate restart or profile switch can re-enable
the camera or its features. While Frigate is unavailable the pause is reported
as partial. When Frigate is back online (or after a profile change) the pause
is re-applied and read back; only a complete readback returns it to paused.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from .channels import async_set_channel, current_value, get_bridge
from .commands import async_turn_off
from .const import EVENT_STATE_CHANGED, NON_PERSISTENT_CHANNELS
from . import restream as restream_control
from .control import (
    UNAVAILABLE_STATES,
    async_reclaim_restream,
    _camera_enabled_topic,
    _camera_is_enabled,
    _camera_lock,
    _confirm_camera_disabled,
    _confirm_state,
    _fresh_mqtt_value,
    _transition,
    frigate_instance,
    something_runs,
)
from .scope import adopt_unknown_targets, after_reapply, cut_missing, enforced_targets, incomplete, never_off, severity
from .status import fire_public_event

_LOGGER = logging.getLogger(__name__)

INTERRUPTIBLE_PHASES = {"paused", "partial"}
# After a Frigate restart the HA camera entity can stay unavailable for a few
# seconds; an incomplete re-apply is retried a bounded number of times.
REAPPLY_RETRY_DELAY = 15.0
REAPPLY_RETRY_ATTEMPTS = 4
# go2rtc can restart on its own (watchdog) without Frigate going offline, so
# an active restream cut is also checked on this interval.
RESTREAM_CHECK_SECONDS = 30
RESTREAM_OUTCOMES = {"verified": "verified", "reapplied": "reapplied",
                     "unavailable": "unavailable", "failed": "readback_failed"}


class FrigateRestartGuard:
    """React to ``<prefix>/available`` and ``<prefix>/profile/state`` changes."""

    def __init__(self, hass: Any, storage: Any, bridge: Any) -> None:
        self.hass = hass
        self.storage = storage
        self.bridge = bridge
        self._tasks: set[asyncio.Task] = set()
        self._retries: dict[str, asyncio.TimerHandle] = {}
        self._restream_task: asyncio.Task | None = None
        self._restream_unsub: Any = None
        self._remove = bridge.add_listener(self._on_message)

    def _track(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _cancel_retry(self, prefix: str) -> None:
        handle = self._retries.pop(prefix, None)
        if handle is not None:
            handle.cancel()

    def _schedule_retry(self, prefix: str, reason: str, attempt: int) -> None:
        """Retry an incomplete re-apply later; retries touch only still-interrupted pauses."""
        self._cancel_retry(prefix)
        if attempt >= REAPPLY_RETRY_ATTEMPTS:
            return

        def fire() -> None:
            self._retries.pop(prefix, None)
            self._track(self.async_reapply(prefix, reason, only_interrupted=True, attempt=attempt + 1))

        self._retries[prefix] = asyncio.get_running_loop().call_later(REAPPLY_RETRY_DELAY, fire)

    def _on_message(self, prefix: str, kind: str, value: str, previous: str | None, first: bool) -> None:
        coro = None
        if kind == "available":
            if first:
                # Startup: finish a re-apply that an HA restart interrupted.
                if value == "online":
                    coro = self.async_reapply(prefix, "frigate_restarted", only_interrupted=True)
            elif value != previous:
                from .hard_stop import frigate_down_on_purpose  # noqa: PLC0415
                offline_reason = ("frigate_hard_stop" if frigate_down_on_purpose(self.hass)
                                  else "frigate_unavailable")
                coro = (self.async_reapply(prefix, "frigate_restarted") if value == "online"
                        else self.async_interrupt(prefix, offline_reason))
        elif kind == "profile" and not first and value != previous:
            coro = self._async_profile_changed(prefix)
        if coro is None:
            return
        self._track(coro)

    async def _async_profile_changed(self, prefix: str) -> None:
        await self.async_interrupt(prefix, "profile_changed")
        await self.async_reapply(prefix, "profile_changed")

    async def _records(self, prefix: str) -> list[str]:
        records = await self.storage.async_get_paused(None) or {}
        matches = []
        for camera_id, record in records.items():
            if (record.get("phase") or "paused") not in INTERRUPTIBLE_PHASES:
                continue
            record_prefix = record.get("frigate_prefix") or frigate_instance(self.hass, camera_id).get("prefix")
            if record_prefix == prefix:
                matches.append(camera_id)
        return matches

    async def async_interrupt(self, prefix: str, reason: str) -> list[str]:
        """Report every active pause of this Frigate instance as partial."""
        self._cancel_retry(prefix)
        interrupted = []
        for camera_id in await self._records(prefix):
            async with _camera_lock(self.storage, camera_id):
                record = await self.storage.async_get_paused(camera_id)
                if not record or (record.get("phase") or "paused") not in INTERRUPTIBLE_PHASES:
                    continue
                now = datetime.now(timezone.utc).isoformat()
                updated = await _transition(
                    self.storage, camera_id, "partial",
                    reason=reason, interruption=reason, interrupted_at=now,
                    interrupted_from=record.get("interrupted_from") or record.get("phase") or "paused",
                    reason_before_interruption=(record.get("reason_before_interruption")
                                                if record.get("interrupted_from") else record.get("reason")),
                    updated_at=now,
                )
            self.hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
            fire_public_event(self.hass, "partial", camera_id, updated or record, phase="partial", reason=reason)
            interrupted.append(camera_id)
        return interrupted

    async def async_reapply(
        self, prefix: str, reason: str, *, only_interrupted: bool = False, attempt: int = 0
    ) -> dict[str, str]:
        """Re-apply and read back every target of active pauses on this instance."""
        phases: dict[str, str] = {}
        unfinished = False
        for camera_id in await self._records(prefix):
            async with _camera_lock(self.storage, camera_id):
                record = await self.storage.async_get_paused(camera_id)
                if not record or (record.get("phase") or "paused") not in INTERRUPTIBLE_PHASES:
                    continue
                if only_interrupted and not (record.get("interruption") or record.get("interrupted_from")):
                    continue
                outcomes, channel_outcomes, ok = await self._reapply_record(record, prefix)
                unfinished = unfinished or not ok
                prior = record.get("interrupted_from") or record.get("phase") or "paused"
                kept = record.get("reason_before_interruption") if record.get("interrupted_from") else record.get("reason")
                updates = await self._settled(camera_id, record, outcomes, channel_outcomes)
                if ok and not incomplete({**record, **updates}):
                    prior = "paused"  # what was missing before is off now as well
                phase = "paused" if ok and prior == "paused" else "partial"
                now = datetime.now(timezone.utc).isoformat()
                # A failed re-apply keeps the pre-interruption facts so a later
                # complete readback can return the pause to its earlier phase.
                updated = await _transition(
                    self.storage, camera_id, phase,
                    **updates,
                    reason=None if phase == "paused" else (kept or "pause_incomplete") if ok else reason,
                    interruption=None,
                    interrupted_from=None if ok else prior,
                    reason_before_interruption=None if ok else kept,
                    last_interruption={"reason": reason, "at": now, "confirmed": ok},
                    reapply_outcomes=outcomes,
                    last_verified_state=phase,
                    observed_at=now, updated_at=now,
                )
            self.hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
            fire_public_event(self.hass, "paused" if phase == "paused" else "partial", camera_id,
                              updated or record, phase=phase,
                              reason=None if phase == "paused" else reason)
            phases[camera_id] = phase
        if unfinished:
            self._schedule_retry(prefix, reason, attempt)
        else:
            self._cancel_retry(prefix)
        return phases

    async def async_reenforce(
        self, camera_id: str, reason: str, *, allow_interrupted: bool = False
    ) -> str | None:
        """Turn the targets of one active pause off again after an HA restart.

        Returns ``paused`` when every target is confirmed off, ``partial`` when
        a target could not be turned off (the pause stays active), ``pending``
        while a target is still unavailable (the record is left untouched and
        the scheduler checks again), or ``None`` when the camera has no active
        pause to keep.

        ``allow_interrupted`` lets the scheduler keep re-applying a pause that
        an earlier failed attempt left interrupted (``partial`` with
        ``interrupted_from``); a complete readback returns it to its earlier
        phase. The scheduler owns the backoff then (6.11.0 QA, D6).
        """
        async with _camera_lock(self.storage, camera_id):
            record = await self.storage.async_get_paused(camera_id)
            phase_before = (record or {}).get("phase") or "paused"
            interrupted = bool(record and (record.get("interruption") or record.get("interrupted_from")))
            if (
                not record
                or phase_before not in INTERRUPTIBLE_PHASES
                or record.get("overridden")
                or (interrupted and not allow_interrupted)
            ):
                return None
            prefix = record.get("frigate_prefix") or frigate_instance(self.hass, camera_id).get("prefix")
            # Finishing an incomplete pause concerns only what never went off:
            # anything else that is on now was turned on by someone meanwhile,
            # and the next check judges that.
            only = never_off(record) if reason == "pause_incomplete" and not interrupted else None
            if record.get("ran_unnoticed") is False and something_runs(self.hass, record):
                record = await self.storage.async_update_record(camera_id, ran_unnoticed=True) or record
            outcomes, channel_outcomes, ok = await self._reapply_record(record, prefix, only)
            problems = {value for value in outcomes.values() if value not in {"verified", "reapplied"}}
            problems.update(value for value in channel_outcomes.values() if value != "paused")
            if not ok and problems <= {"unavailable"}:
                # Not proof of anything yet: keep the pause exactly as stored.
                return "pending"
            reapplied = any(value == "reapplied" for value in outcomes.values())
            settled = await self._settled(camera_id, record, outcomes, channel_outcomes)
            finished = ok and not incomplete({**record, **settled})
            if ok and not reapplied and not interrupted and not (finished and phase_before != "paused"):
                if settled := {key: value for key, value in settled.items() if record.get(key) != value}:
                    await self.storage.async_update_record(camera_id, **settled)
                return phase_before
            prior = record.get("interrupted_from") or phase_before
            kept = record.get("reason_before_interruption") if record.get("interrupted_from") else record.get("reason")
            if finished:
                prior, kept = "paused", None  # what was missing before is off now as well
            phase = prior if ok else "partial"
            # A pause that was incomplete all along was not interrupted.
            cut_short = not ok and (interrupted or reason != "pause_incomplete")
            now = datetime.now(timezone.utc).isoformat()
            updates: dict[str, Any] = {
                **settled,
                "reason": kept if ok else reason,
                "interrupted_from": prior if cut_short else None,
                "reason_before_interruption": kept if cut_short else None,
                "last_interruption": {"reason": reason, "at": now, "confirmed": ok},
                "reapply_outcomes": outcomes,
                "last_verified_state": phase,
                "observed_at": now, "updated_at": now,
            }
            if ok:
                updates["interruption"] = None
            updated = await _transition(self.storage, camera_id, phase, **updates)
        self.hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
        if phase != phase_before:
            fire_public_event(self.hass, "paused" if phase == "paused" else "partial", camera_id,
                              updated or record, phase=phase,
                              reason=None if phase == "paused" else reason)
            if prefix and not ok and not allow_interrupted:
                self._schedule_retry(prefix, reason, 0)
        return phase

    async def _settled(
        self, camera_id: str, record: dict[str, Any], outcomes: dict[str, str], channel_outcomes: dict[str, str]
    ) -> dict[str, Any]:
        """What the readback of a re-apply says about the stored targets, channels and restream."""
        current = await self.storage.async_get_paused(camera_id) or record  # the restream part was saved meanwhile
        channel_set = {
            name: {**item, "confirmed": True} if channel_outcomes.get(name) == "paused" and isinstance(item, dict) else item
            for name, item in (record.get("channel_set") or {}).items()
        }
        if not cut_missing(current):
            # Cut by now, or known to be impossible, as in a pause that knew it from the start.
            outcomes = {**outcomes, restream_control.TARGET: "verified"}
        return {
            **after_reapply(record, outcomes),
            "channel_outcomes": {**(record.get("channel_outcomes") or {}), **channel_outcomes},
            **({"channel_set": channel_set} if channel_set else {}),
            **({"restream": current["restream"]} if current.get("restream") is not None else {}),
        }

    async def _note_was_on(self, record: dict[str, Any], target: str) -> None:
        """Nobody knew yet whether ``target`` was on before the pause: it was, and that is stored
        before it goes off. Later, also after a stop in the middle, it just reads as off."""
        camera_id = str(record.get("camera_id") or "")
        stored = await self.storage.async_get_paused(camera_id) or record
        if updates := adopt_unknown_targets(stored, {target: "pending"}):
            await self.storage.async_update_record(camera_id, **updates)

    async def _reapply_record(
        self, record: dict[str, Any], prefix: str | None = None, only: set[str] | None = None
    ) -> tuple[dict[str, str], dict[str, str], bool]:
        """Turn the targets off and read them back; with ``only``, leave others that are on alone."""
        hass = self.hass
        outcomes: dict[str, str] = {}
        channel_outcomes: dict[str, str] = {}
        # The whole scope of the pause, also targets that were off before it
        # (owner decision 21.12, 6.11.0 D7).
        switches, camera = enforced_targets(record)
        unknown = set(record.get("unknown_prepause") or [])
        if camera and record.get("camera_unknown_prepause") and (
            (cam_state := hass.states.get(camera)) is None or cam_state.state in UNAVAILABLE_STATES
        ):
            camera = None  # never seen yet: nothing to take over or confirm
        if camera:
            state = hass.states.get(camera)
            if state is None or state.state in UNAVAILABLE_STATES:
                # The HA Frigate camera is unavailable while Frigate reports no
                # frames. Frigate's own enabled/state, published after it came
                # back online, is then the proof that the camera stays disabled.
                prefix = record.get("frigate_prefix") or prefix
                topic = _camera_enabled_topic(hass, str(record.get("camera_id") or ""), prefix)
                online = self.bridge.sequence(f"{prefix}/available") if prefix and hasattr(self.bridge, "sequence") else None
                fresh = _fresh_mqtt_value(hass, topic, online, self.bridge) if online else None
                outcomes[camera] = "verified" if fresh == "off" else "unavailable"
            elif _camera_is_enabled(hass, camera) and only is not None and camera not in only:
                outcomes[camera] = "turned_on"
            elif _camera_is_enabled(hass, camera):
                try:
                    await self._note_was_on(record, camera)
                    await async_turn_off(hass, self.storage, camera)
                    outcomes[camera] = "reapplied" if await _confirm_camera_disabled(hass, camera) else "readback_failed"
                except Exception as err:  # noqa: BLE001 - reported as partial
                    _LOGGER.log(severity(err), "Re-apply of a managed camera failed (%s)", type(err).__name__)
                    outcomes[camera] = "service_failed"
            else:
                outcomes[camera] = "verified"
        for entity_id in switches:
            state = hass.states.get(entity_id)
            if state is None or state.state in UNAVAILABLE_STATES:
                if entity_id in unknown:
                    continue  # unavailable since before the pause: reported by the pause itself
                outcomes[entity_id] = "unavailable"
            elif state.state == "off":
                outcomes[entity_id] = "verified"
            elif only is not None and entity_id not in only:
                outcomes[entity_id] = "turned_on"
            else:
                try:
                    await self._note_was_on(record, entity_id)
                    await async_turn_off(hass, self.storage, entity_id)
                    outcomes[entity_id] = "reapplied" if await _confirm_state(hass, entity_id, "off") else "readback_failed"
                except Exception as err:  # noqa: BLE001
                    _LOGGER.log(severity(err), "Re-apply of a managed target failed (%s)", type(err).__name__)
                    outcomes[entity_id] = "service_failed"
        bridge = get_bridge(hass)
        for name, item in (record.get("channel_set") or {}).items():
            if not isinstance(item, dict):
                continue
            if (only is not None and f"channel:{name}" not in only
                    and current_value(hass, item, bridge) not in {None, item.get("set")}):
                channel_outcomes[name] = "turned_on"
                continue
            # Non-persistent channels revert on a Frigate restart while their
            # retained MQTT state may still show the old value: always re-send.
            if name not in NON_PERSISTENT_CHANNELS and current_value(hass, item, bridge) == item.get("set"):
                channel_outcomes[name] = "paused"
                continue
            result = await async_set_channel(hass, item, str(item.get("set")), bridge=bridge, storage=self.storage)
            channel_outcomes[name] = "paused" if result == "confirmed" else result
        if record.get("camera_id"):
            outcome = await async_reclaim_restream(hass, self.storage, str(record["camera_id"]))
            if outcome in RESTREAM_OUTCOMES:
                outcomes[restream_control.TARGET] = RESTREAM_OUTCOMES[outcome]
        ok = all(value in {"verified", "reapplied"} for value in outcomes.values()) and all(
            value == "paused" for value in channel_outcomes.values()
        )
        return outcomes, channel_outcomes, ok

    def async_start_restream_watch(self) -> None:
        """Check active restream cuts every RESTREAM_CHECK_SECONDS and once now.

        ``tick`` is an event-loop callback: without ``@callback`` Home
        Assistant runs a plain function from ``async_track_time_interval`` in
        its executor, where no task can be created (6.11.0 QA, D1).
        """
        from homeassistant.core import callback  # noqa: PLC0415
        from homeassistant.helpers.event import async_track_time_interval  # noqa: PLC0415
        from datetime import timedelta  # noqa: PLC0415

        @callback
        def tick(_now: Any = None) -> None:
            if self._restream_task is not None and not self._restream_task.done():
                return
            self._restream_task = self._background(self._async_restream_tick(), "fp_restream_check")

        self._restream_unsub = async_track_time_interval(
            self.hass, tick, timedelta(seconds=RESTREAM_CHECK_SECONDS)
        )
        tick()

    def _background(self, coro: Any, name: str) -> asyncio.Task:
        """An owned task on the event loop, cancelled on unload."""
        create = getattr(self.hass, "async_create_background_task", None)
        task = create(coro, name) if callable(create) else asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _async_restream_tick(self) -> None:
        try:
            # Frigate's configuration or MQTT may have come after the start.
            await self.bridge.async_start()
            await self.async_check_restream()
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - the next tick retries
            _LOGGER.log(severity(err), "Frigate Privacy restream check failed (%s)", type(err).__name__)

    async def async_check_restream(self) -> dict[str, str]:
        """Keep cuts of active pauses; restore cuts left behind by ended pauses."""
        results: dict[str, str] = {}
        try:
            records = await self.storage.async_get_paused(None, include_inactive=True) or {}
        except TypeError:  # small unit-test doubles
            records = await self.storage.async_get_paused(None) or {}
        for camera_id, record in records.items():
            state = record.get("restream") if isinstance(record, dict) else None
            if not isinstance(state, dict) or not state.get("requested"):
                continue
            active = record.get("active", True)
            if active and not (restream_control.owns_streams(state) or state.get("status") == "restored"):
                continue
            if not active and not restream_control.owns_streams(state):
                continue
            changed = False
            if _camera_lock(self.storage, camera_id).locked():
                continue  # being changed right now; it must not hold up the other cameras
            async with _camera_lock(self.storage, camera_id):
                if active:
                    outcome = await async_reclaim_restream(self.hass, self.storage, camera_id)
                    changed = outcome in {"reapplied", "restored", "failed", "restore_failed"}
                    if outcome == "reapplied":
                        _LOGGER.info("Frigate Privacy cut a returned restream again")
                else:
                    # An ended pause never has its stream cut again; it is only
                    # restored (go2rtc answers) or closed (Frigate recreated it).
                    outcome, changed = await self._restore_orphan(camera_id)
            results[camera_id] = outcome
            if changed:
                self.hass.bus.async_fire(EVENT_STATE_CHANGED, {"camera_id": camera_id})
        return results

    async def _restore_orphan(self, camera_id: str) -> tuple[str, bool]:
        """A pause ended (resume while go2rtc was unreachable, override, identity
        change) while the restream was cut: restore it, never cut it again.

        Returns the restream status and whether the stored record changed.
        """
        getter = getattr(self.storage, "async_get_record", None)
        record = await getter(camera_id) if getter else None
        if not record or record.get("active", True):
            return "none", False
        state = record.get("restream")
        if not restream_control.owns_streams(state):
            return "none", False
        updated = await restream_control.async_restore(self.hass, state)
        before = {key: value for key, value in state.items() if key != "verified_at"}
        after = {key: value for key, value in (updated or {}).items() if key != "verified_at"}
        changed = before != after
        if changed:
            await self.storage.async_update_record(camera_id, restream=updated)
        status = (updated or {}).get("status")
        if status == "restored":
            _LOGGER.info("Frigate Privacy restored a restream left cut by an ended pause")
        elif status == "restore_failed" and changed:
            _LOGGER.warning("Frigate Privacy could not restore a restream yet; it retries")
        return str(status or "none"), changed

    async def async_stop(self) -> None:
        self._remove()
        unsub = getattr(self, "_restream_unsub", None)
        if unsub is not None:
            unsub()
            self._restream_unsub = None
        for prefix in list(self._retries):
            self._cancel_retry(prefix)
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
