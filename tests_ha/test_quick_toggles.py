"""Privacy turned on, off and on again faster than Frigate carries the commands out.

Frigate obeys late, but in order, so the "on" from the end of one pause can
arrive in the next one. It is not someone turning the camera on.
"""
import types
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from custom_components.ha_frigate_privacy import channels
from custom_components.ha_frigate_privacy.const import DATA_CHANNELS, DOMAIN
from tests_ha.test_household_full_privacy import home  # noqa: F401 - fixture
from tests_ha.test_late_commands import SNAPSHOTS, Slow, _check_is_due, _end, messages, slow  # noqa: F401 - fixtures
from tests_ha.test_pause_restores_state import (  # noqa: F401 - fixtures
    CAMERA, DETECT, RECORDINGS, _member_pause, _record, _scheduler, _tick, no_waiting, stream,
)


async def _pause(home):  # noqa: F811
    """A household member turns privacy on; returns the context of that command."""
    context = Context(user_id=home.member.id)
    try:
        await home.hass.services.async_call(
            DOMAIN, "pause_camera", {"camera": "garden"}, blocking=True, context=context)
    except HomeAssistantError:
        pass  # not confirmed yet
    await home.hass.async_block_till_done()
    return context


def _write(home, target, on, context=None):  # noqa: F811
    if target == CAMERA:
        home.hass.states.async_set(target, "streaming" if on else "idle", {"supported_features": 3 if on else 0},
                                   context=context)
    else:
        home.hass.states.async_set(target, "on" if on else "off", context=context)


async def _land_until_on(home, slow, context=None):  # noqa: F811
    """Everything up to and with the next "on" is carried out."""
    while slow.queue:
        target, on = slow.queue.pop(0)
        _write(home, target, on, context if on else None)
        await home.hass.async_block_till_done()
        if on:
            return
    raise AssertionError("no late on")


async def _still_private(home):  # noqa: F811
    record = await _record(home)
    assert record["active"] and not record.get("overridden"), record.get("reason")
    return record


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("carries", ["own_command", "nothing"])
@pytest.mark.parametrize("first_off", ["before", "during"])
async def test_a_late_on_from_the_last_end_does_not_end_the_next_pause(
    home, slow, target, carries, first_off,  # noqa: F811
):
    home.set(SNAPSHOTS, False)
    slow.targets = {target}
    await _pause(home)
    await _end(home, "member")
    if first_off == "before":
        await slow.land(next(index for index, (_target, on) in enumerate(slow.queue) if on))
        assert target not in home.running()
    own = await _pause(home)
    await _land_until_on(home, slow, own if carries == "own_command" else None)
    assert target in home.running()
    await _still_private(home)
    slow.targets = set()  # the "off" of this pause was lost; the next one is obeyed
    slow.queue.clear()
    await _tick(home, 3)
    record = await _still_private(home)
    assert home.running() == [] and record["phase"] == "paused"
    assert home.state("privacy").state == "on"
    await _end(home, "member")
    assert sorted(home.running()) == sorted(set(home.targets()) - {SNAPSHOTS})


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("lands", ["all_at_the_end", "one_round_late"])
async def test_many_quick_changes_keep_the_last_choice_and_the_first_state(home, slow, target, lands):  # noqa: F811
    home.set(SNAPSHOTS, False)
    slow.targets = {target}
    for turn in range(4):
        await _pause(home)
        await _end(home, "member")
        if lands == "one_round_late" and turn:
            await _land_until_on(home, slow)
    own = await _pause(home)
    while any(on for _target, on in slow.queue):
        await _land_until_on(home, slow, own)
        await _tick(home)
        await _still_private(home)
    await slow.land()
    slow.targets = set()
    await _tick(home, 3)
    assert home.running() == [] and (await _still_private(home))["phase"] == "paused"
    await _end(home, "member")
    assert sorted(home.running()) == sorted(set(home.targets()) - {SNAPSHOTS})


