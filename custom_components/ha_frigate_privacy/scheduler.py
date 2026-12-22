"""Server-side schedule application for Frigate Privacy."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_change,
)

from .channels import current_value, get_bridge
from .commands import commands
from .const import DATA_RECOVERY_READY, DOMAIN, EVENT_STATE_CHANGED
from .control import (
    ResumeAuthority,
    async_answer_asked_again,
    async_check_after_end,
    async_dismiss,
    async_finalize_recovery_pending,
    async_notify_override,
    async_pause_cameras,
    async_finish_without_config,
    async_recover_transitions,
    async_report_private_again,
    async_report_stopped_end,
    async_restore_after_override,
    async_note_user_off,
    async_note_user_on,
    async_supervise_again,
    async_resume_camera,
    complete_scope,
    discover_frigate_cameras,
    seen_off,
    seen_on,
    still_waits,
)
from .failsafe import decide_manual_override
from .orders import note_turned_on
from .scope import (
    asked_at, can_finish, channels_unread, config_missing, cut_untried, enforced_targets, full_scope,
    never_off, person_asked_again, restore_cut_short, returning_targets, severity,
)
from .status import fire_public_event, notify_record_changed
from .storage import FrigatePrivacyStorage

_LOGGER = logging.getLogger(__name__)
RECOVERY_ENTITY_GRACE = timedelta(seconds=30)
# After Home Assistant starts, and after a managed Frigate entity comes back
# from unavailable, the entity first reports its integration default (a Frigate
# camera says ``streaming``) until Frigate's MQTT state arrives. Inside this
# window a re-enabled target is re-enforced instead of ending the pause.
TARGET_SETTLE = timedelta(seconds=120)
# A target turned on without a Home Assistant user behind it (Frigate UI, MQTT,
# a delayed echo of the integration's own command) ends a pause only when it is
# still on this long after the change (owner decision 21.12, 6.11.0 QA D8).
ON_STABLE = timedelta(seconds=10)
EVENT_CALL_SERVICE = "call_service"  # homeassistant.const.EVENT_CALL_SERVICE
# Re-apply of a pause whose targets were never read back off in this run.
REAPPLY_RETRY_FIRST = timedelta(seconds=15)
REAPPLY_RETRY_MAX = timedelta(minutes=5)
_UNAVAILABLE_STATES = {"unavailable", "unknown"}
# Any other request that changes a pause changes at least one of these.
_VERIFY_KEYS = ("phase", "generation", "started_at", "asked_at", "updated_at", "verifying_targets")


class FrigatePrivacyScheduler:
    """Apply privacy schedules once per minute and after HA starts."""

    def __init__(
        self, hass: HomeAssistant, storage: FrigatePrivacyStorage
    ) -> None:
        """Initialize scheduler."""
        self.hass = hass
        self.storage = storage
        self._unsub_time = None
        self._unsub_start = None
        self._unsub_states = None
        self._watched_targets: frozenset[str] = frozenset()
        # Readbacks stored at or after this moment were made in this run.
        self._run_started = datetime.now(timezone.utc)
        # Managed targets turned on by a Home Assistant user (6.11.0 QA, D8),
        # targets on without one since when, those of them that only carry the
        # context of the integration's own command, and targets just back from
        # unavailable. Who sent which command: ``commands``.
        self._user_on: set[str] = set()
        self._on_since: dict[str, datetime] = {}
        self._echoes: set[str] = set()
        self._from_unavailable: set[str] = set()
        # Targets seen on since the last check of their pause (see seen_on).
        self._came_on: set[str] = set()
        self._unsub_calls = None
        self._unsub_stop = None
        self._stable_unsub = None
        self._stable_at: datetime | None = None
        self._tick_lock = asyncio.Lock()
        self._owned_tasks: set[asyncio.Task] = set()
        self._deadline_unsubs: dict[str, tuple[str, Any]] = {}
        self._recovery_grace_until: datetime | None = None
        self._recovery_grace_unsub = None
        self._settle_until: datetime | None = None
        self._settling_targets: dict[str, datetime] = {}
        self._settle_unsub = None
        self._settle_at: datetime | None = None
        # A pause can end as a "manual override" only after this run has read
        # every one of its targets back off (6.11.0 QA, O1): camera id ->
        # started_at of the pause that was confirmed. Until then an "on"
        # target is re-applied with backoff, never treated as a user action.
        self._confirmed: dict[str, Any] = {}
        self._reapply: dict[str, tuple[datetime, timedelta]] = {}
        # Those of them that only finish a pause that was incomplete all along.
        self._finishing: set[str] = set()
        self._answering: set[str] = set()
        self._reapply_unsub = None
        # Ends of pauses under way, by camera: they may wait for Frigate and
        # must not hold up anything else.
        self._ending: dict[str, asyncio.Task] = {}
        self._stopping = False

    def async_start(self) -> None:
        """Start minute ticks and re-check on HA start."""
        self._stopping = False
        listen = getattr(getattr(self.hass, "bus", None), "async_listen", None)
        once = getattr(getattr(self.hass, "bus", None), "async_listen_once", None)
        if self._unsub_calls is None and listen is not None:
            self._unsub_calls = listen(EVENT_CALL_SERVICE, self._handle_call)
        if self._unsub_stop is None and once is not None:
            # A stop of Home Assistant does not unload this integration: without this,
            # what runs would go on until Home Assistant breaks it off at the very end.
            self._unsub_stop = once(EVENT_HOMEASSISTANT_STOP, self._handle_stop)
        if self._unsub_time is None:
            self._unsub_time = async_track_time_change(
                self.hass, self._handle_time, second=0
            )
        if self.hass.is_running:
            self._create_task(self.async_tick())
        else:
            self._unsub_start = self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED, self._handle_started
            )

    async def _handle_stop(self, _: Event) -> None:
        self._unsub_stop = None  # listened for once
        await self.async_stop()

    async def async_stop(self) -> None:
        """Stop callbacks and cancel every queued/in-flight owned task."""
        self._stopping = True
        # An end cut short now is finished after the start.
        self.storage.closing = True
        if self._unsub_stop:
            self._unsub_stop()
            self._unsub_stop = None
        if self._unsub_time:
            self._unsub_time()
            self._unsub_time = None
        if self._unsub_start:
            self._unsub_start()
            self._unsub_start = None
        if self._unsub_states:
            self._unsub_states()
            self._unsub_states = None
        self._watched_targets = frozenset()
        for _, unsubscribe in self._deadline_unsubs.values():
            unsubscribe()
        self._deadline_unsubs.clear()
        self._cancel_recovery_grace()
        if self._settle_unsub:
            self._settle_unsub()
            self._settle_unsub = None
        self._settle_at = None
        if self._reapply_unsub:
            self._reapply_unsub()
            self._reapply_unsub = None
        if self._stable_unsub:
            self._stable_unsub()
            self._stable_unsub = None
        if self._unsub_calls:
            self._unsub_calls()
            self._unsub_calls = None
        tasks = list(self._owned_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._owned_tasks.clear()

    def _create_task(self, coro: Any) -> asyncio.Task | None:
        """Create and retain an owned task so unload can cancel it safely."""
        if self._stopping:
            close = getattr(coro, "close", None)
            if close:
                close()
            return None
        task = self.hass.async_create_task(coro)
        self._owned_tasks.add(task)
        task.add_done_callback(self._owned_tasks.discard)
        return task

    def _is_ending(self, camera_id: str) -> bool:
        running = self._ending.get(camera_id)
        return running is not None and not running.done()

    def _start_end(self, camera_id: str, **end: Any) -> None:
        """End one pause in a task of its own, once."""
        if self._is_ending(camera_id):
            return
        task = self._create_task(self._async_end(camera_id, end))
        if task is not None:
            self._ending[camera_id] = task

    async def _async_end(self, camera_id: str, end: dict[str, Any]) -> None:
        ended: dict[str, Any] = {}
        try:
            ended = await async_resume_camera(self.hass, self.storage, camera_id, **end)
        except Exception as err:  # noqa: BLE001 - the pause stays; the next tick looks again
            _LOGGER.log(severity(err), "Could not end a Frigate Privacy pause (%s)", type(err).__name__)
        finally:
            self._ending.pop(camera_id, None)
        if ended.get("operation_id") and ended.get("decision"):  # it was tried: look after the result
            self._create_task(self.async_tick())

    def can_go_on(self, state: dict[str, Any]) -> bool:
        """Whether what a restart cut short can go on: Frigate's entities can be read, or were waited for."""
        targets = [*(state.get("switches") or []), *(
            [state["camera_entity_id"]] if state.get("camera_toggled") and state.get("camera_entity_id") else [])]
        if getattr(self.hass, "is_stopping", False):
            return False  # cut short a moment ago
        ready_by = self._run_started + RECOVERY_ENTITY_GRACE
        if datetime.now(timezone.utc) < ready_by and any(
                (st := self.hass.states.get(target)) is None or st.state in _UNAVAILABLE_STATES for target in targets):
            self._arm_stable_check(ready_by)
            return False
        return True

    def _answer_asked_again(self, records: dict[str, Any]) -> None:
        """Carry out requests for privacy that waited when a restart came."""
        for camera_id, record in records.items():
            asked = person_asked_again(record)
            # Whoever still waits here gets the answer there.
            if (asked and not still_waits(self.storage, camera_id, asked)
                    and camera_id not in self._answering and self.can_go_on(record)):
                self._answering.add(camera_id)
                self._create_task(self._async_answer(camera_id))

    async def _async_answer(self, camera_id: str) -> None:
        try:
            await async_answer_asked_again(self.hass, self.storage, camera_id)
        finally:
            self._answering.discard(camera_id)

    async def _async_finish_overrides(self, records: dict[str, Any]) -> None:
        """Turn the rest on again after a manual change, when a restart came in between."""
        from .control import _camera_lock  # noqa: PLC0415 - shared with resilience

        for camera_id, record in records.items():
            lock = _camera_lock(self.storage, camera_id)
            if (not restore_cut_short(record) or person_asked_again(record) or lock.locked()
                    or not self.can_go_on(record)):
                continue
            async with lock:
                record = await self.storage.async_get_record(camera_id)
                if restore_cut_short(record):
                    await async_restore_after_override(
                        self.hass, self.storage, camera_id, keep_on=record.get("overridden_switches") or [],
                        keep_channels=record.get("overridden_channels") or [])
            notify_record_changed(self.hass, camera_id)

    def _continue_end(self, camera_id: str, state: dict[str, Any]) -> bool:
        """Finish an end that a restart cut short, once Frigate's entities can be read."""
        if not self.can_go_on(state):
            return False
        self._start_end(camera_id, authority=ResumeAuthority.RECOVERY, reason="restart_recovery",
                        operation_id=state.get("resume_operation_id"))
        return True

    def _set_recovery_ready(self, ready: bool) -> None:
        """Store recovery readiness and refresh entities when it flips.

        Entity availability reads this flag and buttons do not poll, so a
        change must be announced or they stay unavailable after an HA restart.
        """
        if not hasattr(self.hass, "data"):
            return
        bucket = self.hass.data.setdefault(DOMAIN, {})
        changed = bool(bucket.get(DATA_RECOVERY_READY, False)) != ready
        bucket[DATA_RECOVERY_READY] = ready
        bus = getattr(self.hass, "bus", None)
        if changed and bus is not None:
            bus.async_fire(EVENT_STATE_CHANGED, {})

    def async_request_tick(self) -> None:
        """Queue one owned reconciliation tick."""
        self._create_task(self.async_tick())

    @callback
    def _handle_started(self, _: Event) -> None:
        """Re-arm schedule state after Home Assistant startup."""
        self._unsub_start = None
        now = datetime.now(timezone.utc)
        self._run_started = now
        self._confirmed.clear()
        self._settle_until = now + TARGET_SETTLE
        self._arm_settle_recheck(self._settle_until)
        self._create_task(self.async_tick())

    @callback
    def _handle_time(self, now: datetime) -> None:
        """Schedule a tick from async_track_time_change.

        Minute ticks wait until Home Assistant has started: before that,
        Frigate entities may simply not be loaded yet, and the started event
        runs the first authoritative reconcile.
        """
        if not getattr(self.hass, "is_running", True):
            return
        self._create_task(self.async_tick(now))

    def _arm_settle_recheck(self, when: datetime) -> None:
        """Run one reconcile when the latest settle window ends."""
        if self._stopping or (self._settle_at is not None and self._settle_at >= when):
            return
        if self._settle_unsub:
            self._settle_unsub()

        @callback
        def _settled(_utc_now: datetime) -> None:
            self._settle_unsub = None
            self._settle_at = None
            self._create_task(self.async_tick())

        self._settle_at = when
        self._settle_unsub = async_track_point_in_utc_time(self.hass, _settled, when)

    def _mark_target_settling(self, entity_id: str) -> None:
        """Remember a managed entity that just came back from unavailable."""
        until = datetime.now(timezone.utc) + TARGET_SETTLE
        self._settling_targets[entity_id] = until
        self._arm_settle_recheck(until)

    def _settle_reason(self, targets: list[str], now: datetime) -> str | None:
        """Return why ``targets`` may still show integration defaults, if they may."""
        for entity_id, until in list(self._settling_targets.items()):
            if until <= now:
                self._settling_targets.pop(entity_id, None)
        if self._settle_until is not None:
            if now < self._settle_until:
                return "ha_restarted"
            self._settle_until = None
        if any(target in self._settling_targets for target in targets):
            return "target_reappeared"
        return None

    async def _async_reenforce(self, camera_id: str, reason: str) -> None:
        """Ask the Frigate restart guard to turn the pause's targets off again."""
        data = getattr(self.hass, "data", None) or {}
        guard = (data.get(DOMAIN) or {}).get("restart_guard")
        reenforce = getattr(guard, "async_reenforce", None)
        if reenforce is None:
            return
        try:
            # The scheduler retries with its own backoff, also when an earlier
            # failed attempt left the pause interrupted (6.11.0 QA, D6).
            await reenforce(camera_id, reason, allow_interrupted=True)
        except Exception as err:  # noqa: BLE001 - the pause stays active
            _LOGGER.log(
                severity(err),
                "Could not re-enforce a Frigate Privacy pause (%s)",
                type(err).__name__,
            )

    async def async_tick(self, now: datetime | None = None) -> None:
        """Apply active windows and exit inactive windows."""
        async with self._tick_lock:
            await self._async_tick_locked(now)

    async def _async_tick_locked(self, now: datetime | None = None) -> None:
        """Run one serialized reconciliation and scheduling tick."""
        now = now or datetime.now().astimezone()
        recovery = await async_recover_transitions(self.hass, self.storage, self._continue_end)
        pending = list(recovery.get("pending") or [])
        if pending:
            utc_now = datetime.now(timezone.utc)
            if self._recovery_grace_until is None:
                self._recovery_grace_until = utc_now + RECOVERY_ENTITY_GRACE

                @callback
                def _grace_reached(_utc_now: datetime) -> None:
                    self._recovery_grace_unsub = None
                    self._create_task(self.async_tick())

                self._recovery_grace_unsub = async_track_point_in_utc_time(
                    self.hass,
                    _grace_reached,
                    self._recovery_grace_until,
                )
            if utc_now < self._recovery_grace_until:
                self._set_recovery_ready(False)
                await self._async_refresh_override_watch()
                await self._async_refresh_deadlines()
                return
            await async_finalize_recovery_pending(
                self.hass, self.storage, pending
            )
            recovery = await async_recover_transitions(self.hass, self.storage, self._continue_end)
            pending = list(recovery.get("pending") or [])
        if not pending:
            self._cancel_recovery_grace()
        self._set_recovery_ready(not pending)
        if pending:
            await self._async_refresh_override_watch()
            await self._async_refresh_deadlines()
            return
        # While Frigate Privacy has stopped the Frigate add-on (and briefly
        # after it started again) Frigate entities are unavailable. Schedules,
        # deadlines and override checks wait; the next tick catches up.
        from .hard_stop import blocks_control  # noqa: PLC0415
        if blocks_control(self.hass):
            await self._async_refresh_override_watch()
            await self._async_refresh_deadlines()
            return
        schedules = await self.storage.async_get_schedules()
        cameras = discover_frigate_cameras(self.hass)
        camera_ids = [item["camera_id"] for item in cameras]

        active = {
            schedule["id"]: schedule
            for schedule in schedules
            if schedule.get("enabled") and schedule_in_window(schedule, now)
        }
        # Per-camera coverage: the active windows whose targets include it.
        cover: dict[str, list[str]] = {}
        for schedule_id in sorted(active):
            for camera_id in schedule_targets(self.hass, active[schedule_id], camera_ids):
                cover.setdefault(camera_id, []).append(schedule_id)

        paused_all = await self.storage.async_get_paused(None) or {}
        schedule_covered = {
            camera_id: state
            for camera_id, state in paused_all.items()
            if state.get("source") == "schedule"
            or state.get("active_schedule_ids")
        }

        try:
            all_records = await self.storage.async_get_paused(
                None, include_inactive=True
            ) or {}
        except TypeError:  # Compatibility with small unit-test doubles.
            all_records = paused_all
        self._answer_asked_again(all_records)
        await self._async_finish_overrides(all_records)
        terminal_schedule_overrides = {
            camera_id: state
            for camera_id, state in all_records.items()
            if state.get("source") == "schedule"
            and state.get("overridden")
            and not state.get("active", True)
        }
        release = getattr(self.storage, "async_release_schedule_override", None)
        if release is not None:
            for camera_id in terminal_schedule_overrides:
                if not cover.get(camera_id):
                    await release(camera_id)
        suppressed_for_current_coverage = {
            camera_id
            for camera_id, state in terminal_schedule_overrides.items()
            if cover.get(camera_id)
            and set(
                state.get("override_active_schedule_ids")
                or state.get("active_schedule_ids")
                or ([state.get("schedule_id")] if state.get("schedule_id") else [])
            )
            == set(cover[camera_id])
        }
        if cover:
            # Schedule windows are union coverage. A camera remains private while
            # at least one window that covers it is active, even when the window
            # that originally created the pause has ended.
            for camera_id, state in schedule_covered.items():
                ids = cover.get(camera_id)
                if (
                    ids
                    and state.get("source") == "schedule"
                    and state.get("active_schedule_ids") != ids
                ):
                    await self.storage.async_transition_paused(
                        camera_id,
                        state.get("phase") or "paused",
                        schedule_id=ids[0],
                        active_schedule_ids=ids,
                    )

            refs = [
                camera_id
                for camera_id in camera_ids
                if cover.get(camera_id)
                if camera_id not in suppressed_for_current_coverage
                if (state := paused_all.get(camera_id)) is None
                or (
                    state.get("source") != "schedule"
                    and set(state.get("active_schedule_ids") or [])
                    != set(cover[camera_id])
                )
            ]
            batches: dict[tuple[str, ...], list[str]] = {}
            for camera_id in refs:
                batches.setdefault(tuple(cover[camera_id]), []).append(camera_id)
            for ids, batch in batches.items():
                _LOGGER.debug(
                    "Applying Frigate Privacy schedule coverage (%s windows, %s cameras)",
                    len(ids),
                    len(batch),
                )
                await async_pause_cameras(
                    self.hass,
                    self.storage,
                    batch,
                    stream_type="all",
                    source="schedule",
                    schedule_id=ids[0],
                )
                for camera_id in batch:
                    state = await self.storage.async_get_paused(camera_id)
                    if state and state.get("source") == "schedule":
                        await self.storage.async_transition_paused(
                            camera_id,
                            state.get("phase") or "paused",
                            schedule_id=ids[0],
                            active_schedule_ids=list(ids),
                        )

        for camera_id, state in schedule_covered.items():
            if cover.get(camera_id):
                continue
            if state.get("phase") == "resuming":
                continue  # ending already
            if state.get("source") == "schedule" and not state.get("resume_blocked"):
                self._start_end(camera_id, authority=ResumeAuthority.SCHEDULE, reason="schedule_window_ended")
            elif state.get("source") == "schedule":
                # Its end failed and only a person tries again; no window holds it.
                # When it covers only a part, the next window has to take it to full privacy.
                part = {} if full_scope(state) else {"source": "manual", "schedule_id": None}
                if part or state.get("active_schedule_ids"):
                    await self.storage.async_update_record(camera_id, active_schedule_ids=[], **part)
            else:
                await self.storage.async_transition_paused(
                    camera_id,
                    state.get("phase") or "paused",
                    schedule_id=None,
                    active_schedule_ids=[],
                )

        paused_all = await self.storage.async_get_paused(None) or {}
        for camera_id, state in paused_all.items():
            if state.get("source") == "schedule" or state.get("resume_blocked") or state.get("phase") == "resuming":
                continue
            if cover.get(camera_id):
                continue
            ends_at = _parse_datetime(state.get("ends_at"))
            if ends_at and datetime.now(timezone.utc) >= ends_at:
                self._start_end(camera_id, authority=ResumeAuthority.DEADLINE, reason="manual_deadline_elapsed")

        for camera_id, state in all_records.items():
            if state.get("check_after_end"):
                await async_check_after_end(self.hass, self.storage, camera_id)
        await self._async_handle_manual_overrides()
        await self._async_refresh_override_watch()
        await self._async_refresh_deadlines()

    async def _async_refresh_deadlines(self) -> None:
        """Keep exactly one callback for each future manual pause deadline."""
        paused_all = await self.storage.async_get_paused(None) or {}
        now = datetime.now(timezone.utc)
        desired: dict[str, tuple[str, datetime]] = {}
        for camera_id, state in paused_all.items():
            if state.get("source") == "schedule" or state.get("resume_blocked"):
                continue
            deadline = _parse_datetime(state.get("ends_at"))
            if deadline and deadline > now:
                key = f"{state.get('operation_id') or camera_id}:{deadline.isoformat()}"
                desired[camera_id] = (key, deadline)

        for camera_id, (key, unsubscribe) in list(self._deadline_unsubs.items()):
            wanted = desired.get(camera_id)
            if wanted and wanted[0] == key:
                continue
            unsubscribe()
            self._deadline_unsubs.pop(camera_id, None)

        for camera_id, (key, deadline) in desired.items():
            if camera_id in self._deadline_unsubs:
                continue

            @callback
            def _deadline_reached(
                _utc_now: datetime,
                *,
                target_camera_id: str = camera_id,
            ) -> None:
                self._deadline_unsubs.pop(target_camera_id, None)
                # The HA point-in-time callback supplies UTC. Recompute the
                # local wall clock inside async_tick so schedule windows are
                # never evaluated against UTC by accident.
                self._create_task(self.async_tick())

            unsubscribe = async_track_point_in_utc_time(
                self.hass, _deadline_reached, deadline
            )
            self._deadline_unsubs[camera_id] = (key, unsubscribe)

    def _cancel_recovery_grace(self) -> None:
        """Cancel and clear the bounded late-entity recovery grace callback."""
        if self._recovery_grace_unsub:
            self._recovery_grace_unsub()
            self._recovery_grace_unsub = None
        self._recovery_grace_until = None

    def _override_decision(self, state: dict[str, Any], bridge: Any) -> tuple[dict[str, Any] | None, bool]:
        """The manual-override verdict for one pause and whether every managed switch reported a state."""
        # The whole scope of the pause (owner decision 21.12, 6.11.0 D7);
        # a target unavailable since before the pause is not judged yet.
        unknown = set(state.get("unknown_prepause") or [])
        switches, camera_entity = enforced_targets(state)
        switches = [
            entity_id for entity_id in switches
            if entity_id not in unknown
            or ((st := self.hass.states.get(entity_id)) is not None and st.state not in _UNAVAILABLE_STATES)
        ]
        if camera_entity and state.get("camera_unknown_prepause") and (
            (cam := self.hass.states.get(camera_entity)) is None or cam.state in _UNAVAILABLE_STATES
        ):
            camera_entity = None
        # An extra channel this pause confirmed off and that is on again was
        # turned on by someone else, like a switch.
        channels_on = (
            [
                name for name, item in (state.get("channel_set") or {}).items()
                if isinstance(item, dict) and item.get("confirmed")
                and current_value(self.hass, item, bridge) not in {None, item.get("set")}
            ]
            if (state.get("phase") or "paused") in {"paused", "partial"} else []
        )
        if not switches and not camera_entity and not channels_on:
            return None, False
        switch_states = {
            entity_id: (st.state if (st := self.hass.states.get(entity_id)) else None)
            for entity_id in switches
        }
        switch_states.update({f"channel:{name}": "on" for name in channels_on})
        decision = decide_manual_override(
            started_at=_parse_datetime(state.get("started_at")),
            now=datetime.now(timezone.utc),
            # No time grace (6.11.0 QA, O3): targets are judged only once this
            # run has read the whole scope back off (see _confirmed), so a
            # change to on after that is someone's action and is acted on at once.
            grace_seconds=0,
            switch_states=switch_states,
            camera_entity_id=camera_entity,
            camera_state=(
                camera_state.state
                if camera_entity
                and (camera_state := self.hass.states.get(camera_entity))
                else None
            ),
            camera_supported_features=(
                (getattr(camera_state, "attributes", {}) or {}).get(
                    "supported_features"
                )
                if camera_entity and camera_state
                else None
            ),
            camera_toggled=bool(camera_entity),
        )
        targets_available = all(
            value is not None and value not in _UNAVAILABLE_STATES
            for key, value in switch_states.items() if not key.startswith("channel:")
        )
        return decision, targets_available

    @staticmethod
    def _time_is_over(state: dict[str, Any]) -> bool:
        """Whether the next check ends this pause; the tick has just stored the windows that hold it."""
        if state.get("active_schedule_ids"):
            return False
        ends_at = _parse_datetime(state.get("ends_at"))
        return state.get("source") == "schedule" or bool(ends_at and datetime.now(timezone.utc) >= ends_at)

    def _verified_this_run(self, state: dict[str, Any]) -> bool:
        """Whether the stored readback of a paused record was made since this run started."""
        if state.get("last_verified_state") != "paused" or (state.get("phase") or "paused") != "paused":
            return False
        observed = _parse_datetime(state.get("observed_at"))
        return observed is not None and observed >= self._run_started

    def _user_context(self, old_state: Any, new_state: Any) -> bool:
        """Whether a state change was made by a Home Assistant user (6.11.0 QA, D8).

        ``context.user_id`` on the new state, or a parent context that a user's
        service call created (an automation or script a user ran). A state that
        keeps the context of the previous state is a delayed write for the
        same command (Frigate's MQTT echo of the integration's own call keeps
        the pausing user's context): never a new user action.
        """
        context = getattr(new_state, "context", None)
        if context is None:
            return False
        old_context = getattr(old_state, "context", None)
        if old_context is not None and getattr(old_context, "id", None) == context.id:
            return False
        return commands(self.hass).by_person(context)

    def _note_target_change(self, entity_id: str, old_state: Any, new_state: Any) -> None:
        state = getattr(new_state, "state", None)
        domain = entity_id.split(".", 1)[0]
        on = state == "on" or (domain == "camera" and state not in {*_UNAVAILABLE_STATES, "off", "idle"})
        if domain == "camera" and state == "idle":
            features = (getattr(new_state, "attributes", None) or {}).get("supported_features")
            on = isinstance(features, int) and bool(features & 1)
        if not on:
            self._user_on.discard(entity_id)
            self._on_since.pop(entity_id, None)
            self._echoes.discard(entity_id)
            self._from_unavailable.discard(entity_id)
            return
        self._came_on.add(entity_id)
        was = getattr(old_state, "state", None)
        if old_state is None or was in _UNAVAILABLE_STATES:
            self._from_unavailable.add(entity_id)
            return
        context_id = getattr(getattr(new_state, "context", None), "id", None)
        sent = commands(self.hass)
        if self._user_context(old_state, new_state) and not sent.known(entity_id, context_id):
            self._user_on.add(entity_id)
        else:
            self._on_since.setdefault(entity_id, datetime.now(timezone.utc))
            if sent.echo(entity_id, context_id):
                self._echoes.add(entity_id)

    @callback
    def _handle_call(self, event: Event) -> None:
        """Remember every command; what is turned off after a pause ended is not reported as missing."""
        off = commands(self.hass).note(self.hass, event.data, getattr(event, "context", None))
        if off:
            self._create_task(async_note_user_off(self.hass, self.storage, off))
        if on := commands(self.hass).turned_on(getattr(event, "context", None)):
            note_turned_on(self.storage, on)
            self._create_task(async_note_user_on(self.hass, self.storage, on))
        context_id = getattr(getattr(event, "context", None), "id", None)
        if any((command := commands(self.hass).told_on(target, None)) and command.person
               and command.context_id == context_id for target in self._watched_targets):
            # A target that has not gone off yet does not change its state: look now.
            self._create_task(self.async_tick())

    def _entity(self, state: dict[str, Any], target: str) -> str:
        """The entity behind a target; a channel may have a switch of its own."""
        if not target.startswith("channel:"):
            return target
        return ((state.get("channel_set") or {}).get(target.removeprefix("channel:")) or {}).get("entity_id") or ""

    def _by_user(self, state: dict[str, Any], target: str) -> bool:
        """Whether a person's command, newer than the last request for privacy, turned a target on."""
        sent, entity_id = commands(self.hass), self._entity(state, target)
        if command := sent.told_on(entity_id, asked_at(state)):
            return command.person
        if entity_id != target:
            context = getattr(self.hass.states.get(entity_id), "context", None)
            return bool(getattr(context, "user_id", None)) and not sent.known(entity_id, context.id)
        return target in self._user_on

    def _told_by_person(self, state: dict[str, Any], target: str) -> bool:
        """Whether a person told a target to go on after privacy was asked for last."""
        command = commands(self.hass).told_on(self._entity(state, target), asked_at(state))
        return bool(command and command.person)

    def _own_change(self, state: dict[str, Any], target: str) -> bool:
        """Whether an "on" is only late: something newer has overruled the command behind it."""
        sent, entity_id = commands(self.hass), self._entity(state, target)
        if self._by_user(state, target) or sent.told_on(entity_id, asked_at(state)):
            return False
        return (target in returning_targets(state, self._on_since.get(target)) or target in self._echoes
                or sent.overruled(entity_id, asked_at(state)))

    def _arm_stable_check(self, when: datetime) -> None:
        """One tick when the earliest stabilization window ends."""
        if self._stopping or (self._stable_at is not None and self._stable_at <= when and self._stable_unsub):
            return
        if self._stable_unsub:
            self._stable_unsub()

        @callback
        def _due(_utc_now: datetime) -> None:
            self._stable_unsub = None
            self._stable_at = None
            self._create_task(self.async_tick())

        self._stable_at = when
        self._stable_unsub = async_track_point_in_utc_time(self.hass, _due, when)

    async def _async_set_verifying(self, camera_id: str, state: dict[str, Any], targets: list[str]) -> None:
        """While an on target may be an echo, the pause is not reported as confirmed."""
        if sorted(state.get("verifying_targets") or []) == sorted(targets):
            return
        from .control import _camera_lock  # noqa: PLC0415 - shared with resilience

        async with _camera_lock(self.storage, camera_id):
            current = await self.storage.async_get_paused(camera_id)
            if not current or any(current.get(key) != state.get(key) for key in _VERIFY_KEYS):
                # Another request changed the pause meanwhile: what was read
                # before says nothing about it. Judge it afresh.
                self._create_task(self.async_tick())
                return
            prior = state.get("verify_from") or state.get("phase") or "paused"
            updates: dict[str, Any] = {"verifying_targets": list(targets), "verify_from": prior}
            if not state.get("verifying_targets"):
                updates["reason_before_verify"] = state.get("reason")
            await self.storage.async_transition_paused(
                camera_id, "partial", reason="verifying_state_change", **updates
            )
        notify_record_changed(self.hass, camera_id)
        self.hass.bus.async_fire(EVENT_STATE_CHANGED, {})

    async def _async_end_verifying(self, camera_id: str, state: dict[str, Any]) -> None:
        """Every target is off again: it was an echo, the pause stays as it was."""
        from .control import _camera_lock  # noqa: PLC0415 - shared with resilience

        async with _camera_lock(self.storage, camera_id):
            current = await self.storage.async_get_paused(camera_id)
            if not current or any(current.get(key) != state.get(key) for key in _VERIFY_KEYS):
                self._create_task(self.async_tick())
                return
            prior = state.get("verify_from") or "paused"
            now = datetime.now(timezone.utc).isoformat()
            await self.storage.async_transition_paused(
                camera_id, prior, verifying_targets=None, verify_from=None,
                reason=state.get("reason_before_verify"), reason_before_verify=None,
                **({"last_verified_state": prior, "observed_at": now} if prior == "paused" else {}),
            )
        notify_record_changed(self.hass, camera_id)
        self.hass.bus.async_fire(EVENT_STATE_CHANGED, {})

    async def _async_turn_off_again(self, camera_id: str, state: dict[str, Any], targets: list[str]) -> None:
        """Nobody turned these on: from now on they count as not off yet, like any
        target that did not obey, and the pause is finished again."""
        from .control import _camera_lock  # noqa: PLC0415 - shared with resilience

        async with _camera_lock(self.storage, camera_id):
            current = await self.storage.async_get_paused(camera_id)
            if not current or any(current.get(key) != state.get(key) for key in _VERIFY_KEYS):
                self._create_task(self.async_tick())
                return
            names = [target.removeprefix("channel:") for target in targets if target.startswith("channel:")]
            channel_set = dict(current.get("channel_set") or {})
            channel_set.update({name: {**channel_set[name], "confirmed": False} for name in names})
            await self.storage.async_transition_paused(
                camera_id, "partial", reason="pause_incomplete",
                verifying_targets=None, verify_from=None, reason_before_verify=None,
                target_outcomes={**(current.get("target_outcomes") or {}), **{
                    target: "readback_failed" for target in targets if not target.startswith("channel:")}},
                channel_outcomes={**(current.get("channel_outcomes") or {}), **dict.fromkeys(names, "readback_failed")},
                channel_set=channel_set,
            )
        _LOGGER.info("Frigate Privacy turns off again what a late command turned on (%s targets)", len(targets))
        self._reapply.pop(camera_id, None)  # now, not when an earlier attempt would be repeated
        await self._async_reapply_unconfirmed(camera_id, "pause_incomplete")
        notify_record_changed(self.hass, camera_id)
        self.hass.bus.async_fire(EVENT_STATE_CHANGED, {})

    def reapplying(self) -> list[str]:
        """Cameras whose pause is being re-applied after a restart until its targets read back off."""
        return sorted(set(self._reapply) - self._finishing)

    def restoring(self, camera_id: str, state: dict[str, Any]) -> bool:
        """Whether a re-apply is due for this pause and nothing has confirmed it since this run started."""
        return camera_id in self._reapply and not self._verified_this_run(state)

    def _arm_reapply_tick(self) -> None:
        """One owned tick at the earliest pending re-apply."""
        if self._reapply_unsub:
            self._reapply_unsub()
            self._reapply_unsub = None
        if self._stopping or not self._reapply:
            return
        when = min(due for due, _ in self._reapply.values())

        @callback
        def _due(_utc_now: datetime) -> None:
            self._reapply_unsub = None
            self._create_task(self.async_tick())

        self._reapply_unsub = async_track_point_in_utc_time(self.hass, _due, when)

    async def _async_reapply_unconfirmed(self, camera_id: str, reason: str) -> None:
        """Turn an unconfirmed pause's targets off again, with backoff, until they read back off."""
        (self._finishing.add if reason == "pause_incomplete" else self._finishing.discard)(camera_id)
        now = datetime.now(timezone.utc)
        due, delay = self._reapply.get(camera_id, (now, REAPPLY_RETRY_FIRST))
        if now >= due:
            first = camera_id not in self._reapply
            if first:
                _LOGGER.info("Frigate Privacy re-applies a pause whose targets are not confirmed off")
            await self._async_reenforce(camera_id, reason)
            self._reapply[camera_id] = (now + delay, min(delay * 2, REAPPLY_RETRY_MAX))
            self._arm_reapply_tick()
            if first:
                # The card shows "restoring privacy after the restart".
                self.hass.bus.async_fire(EVENT_STATE_CHANGED, {})

    def _went_off_late(self, state: dict[str, Any]) -> bool:
        """Whether something the pause never saw off can be read back now."""
        return any(
            target.startswith("channel:")
            or ((st := self.hass.states.get(target)) is not None and st.state not in _UNAVAILABLE_STATES)
            for target in never_off(state)
        )

    def _clear_reapply(self, camera_id: str) -> None:
        self._finishing.discard(camera_id)
        if self._reapply.pop(camera_id, None) is not None:
            self._arm_reapply_tick()
            self.hass.bus.async_fire(EVENT_STATE_CHANGED, {})

    async def _async_handle_manual_overrides(self) -> None:
        """Detect pauses whose switches were re-enabled outside the integration.

        A state change outside this integration is evidence that privacy is no
        longer enforced, not authority to re-enable any other target. Both
        manual and scheduled pauses therefore become a truthful terminal
        ``manual_override`` record without additional control side effects.
        """
        from .control import _camera_lock  # noqa: PLC0415 - shared with resilience

        paused_all = await self.storage.async_get_paused(None) or {}
        bridge = get_bridge(self.hass)
        for camera_id in [cid for cid in self._reapply if cid not in paused_all]:
            self._clear_reapply(camera_id)
        for camera_id, state in paused_all.items():
            if state.get("overridden"):
                self._clear_reapply(camera_id)
                continue
            if self._is_ending(camera_id):
                continue  # this tick has just started its end: nothing goes off any more
            # A Frigate restart or profile switch re-enables targets by itself;
            # the restart guard re-applies the pause instead of ending it.
            if bridge is not None and bridge.recently_disturbed(state.get("frigate_prefix")):
                continue
            lock = _camera_lock(self.storage, camera_id)
            if lock.locked():
                continue  # being changed right now: judged once that is done
            async with lock:
                state = await self.storage.async_get_paused(camera_id)
                if not state:
                    continue
                await async_report_stopped_end(self.hass, self.storage, camera_id, state)
                switches, camera = enforced_targets(state)
                if (state.get("phase") == "error" and not state.get("kept_private")
                        and self._settle_reason([*switches, camera], datetime.now(timezone.utc))):
                    continue  # from an earlier version: what reads as on may not be so yet
                blocked = state.get("resume_blocked")
                state = await async_supervise_again(
                    self.hass, self.storage, camera_id, state, time_is_over=self._time_is_over(state))
                if not state.get("active", True):
                    continue
                if blocked and not state.get("resume_blocked") and self._time_is_over(state):
                    # Its time ran out while it was left alone: nothing goes off any more, it just ends.
                    self._create_task(self.async_tick())
                    continue
                # Older records knew only what the pause turned off: extend them to
                # the whole scope once, without turning anything on (6.11.0 D7).
                if updates := complete_scope(self.hass, camera_id, state):
                    await self.storage.async_update_record(camera_id, **updates)
                    state = {**state, **updates}
                came_on = self._came_on & {*switches, camera}
                self._came_on -= came_on
                if updates := seen_on(self.hass, state, came_on):
                    await self.storage.async_update_record(camera_id, **updates)
                    state = {**state, **updates}
                if updates := seen_off(self.hass, state, bridge):
                    await self.storage.async_update_record(camera_id, **updates)
                    state = {**state, **updates}
                    if not never_off(state):
                        self._reapply.pop(camera_id, None)  # everything is off: finish now
                if (state.get("phase") or "paused") in {"paused", "partial"} and (
                        cut_untried(state) or config_missing(state) or channels_unread(state)):
                    # Stored complete by a version that did not cut the stream yet,
                    # or turned on before Frigate's configuration or channels could be read.
                    await async_finish_without_config(self.hass, self.storage, camera_id, state)
                    state = await self.storage.async_get_paused(camera_id) or state
                await async_report_private_again(self.hass, self.storage, camera_id, state)
            # Only a settled pause is judged: pausing and resuming are the
            # integration's own transitions (6.11.0 QA, O3), and of one in error
            # the targets are not known for sure.
            if (state.get("phase") or "paused") not in {"paused", "partial"}:
                continue
            interrupted = bool(state.get("interruption") or state.get("interrupted_from"))
            key = state.get("started_at")
            if not interrupted and self._verified_this_run(state):
                # The pause itself (or a re-apply) read every target of its
                # scope back off in this run: that is the confirmation.
                self._confirmed[camera_id] = key
            decision, targets_available = self._override_decision(state, bridge)
            if decision is None:
                continue
            for target in [t for t in self._on_since if t.startswith("channel:")]:
                if target not in (decision.get("on_targets") or []):
                    self._on_since.pop(target, None)
            # A target this pause never saw off (it did not obey yet, also when
            # the pause was extended) is no proof of a manual change when it is on.
            unproven = never_off(state)
            # Unless a person has just told it to go on.
            told_on = {target for target in decision["on_targets"] if self._told_by_person(state, target)}
            proven_on = [target for target in decision["on_targets"] if target not in unproven or target in told_on]
            if not proven_on and not (interrupted and decision["on_targets"]):
                if state.get("verifying_targets"):
                    # An echo that went back off by itself: nothing to do.
                    await self._async_end_verifying(camera_id, state)
                    self._confirmed[camera_id] = key
                    continue
                # Everything else reads back off in this run: from now on an
                # "on" target is a change someone made.
                if targets_available:
                    if interrupted:
                        # Read back once more through the guard, which returns
                        # an interrupted pause to its earlier phase.
                        await self._async_reenforce(camera_id, "ha_restarted")
                        state = await self.storage.async_get_paused(camera_id) or state
                    self._confirmed[camera_id] = key
                if decision["on_targets"] or self._went_off_late(state) or can_finish(state):
                    # Keep turning it off, read back what obeyed too late, or
                    # do what is left once everything is off (the stream cut).
                    await self._async_reapply_unconfirmed(camera_id, "pause_incomplete")
                elif targets_available:
                    self._clear_reapply(camera_id)
                continue
            if not told_on and (interrupted or self._confirmed.get(camera_id) != key):
                # Not yet read back off since this Home Assistant start (or
                # since this pause began): Frigate defaults, a pending MQTT
                # connection or a lost command, never proof of a user action.
                # Keep privacy and turn the targets off again with backoff.
                reason = self._settle_reason(
                    [t for t in decision["on_targets"] if not t.startswith("channel:")],
                    datetime.now(timezone.utc),
                )
                await self._async_reapply_unconfirmed(camera_id, reason or "ha_restarted")
                continue
            if not decision["override"]:
                continue
            now = datetime.now(timezone.utc)
            on_targets = proven_on
            entity_targets = [target for target in on_targets if not target.startswith("channel:")]
            # A Frigate entity that just came back from unavailable reports its
            # default first: turn it off again at once, as before (6.11.0 QA, D8).
            returned = [
                target for target in entity_targets if target in self._from_unavailable and target not in told_on]
            settle_reason = self._settle_reason(entity_targets, now)
            if returned and settle_reason is not None:
                _LOGGER.info(
                    "Frigate Privacy re-enforces a pause while targets settle (%s)",
                    settle_reason,
                )
                self._from_unavailable.difference_update(returned)
                await self._async_reenforce(camera_id, settle_reason)
                continue
            by_user = told_on or [target for target in entity_targets if self._by_user(state, target)]
            own_changes = [target for target in on_targets if self._own_change(state, target)]
            if not by_user:
                # No Home Assistant user behind the change: a delayed echo of
                # the integration's own command looks exactly like this. Wait
                # until it has stayed on for ON_STABLE, without turning
                # anything off meanwhile (an echo would answer every command).
                waiting = []
                for target in on_targets:
                    since = self._on_since.setdefault(target, now)
                    if now - since < ON_STABLE:
                        waiting.append((target, since))
                if len(waiting) == len(on_targets):
                    await self._async_set_verifying(camera_id, state, on_targets)
                    self._arm_stable_check(min(since for _t, since in waiting) + ON_STABLE)
                    continue
                if settle_reason is not None:
                    # Still on after the window, but Home Assistant just
                    # started or the entity just came back: re-apply with
                    # backoff instead of ending the pause.
                    await self._async_reapply_unconfirmed(camera_id, settle_reason)
                    continue
                held = {target for target, _since in waiting}
                stable = [target for target in on_targets if target not in held]
                if set(stable) <= set(own_changes):
                    await self._async_turn_off_again(camera_id, state, stable)
                    if waiting:
                        self._arm_stable_check(min(since for _t, since in waiting) + ON_STABLE)
                    continue

            on_targets = list(decision["on_targets"])  # whatever is on now stays on
            on_list = [target for target in on_targets if not target.startswith("channel:")]
            on_channels = [target.split(":", 1)[1] for target in on_targets if target.startswith("channel:")]
            if lock.locked():
                continue  # a request came in between: judged once that is done
            # One hold of the lock from the decision to the end of the restore, so
            # a request for privacy comes either before both or after both.
            async with lock:
                current = await self.storage.async_get_paused(camera_id)
                if not current or any(current.get(name) != state.get(name) for name in _VERIFY_KEYS):
                    self._create_task(self.async_tick())
                    continue
                _LOGGER.info(
                    "Frigate Privacy pause overridden manually (%s targets on)",
                    len(on_list) + len(on_channels),
                )
                self.hass.bus.async_fire(
                    f"{DOMAIN}_pause_interrupted",
                    {
                        "reason": "managed_target_reenabled",
                        "affected_target_count": len(on_list) + len(on_channels),
                    },
                )
                overridden = await self.storage.async_mark_overridden(
                    camera_id, on_switches=on_list, restore=True,
                    **({"on_channels": on_channels} if on_channels else {}),
                )
                # What someone turned on stays on; everything else returns to its
                # state before the pause instead of staying off for good (owner
                # decision 21.12, 6.11.0 D7).
                await async_restore_after_override(
                    self.hass, self.storage, camera_id, keep_on=on_list, keep_channels=on_channels,
                )
            notify_record_changed(self.hass, camera_id)
            fire_public_event(
                self.hass, "overridden", camera_id, overridden or state,
                phase="overridden", reason="managed_target_reenabled",
            )
            if state.get("resume_blocked") or state.get("ran_unnoticed"):
                await async_dismiss(self.hass, "resume-failed", camera_id)
            await async_notify_override(
                self.hass, camera_id, state, [target for target in proven_on if target not in own_changes])

    async def _async_refresh_override_watch(self) -> None:
        """Keep an instant state listener on every target changed by a pause."""
        paused_all = await self.storage.async_get_paused(None) or {}
        wanted: set[str] = set()
        for state in paused_all.values():
            if state.get("phase") == "error" or state.get("overridden"):
                continue
            switches, camera = enforced_targets(state)
            wanted.update([*switches, *([camera] if camera else [])])
        wanted_frozen = frozenset(wanted)
        if wanted_frozen == self._watched_targets:
            return
        if self._unsub_states:
            self._unsub_states()
            self._unsub_states = None
        # What is remembered about a target belongs to one watch: a user's
        # resume must not count as a user action during the next pause, whose
        # own "off" may land before the target is watched again.
        for target in self._watched_targets ^ wanted_frozen:
            self._user_on.discard(target)
            self._on_since.pop(target, None)
            self._echoes.discard(target)
            self._from_unavailable.discard(target)
            self._came_on.discard(target)
        self._watched_targets = wanted_frozen
        if not wanted_frozen:
            return

        @callback
        def _on_switch_change(event: Event) -> None:
            new_state = event.data.get("new_state")
            if new_state is None:
                return
            old_state = event.data.get("old_state")
            entity_id = event.data.get("entity_id")
            if entity_id and (
                old_state is None
                or getattr(old_state, "state", None) in _UNAVAILABLE_STATES
            ):
                self._mark_target_settling(entity_id)
            if entity_id:
                self._note_target_change(entity_id, old_state, new_state)
            self._create_task(self.async_tick())

        self._unsub_states = async_track_state_change_event(
            self.hass, sorted(wanted_frozen), _on_switch_change
        )


