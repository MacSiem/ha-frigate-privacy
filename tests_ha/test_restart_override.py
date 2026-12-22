"""A Home Assistant restart never ends privacy by itself (6.11.0 QA, O1).

Kit repro on 9916d6a (1 of 6 restarts): Frigate entities report their
defaults (everything on) after the start, the re-apply stays pending (no MQTT)
for the whole 120 s settle window, and the pause ended as a manual override.
"""

import logging

import pytest
from datetime import timedelta

from homeassistant.core import Context, HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ha_frigate_privacy.const import DOMAIN
from custom_components.ha_frigate_privacy.scheduler import FrigatePrivacyScheduler
from custom_components.ha_frigate_privacy.storage import FrigatePrivacyStorage


class _PendingGuard:
    """The restart guard while Frigate's MQTT is not connected: nothing reads back off."""

    def __init__(self):
        self.calls = []

    async def async_reenforce(self, camera_id, reason, **_kwargs):
        self.calls.append((camera_id, reason))
        return "pending"


async def test_reapply_pending_through_the_settle_window_never_ends_the_pause(
    hass: HomeAssistant, freezer, caplog
):
    caplog.set_level(logging.INFO)
    hass.states.async_set("switch.garden_detect", "on")
    hass.states.async_set("switch.garden_recordings", "on")
    hass.states.async_set("camera.garden", "streaming", {"supported_features": 2})
    storage = FrigatePrivacyStorage(hass)
    guard = _PendingGuard()
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    start = dt_util.utcnow()
    # As in o1-run1-period.json: the stored pause began right after the start.
    await storage.async_set_paused("garden", {
        "phase": "paused", "source": "manual", "operation_id": "probe-o1",
        "camera_entity_id": "camera.garden", "camera_toggled": True,
        "switches": ["switch.garden_detect", "switch.garden_recordings"],
        "started_at": (start + timedelta(seconds=5)).isoformat(),
        "ends_at": (start + timedelta(minutes=45)).isoformat(),
    })
    scheduler = FrigatePrivacyScheduler(hass, storage)
    scheduler._handle_started(None)
    await hass.async_block_till_done()
    try:
        for _step in range(60):  # ten minutes, past the 120 s window and the 90 s grace
            freezer.tick(timedelta(seconds=10))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            await scheduler.async_tick()
            record = await storage.async_get_record("garden")
            assert record["active"] is True and not record.get("overridden"), record.get("reason")
        assert scheduler.reapplying() == ["garden"]
        assert guard.calls and {reason for _c, reason in guard.calls} == {"ha_restarted"}
        assert len(guard.calls) <= 10, "re-applied with backoff, not on every check"
        # Once a re-apply is read back off, a later re-enable is a real override.
        hass.states.async_set("switch.garden_detect", "off")
        hass.states.async_set("switch.garden_recordings", "off")
        hass.states.async_set("camera.garden", "idle", {"supported_features": 0})
        await hass.async_block_till_done()
        await scheduler.async_tick()
        assert scheduler.reapplying() == []
        # A Home Assistant user's change (6.11.0 QA, D8: no stabilization window).
        hass.states.async_set("switch.garden_detect", "on", context=Context(user_id="synthetic-user"))
        await hass.async_block_till_done()
        await scheduler.async_tick()
        record = await storage.async_get_record("garden")
        assert record.get("overridden") is True and record["reason"] == "manual_override"
    finally:
        await scheduler.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]


class _NoMqtt:
    async def async_start(self):
        """Nothing to subscribe to."""

    def add_listener(self, _listener):
        return lambda: None

    def recently_disturbed(self, _prefix):
        return False


