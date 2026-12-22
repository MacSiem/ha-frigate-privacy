"""A timed privacy pause survives a Home Assistant restart.

During startup the HA Frigate camera entity briefly reports ``streaming``
(and its switches ``unavailable``) before Frigate's MQTT state arrives. That
default is not evidence that somebody re-enabled the camera, so it must never
end a persisted pause early. While targets settle the pause is re-enforced
instead, and its deadline timer is armed again.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "ha_frigate_privacy"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


sched = _load("fpr_restart_settle_sched", ROOT / "tests" / "test_scheduler_recovery.py")
scheduler_module = sched.scheduler_module
real_failsafe = _load("fpr_restart_settle_failsafe", PKG / "failsafe.py")
resil = _load("fpr_restart_settle_resilience", ROOT / "tests" / "test_channels_resilience.py")


class _Camera(sched._State):
    def __init__(self, state, features=0):
        super().__init__(state)
        self.attributes = {"supported_features": features}


class _Guard:
    """Records re-enforcement requests from the scheduler."""

    def __init__(self):
        self.calls = []

    async def async_reenforce(self, camera_id, reason, **_kwargs):
        self.calls.append((camera_id, reason))
        return "paused"


def _record(now, **overrides):
    """The persisted przedpokoj-style record: a 30 minute manual pause, 18 minutes in."""
    record = {
        "camera_id": "front",
        "camera_entity_id": "camera.front",
        "phase": "paused",
        "active": True,
        "source": "manual",
        "operation_id": "quick-pause-all-front",
        "switches": ["switch.front_review_alerts"],
        "camera_toggled": True,
        "frigate_prefix": "frigate",
        "started_at": (now - timedelta(minutes=18)).isoformat(),
        "ends_at": (now + timedelta(minutes=12)).isoformat(),
    }
    record.update(overrides)
    return record


def _hass(values, guard):
    hass = sched._OverrideHass(values)
    hass.data = {"ha_frigate_privacy": {"restart_guard": guard}}
    hass.is_running = True
    return hass


def _patch_scheduler(scheduled=None):
    previous = (
        scheduler_module.decide_manual_override,
        scheduler_module.async_track_point_in_utc_time,
        scheduler_module.async_track_state_change_event,
    )
    scheduler_module.decide_manual_override = real_failsafe.decide_manual_override

    def track(_hass, callback, when):
        if scheduled is not None:
            scheduled.append((when, callback))
        return lambda: None

    scheduler_module.async_track_point_in_utc_time = track
    scheduler_module.async_track_state_change_event = lambda *_a, **_k: lambda: None
    return previous


def _restore(previous):
    (
        scheduler_module.decide_manual_override,
        scheduler_module.async_track_point_in_utc_time,
        scheduler_module.async_track_state_change_event,
    ) = previous


def test_startup_streaming_default_does_not_end_a_timed_pause():
    """Regression for the 2026-12-06 report: restart must not shorten a pause."""
    previous = _patch_scheduler()
    try:
        async def scenario():
            now = datetime.now(timezone.utc)
            storage = sched._Storage({"front": _record(now)})
            guard = _Guard()
            hass = _hass({
                # Frigate camera entity default before MQTT state arrives.
                "camera.front": _Camera("streaming", features=2),
                "switch.front_review_alerts": sched._State("unavailable"),
            }, guard)
            scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
            scheduler._handle_started(None)
            for task in list(scheduler._owned_tasks):
                task.cancel()
            await scheduler._async_handle_manual_overrides()
            await scheduler.async_stop()
            return hass, storage, guard

        hass, storage, guard = asyncio.run(scenario())
    finally:
        _restore(previous)

    record = storage.paused["front"]
    assert record["active"] is True and record["phase"] == "paused"
    assert not record.get("overridden")
    assert guard.calls == [("front", "ha_restarted")]
    # Only the payload-free refresh for the card ("restoring privacy"), no public event.
    assert hass.bus.events == [("ha_frigate_privacy_state_changed", {})]
    assert hass.services.calls == []


def test_reappearing_camera_entity_is_reenforced_not_overridden():
    """A Frigate entity that comes back from unavailable settles before any override verdict."""
    previous = _patch_scheduler()
    try:
        async def scenario():
            now = datetime.now(timezone.utc)
            storage = sched._Storage({"front": _record(now)})
            guard = _Guard()
            hass = _hass({
                "camera.front": _Camera("streaming", features=2),
                "switch.front_review_alerts": sched._State("off"),
            }, guard)
            scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
            ticks = []

            async def tick(_now=None):
                ticks.append(_now)

            scheduler.async_tick = tick
            listeners = []
            scheduler_module.async_track_state_change_event = (
                lambda _hass, _ids, callback: listeners.append(callback) or (lambda: None)
            )
            await scheduler._async_refresh_override_watch()
            # The Frigate integration reloads: unavailable -> streaming.
            listeners[0](sched.types.SimpleNamespace(data={
                "entity_id": "camera.front",
                "old_state": sched._State("unavailable"),
                "new_state": sched._State("streaming"),
            }))
            await asyncio.sleep(0)
            await scheduler._async_handle_manual_overrides()
            await scheduler.async_stop()
            return storage, guard, ticks

        storage, guard, ticks = asyncio.run(scenario())
    finally:
        _restore(previous)

    assert ticks, "a state change still triggers a reconcile tick"
    assert storage.paused["front"]["active"] is True
    assert not storage.paused["front"].get("overridden")
    assert guard.calls == [("front", "target_reappeared")]


def test_settled_external_reenable_is_still_reported_as_override():
    """Outside the settle window a real re-enable keeps the truthful override verdict."""
    previous = _patch_scheduler()
    try:
        async def scenario():
            now = datetime.now(timezone.utc)
            storage = sched._Storage({"front": _record(now)})
            guard = _Guard()
            hass = _hass({
                "camera.front": _Camera("streaming", features=2),
                "switch.front_review_alerts": sched._State("off"),
            }, guard)
            scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
            # This run reads the pause back: camera disabled, switch off.
            hass.states.values["camera.front"] = _Camera("idle", features=0)
            await scheduler._async_handle_manual_overrides()
            # Then somebody turns the camera on again in Home Assistant.
            hass.states.values["camera.front"] = _Camera("streaming", features=2)
            scheduler._user_on.add("camera.front")
            await scheduler._async_handle_manual_overrides()
            await scheduler.async_stop()
            return storage, guard

        storage, guard = asyncio.run(scenario())
    finally:
        _restore(previous)

    assert storage.paused["front"]["overridden"] is True
    assert storage.paused["front"]["active"] is False
    assert guard.calls == []


def test_settle_window_ends_with_a_recheck_tick():
    scheduled = []
    previous = _patch_scheduler(scheduled)
    try:
        async def scenario():
            storage = sched._Storage({})
            hass = _hass({}, _Guard())
            scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
            started = datetime.now(timezone.utc)
            scheduler._handle_started(None)
            for task in list(scheduler._owned_tasks):
                task.cancel()
            await asyncio.sleep(0)
            armed = [when for when, _ in scheduled]
            await scheduler.async_stop()
            return started, armed

        started, armed = asyncio.run(scenario())
    finally:
        _restore(previous)

    assert len(armed) == 1
    assert armed[0] - started >= scheduler_module.TARGET_SETTLE - timedelta(seconds=1)


def test_minute_tick_waits_until_home_assistant_has_started():
    """Authoritative reconcile never runs before HA has started (load-order absences)."""
    async def scenario():
        hass = _hass({}, _Guard())
        hass.is_running = False
        scheduler = scheduler_module.FrigatePrivacyScheduler(hass, sched._Storage({}))
        ticks = []

        async def tick(_now=None):
            ticks.append(_now)

        scheduler.async_tick = tick
        scheduler._handle_time(datetime.now(timezone.utc))
        await asyncio.sleep(0)
        before = list(ticks)
        hass.is_running = True
        scheduler._handle_time(datetime.now(timezone.utc))
        await asyncio.sleep(0)
        await scheduler.async_stop()
        return before, ticks

    before, ticks = asyncio.run(scenario())
    assert before == []
    assert len(ticks) == 1


def test_restart_rearms_future_deadline_and_keeps_pause():
    """The first tick after a restart arms the persisted deadline and resumes nothing."""
    scheduled = []
    previous = _patch_scheduler(scheduled)
    saved = (
        scheduler_module.async_recover_transitions,
        scheduler_module.async_resume_camera,
        scheduler_module.discover_frigate_cameras,
    )
    try:
        async def scenario():
            now = datetime.now(timezone.utc)
            storage = sched._Storage({"front": _record(now)})
            resumed = []

            async def recover(_hass, _storage, *_args):
                return {"recovered": [], "held": []}

            async def resume(_hass, _storage, camera_id, **kwargs):
                resumed.append((camera_id, kwargs))

            scheduler_module.async_recover_transitions = recover
            scheduler_module.async_resume_camera = resume
            scheduler_module.discover_frigate_cameras = lambda _hass: [{"camera_id": "front"}]
            guard = _Guard()
            hass = _hass({
                "camera.front": _Camera("idle", features=0),
                "switch.front_review_alerts": sched._State("off"),
            }, guard)
            scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
            await scheduler.async_tick()
            armed = {camera_id: key for camera_id, (key, _unsub) in scheduler._deadline_unsubs.items()}
            await scheduler.async_stop()
            return storage, resumed, armed, guard

        storage, resumed, armed, guard = asyncio.run(scenario())
    finally:
        _restore(previous)
        (
            scheduler_module.async_recover_transitions,
            scheduler_module.async_resume_camera,
            scheduler_module.discover_frigate_cameras,
        ) = saved

    record = storage.paused["front"]
    assert resumed == []
    assert record["active"] is True and not record.get("overridden")
    assert armed == {"front": f"quick-pause-all-front:{datetime.fromisoformat(record['ends_at']).isoformat()}"}
    assert any(when == datetime.fromisoformat(record["ends_at"]) for when, _ in scheduled)
    assert guard.calls == []


def _reenforce(camera_state):
    async def scenario():
        hass, storage, broker, bridge = resil._setup()
        guard = resil.resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(resil.PREFIX)
        await resil.control.async_pause_camera(hass, storage, "front")
        assert storage.paused["front"]["phase"] == "paused"
        before = json.loads(json.dumps(storage.paused["front"]))
        hass.services.calls.clear()
        hass.bus.events.clear()
        hass.states.values["camera.front"].state = camera_state
        result = await guard.async_reenforce("front", "ha_restarted")
        await guard.async_stop()
        return hass, storage, before, result

    return asyncio.run(scenario())


def test_guard_reenforce_turns_a_reenabled_camera_off_and_keeps_the_pause():
    hass, storage, before, result = _reenforce("streaming")
    record = storage.paused["front"]
    assert result == "paused"
    assert ("camera", "turn_off", "camera.front") in hass.services.calls
    assert record["active"] is True and record["phase"] == "paused"
    assert record["ends_at"] == before["ends_at"]
    assert record["reapply_outcomes"]["camera.front"] == "reapplied"
    assert record["last_interruption"] == {
        "reason": "ha_restarted", "at": record["last_interruption"]["at"], "confirmed": True,
    }
    assert resil.status.privacy_enforced(record) is resil.status.privacy_enforced(before)
    # The pause did not change phase, so no public paused/partial event is re-fired.
    assert resil._events(hass, "paused") == [] and resil._events(hass, "partial") == []


def test_guard_reenforce_waits_for_an_unavailable_camera_without_touching_the_record():
    hass, storage, before, result = _reenforce("unavailable")
    record = storage.paused["front"]
    assert result == "pending"
    assert record == before
    assert [call for call in hass.services.calls if call[0] == "camera"] == []


def test_guard_reenforce_continues_an_interrupted_pause_only_when_the_scheduler_asks():
    """QA D6: after one failed re-apply the pause is partial/interrupted; the scheduler's retries must still act."""
    async def scenario():
        hass, storage, broker, bridge = resil._setup()
        guard = resil.resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(resil.PREFIX)
        await resil.control.async_pause_camera(hass, storage, "front")
        # What the first failed re-apply left behind after the restart.
        storage.paused["front"].update(phase="partial", interrupted_from="paused",
                                       reason="ha_restarted", reason_before_interruption=None)
        hass.states.values["camera.front"].state = "streaming"
        hass.services.calls.clear()
        refused = await guard.async_reenforce("front", "ha_restarted")
        untouched = [call for call in hass.services.calls if call[0] == "camera"]
        result = await guard.async_reenforce("front", "ha_restarted", allow_interrupted=True)
        await guard.async_stop()
        return hass, storage, refused, untouched, result

    hass, storage, refused, untouched, result = asyncio.run(scenario())
    record = storage.paused["front"]
    assert refused is None and untouched == [], "the guard's own path still leaves interrupted pauses to its retries"
    assert result == "paused"
    assert ("camera", "turn_off", "camera.front") in hass.services.calls
    assert record["phase"] == "paused" and record["active"] is True
    assert record.get("interrupted_from") is None and record.get("reason") is None
    assert record["last_interruption"]["confirmed"] is True
    assert resil._events(hass, "paused"), "the pause is announced as enforced again"


