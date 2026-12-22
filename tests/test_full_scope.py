"""A pause owns its whole scope (owner decision 21.12, 6.11.0 QA D7).

Kit repro on edec83c: pause garden, someone turns detect on (manual override),
resume, pause again: the new record kept only detect (everything else was off),
and after an HA restart with Frigate's defaults (everything on) only detect was
turned off and read back, so privacy was reported while the camera streamed.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


resil = _load("fpr_full_scope_resilience", ROOT / "tests" / "test_channels_resilience.py")
control, resilience = resil.control, resil.resilience
SWITCHES = ["switch.front_detect", "switch.front_recordings", "switch.front_snapshots", "switch.front_motion"]


def _hass(**states):
    hass, storage, broker, bridge = resil._setup()
    for entity_id in SWITCHES:
        if entity_id not in hass.states.values:
            hass.states.values[entity_id] = resil.rr._State("on")
    hass.entity_registry = resil._Registry(hass.states.values)
    for entity_id, value in states.items():
        hass.states.values[entity_id.replace("__", ".")].state = value
    return hass, storage, broker, bridge


def _disable_camera(hass):
    hass.states.values["camera.front"].state = "idle"
    hass.states.values["camera.front"].attributes["supported_features"] = 0


def _restart_defaults(hass):
    """Frigate's entities right after a Home Assistant start: everything on."""
    for entity_id in SWITCHES:
        hass.states.values[entity_id].state = "on"
    hass.states.values["camera.front"].state = "streaming"
    hass.states.values["camera.front"].attributes["supported_features"] = 2


def _state(hass, entity_id):
    return hass.states.values[entity_id].state


def test_restart_defaults_are_turned_off_for_the_whole_scope_not_only_what_the_pause_turned_off():
    async def scenario():
        # After the earlier override only detect was on; the camera was off.
        hass, storage, broker, bridge = _hass(switch__front_recordings="off", switch__front_snapshots="off",
                                              switch__front_motion="off")
        _disable_camera(hass)
        guard = resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(resil.PREFIX)
        await control.async_pause_camera(hass, storage, "front")
        record = dict(storage.paused["front"])
        _restart_defaults(hass)
        result = await guard.async_reenforce("front", "ha_restarted", allow_interrupted=True)
        after_restart = {entity_id: _state(hass, entity_id) for entity_id in [*SWITCHES, "camera.front"]}
        phase = storage.paused["front"]["phase"]
        await control.async_resume_camera(hass, storage, "front")
        after_resume = {entity_id: _state(hass, entity_id) for entity_id in [*SWITCHES, "camera.front"]}
        await guard.async_stop()
        return record, result, after_restart, phase, after_resume

    record, result, after_restart, phase, after_resume = asyncio.run(scenario())
    assert record["switches"] == ["switch.front_detect"]
    assert set(record["preexisting_off"]) >= {"switch.front_recordings", "switch.front_snapshots", "switch.front_motion"}
    # edec83c: only detect was turned off and read back, yet the pause was confirmed.
    assert after_restart == {**{entity_id: "off" for entity_id in SWITCHES}, "camera.front": "idle"}, after_restart
    assert result == "paused" and phase == "paused"
    assert record.get("camera_preexisting_off") is True
    # The end of the pause returns every target to its state before the pause.
    assert after_resume["switch.front_detect"] == "on"
    assert all(after_resume[entity_id] == "off" for entity_id in SWITCHES[1:]), after_resume
    assert after_resume["camera.front"] == "idle", "a camera off before the pause stays off"


def test_after_a_manual_override_the_other_targets_return_to_their_state_before_the_pause():
    async def scenario():
        hass, storage, broker, bridge = _hass(switch__front_motion="off")
        await bridge.async_ensure(resil.PREFIX)
        await control.async_pause_camera(hass, storage, "front")
        assert all(_state(hass, entity_id) == "off" for entity_id in SWITCHES)
        # Someone turns detection on: a manual override.
        hass.states.values["switch.front_detect"].state = "on"
        hass.services.calls.clear()
        storage.paused["front"].update(active=False, overridden=True)
        results = await control.async_restore_after_override(
            hass, storage, "front", keep_on=["switch.front_detect"], keep_channels=[])
        return hass, storage, results

    hass, storage, results = asyncio.run(scenario())
    assert _state(hass, "switch.front_detect") == "on", "the user's change stays"
    assert _state(hass, "switch.front_recordings") == "on" and _state(hass, "switch.front_snapshots") == "on"
    assert control._camera_is_enabled(hass, "camera.front")
    assert _state(hass, "switch.front_motion") == "off", "off before the pause, off after it"
    assert ("switch", "turn_on", "switch.front_detect") not in hass.services.calls
    assert storage.paused["front"]["override_restore"] == results
    assert results["switch.front_recordings"] == "restored" and results["camera.front"] == "restored"