async def test_a_pause_confirmed_by_the_previous_off_also_returns_everything(home, slow):  # noqa: F811
    """Off is read back from the first pause; the second one ends before its own "off" lands."""
    slow.targets = {RECORDINGS}
    await _pause(home)
    await _end(home, "member")
    await slow.land(next(index for index, (_target, on) in enumerate(slow.queue) if on))
    await _pause(home)
    await _land_until_on(home, slow)
    await _end(home, "member")
    await slow.land(1)  # the "off" of the second pause
    assert RECORDINGS not in home.running()
    await _pause(home)
    await slow.land()
    slow.targets = set()
    await _tick(home, 2)
    assert home.running() == []
    await _end(home, "member")
    assert sorted(home.running()) == sorted(home.targets())


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
async def test_a_user_still_ends_privacy_right_after_a_quick_change(home, slow, messages, target):  # noqa: F811
    slow.targets = {target}
    await _pause(home)
    await _end(home, "member")
    await slow.land(next(index for index, (_target, on) in enumerate(slow.queue) if on))
    await _pause(home)
    await _tick(home)
    slow.queue.clear()
    slow.targets = set()
    _write(home, target, True, Context(user_id=home.admin.id))
    await home.hass.async_block_till_done()
    assert (await _record(home)).get("overridden") is True
    assert sorted(home.running()) == sorted(home.targets())


async def test_the_notification_names_only_what_the_user_turned_on(home, slow, messages):  # noqa: F811
    slow.targets = {RECORDINGS}
    await _pause(home)
    await _end(home, "member")
    await slow.land(next(index for index, (_target, on) in enumerate(slow.queue) if on))
    own = await _pause(home)
    await _tick(home)
    await _land_until_on(home, slow, own)
    messages.clear()
    _write(home, DETECT, True, Context(user_id=home.admin.id))
    await home.hass.async_block_till_done()
    assert (await _record(home)).get("overridden") is True
    assert len(messages) == 1 and DETECT in messages[0]["message"] and RECORDINGS not in messages[0]["message"]


@pytest.mark.parametrize("command", ["first", "try_again"])
async def test_an_on_with_the_context_of_the_pause_itself_is_never_a_manual_change(home, command):  # noqa: F811
    home.refusing.add(DETECT)
    own = await _pause(home)
    if command == "try_again":
        await _pause(home)  # sends nothing to what is off already
    home.refusing.clear()
    await _tick(home, 2)
    _write(home, RECORDINGS, True, own)
    await home.hass.async_block_till_done()
    await _still_private(home)
    await _tick(home, 3)
    assert home.running() == [] and (await _still_private(home))["phase"] == "paused"
    _write(home, RECORDINGS, True, Context(user_id=home.member.id))
    await home.hass.async_block_till_done()
    assert (await _record(home)).get("overridden") is True


async def test_a_change_in_frigate_counts_again_after_two_minutes(home, slow):  # noqa: F811
    slow.targets = {RECORDINGS}
    await _pause(home)
    await _end(home, "member")
    await _pause(home)
    await slow.land()
    await _tick(home)
    record = await _still_private(home)
    left = datetime.fromisoformat(record["returning"]["until"]) - datetime.now(timezone.utc)
    assert timedelta(seconds=100) < left <= timedelta(minutes=2)
    past = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
    await home.storage.async_update_record("garden", returning={**record["returning"], "until": past})
    home.set(RECORDINGS, True)
    await home.hass.async_block_till_done()
    await _still_private(home)
    await _tick(home)
    assert (await _record(home)).get("overridden") is True