class _LateFrigateGuard(_Guard):
    """Like the real guard: a failed re-apply leaves the pause interrupted, and an
    interrupted pause is only re-applied when the caller allows it. Frigate obeys
    turn_off only after ``obey_after`` seconds."""

    def __init__(self, hass_ref, storage, clock, obey_after):
        super().__init__()
        self.hass_ref, self.storage, self.clock, self.obey_after = hass_ref, storage, clock, obey_after
        self.start = clock["now"]

    async def async_reenforce(self, camera_id, reason, allow_interrupted=False):
        record = self.storage.paused[camera_id]
        if record.get("interrupted_from") and not allow_interrupted:
            return None
        self.calls.append((camera_id, reason))
        if (self.clock["now"] - self.start).total_seconds() >= self.obey_after:
            self.hass_ref[0].states.values["switch.front_review_alerts"].state = "off"
            self.hass_ref[0].states.values["camera.front"] = _Camera("idle", features=0)
            record.update(phase=record.get("interrupted_from") or record["phase"], interrupted_from=None)
            return "paused"
        record.update(phase="partial", interrupted_from=record.get("interrupted_from") or "paused")
        return "partial"


def test_reapply_retries_with_backoff_after_a_failed_attempt_until_frigate_obeys():
    """QA D6: Frigate executes turn_off only after 90 s and after 6 min; retries never stop."""
    for obey_after in (90, 360):
        scheduled = []
        previous = _patch_scheduler(scheduled)
        clock = {"now": datetime.now(timezone.utc)}
        real_datetime = scheduler_module.datetime

        class _Clock(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return clock["now"] if tz else clock["now"].astimezone()

        scheduler_module.datetime = _Clock
        try:
            async def scenario():
                start = clock["now"]
                storage = sched._Storage({"front": _record(start)})
                ref = [None]
                guard = _LateFrigateGuard(ref, storage, clock, obey_after)
                hass = _hass({
                    "camera.front": _Camera("streaming", features=2),
                    "switch.front_review_alerts": sched._State("on"),
                }, guard)
                ref[0] = hass
                scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
                scheduler._handle_started(None)
                for task in list(scheduler._owned_tasks):
                    task.cancel()
                confirmed_at = None
                for step in range(1, 61):
                    clock["now"] = start + timedelta(seconds=10 * step)
                    await scheduler._async_handle_manual_overrides()
                    record = storage.paused["front"]
                    assert record["active"] is True and not record.get("overridden"), (obey_after, step)
                    if confirmed_at is None and not scheduler.reapplying():
                        confirmed_at = step * 10
                phase = storage.paused["front"]["phase"]
                hass.states.values["switch.front_review_alerts"].state = "on"
                scheduler._user_on.add("switch.front_review_alerts")  # a user's change (6.11.0 QA, D8)
                await scheduler._async_handle_manual_overrides()
                await scheduler.async_stop()
                return storage, guard, confirmed_at, phase

            storage, guard, confirmed_at, phase = asyncio.run(scenario())
        finally:
            scheduler_module.datetime = real_datetime
            _restore(previous)
        assert confirmed_at is not None and confirmed_at <= obey_after + 310, (obey_after, confirmed_at, guard.calls)
        assert phase == "paused"
        assert storage.paused["front"]["overridden"] is True, "a re-enable after the confirmed re-apply is an override"


class _SwitchingGuard(_Guard):
    """Turns the pause's targets off, like a confirmed re-apply."""

    def __init__(self, hass_ref):
        super().__init__()
        self.hass_ref = hass_ref
        self.effective = True

    async def async_reenforce(self, camera_id, reason, **_kwargs):
        self.calls.append((camera_id, reason))
        if self.effective:
            self.hass_ref[0].states.values["switch.front_review_alerts"].state = "off"
            self.hass_ref[0].states.values["camera.front"] = _Camera("idle", features=0)
        return "paused"


def test_ha_restart_defaults_never_end_a_pause_before_a_confirmed_reapply():
    """O1: Frigate defaults (all on) after an HA restart are re-applied, even after the settle window."""
    previous = _patch_scheduler()
    try:
        async def scenario():
            now = datetime.now(timezone.utc)
            storage = sched._Storage({"front": _record(now)})
            ref = [None]
            guard = _SwitchingGuard(ref)
            guard.effective = False  # Frigate keeps reporting its defaults for a while
            hass = _hass({
                "camera.front": _Camera("streaming", features=2),
                "switch.front_review_alerts": sched._State("on"),
            }, guard)
            ref[0] = hass
            scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
            scheduler._handle_started(None)
            for task in list(scheduler._owned_tasks):
                task.cancel()
            # The 120 s settle window passed without a successful re-apply.
            scheduler._settle_until = now - timedelta(seconds=1)
            await scheduler._async_handle_manual_overrides()
            still_paused = storage.paused["front"]["active"] is True and not storage.paused["front"].get("overridden")
            # The next re-apply (after its backoff) succeeds; the state change
            # triggers another check that reads the targets back off: confirmed.
            guard.effective = True
            assert scheduler.reapplying() == ["front"]
            scheduler._reapply["front"] = (datetime.now(timezone.utc), scheduler_module.REAPPLY_RETRY_FIRST)
            await scheduler._async_handle_manual_overrides()
            await scheduler._async_handle_manual_overrides()
            assert scheduler.reapplying() == []
            confirmed = scheduler._confirmed.get("front") == storage.paused["front"]["started_at"]
            # A change after the confirmed re-apply is a real manual override.
            hass.states.values["switch.front_review_alerts"].state = "on"
            scheduler._user_on.add("switch.front_review_alerts")  # a user's change (6.11.0 QA, D8)
            await scheduler._async_handle_manual_overrides()
            await scheduler.async_stop()
            return storage, guard, still_paused, confirmed

        storage, guard, still_paused, confirmed = asyncio.run(scenario())
    finally:
        _restore(previous)

    assert still_paused, "privacy never ends by itself because of a restart"
    assert confirmed
    assert guard.calls == [("front", "ha_restarted"), ("front", "ha_restarted")]
    assert storage.paused["front"]["overridden"] is True
    assert storage.paused["front"]["active"] is False


class _PendingGuard(_Guard):
    """Frigate without MQTT: every re-apply stays pending, targets stay on."""

    async def async_reenforce(self, camera_id, reason, **_kwargs):
        self.calls.append((camera_id, reason))
        return "pending"


def _o1_pending_run(started_offset):
    """Targets report on for the whole settle window and long after; re-apply stays pending."""
    scheduled = []
    previous = _patch_scheduler(scheduled)
    clock = {"now": datetime.now(timezone.utc)}
    real_datetime = scheduler_module.datetime

    class _Clock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"] if tz else clock["now"].astimezone()

    scheduler_module.datetime = _Clock
    try:
        async def scenario():
            start = clock["now"]
            storage = sched._Storage({"front": _record(start, started_at=(start + started_offset).isoformat())})
            guard = _PendingGuard()
            hass = _hass({
                "camera.front": _Camera("streaming", features=2),
                "switch.front_review_alerts": sched._State("on"),
            }, guard)
            scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
            scheduler._handle_started(None)
            for task in list(scheduler._owned_tasks):
                task.cancel()
            seen = []
            # Ten minutes of 10-second checks, well past the 120 s window and the 90 s grace.
            for step in range(61):
                clock["now"] = start + timedelta(seconds=10 * step)
                await scheduler._async_handle_manual_overrides()
                record = storage.paused["front"]
                seen.append((record["active"], bool(record.get("overridden"))))
            reapplying = getattr(scheduler, "reapplying", list)()
            await scheduler.async_stop()
            return storage, guard, seen, reapplying, start

        return asyncio.run(scenario())
    finally:
        scheduler_module.datetime = real_datetime
        _restore(previous)


def test_ha_restart_with_reapply_pending_for_the_whole_window_never_ends_the_pause():
    """O1 kit repro (9916d6a, 1 of 6): pause started before the restart, re-apply pending throughout."""
    storage, guard, seen, reapplying, _start = _o1_pending_run(-timedelta(minutes=2))
    assert all(active and not overridden for active, overridden in seen)
    assert storage.paused["front"]["active"] is True and not storage.paused["front"].get("overridden")
    assert reapplying == ["front"], "the card shows that privacy is being restored"
    # Re-applied with backoff (15 s, 30 s, 60 s, 120 s, 240 s, 300 s ...), not on every check.
    assert 4 <= len(guard.calls) <= 8
    assert {reason for _camera, reason in guard.calls} == {"ha_restarted"}


def test_pause_recorded_after_the_ha_start_but_never_read_back_off_is_not_overridden():
    """O1 kit evidence: the record's started_at came after the start (o1-run1-period.json)."""
    storage, guard, seen, reapplying, _start = _o1_pending_run(timedelta(seconds=5))
    assert all(active and not overridden for active, overridden in seen)
    assert reapplying == ["front"]
    assert guard.calls


