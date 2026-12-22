"""After a pause every target is back in its state from before it, whatever happened in between.

Also here: an incomplete pause never ends by itself, a check never disturbs a
pause that is being turned on, and repeating a request never moves its end.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.setup import async_setup_component

from custom_components.ha_frigate_privacy import control, resilience, restream, scheduler as scheduler_module
from custom_components.ha_frigate_privacy.const import DOMAIN, OPTION_HOUSEHOLD_CAN_PAUSE
from custom_components.ha_frigate_privacy.control import async_resume_cameras
from custom_components.ha_frigate_privacy.household import household_status
from tests_ha.test_household_full_privacy import home  # noqa: F401 - fixture

RECORDINGS, DETECT, CAMERA = "switch.garden_recordings", "switch.garden_detect", "camera.garden"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """The synthetic Frigate answers at once or never."""
    async def state(hass, entity_id, expected):
        await asyncio.sleep(0)
        current = hass.states.get(entity_id)
        return current is not None and current.state == expected

    async def camera(hass, entity_id, *_args, **_kwargs):
        await asyncio.sleep(0)
        return hass.states.get(entity_id).state in {"off", "idle"}

    for module in (control, resilience):
        monkeypatch.setattr(module, "_confirm_state", state)
        monkeypatch.setattr(module, "_confirm_camera_disabled", camera)


class Stream:
    """go2rtc of the garden camera, in memory; ``up`` says whether it answers."""

    source = "rtsp://10.0.0.5:554/garden"

    def __init__(self):
        self.names, self.up, self.version, self.cuts = {"garden"}, True, (0, 18, 0), 0

    def instance(self, found):
        return {**found, "entry_id": "frigate-entry", "camera": "garden", "version": self.version, "config": {
            "go2rtc": {"streams": {"garden": [self.source]}},
            "cameras": {"garden": {"live": {"streams": {"garden": "garden"}}}}}}


@pytest.fixture
def stream(monkeypatch):
    fake, find = Stream(), control.frigate_instance

    async def nothing(*_args):
        return None

    async def names(*_args):
        return {name: {"consumers": []} for name in fake.names} if fake.up else None

    async def delete(*_args):
        fake.cuts += 1
        fake.names.discard("garden")
        return 200

    async def put(*_args):
        fake.names.add("garden")

    async def request(*_args, **_kwargs):
        return (200, {"go2rtc": {"streams": {"garden": [fake.source]}}}) if fake.up else (None, None)

    for name, value in (("_client", lambda *_args: object()), ("_direct", nothing), ("_streams", names),
                        ("_delete", delete), ("_put", put), ("_request", request)):
        monkeypatch.setattr(restream, name, value)

    def instance(hass, base):
        return fake.instance(find(hass, base)) if base == "garden" else find(hass, base)

    for module in (control, resilience):
        monkeypatch.setattr(module, "frigate_instance", instance)
    return fake


def _retrying(home):
    return "garden" in _scheduler(home)._reapply


async def _turned_on_by_user(home, target):
    context = Context(user_id=home.admin.id)
    if target == CAMERA:
        home.hass.states.async_set(target, "streaming", {"supported_features": 3}, context=context)
    else:
        home.hass.states.async_set(target, "on", context=context)
    await home.hass.async_block_till_done()


def _scheduler(home):
    return home.hass.data[DOMAIN]["scheduler"]


async def _record(home):
    return await home.storage.async_get_record("garden")


async def _tick(home, count=1):
    """Checks long after the start, with every retry due and every change stable."""
    checker = _scheduler(home)
    for _ in range(count):
        checker._settle_until = None
        checker._settling_targets.clear()
        past = datetime.now(timezone.utc) - timedelta(minutes=10)
        for target in list(checker._on_since):
            checker._on_since[target] = past
        checker._reapply = {key: (past, delay) for key, (_due, delay) in checker._reapply.items()}
        await checker.async_tick()
        await home.hass.async_block_till_done()


async def _member_pause(home):
    try:
        await home.action("pause_camera", home.member, camera="garden")
    except HomeAssistantError:
        return False
    return True


async def _resume(home):
    result = await async_resume_cameras(home.hass, home.storage, ["garden"])
    await home.hass.async_block_till_done()
    assert result["ok"], result


async def _interrupted_pause(home):
    """Home Assistant stops while the pause is being turned on."""
    home.gate = asyncio.Event()
    task = home.hass.async_create_task(home.action("pause_camera", home.member, camera="garden"))
    for _ in range(200):
        await asyncio.sleep(0)
        if ((await home.storage.async_get_paused("garden")) or {}).get("phase") == "pausing":
            break
    assert (await _record(home))["phase"] == "pausing"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    home.gate = None


# --- an incomplete pause does not end by itself (review 1) ---------------------------------

@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("path", ["household", "schedule", "plain"])
async def test_a_target_that_never_went_off_is_not_a_manual_change(home, target, path):
    if path != "plain":
        await home.admin_pause({"stream_type": "detect"})
        await _tick(home)
    home.refusing.add(target)
    if path == "schedule":
        for start, end in ((0, 12), (12, 0)):  # some window is always active
            await home.storage.async_upsert_schedule({
                "id": f"from-{start}", "name": "Always", "enabled": True, "cameras": ["garden"],
                "days": [1, 2, 3, 4, 5, 6, 7], "startHour": start, "startMin": 0, "endHour": end, "endMin": 0})
        await _tick(home)
        assert (await _record(home))["active_schedule_ids"]
    else:
        assert not await _member_pause(home)
    await _tick(home, 6)
    record = await _record(home)
    assert not record.get("overridden") and record["phase"] == "partial" and not record.get("verifying_targets")
    assert home.running() == [target] and home.turned_on == []
    assert record["reason"] == "pause_incomplete" and _scheduler(home).reapplying() == []
    # It obeys at last: the check finishes the pause without anyone pressing anything.
    home.refusing.clear()
    await _tick(home, 2)
    assert home.running() == [] and home.state("privacy").state == "on"


async def test_retries_of_an_incomplete_pause_are_spaced(home):
    calls = []
    home.refusing.add(RECORDINGS)
    await _member_pause(home)
    await _tick(home)
    home.hass.bus.async_listen("call_service", lambda event: calls.append(event.data))
    for _ in range(5):
        await _scheduler(home).async_tick()
        await home.hass.async_block_till_done()
    assert calls == [], "the next attempt waits for its time"


@pytest.mark.parametrize("complete", [True, False])
async def test_a_real_manual_change_still_ends_the_pause(home, complete):
    if not complete:
        home.refusing.add(RECORDINGS)
    await _member_pause(home)
    await _tick(home, 2)
    home.hass.states.async_set(DETECT, "on", context=Context(user_id=home.admin.id))
    await home.hass.async_block_till_done()
    await _tick(home)
    record = await _record(home)
    assert record.get("overridden") is True
    assert sorted(home.running()) == sorted(home.targets()), "the rest returns to its state before the pause"


# --- an incomplete pause is finished by itself, with its stream cut --------------------------

@pytest.mark.parametrize("frigate", ["current", "older_than_0_17", "unknown"])
async def test_a_restart_while_turning_on_ends_in_complete_privacy(home, stream, monkeypatch, frigate):
    if frigate == "older_than_0_17":
        stream.version = (0, 16, 4)
    elif frigate == "unknown":
        monkeypatch.setattr(stream, "instance", lambda found: found)
    await _interrupted_pause(home)
    await _tick(home, 3)
    record = await _record(home)
    assert home.running() == [] and (record["phase"], record["reason"]) == ("paused", None)
    assert home.state("privacy").state == "on" and not _retrying(home)
    assert stream.names == (set() if frigate == "current" else {"garden"})
    await _resume(home)
    assert sorted(home.running()) == sorted(home.targets()) and stream.names == {"garden"}


@pytest.mark.parametrize("cut_by", ["retry", "stream_check"])
async def test_a_stream_cut_late_completes_the_pause(home, stream, cut_by):
    stream.up = False
    assert not await _member_pause(home)
    await _tick(home, 2)
    assert (await _record(home))["phase"] == "partial" and stream.names == {"garden"}
    stream.up = True
    if cut_by == "stream_check":
        await home.hass.data[DOMAIN]["restart_guard"].async_check_restream()
        assert stream.names == set()
    await _tick(home, 2)
    record = await _record(home)
    assert (record["phase"], record["failed"], stream.names) == ("paused", [], set())
    assert home.state("privacy").state == "on" and not _retrying(home)
    await _resume(home)
    assert sorted(home.running()) == sorted(home.targets()) and stream.names == {"garden"}


async def test_a_stream_that_may_not_be_cut_after_all_does_not_keep_the_pause_incomplete(home, stream):
    """As in a pause that knew it from the start: the card says the live view may still work."""
    stream.up = False
    assert not await _member_pause(home)
    stream.source = "rtsp://user:synthetic@10.0.0.5:554/garden"
    stream.up = True
    await _tick(home, 3)
    record = await _record(home)
    assert (record["restream"]["status"], record["phase"], stream.cuts) == ("unsupported", "paused", 0)
    assert home.state("privacy").state == "on" and not _retrying(home)


async def test_an_administrators_partial_scope_is_finished_without_cutting_the_stream(home, stream):
    home.gate = asyncio.Event()
    task = home.hass.async_create_task(home.admin_pause({"stream_type": "detect"}))
    for _ in range(200):
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    home.gate = None
    assert (await _record(home))["phase"] == "pausing"
    await _tick(home, 3)
    record = await _record(home)
    assert (record["phase"], record.get("restream"), stream.cuts) == ("paused", None, 0)
    assert CAMERA in home.running() and RECORDINGS in home.running() and not _retrying(home)


async def test_an_administrator_can_ask_again_for_an_incomplete_full_pause(home, stream):
    stream.up = False
    await _interrupted_pause(home)
    await _tick(home, 2)
    assert (await _record(home))["phase"] == "partial"
    await home.admin_pause({"stream_type": "all"})
    stream.up = True
    await _tick(home, 2)
    assert (await _record(home))["phase"] == "paused" and stream.names == set()
    assert home.state("privacy").state == "on"


async def test_a_scope_frigate_cannot_give_is_not_tried_forever(home, stream):
    await home.admin_pause({"features": ["recordings", "notifications"]})
    await _tick(home, 3)
    assert (await _record(home))["phase"] == "partial" and not _retrying(home) and stream.cuts == 0


# --- a retry never undoes what someone did --------------------------------------------------

@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
async def test_what_went_off_late_and_was_turned_on_by_a_user_stays_on(home, target):
    home.refusing.add(target)
    assert not await _member_pause(home)
    await _tick(home)
    home.refusing.clear()
    home.set(target, False)
    await home.hass.async_block_till_done()
    await _turned_on_by_user(home, target)  # before the next attempt is due
    assert (await _record(home)).get("overridden") is True
    assert sorted(home.running()) == sorted(home.targets())


async def test_what_a_user_turns_on_during_a_retry_stays_on(home):
    other = "switch.garden_review_detections"
    home.refusing.update({RECORDINGS, CAMERA})
    assert not await _member_pause(home)
    await _tick(home)
    off = []
    home.hass.bus.async_listen("call_service", lambda event: off.append(event.data["service_data"].get("entity_id"))
                               if event.data["service"] == "turn_off" else None)
    home.gate = asyncio.Event()
    retry = home.hass.async_create_task(_tick(home))
    for _ in range(50):
        await asyncio.sleep(0)
    home.hass.states.async_set(other, "on", context=Context(user_id=home.admin.id))
    for _ in range(20):
        await asyncio.sleep(0)
    home.gate.set()
    await retry
    await home.hass.async_block_till_done()
    assert RECORDINGS in str(off) and other not in str(off)
    assert (await _record(home)).get("overridden") is True and other in home.running()


# --- the end of a pause with something unavailable ------------------------------------------

@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("course", ["refused", "restart"])
async def test_what_never_went_off_and_is_unavailable_does_not_block_the_rest(home, stream, target, course):
    if course == "refused":
        home.refusing.add(target)
        assert not await _member_pause(home)
    else:
        await _interrupted_pause(home)
    home.hass.states.async_set(target, "unavailable", {"friendly_name": "Garden part"})
    await home.hass.async_block_till_done()
    messages = []
    home.hass.bus.async_listen("call_service", lambda event: messages.append(event.data["service_data"].get("message"))
                               if event.data["domain"] == "persistent_notification" else None)
    if course == "restart":
        await _tick(home)
    await _resume(home)
    record = await _record(home)
    assert not record.get("active", True) and not record.get("resume_blocked")
    assert sorted(home.running()) == sorted(set(home.targets()) - {target}) and stream.names == {"garden"}
    assert len(messages) == 1 and "Garden part" in messages[0] and "unavailable" in messages[0]


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
async def test_what_was_confirmed_off_and_is_unavailable_still_blocks_the_end(home, target):
    assert await _member_pause(home)
    home.hass.states.async_set(target, "unavailable")
    await home.hass.async_block_till_done()
    result = await async_resume_cameras(home.hass, home.storage, ["garden"])
    record = await _record(home)
    assert not result["ok"] and record["phase"] == "partial" and record["resume_blocked"]
    assert home.running() == []


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
async def test_another_try_does_not_forget_what_was_confirmed_off(home, target):
    assert await _member_pause(home)
    home.hass.states.async_set(target, "unavailable")
    await home.hass.async_block_till_done()
    home.hass.states.async_set(DETECT, "on")
    await home.hass.async_block_till_done()
    for _ in range(2):
        assert not await _member_pause(home)
    record = await _record(home)
    assert record["phase"] == "partial" and record["target_outcomes"][target] == "unavailable"
    result = await async_resume_cameras(home.hass, home.storage, ["garden"])
    assert not result["ok"] and (await _record(home))["resume_blocked"] and home.running() == []
    home.set(target, False)
    await home.hass.async_block_till_done()
    await _resume(home)
    assert sorted(home.running()) == sorted(home.targets())


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
async def test_a_confirmed_part_that_is_back_completes_the_pause_after_another_try(home, target):
    assert await _member_pause(home)
    home.hass.states.async_set(target, "unavailable")
    await home.hass.async_block_till_done()
    home.hass.states.async_set(DETECT, "on")
    await home.hass.async_block_till_done()
    assert not await _member_pause(home)
    home.set(target, False)
    await home.hass.async_block_till_done()
    await _tick(home, 2)
    record = await _record(home)
    assert record["phase"] == "paused" and record["unavailable"] == [] and home.state("privacy").state == "on"


# --- what was on before the pause is on after it (reviews 2 and 3) -------------------------

@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("start", ["narrow", "none"])
async def test_a_target_that_went_off_late_is_turned_on_again(home, target, start):
    if start == "narrow":
        await home.admin_pause({"stream_type": "detect"})
    home.refusing.add(target)
    assert not await _member_pause(home)
    home.refusing.clear()
    home.set(target, False)
    await home.hass.async_block_till_done()
    assert await _member_pause(home), "Try again completes the pause"
    await _resume(home)
    assert sorted(home.running()) == sorted(home.targets())


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
async def test_a_target_the_check_turned_off_is_turned_on_again(home, target):
    home.refusing.add(target)
    assert not await _member_pause(home)
    home.refusing.clear()
    await _tick(home, 2)
    assert home.running() == [] and home.state("privacy").state == "on"
    await _resume(home)
    assert sorted(home.running()) == sorted(home.targets())


@pytest.mark.parametrize("start", ["narrow", "none"])
@pytest.mark.parametrize("retry", [True, False])
async def test_a_restart_while_turning_on_forgets_nothing(home, start, retry):
    if start == "narrow":
        await home.admin_pause({"stream_type": "detect"})
    await _interrupted_pause(home)
    await _tick(home)
    record = await _record(home)
    assert not record.get("migrated_unknown") and not record.get("unknown_prepause")
    if retry:
        assert await _member_pause(home)
    await _resume(home)
    assert sorted(home.running()) == sorted(home.targets())
    assert not (await _record(home)).get("unknown_left_off")


async def test_a_camera_off_before_the_pause_stays_off_after_a_retry(home):
    home.set(CAMERA, False)
    assert await _member_pause(home)
    home.set(CAMERA, True)
    home.hass.states.async_set(DETECT, "on")
    assert await _member_pause(home)
    assert home.running() == []
    await _resume(home)
    assert sorted(home.running()) == sorted(set(home.targets()) - {CAMERA})


COURSES = ("plain", "failed_then_retried", "late", "restart", "extension")


@pytest.mark.parametrize("target", [RECORDINGS, CAMERA])
@pytest.mark.parametrize("before", ["on", "off", "unavailable"])
@pytest.mark.parametrize("course", COURSES)
async def test_every_target_returns_to_its_state_before_the_pause(home, target, before, course):
    """Unavailable before: it comes back on during the pause, so it was running."""
    if before == "off":
        home.set(target, False)
    elif before == "unavailable":
        home.hass.states.async_set(target, "unavailable")
    if course == "extension":
        await home.admin_pause({"stream_type": "detect"})
    if course in {"failed_then_retried", "late"}:
        home.refusing.add(target)
    if course == "restart":
        await _interrupted_pause(home)
        await _tick(home)
    else:
        await _member_pause(home)
    if before == "unavailable":
        home.set(target, True)
        await home.hass.async_block_till_done()
    if course == "late":
        if before == "unavailable":
            await _member_pause(home)  # seen on, asked to go off, does not obey yet
        home.set(target, False)
        await home.hass.async_block_till_done()
    home.refusing.clear()
    assert await _member_pause(home)
    assert home.running() == [] and home.state("privacy").state == "on"
    await _tick(home, 2)
    assert home.running() == [] and not (await _record(home)).get("overridden")
    await _resume(home)
    expected = set(home.targets()) - ({target} if before == "off" else set())
    assert sorted(home.running()) == sorted(expected)


# --- a check during a request, and repeated requests (reviews 7 to 9) ----------------------

@pytest.mark.parametrize("start", ["narrow", "none"])
async def test_a_check_leaves_a_pause_that_is_being_turned_on_alone(home, start):
    if start == "narrow":
        await home.admin_pause({"stream_type": "detect"})
    home.gate = asyncio.Event()
    reasons = []
    home.hass.bus.async_listen(f"{DOMAIN}_partial", lambda event: reasons.append(event.data))
    task = home.hass.async_create_task(home.action("pause_camera", home.member, camera="garden"))
    for _ in range(200):
        await asyncio.sleep(0)
        if ((await home.storage.async_get_paused("garden")) or {}).get("phase") == "pausing":
            break
    await asyncio.wait_for(_scheduler(home).async_tick(), 5)
    record = await _record(home)
    assert (record["phase"], record.get("reason")) == ("pausing", None)
    assert not record.get("migrated_unknown") and not record.get("unknown_prepause")
    home.gate.set()
    await task
    assert home.running() == [] and home.state("privacy").state == "on" and reasons == []
    await _resume(home)
    assert sorted(home.running()) == sorted(home.targets())


@pytest.mark.parametrize("retry", [{}, {"duration_minutes": 120}])
async def test_a_retry_of_an_incomplete_pause_keeps_its_end(home, retry):
    home.refusing.add(RECORDINGS)
    with pytest.raises(HomeAssistantError):
        await home.action("pause_camera", home.member, camera="garden", duration_minutes=30)
    end = (await _record(home))["ends_at"]
    assert end
    for refusing in (True, False):
        if not refusing:
            home.refusing.clear()
        try:
            await home.action("pause_camera", home.member, camera="garden", **retry)
        except HomeAssistantError:
            assert refusing
        assert (await _record(home))["ends_at"] == end
    assert home.state("privacy").state == "on"


async def test_try_again_acts_when_a_paused_camera_is_not_called_on(home, monkeypatch):
    assert await _member_pause(home)

    async def later(_self, *_args):
        """The next check has not run yet."""

    monkeypatch.setattr(scheduler_module.FrigatePrivacyScheduler, "async_tick", later)
    home.hass.states.async_set(RECORDINGS, "on")
    assert (await _record(home))["phase"] == "paused"
    assert household_status(home.hass, "garden", await _record(home)) == "incomplete"
    assert await _member_pause(home)
    assert home.running() == [] and home.state("privacy").state == "on"


async def test_a_real_trusted_automation_makes_the_pause_full_and_keeps_its_end(home):
    home.hass.config_entries.async_update_entry(home.entry, options={
        OPTION_HOUSEHOLD_CAN_PAUSE: True, "trusted_actions": ["automation.privacy_from_a_helper"]})
    assert await async_setup_component(home.hass, "input_boolean", {"input_boolean": {"privacy": {}}})
    assert await async_setup_component(home.hass, "automation", {"automation": [{
        "id": "privacy-from-a-helper", "alias": "Privacy from a helper",
        "triggers": [{"trigger": "state", "entity_id": "input_boolean.privacy", "to": "on"}],
        "actions": [{"action": f"{DOMAIN}.pause_camera",
                     "data": {"camera": "garden", "stream_type": "all", "duration_minutes": 30}}],
    }]})
    await home.hass.async_block_till_done()
    member = await home.hass.auth.async_create_user("Household member", group_ids=["system-users"])

    async def toggle():
        for service in ("turn_off", "turn_on"):
            await home.hass.services.async_call(
                "input_boolean", service, {"entity_id": "input_boolean.privacy"},
                blocking=True, context=Context(user_id=member.id))
            await home.hass.async_block_till_done()

    await home.admin_pause({"stream_type": "detect"}, duration_minutes=10)
    first = (await _record(home))["ends_at"]
    home.refusing.add(RECORDINGS)
    await toggle()
    record = await _record(home)
    assert record["stream_type"] == "all" and record["ends_at"] > first
    assert home.running() == [RECORDINGS]
    # It runs again and again: neither the retry nor the complete pause moves the end.
    await toggle()
    home.refusing.clear()
    await toggle()
    await toggle()
    assert home.running() == [] and (await _record(home))["ends_at"] == record["ends_at"]
    with pytest.raises(Unauthorized):
        await home.action("pause_camera", home.member, camera="garden", stream_type="recordings")


# --- an active pause stored by 6.9.1 -------------------------------------------------------

@pytest.mark.parametrize("phase", ["paused", "partial"])
async def test_an_active_pause_stored_by_6_9_1_is_kept_and_undone(home, stream, phase):
    """6.9.1 kept a target that did not obey only in ``failed``."""
    failed = [RECORDINGS] if phase == "partial" else []
    home.set("switch.garden_snapshots", False)
    planned = [item for item in home.targets() if item not in {CAMERA, "switch.garden_snapshots"}]
    for target in [*planned, CAMERA]:
        if target not in failed:
            home.set(target, False)
    now = datetime.now(timezone.utc).isoformat()
    await home.storage.async_set_paused("garden", {
        "camera_id": "garden", "camera_entity_id": CAMERA, "phase": phase, "active": True, "source": "manual",
        "stream_type": "all", "features": None, "started_at": now, "ends_at": None, "operation_id": "from-6-9-1",
        "switches": [item for item in planned if item not in failed], "planned_switches": planned,
        "preexisting_off": ["switch.garden_snapshots"], "unavailable": [], "failed": failed,
        "camera_toggled": True, "camera_failed": False, "camera_planned": True,
        "reason": "pause_incomplete" if failed else None,
        "target_outcomes": {**{item: "paused" for item in [*planned, CAMERA]},
                            "switch.garden_snapshots": "preexisting_off",
                            **{item: "readback_failed" for item in failed}},
    })
    await _tick(home, 3)
    record = await _record(home)
    assert not record.get("overridden") and home.running() == []
    assert not record.get("unknown_prepause")
    assert record["phase"] == "paused" and household_status(home.hass, "garden", record) == "on" and not _retrying(home)
    if phase == "partial":
        assert stream.names == set(), "what 6.9.1 could not do is finished now"
    await _resume(home)
    assert sorted(home.running()) == sorted(set(home.targets()) - {"switch.garden_snapshots"})
    assert stream.names == {"garden"}