async def test_a_home_assistant_restart_does_not_forget_it(hass_storage, home, slow):  # noqa: F811
    slow.targets = {RECORDINGS}
    await _pause(home)
    await _end(home, "member")
    await slow.land(next(index for index, (_target, on) in enumerate(slow.queue) if on))
    own = await _pause(home)
    before = home.storage
    assert await home.hass.config_entries.async_reload(home.entry.entry_id)
    await home.hass.async_block_till_done()
    assert home.storage is not before
    await _tick(home)
    await _still_private(home)
    await _land_until_on(home, slow, own)
    slow.targets = set()
    slow.queue.clear()
    await _tick(home, 3)
    await _still_private(home)
    assert home.running() == []


# --- extra channels -------------------------------------------------------------------------

class Mqtt:
    """Frigate's per-camera topics; ``land`` carries out what was published."""

    def __init__(self, home, monkeypatch):  # noqa: F811
        self.handlers, self.queue = {}, []
        self.bridge = channels.ChannelBridge(
            home.hass, subscribe=self.subscribe, publish=self.publish, is_connected=lambda: True)
        home.hass.data[DOMAIN][DATA_CHANNELS] = self.bridge
        monkeypatch.setattr(channels, "READBACK_TIMEOUT", 0.01)
        monkeypatch.setattr(channels, "RETAINED_WAIT", 0.01)
        entry = next(item for item in home.hass.config_entries.async_entries("frigate"))
        home.hass.data["frigate"] = {entry.entry_id: {"config": {
            "version": "0.18.0", "mqtt": {"topic_prefix": "frigate"}, "cameras": {"garden": {"birdseye": {}}}}}}
        home.hass.states.async_set(CAMERA, "streaming", {"supported_features": 3, "camera_name": "garden"})

    async def subscribe(self, topic, handler):
        self.handlers[topic] = handler
        return lambda: None

    async def publish(self, topic, payload):
        self.queue.append(payload)

    def state(self, payload):
        self.handlers["frigate/+/+/state"](types.SimpleNamespace(
            topic="frigate/garden/birdseye/state", payload=payload))

    def land(self, last):
        """Everything up to and with the next ``last``."""
        while True:
            payload = self.queue.pop(0)
            self.state(payload)
            if payload == last:
                return


async def test_a_late_on_of_an_mqtt_channel_does_not_end_the_next_pause(home, monkeypatch):  # noqa: F811
    mqtt = Mqtt(home, monkeypatch)
    await mqtt.bridge.async_ensure("frigate")
    mqtt.state("ON")
    # The camera entity of this Frigate keeps its name while it is off.
    real = home.set
    monkeypatch.setattr(home, "set", lambda target, on: home.hass.states.async_set(
        CAMERA, "streaming" if on else "idle", {"supported_features": 3 if on else 0, "camera_name": "garden"})
        if target == CAMERA else real(target, on))
    await _pause(home)
    assert (await _record(home))["channel_outcomes"]["birdseye"] == "readback_failed"
    await _end(home, "member")
    mqtt.land("OFF")
    await _pause(home)
    mqtt.land("ON")
    assert mqtt.bridge.current("frigate/garden/birdseye/state") == "ON"
    await _tick(home)
    await _still_private(home)
    while mqtt.queue:
        mqtt.land("OFF")
    await _tick(home, 3)
    record = await _still_private(home)
    assert record["channel_outcomes"]["birdseye"] == "paused" and record["phase"] == "paused"
    # Confirmed off, and once more a late "on" with nothing after it.
    mqtt.state("ON")
    scheduler = _scheduler(home)
    await scheduler.async_tick()
    await _tick(home)
    await _still_private(home)
    assert mqtt.queue == ["OFF"], "told to go off again"
    mqtt.land("OFF")
    await _tick(home, 2)
    assert (await _still_private(home))["phase"] == "paused"
    await _end(home, "member")
    assert mqtt.queue == ["ON"]


# --- the camera's stream --------------------------------------------------------------------