def test_older_records_are_completed_without_turning_anything_on_and_unknown_targets_stay_off():
    async def scenario():
        hass, storage, broker, bridge = _hass()
        guard = resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(resil.PREFIX)
        await control.async_pause_camera(hass, storage, "front")
        # A record written before 6.11.0 D7: only detect, no camera fields.
        for key in ("unknown_prepause", "camera_preexisting_off", "camera_unknown_prepause"):
            storage.paused["front"].pop(key, None)
        storage.paused["front"].update(
            switches=["switch.front_detect"], planned_switches=["switch.front_detect"], preexisting_off=[],
            camera_toggled=False, camera_planned=False, target_outcomes={"switch.front_detect": "paused"})
        hass.services.calls.clear()
        updates = control.complete_scope(hass, "front", storage.paused["front"])
        calls_during_migration = list(hass.services.calls)
        storage.paused["front"].update(updates)
        _restart_defaults(hass)
        await guard.async_reenforce("front", "ha_restarted", allow_interrupted=True)
        record = dict(storage.paused["front"])
        await control.async_resume_camera(hass, storage, "front")
        hass.final_record = dict(storage.paused["front"])
        await guard.async_stop()
        return hass, updates, calls_during_migration, record

    hass, updates, calls, record = asyncio.run(scenario())
    assert calls == []
    assert set(updates["unknown_prepause"]) == set(SWITCHES[1:]) and updates["camera_unknown_prepause"] is True
    # Turned off after the restart, but on after a restart says nothing about
    # the state before the pause: they stay off when the pause ends, with one
    # notification and a note (owner decision 21.12).
    assert record["switches"] == ["switch.front_detect"] and not record.get("camera_toggled")
    assert set(record["unknown_prepause"]) == set(SWITCHES[1:]) and record["phase"] == "paused"
    assert _state(hass, "switch.front_detect") == "on"
    assert all(_state(hass, entity_id) == "off" for entity_id in SWITCHES[1:])
    assert not control._camera_is_enabled(hass, "camera.front")
    assert ("camera", "turn_on", "camera.front") not in hass.services.calls
    notes = [call for call in hass.services.calls if call[0] == "persistent_notification"]
    assert len(notes) == 1
    assert set(hass.final_record["unknown_left_off"]) == {*SWITCHES[1:], "camera.front"}


def test_a_target_unavailable_at_the_pause_and_seen_on_is_turned_on_again_at_the_end():
    async def scenario():
        hass, storage, broker, bridge = _hass(switch__front_motion="unavailable")
        guard = resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(resil.PREFIX)
        await control.async_pause_camera(hass, storage, "front")
        unknown = list(storage.paused["front"]["unknown_prepause"])
        hass.states.values["switch.front_motion"].state = "on"
        await guard.async_reenforce("front", "ha_restarted", allow_interrupted=True)
        await control.async_resume_camera(hass, storage, "front")
        await guard.async_stop()
        return hass, storage, unknown

    hass, storage, unknown = asyncio.run(scenario())
    assert unknown == ["switch.front_motion"]
    assert _state(hass, "switch.front_motion") == "on"
    assert not storage.paused["front"].get("unknown_left_off")


def test_a_channel_that_went_off_late_is_recorded_unless_frigate_may_have_forgotten_it():
    class Bridge:
        def current(self, _topic):
            return "OFF"

    def item(name):
        return {"via": "mqtt", "topic": f"frigate/front/{name}/state", "set": "off", "previous": "on"}

    names = ("object_descriptions", "notifications")
    record = {"phase": "partial", "channel_set": {name: item(name) for name in names},
              "channel_outcomes": dict.fromkeys(names, "readback_failed")}
    updates = control.seen_off(resil._setup()[0], record, Bridge())
    assert updates["channel_outcomes"] == {"object_descriptions": "paused", "notifications": "readback_failed"}
    assert updates["channel_set"]["object_descriptions"]["confirmed"] is True
    assert "confirmed" not in updates["channel_set"]["notifications"]