@pytest.mark.parametrize("obey_after", [90, 360])
async def test_reapply_keeps_retrying_after_a_failed_attempt_until_frigate_obeys(
    hass: HomeAssistant, freezer, caplog, monkeypatch, obey_after
):
    """QA D6 (kit scenario oc on dce2bf7): Frigate ignores turn_off for a while after the restart.

    The first failed re-apply left the pause interrupted (partial), after which
    the guard refused further re-applies and nothing turned the targets off
    again. The re-apply must continue with backoff until Frigate obeys, the
    pause must return to paused, and only a later re-enable is an override.
    """
    from custom_components.ha_frigate_privacy import resilience

    caplog.set_level(logging.INFO)
    targets = ["switch.garden_detect", "switch.garden_recordings"]
    for entity_id in targets:
        hass.states.async_set(entity_id, "on")
    start = dt_util.utcnow()
    commands = []

    async def turn_off(call):
        for entity_id in call.data["entity_id"] if isinstance(call.data["entity_id"], list) else [call.data["entity_id"]]:
            commands.append((dt_util.utcnow() - start).total_seconds())
            if dt_util.utcnow() - start >= timedelta(seconds=obey_after):
                hass.states.async_set(entity_id, "off")

    hass.services.async_register("switch", "turn_off", turn_off)

    async def readback(_hass, entity_id, expected):  # one read instead of 2 s of polling
        state = hass.states.get(entity_id)
        return state is not None and state.state == expected

    monkeypatch.setattr(resilience, "_confirm_state", readback)
    storage = FrigatePrivacyStorage(hass)
    guard = resilience.FrigateRestartGuard(hass, storage, _NoMqtt())
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    await storage.async_set_paused("garden", {
        "phase": "paused", "source": "manual", "operation_id": "probe-oc", "frigate_prefix": "frigate",
        "switches": targets,
        "started_at": (start - timedelta(minutes=2)).isoformat(),
        "ends_at": (start + timedelta(minutes=45)).isoformat(),
    })
    scheduler = FrigatePrivacyScheduler(hass, storage)
    scheduler._handle_started(None)
    await hass.async_block_till_done()
    confirmed_at = None
    try:
        for step in range(1, 61):  # ten minutes
            freezer.tick(timedelta(seconds=10))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            await scheduler.async_tick()
            record = await storage.async_get_record("garden")
            assert record["active"] is True and not record.get("overridden"), (step, record.get("reason"))
            if confirmed_at is None and not scheduler.reapplying():
                confirmed_at = step * 10
        assert commands, "the re-apply sent turn_off"
        assert any(at >= obey_after for at in commands), f"turn_off still sent after {obey_after} s: {commands}"
        assert confirmed_at is not None and confirmed_at <= obey_after + 310, (confirmed_at, commands)
        record = await storage.async_get_record("garden")
        assert record["phase"] == "paused" and not record.get("interrupted_from"), record
        assert all(hass.states.get(entity_id).state == "off" for entity_id in targets)
        # A re-enable after the confirmed re-apply is a real manual override.
        # A Home Assistant user's change (6.11.0 QA, D8: no stabilization window).
        hass.states.async_set("switch.garden_detect", "on", context=Context(user_id="synthetic-user"))
        await hass.async_block_till_done()
        await scheduler.async_tick()
        record = await storage.async_get_record("garden")
        assert record.get("overridden") is True and record["reason"] == "manual_override"
    finally:
        await scheduler.async_stop()
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]


SCOPE_SWITCHES = [
    "switch.garden_detect", "switch.garden_recordings", "switch.garden_snapshots", "switch.garden_motion",
    "switch.garden_audio_detection", "switch.garden_review_alerts", "switch.garden_review_detections",
]


def _frigate_garden(hass):
    """Frigate's garden entities in the real registry, so the pause scope resolves them."""
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    source = MockConfigEntry(domain="frigate", data={}, unique_id="synthetic-frigate-d7")
    source.add_to_hass(hass)
    hass.data["frigate"] = {source.entry_id: {"config": {"version": "0.18.0", "cameras": {"garden": {}}}}}
    registry = er.async_get(hass)
    for entity_id in [*SCOPE_SWITCHES, "camera.garden"]:
        domain, object_id = entity_id.split(".", 1)
        registry.async_get_or_create(domain, "frigate", f"{source.entry_id}:{domain}:{object_id}",
                                     suggested_object_id=object_id, config_entry=source)


def _defaults_after_start(hass):
    for entity_id in SCOPE_SWITCHES:
        hass.states.async_set(entity_id, "on")
    hass.states.async_set("camera.garden", "streaming", {"supported_features": 2})


