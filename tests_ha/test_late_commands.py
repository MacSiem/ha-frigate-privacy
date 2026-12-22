"""Frigate may carry out "off" only after privacy has ended: everything is on again anyway."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.core import Context

from custom_components.ha_frigate_privacy import control
from custom_components.ha_frigate_privacy.const import DOMAIN
from custom_components.ha_frigate_privacy.control import async_resume_cameras
from custom_components.ha_frigate_privacy.household import household_status
from tests_ha.test_household_full_privacy import home  # noqa: F401 - fixture
from tests_ha.test_pause_restores_state import (  # noqa: F401 - fixtures
    CAMERA, DETECT, RECORDINGS, _member_pause, _record, _scheduler, _tick, no_waiting, stream,
)

SNAPSHOTS = "switch.garden_snapshots"


class Slow:
    """Frigate that carries out the commands for ``targets`` in order, but only on ``land``."""

    def __init__(self, home):
        self.home, self.targets, self.queue, self.loses_on, self.sent = home, set(), [], False, []
        for domain in ("switch", "camera"):
            for service in ("turn_on", "turn_off"):
                home.hass.services.async_register(domain, service, self.handler(service == "turn_on"))

    def handler(self, on):
        async def handle(call):
            ids = call.data["entity_id"]
            for entity_id in ids if isinstance(ids, list) else [ids]:
                self.sent.append((entity_id, on))
                if entity_id in self.targets:
                    self.queue.append((entity_id, on))
                else:
                    self.home.set(entity_id, on)
        return handle

    async def land(self, count=None):
        landing, self.queue = self.queue[:count], self.queue[count:] if count else []
        for entity_id, on in landing:
            if not (on and self.loses_on):
                self.home.set(entity_id, on)
            await self.home.hass.async_block_till_done()


@pytest.fixture
def slow(home):  # noqa: F811
    return Slow(home)


@pytest.fixture
def messages(home):  # noqa: F811
    found = []
    home.hass.bus.async_listen("call_service", lambda event: found.append(event.data["service_data"])
                               if event.data["domain"] == "persistent_notification"
                               and event.data["service"] == "create" else None)
    return found


async def _check_is_due(home):  # noqa: F811
    record = await _record(home)
    check = record.get("check_after_end")
    if check:
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        await home.storage.async_update_record("garden", check_after_end={**check, "at": past})
    await _tick(home)


async def _end(home, how):  # noqa: F811
    if how in {"member", "admin"}:
        await home.action("resume_camera", getattr(home, how), camera="garden")
    elif how == "deadline":
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        await home.storage.async_update_record("garden", ends_at=past)
        await _scheduler(home).async_tick()
    elif how == "schedule":
        await home.storage.async_update_record("garden", source="schedule", active_schedule_ids=["gone"])
        await _scheduler(home).async_tick()
    else:
        await _tick(home)
        home.hass.states.async_set(DETECT, "on", context=Context(user_id=home.admin.id))
        await home.hass.async_block_till_done()
        assert (await _record(home)).get("overridden") is True
    await home.hass.async_block_till_done()
    assert not (await _record(home)).get("active", True)


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("how", ["member", "admin", "deadline", "schedule", "manual_change"])
async def test_what_goes_off_after_the_end_is_turned_on_again(home, slow, messages, target, how):  # noqa: F811
    home.set(SNAPSHOTS, False)
    slow.targets = {target}
    assert not await _member_pause(home)
    await _end(home, how)
    messages.clear()
    await slow.land()
    expected = sorted(set(home.targets()) - {SNAPSHOTS})
    assert sorted(home.running()) == expected
    assert (SNAPSHOTS, True) not in slow.sent, "off before the pause stays off"
    await _check_is_due(home)
    assert sorted(home.running()) == expected and messages == []
    assert not (await _record(home)).get("check_after_end")


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("language", ["en", "pl"])
async def test_what_stays_off_after_the_end_is_named(home, slow, messages, target, language):  # noqa: F811
    home.hass.config.language = language
    slow.targets, slow.loses_on = {target}, True
    assert not await _member_pause(home)
    await _end(home, "member")
    await slow.land()
    messages.clear()
    before = list(slow.sent)
    await _tick(home)
    assert messages == [], "not judged before its time"
    await _check_is_due(home)
    name = home.hass.states.get(target).attributes.get("friendly_name") or target
    assert len(messages) == 1 and name in messages[0]["message"]
    assert ("nie włączyło się" if language == "pl" else "did not turn on again") in messages[0]["message"]
    assert slow.sent == before, "nothing is switched behind anyone's back"
    await _check_is_due(home)
    assert len(messages) == 1


async def test_what_a_user_turned_off_after_the_end_is_left_alone(home, slow, messages):  # noqa: F811
    slow.targets = {RECORDINGS}
    assert not await _member_pause(home)
    await _end(home, "member")
    await slow.land()
    slow.targets = set()
    await home.hass.services.async_call(
        "switch", "turn_off", {"entity_id": RECORDINGS}, blocking=True, context=Context(user_id=home.admin.id))
    await home.hass.async_block_till_done()
    messages.clear()
    before = list(slow.sent)
    await _check_is_due(home)
    assert messages == [] and slow.sent == before and RECORDINGS not in home.running()


async def test_privacy_turned_on_again_before_the_late_commands_land(home, slow):  # noqa: F811
    slow.targets = {RECORDINGS}
    assert not await _member_pause(home)
    await _end(home, "member")
    offs = next(index for index, (_target, on) in enumerate(slow.queue) if on)
    await slow.land(offs)  # the late "off" is in, the "on" after it is not
    assert RECORDINGS not in home.running()
    await _member_pause(home)
    await slow.land()
    slow.targets = set()
    await _end(home, "member")
    assert sorted(home.running()) == sorted(home.targets())


async def test_a_resume_that_failed_halfway_loses_nothing(home, slow):  # noqa: F811
    assert await _member_pause(home)
    # The camera comes back at once and is told to go off again, which lands late.
    real = control._confirm_state

    async def refuse(hass, entity_id, expected):
        if entity_id == RECORDINGS and expected == "on":
            slow.targets = {CAMERA, DETECT}
            return False
        return await real(hass, entity_id, expected)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(control, "_confirm_state", refuse)
        result = await async_resume_cameras(home.hass, home.storage, ["garden"])
    assert not result["ok"] and (await _record(home))["resume_blocked"] and slow.queue
    assert {CAMERA, DETECT} & set(home.running())
    result = await async_resume_cameras(home.hass, home.storage, ["garden"])
    assert result["ok"]
    await slow.land()
    assert sorted(home.running()) == sorted(home.targets())


async def test_a_stream_cut_only_after_the_end_is_restored(home, stream):  # noqa: F811
    stream.up = False
    assert not await _member_pause(home)
    stream.up = True
    await _end(home, "member")
    stream.names.discard("garden")  # the request that got no answer is carried out now
    await _check_is_due(home)
    assert stream.names == {"garden"}


# --- a complete pause stored before the stream was cut --------------------------------------

@pytest.mark.parametrize("frigate", ["current", "older_than_0_17", "not_answering"])
async def test_a_complete_pause_stored_by_6_9_1_gets_its_stream_cut_once(home, stream, frigate):  # noqa: F811
    planned = [item for item in home.targets() if item != CAMERA]
    for target in home.targets():
        home.set(target, False)
    if frigate == "older_than_0_17":
        stream.version = (0, 16, 4)
    stream.up = frigate != "not_answering"
    now = datetime.now(timezone.utc).isoformat()
    await home.storage.async_set_paused("garden", {
        "camera_id": "garden", "camera_entity_id": CAMERA, "phase": "paused", "active": True, "source": "manual",
        "stream_type": "all", "features": None, "started_at": now, "ends_at": None, "operation_id": "from-6-9-1",
        "switches": planned, "planned_switches": planned, "preexisting_off": [], "unavailable": [], "failed": [],
        "camera_toggled": True, "camera_failed": False, "camera_planned": True, "reason": None,
        "target_outcomes": {item: "paused" for item in home.targets()},
    })
    await _tick(home, 3)
    if frigate == "not_answering":
        stream.up = True
        await home.hass.data[DOMAIN]["restart_guard"].async_check_restream()
    record = await _record(home)
    assert record["phase"] == "paused" and household_status(home.hass, "garden", record) == "on"
    assert stream.names == ({"garden"} if frigate == "older_than_0_17" else set())
    assert "garden" not in _scheduler(home)._reapply
    cuts = stream.cuts
    await _tick(home, 3)
    assert stream.cuts == cuts <= 1
    await _end(home, "member")
    assert sorted(home.running()) == sorted(home.targets()) and stream.names == {"garden"}


@pytest.mark.parametrize("possible", [True, False])
async def test_the_stream_is_cut_only_once_frigate_is_loaded(home, stream, monkeypatch, possible):  # noqa: F811
    """After the update Home Assistant loads Frigate Privacy before Frigate's configuration is there."""
    planned = [item for item in home.targets() if item != CAMERA]
    for target in home.targets():
        home.hass.states.async_set(target, "unavailable")
    now = datetime.now(timezone.utc).isoformat()
    await home.storage.async_set_paused("garden", {
        "camera_id": "garden", "camera_entity_id": CAMERA, "phase": "paused", "active": True, "source": "manual",
        "stream_type": "all", "features": None, "started_at": now, "ends_at": None, "operation_id": "from-6-9-1",
        "switches": planned, "planned_switches": planned, "preexisting_off": [], "unavailable": [], "failed": [],
        "camera_toggled": True, "camera_failed": False, "camera_planned": True, "reason": None,
        "target_outcomes": {item: "paused" for item in home.targets()},
    })
    real = stream.instance
    monkeypatch.setattr(stream, "instance", lambda found: {**real(found), "config": None})
    await _tick(home, 2)
    assert stream.names == {"garden"}
    monkeypatch.setattr(stream, "instance", real)
    if not possible:
        stream.source = "rtsp://user:synthetic@10.0.0.5:554/garden"
    for target in home.targets():
        home.set(target, False)
    await home.hass.async_block_till_done()
    await _tick(home, 3)
    assert stream.names == (set() if possible else {"garden"}) and stream.cuts == int(possible)
    tries = []
    detach = control.restream_control.async_detach

    async def counted(*args):
        tries.append(args)
        return await detach(*args)

    monkeypatch.setattr(control.restream_control, "async_detach", counted)
    await _tick(home, 3)
    assert tries == [], "tried once"
    await _end(home, "member")
    assert sorted(home.running()) == sorted(home.targets()) and stream.names == {"garden"}


