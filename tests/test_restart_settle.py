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

    async def async_reenforce(self, camera_id, reason):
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
    assert hass.bus.events == []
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

            async def recover(_hass, _storage):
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


class _SwitchingGuard(_Guard):
    """Turns the pause's targets off, like a confirmed re-apply."""

    def __init__(self, hass_ref):
        super().__init__()
        self.hass_ref = hass_ref
        self.effective = True

    async def async_reenforce(self, camera_id, reason):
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
            # The re-apply now succeeds and is read back: confirmed.
            guard.effective = True
            await scheduler._async_handle_manual_overrides()
            confirmed = "front" in scheduler._boot_confirmed
            # A change after the confirmed re-apply is a real manual override.
            hass.states.values["switch.front_review_alerts"].state = "on"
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


def test_pause_started_after_the_ha_start_needs_no_extra_confirmation():
    previous = _patch_scheduler()
    try:
        async def scenario():
            now = datetime.now(timezone.utc)
            storage = sched._Storage({})
            guard = _Guard()
            hass = _hass({
                "camera.front": _Camera("streaming", features=2),
                "switch.front_review_alerts": sched._State("on"),
            }, guard)
            scheduler = scheduler_module.FrigatePrivacyScheduler(hass, storage)
            scheduler._handle_started(None)
            for task in list(scheduler._owned_tasks):
                task.cancel()
            scheduler._settle_until = now - timedelta(seconds=1)
            # Home Assistant started 10 minutes ago; this pause began 5 minutes ago
            # and was confirmed by its own apply.
            scheduler._boot_at = now - timedelta(minutes=10)
            storage.paused["front"] = _record(now, started_at=(now - timedelta(minutes=5)).isoformat())
            await scheduler._async_handle_manual_overrides()
            await scheduler.async_stop()
            return storage, guard

        storage, guard = asyncio.run(scenario())
    finally:
        _restore(previous)

    assert storage.paused["front"]["overridden"] is True
    assert guard.calls == []