@pytest.mark.parametrize("between", ["nothing", "narrow_pause", "ended_narrow_pause"])
async def test_a_stream_cut_that_lands_after_the_end_is_not_lost_by_the_next_pause(home, stream, between):  # noqa: F811
    stream.up = False
    assert not await _member_pause(home)
    stream.up = True
    await _end(home, "member")
    stream.names.discard("garden")  # the request that got no answer is carried out now
    if between != "nothing":
        await home.admin_pause({"stream_type": "detect"})
    if between == "ended_narrow_pause":
        await _end(home, "admin")
    assert await _member_pause(home)
    await _tick(home)
    assert stream.names == set()
    await _end(home, "member")
    await _check_is_due(home)
    assert stream.names == {"garden"} and sorted(home.running()) == sorted(home.targets())


@pytest.mark.parametrize("answers", ["at_once", "later"])
async def test_a_stream_cut_that_lands_during_a_narrow_pause_is_restored(home, stream, answers):  # noqa: F811
    stream.up = False
    assert not await _member_pause(home)
    stream.up = True
    await _end(home, "member")
    await home.admin_pause({"stream_type": "detect"})
    stream.names.discard("garden")
    cuts = stream.cuts
    if answers == "later":
        stream.up = False
        await _check_is_due(home)
        stream.up = True
    await _check_is_due(home)
    assert stream.names == {"garden"} and stream.cuts == cuts
    assert not (await _record(home)).get("check_after_end")
    await home.hass.data[DOMAIN]["restart_guard"].async_check_restream()
    assert stream.names == {"garden"}, "the narrow pause does not cut it"


# --- a narrow pause in between --------------------------------------------------------------

@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("reads", ["off", "unavailable"])
@pytest.mark.parametrize("narrow_ends", [True, False])
async def test_a_narrow_pause_in_between_forgets_nothing(home, slow, target, reads, narrow_ends):  # noqa: F811
    home.set(SNAPSHOTS, False)
    slow.targets = {target}
    await _pause(home)
    await _end(home, "member")
    await slow.land(next(index for index, (_target, on) in enumerate(slow.queue) if on))
    late = list(slow.queue)
    if reads == "unavailable":
        home.hass.states.async_set(target, "unavailable")
        await home.hass.async_block_till_done()
    await home.admin_pause({"stream_type": "detect"})
    if narrow_ends:
        await _end(home, "admin")
    await _pause(home)
    record = await _record(home)
    assert target not in record["preexisting_off"] and target not in record["unknown_prepause"]
    assert not record["camera_preexisting_off"] and not record["camera_unknown_prepause"]
    slow.queue, slow.targets = late, set()
    if reads == "unavailable":
        home.set(target, False)
        await home.hass.async_block_till_done()
    await slow.land()
    await _tick(home, 3)
    assert home.running() == [] and (await _still_private(home))["phase"] == "paused"
    await _end(home, "member")
    assert sorted(home.running()) == sorted(set(home.targets()) - {SNAPSHOTS})


async def test_what_a_user_turned_off_in_between_stays_off(home, slow):  # noqa: F811
    slow.targets = {RECORDINGS}
    await _pause(home)
    await _end(home, "member")
    await slow.land()
    slow.targets = set()
    await home.admin_pause({"stream_type": "detect"})
    await home.hass.services.async_call(
        "switch", "turn_off", {"entity_id": RECORDINGS}, blocking=True, context=Context(user_id=home.admin.id))
    await home.hass.async_block_till_done()
    await _pause(home)
    await _end(home, "member")
    assert sorted(home.running()) == sorted(set(home.targets()) - {RECORDINGS})


async def test_what_never_came_back_is_named_after_the_narrow_pause(home, slow, messages):  # noqa: F811
    slow.targets, slow.loses_on = {RECORDINGS}, True
    await _pause(home)
    await _end(home, "member")
    await slow.land()
    await home.admin_pause({"stream_type": "detect"})
    messages.clear()
    await _check_is_due(home)
    assert messages == [], "privacy is not off now"
    await _end(home, "admin")
    await _check_is_due(home)
    assert len(messages) == 1 and RECORDINGS in messages[0]["message"]