async def test_restart_reapplies_and_confirms_the_whole_scope_not_only_the_switch_the_pause_turned_off(
    hass: HomeAssistant, freezer, caplog, monkeypatch
):
    """QA D7 (kit oc160_2 on edec83c): pause garden, the user turns detect on
    (manual override), resume, pause again. The second record held only detect,
    the other targets were off after the override. After an HA restart with
    Frigate's defaults (everything on) only detect was turned off and checked,
    and the card said privacy was confirmed while camera.garden streamed.
    """
    from custom_components.ha_frigate_privacy import resilience

    caplog.set_level(logging.INFO)
    _frigate_garden(hass)
    _defaults_after_start(hass)

    async def switch_service(call):
        ids = call.data["entity_id"] if isinstance(call.data["entity_id"], list) else [call.data["entity_id"]]
        for entity_id in ids:
            hass.states.async_set(entity_id, "on" if call.service == "turn_on" else "off")

    async def camera_service(call):
        ids = call.data["entity_id"] if isinstance(call.data["entity_id"], list) else [call.data["entity_id"]]
        for entity_id in ids:
            if call.service == "turn_on":
                hass.states.async_set(entity_id, "streaming", {"supported_features": 2})
            else:
                hass.states.async_set(entity_id, "idle", {"supported_features": 0})

    for service in ("turn_on", "turn_off"):
        hass.services.async_register("switch", service, switch_service)
        hass.services.async_register("camera", service, camera_service)

    async def readback(_hass, entity_id, expected):
        state = hass.states.get(entity_id)
        return state is not None and state.state == expected

    async def camera_off(_hass, entity_id, **_kwargs):
        state = hass.states.get(entity_id)
        return state is not None and state.state == "idle"

    monkeypatch.setattr(resilience, "_confirm_state", readback)
    monkeypatch.setattr(resilience, "_confirm_camera_disabled", camera_off)
    storage = FrigatePrivacyStorage(hass)
    guard = resilience.FrigateRestartGuard(hass, storage, _NoMqtt())
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    start = dt_util.utcnow()
    # The second pause exactly as edec83c stored it.
    preexisting = SCOPE_SWITCHES[1:]
    await storage.async_set_paused("garden", {
        "phase": "paused", "source": "manual", "operation_id": "probe-oc160-2", "frigate_prefix": "frigate",
        "stream_type": "all", "camera_entity_id": "camera.garden", "camera_toggled": False,
        "switches": ["switch.garden_detect"], "planned_switches": ["switch.garden_detect"],
        "preexisting_off": preexisting,
        "target_outcomes": {"switch.garden_detect": "paused", "camera.garden": "preexisting_off",
                            **{entity_id: "preexisting_off" for entity_id in preexisting}},
        "started_at": (start - timedelta(minutes=2)).isoformat(),
        "ends_at": (start + timedelta(minutes=45)).isoformat(),
    })
    scheduler = FrigatePrivacyScheduler(hass, storage)
    scheduler._handle_started(None)
    await hass.async_block_till_done()
    try:
        for _step in range(30):  # five minutes, past the settle window and grace
            freezer.tick(timedelta(seconds=10))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            await scheduler.async_tick()
            record = await storage.async_get_record("garden")
            assert record["active"] is True and not record.get("overridden"), record.get("reason")
        record = await storage.async_get_record("garden")
        states = {entity_id: hass.states.get(entity_id).state for entity_id in [*SCOPE_SWITCHES, "camera.garden"]}
        assert states == {**{entity_id: "off" for entity_id in SCOPE_SWITCHES}, "camera.garden": "idle"}, states
        assert record["phase"] == "paused" and scheduler.reapplying() == []
        # Nothing was turned on by the migration; the end of the pause returns
        # each target to its state before the pause: on for what the restart
        # turned on (unknown before), off for what was off before the pause.
        assert record.get("camera_preexisting_off") is True
        from custom_components.ha_frigate_privacy import control

        async def camera_on(_hass, entity_id, **_kwargs):
            return control._camera_is_enabled(hass, entity_id)

        monkeypatch.setattr(control, "_confirm_state", readback)
        monkeypatch.setattr(control, "_confirm_camera_enabled", camera_on)
        resume = hass.async_create_task(control.async_resume_camera(hass, storage, "garden"))
        for _step in range(60):  # the resume waits briefly for Frigate's side effects
            if resume.done():
                break
            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
        assert resume.done()
        resume.result()
        assert hass.states.get("switch.garden_detect").state == "on"
        assert all(hass.states.get(entity_id).state == "off" for entity_id in preexisting)
        assert hass.states.get("camera.garden").state == "idle"
    finally:
        await scheduler.async_stop()
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]