def schedule_in_window(schedule: dict[str, Any], now: datetime) -> bool:
    """Return True when a v4 schedule is active at local time ``now``."""
    days = set(schedule.get("days") or [])
    now_min = now.hour * 60 + now.minute
    start_min = int(schedule.get("startHour", 0)) * 60 + int(
        schedule.get("startMin", 0)
    )
    end_min = int(schedule.get("endHour", 0)) * 60 + int(schedule.get("endMin", 0))
    today = now.isoweekday()

    if end_min > start_min:
        return today in days and start_min <= now_min < end_min

    prev_day = 7 if today == 1 else today - 1
    return (today in days and now_min >= start_min) or (
        prev_day in days and now_min < end_min
    )


def frigate_camera_groups(hass: HomeAssistant, camera_ids: list[str]) -> dict[str, list[str]]:
    """Frigate ``camera_groups`` by name, mapped to discovered camera ids."""
    from .control import frigate_instance  # noqa: PLC0415 - avoid import cycle

    groups: dict[str, list[str]] = {}
    for camera_id in camera_ids:
        instance = frigate_instance(hass, camera_id)
        config = instance.get("config") if isinstance(instance, dict) else None
        logical = instance.get("camera") if isinstance(instance, dict) else None
        defined = config.get("camera_groups") if isinstance(config, dict) else None
        if not isinstance(defined, dict) or not isinstance(logical, str):
            continue
        for name, group in defined.items():
            members = group.get("cameras") if isinstance(group, dict) else None
            if isinstance(name, str) and isinstance(members, list) and logical in members:
                groups.setdefault(name, []).append(camera_id)
    return groups


def schedule_targets(hass: HomeAssistant, schedule: dict[str, Any], camera_ids: list[str]) -> list[str]:
    """Cameras a schedule covers: chosen cameras and Frigate groups, else all."""
    cameras = [item for item in schedule.get("cameras") or [] if isinstance(item, str)]
    group_names = [item for item in schedule.get("camera_groups") or [] if isinstance(item, str)]
    if not cameras and not group_names:
        return list(camera_ids)
    wanted = {item for item in cameras if item in camera_ids}
    if group_names:
        groups = frigate_camera_groups(hass, camera_ids)
        for name in group_names:
            wanted.update(groups.get(name) or [])
    return [camera_id for camera_id in camera_ids if camera_id in wanted]


def async_start_scheduler(
    hass: HomeAssistant, storage: FrigatePrivacyStorage
) -> FrigatePrivacyScheduler:
    """Create and start the integration scheduler."""
    scheduler = FrigatePrivacyScheduler(hass, storage)
    scheduler.async_start()
    return scheduler


def _already_paused_by_schedule(
    state: dict[str, Any] | None, schedule_id: str
) -> bool:
    return bool(state and state.get("source") == "schedule" and state.get("schedule_id") == schedule_id)


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