async def test_a_partial_scope_stored_by_6_9_1_keeps_its_stream(home, stream):  # noqa: F811
    await home.admin_pause({"stream_type": "detect"})
    await _tick(home, 3)
    record = await _record(home)
    assert record["phase"] == "paused" and record.get("restream") is None and stream.cuts == 0


# --- plain notifications --------------------------------------------------------------------

@pytest.mark.parametrize("language", ["en", "pl"])
async def test_notifications_say_which_camera_and_what_to_do(home, messages, language):  # noqa: F811
    home.hass.config.language = language
    home.hass.states.async_set(CAMERA, "streaming", {"supported_features": 3, "friendly_name": "Garden camera"})
    assert await _member_pause(home)
    await _tick(home)
    await _end(home, "manual_change")
    assert len(messages) == 1
    text = messages[0]["title"] + " " + messages[0]["message"]
    assert "Garden camera" in text and "managed" not in text and "integration" not in text
    assert ("ktoś włączył" if language == "pl" else "someone turned on") in text
    messages.clear()
    assert await _member_pause(home)
    home.hass.states.async_set(RECORDINGS, "unavailable")
    await home.hass.async_block_till_done()
    await asyncio.sleep(0)
    assert not (await async_resume_cameras(home.hass, home.storage, ["garden"]))["ok"]
    text = messages[0]["title"] + " " + messages[0]["message"]
    assert len(messages) == 1 and ("Garden camera" in text or "garden" in text.lower())
    assert "evidence" not in text and ("spróbuj" if language == "pl" else "try again") in text