def _garden_services(hass, monkeypatch, echo=None):
    """Frigate-like switch/camera services and instant readbacks for a real pause.

    ``echo`` ("once" or "loop") imitates the kit's delayed MQTT echo (6.11.0
    QA, D8): 1 s after a turn_off Frigate's stale "on" arrives with the same
    context, 1 s later the real "off". Every service call is recorded.
    """
    from homeassistant.core import callback
    from homeassistant.helpers.event import async_call_later
    from custom_components.ha_frigate_privacy import control, resilience

    calls = []
    echoed = set()

    def _write(entity_id, on, context):
        if entity_id.startswith("camera."):
            hass.states.async_set(entity_id, "streaming" if on else "idle", {"supported_features": 2 if on else 0},
                                  context=context)
        else:
            hass.states.async_set(entity_id, "on" if on else "off", context=context)

    def _echo(entity_id, context):
        if echo is None or (echo == "once" and entity_id in echoed):
            return
        echoed.add(entity_id)
        async_call_later(hass, 1, callback(lambda _now: _write(entity_id, True, context)))
        async_call_later(hass, 2, callback(lambda _now: _write(entity_id, False, context)))

    async def service(call):
        ids = call.data["entity_id"] if isinstance(call.data["entity_id"], list) else [call.data["entity_id"]]
        for entity_id in ids:
            calls.append((call.service, entity_id))
            _write(entity_id, call.service == "turn_on", call.context)
            if call.service == "turn_off":
                _echo(entity_id, call.context)

    switch_service = camera_service = service

    for service in ("turn_on", "turn_off"):
        hass.services.async_register("switch", service, switch_service)
        hass.services.async_register("camera", service, camera_service)

    async def readback(_hass, entity_id, expected, *_args, **_kwargs):
        state = hass.states.get(entity_id)
        return state is not None and state.state == expected

    async def camera_off(_hass, entity_id, **_kwargs):
        return not control._camera_is_enabled(hass, entity_id)

    async def camera_on(_hass, entity_id, **_kwargs):
        return control._camera_is_enabled(hass, entity_id)

    for module in (control, resilience):
        monkeypatch.setattr(module, "_confirm_state", readback)
        monkeypatch.setattr(module, "_confirm_camera_disabled", camera_off)
    monkeypatch.setattr(control, "_confirm_camera_enabled", camera_on)
    return calls


async def _settle(hass, freezer, seconds):
    for _step in range(seconds):
        freezer.tick(timedelta(seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def test_a_target_turned_on_during_a_pause_ends_it_within_seconds(
    hass: HomeAssistant, freezer, caplog, monkeypatch, hass_admin_user
):
    """QA O3 (kit c23daf6, also v6.9.1): turning detect on during a pause was
    noticed only after 93-135 s (90 s grace after the start plus the minute
    tick); meanwhile the card said "Paused" and "Confirmed stopped"."""
    from homeassistant.core import Context
    from custom_components.ha_frigate_privacy import control, resilience

    caplog.set_level(logging.INFO)
    _frigate_garden(hass)
    _defaults_after_start(hass)
    _garden_services(hass, monkeypatch)
    storage = FrigatePrivacyStorage(hass)
    guard = resilience.FrigateRestartGuard(hass, storage, _NoMqtt())
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    scheduler = FrigatePrivacyScheduler(hass, storage)
    try:
        result = await control.async_pause_camera(hass, storage, "garden", duration_minutes=45)
        assert result["phase"] == "paused", result
        await scheduler.async_tick()  # the pause kicks one tick, as the websocket does
        await hass.async_block_till_done()
        # Someone turns detection on: a manual override within 5 seconds.
        hass.states.async_set("switch.garden_detect", "on", context=Context(user_id=hass_admin_user.id))
        await _settle(hass, freezer, 5)
        record = await storage.async_get_record("garden")
        assert record.get("overridden") is True and record["reason"] == "manual_override", record.get("phase")
        assert hass.states.get("switch.garden_detect").state == "on"
    finally:
        await scheduler.async_stop()
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]


async def test_own_reapply_and_a_target_back_from_unavailable_never_end_the_pause(
    hass: HomeAssistant, freezer, caplog, monkeypatch
):
    """QA O3 counterpart: without the time grace the integration's own changes
    and Frigate defaults after an entity returns must still not count."""
    from custom_components.ha_frigate_privacy import control, resilience

    caplog.set_level(logging.INFO)
    _frigate_garden(hass)
    _defaults_after_start(hass)
    _garden_services(hass, monkeypatch)
    storage = FrigatePrivacyStorage(hass)
    guard = resilience.FrigateRestartGuard(hass, storage, _NoMqtt())
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    scheduler = FrigatePrivacyScheduler(hass, storage)
    try:
        result = await control.async_pause_camera(hass, storage, "garden", duration_minutes=45)
        assert result["phase"] == "paused", result
        await scheduler.async_tick()
        await hass.async_block_till_done()
        # The integration's own re-apply (all targets already off) never counts.
        await guard.async_reenforce("garden", "frigate_restarted", allow_interrupted=True)
        await _settle(hass, freezer, 3)
        assert not (await storage.async_get_record("garden")).get("overridden")
        # A Frigate entity coming back from unavailable reports its default first:
        # the pause turns it off again instead of ending.
        hass.states.async_set("switch.garden_motion", "unavailable")
        await hass.async_block_till_done()
        hass.states.async_set("switch.garden_motion", "on")
        await _settle(hass, freezer, 5)
        record = await storage.async_get_record("garden")
        assert record["active"] is True and not record.get("overridden"), record.get("reason")
        assert hass.states.get("switch.garden_motion").state == "off"
        await _settle(hass, freezer, 120)
        record = await storage.async_get_record("garden")
        assert record["active"] is True and not record.get("overridden"), record.get("reason")
    finally:
        await scheduler.async_stop()
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]


ALL_GARDEN = [*SCOPE_SWITCHES, "camera.garden"]


def _all_off(hass):
    return {entity_id: hass.states.get(entity_id).state for entity_id in ALL_GARDEN} == {
        **{entity_id: "off" for entity_id in SCOPE_SWITCHES}, "camera.garden": "idle"}


@pytest.mark.parametrize("echo", ["once", "loop"])
async def test_a_delayed_mqtt_echo_after_the_pause_never_ends_it(
    hass: HomeAssistant, freezer, caplog, monkeypatch, echo
):
    """QA D8 (kit 34e0db9 on 2774e80): Frigate's stale "on" 0.5-3 s after the
    pause's own "off" ended the pause as a manual override and the integration
    turned the whole scope on. An "on" without a Home Assistant user counts
    only when it stays on for 10 s."""
    from custom_components.ha_frigate_privacy import control, resilience

    caplog.set_level(logging.INFO)
    _frigate_garden(hass)
    _defaults_after_start(hass)
    calls = _garden_services(hass, monkeypatch, echo=echo)
    storage = FrigatePrivacyStorage(hass)
    guard = resilience.FrigateRestartGuard(hass, storage, _NoMqtt())
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    scheduler = FrigatePrivacyScheduler(hass, storage)
    try:
        result = await control.async_pause_camera(hass, storage, "garden", duration_minutes=45)
        assert result["phase"] == "paused", result
        await scheduler.async_tick()
        phases = set()
        for _step in range(60):
            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            record = await storage.async_get_record("garden")
            phases.add(record["phase"])
            assert record["active"] is True and not record.get("overridden"), record.get("reason")
        record = await storage.async_get_record("garden")
        assert record["phase"] == "paused" and not record.get("verifying_targets"), record
        assert [c for c in calls if c[0] == "turn_on"] == []
        assert _all_off(hass)
        assert "partial" in phases, "not reported as paused while the echo was checked"
    finally:
        await scheduler.async_stop()
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]


async def test_a_users_resume_does_not_make_an_echo_in_the_next_pause_an_override(
    hass: HomeAssistant, freezer, caplog, monkeypatch, hass_admin_user
):
    """QA round 7 (e425d93): a user resumed and paused again; the "on" of that
    resume was still remembered as a user action, so the first delayed echo of
    the new pause ended it at once and turned the camera on."""
    from homeassistant.core import Context
    from custom_components.ha_frigate_privacy import control, resilience

    caplog.set_level(logging.INFO)
    _frigate_garden(hass)
    _defaults_after_start(hass)
    calls = _garden_services(hass, monkeypatch, echo="loop")
    storage = FrigatePrivacyStorage(hass)
    guard = resilience.FrigateRestartGuard(hass, storage, _NoMqtt())
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    scheduler = FrigatePrivacyScheduler(hass, storage)

    def user():
        return Context(user_id=hass_admin_user.id)

    try:
        await control.async_pause_camera(hass, storage, "garden", duration_minutes=45, context=user())
        await scheduler.async_tick()
        await _settle(hass, freezer, 5)
        await control.async_resume_camera(hass, storage, "garden", context=user())
        await scheduler.async_tick()
        await _settle(hass, freezer, 5)
        assert hass.states.get("switch.garden_detect").state == "on"
        calls.clear()
        result = await control.async_pause_camera(hass, storage, "garden", duration_minutes=45, context=user())
        assert result["phase"] == "paused", result
        await scheduler.async_tick()
        for _step in range(30):
            await _settle(hass, freezer, 1)
            record = await storage.async_get_record("garden")
            assert record["active"] is True and not record.get("overridden"), record.get("reason")
        assert [c for c in calls if c[0] == "turn_on"] == []
        assert _all_off(hass)
        # A real user action during this pause still ends it at once.
        hass.states.async_set("switch.garden_detect", "on", context=user())
        await _settle(hass, freezer, 5)
        assert (await storage.async_get_record("garden")).get("overridden") is True
    finally:
        await scheduler.async_stop()
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]


@pytest.mark.parametrize("echo", ["once", "loop"])
async def test_a_delayed_mqtt_echo_after_the_reapply_on_restart_never_ends_the_pause(
    hass: HomeAssistant, freezer, caplog, monkeypatch, echo
):
    """QA D8, restart variant: each re-apply after an HA restart is answered by
    a stale "on"; the pause must stay, with no turn_on and everything off."""
    from custom_components.ha_frigate_privacy import resilience

    caplog.set_level(logging.INFO)
    _frigate_garden(hass)
    _defaults_after_start(hass)
    calls = _garden_services(hass, monkeypatch, echo=echo)
    storage = FrigatePrivacyStorage(hass)
    guard = resilience.FrigateRestartGuard(hass, storage, _NoMqtt())
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    start = dt_util.utcnow()
    await storage.async_set_paused("garden", {
        "phase": "paused", "source": "manual", "operation_id": "probe-d8", "frigate_prefix": "frigate",
        "stream_type": "all", "camera_entity_id": "camera.garden", "camera_toggled": True,
        "switches": list(SCOPE_SWITCHES), "planned_switches": list(SCOPE_SWITCHES), "preexisting_off": [],
        "target_outcomes": {entity_id: "paused" for entity_id in ALL_GARDEN},
        "started_at": (start - timedelta(minutes=2)).isoformat(),
        "ends_at": (start + timedelta(minutes=45)).isoformat(),
    })
    scheduler = FrigatePrivacyScheduler(hass, storage)
    scheduler._handle_started(None)
    await hass.async_block_till_done()
    try:
        for _step in range(240):  # four minutes, past the settle window
            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            record = await storage.async_get_record("garden")
            assert record["active"] is True and not record.get("overridden"), record.get("reason")
        record = await storage.async_get_record("garden")
        assert record["phase"] == "paused" and not record.get("verifying_targets"), record
        assert [c for c in calls if c[0] == "turn_on"] == []
        assert _all_off(hass)
        assert scheduler.reapplying() == []
    finally:
        await scheduler.async_stop()
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]


async def test_an_on_without_a_user_that_stays_on_for_10_s_ends_the_pause(
    hass: HomeAssistant, freezer, caplog, monkeypatch
):
    """QA D8: a change in the Frigate UI (no Home Assistant user) is an
    override once it has stayed on for 10 s; before that the pause is partial."""
    from homeassistant.core import Context
    from custom_components.ha_frigate_privacy import control, resilience

    caplog.set_level(logging.INFO)
    _frigate_garden(hass)
    _defaults_after_start(hass)
    calls = _garden_services(hass, monkeypatch)
    storage = FrigatePrivacyStorage(hass)
    guard = resilience.FrigateRestartGuard(hass, storage, _NoMqtt())
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    scheduler = FrigatePrivacyScheduler(hass, storage)
    try:
        result = await control.async_pause_camera(hass, storage, "garden", duration_minutes=45)
        assert result["phase"] == "paused", result
        await scheduler.async_tick()
        before = len(calls)
        hass.states.async_set("switch.garden_detect", "on", context=Context())
        await _settle(hass, freezer, 5)
        record = await storage.async_get_record("garden")
        assert record["phase"] == "partial" and record["verifying_targets"] == ["switch.garden_detect"]
        assert not record.get("overridden")
        assert hass.states.get("switch.garden_detect").state == "on", "not turned off while it is checked"
        await _settle(hass, freezer, 7)
        record = await storage.async_get_record("garden")
        assert record.get("overridden") is True and record["reason"] == "manual_override"
        assert ("turn_off", "switch.garden_detect") not in calls[before:]
    finally:
        await scheduler.async_stop()
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]
