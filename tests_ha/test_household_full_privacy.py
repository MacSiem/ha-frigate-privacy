"""Privacy a household member turns on is always complete, and is never called on while a camera may record."""
import asyncio

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_frigate_privacy.const import (
    DATA_DEFAULT_SCOPES, DOMAIN, EVENT_PAUSED, OPTION_HOUSEHOLD_CAN_PAUSE, STREAM_TYPES,
)
from custom_components.ha_frigate_privacy.control import (
    async_pause_cameras, async_recover_transitions, async_resume_cameras,
)
from custom_components.ha_frigate_privacy.household import household_camera
from tests_ha.test_frontend import _setup

SWITCHES = ("detect", "recordings", "snapshots", "motion", "audio_detection", "review_alerts", "review_detections")
PARTIAL = [{"stream_type": scope} for scope in STREAM_TYPES if scope != "all"] + [{"features": ["recordings", "live_view"]}]


class Home:
    """Two synthetic Frigate cameras behind the real integration."""

    def __init__(self, hass, entry, admin, member):
        self.hass, self.entry, self.admin, self.member = hass, entry, admin, member
        self.turned_on, self.refusing, self.gate = [], set(), None

    @property
    def storage(self):
        return self.hass.data[DOMAIN]["storage"]

    def targets(self, camera="garden"):
        return [f"switch.{camera}_{name}" for name in SWITCHES] + [f"camera.{camera}"]

    def running(self, camera="garden"):
        return [item for item in self.targets(camera) if self.hass.states.get(item).state in {"on", "streaming"}]

    def set(self, entity_id, on):
        if entity_id.startswith("camera."):
            self.hass.states.async_set(entity_id, "streaming" if on else "idle", {"supported_features": 3 if on else 0})
        else:
            self.hass.states.async_set(entity_id, "on" if on else "off")

    def own(self, key, camera="garden"):
        unique = f"{DOMAIN}_{camera}_{key}" if camera else f"{DOMAIN}_{key}"
        return next(item.entity_id for item in er.async_get(self.hass).entities.values() if item.unique_id == unique)

    def state(self, key, camera="garden"):
        return self.hass.states.get(self.own(key, camera))

    async def press(self, key, action, user, camera="garden"):
        entity_id = self.own(key, camera)
        entity = self.hass.data[entity_id.split(".")[0]].get_entity(entity_id)
        entity.async_set_context(Context(user_id=user.id))
        await getattr(entity, action)()
        await self.hass.async_block_till_done()

    async def action(self, name, user, **data):
        await self.hass.services.async_call(DOMAIN, name, data, blocking=True, context=Context(user_id=user.id))
        await self.hass.async_block_till_done()

    async def admin_pause(self, scope, camera="garden", **extra):
        await self.action("pause_camera", self.admin, camera=camera, **scope, **extra)


@pytest.fixture
async def home(hass: HomeAssistant, hass_admin_user, hass_read_only_user):
    entry = await _setup(hass)
    hass.config_entries.async_update_entry(entry, options={**entry.options, OPTION_HOUSEHOLD_CAN_PAUSE: True})
    source = MockConfigEntry(domain="frigate", data={}, unique_id="synthetic-frigate")
    source.add_to_hass(hass)
    # Loaded, without any stream or channel of its own: the entities are everything there is to turn off.
    hass.data["frigate"] = {source.entry_id: {"config": {"version": "0.18.0", "cameras": {"garden": {}, "hall": {}}}}}
    built = Home(hass, entry, hass_admin_user, hass_read_only_user)
    registry = er.async_get(hass)
    for camera in ("garden", "hall"):
        for entity_id in reversed(built.targets(camera)):
            domain, name = entity_id.split(".")
            registry.async_get_or_create(domain, "frigate", f"{source.entry_id}:{domain}:{name}",
                                         suggested_object_id=name, config_entry=source)
            built.set(entity_id, True)
    await hass.async_block_till_done()

    async def turn(call, on):
        ids = call.data["entity_id"]
        for entity_id in ids if isinstance(ids, list) else [ids]:
            if built.gate:
                await built.gate.wait()
            if on:
                built.turned_on.append(entity_id)
            if entity_id not in built.refusing:
                built.set(entity_id, on)

    async def turn_on(call):
        await turn(call, True)

    async def turn_off(call):
        await turn(call, False)

    for domain in ("switch", "camera"):
        hass.services.async_register(domain, "turn_on", turn_on)
        hass.services.async_register(domain, "turn_off", turn_off)
    return built


async def _ws(client, message_id, command, **data):
    await client.send_json({"id": message_id, "type": f"{DOMAIN}/{command}", **data})
    return await client.receive_json()


@pytest.mark.parametrize("scope", PARTIAL, ids=lambda item: item.get("stream_type", "features"))
async def test_one_request_takes_a_partial_pause_to_the_full_scope_without_exposing_anything(home, scope):
    await home.admin_pause(scope)
    assert home.running(), "the administrator paused only a part"
    assert home.state("privacy").state == "unknown", "a partial pause never reads as on"
    assert home.state("privacy_state").attributes["full_privacy"] is False

    events = []
    home.hass.bus.async_listen(EVENT_PAUSED, lambda event: events.append(event.data))
    await home.action("pause_camera", home.member, camera="garden")
    assert home.running() == [] and home.turned_on == []
    record = await home.storage.async_get_paused("garden")
    assert (record["phase"], record["stream_type"], record["features"]) == ("paused", "all", None)
    assert record["request_user_id"] == home.member.id
    assert [(event["scope"], event["user_id"]) for event in events] == [("all", home.member.id)]
    assert home.state("privacy").state == "on"
    assert home.state("privacy_state").attributes["full_privacy"] is True

    await home.action("resume_camera", home.member, camera="garden")
    assert sorted(home.running()) == sorted(home.targets())
    assert home.state("privacy").state == "off"


@pytest.mark.parametrize(("key", "action"), [("privacy", "async_turn_on"), ("privacy_15_minutes", "async_press")])
async def test_switch_and_button_complete_a_partial_pause(home, key, action):
    home.hass.data[DOMAIN].setdefault(DATA_DEFAULT_SCOPES, {})["garden"] = "recordings"
    await home.press(key, action, home.admin)
    assert (await home.storage.async_get_paused("garden"))["stream_type"] == "recordings"
    await home.press(key, action, home.member)
    assert home.running() == [] and home.state("privacy").state == "on"


async def test_all_cameras_switch_is_full_for_a_member_and_keeps_default_scopes_for_an_administrator(home):
    scopes = home.hass.data[DOMAIN].setdefault(DATA_DEFAULT_SCOPES, {})
    scopes.update(garden="detect", hall="recordings")
    await home.press("all_cameras_privacy", "async_turn_on", home.admin, None)
    assert {key: item["stream_type"] for key, item in (await home.storage.async_get_paused(None)).items()} == {
        "garden": "detect", "hall": "recordings"}
    assert home.state("all_cameras_privacy", None).state == "unknown"
    await home.press("all_cameras_privacy", "async_turn_on", home.member, None)
    assert home.running("garden") == home.running("hall") == [] and home.turned_on == []
    assert home.state("all_cameras_privacy", None).state == "on"
    await home.press("all_cameras_privacy", "async_turn_off", home.member, None)
    assert home.state("all_cameras_privacy", None).state == "off"
    # From scratch, with a narrow default scope on every camera.
    await home.press("all_cameras_privacy", "async_turn_on", home.member, None)
    assert home.running("garden") == home.running("hall") == []


async def test_without_the_option_the_switch_keeps_its_meaning_for_administrators(home):
    home.hass.config_entries.async_update_entry(home.entry, options={})
    await home.admin_pause({"stream_type": "detect"})
    assert home.state("privacy").state == "on"
    assert home.state("privacy_state").attributes["full_privacy"] is False
    with pytest.raises(HomeAssistantError):
        await home.press("privacy", "async_turn_on", home.member)
    assert (await home.storage.async_get_paused("garden"))["stream_type"] == "detect"


async def test_an_administrators_own_request_leaves_an_existing_pause_as_it_is(home):
    await home.admin_pause({"stream_type": "detect"})
    await home.admin_pause({"stream_type": "all"})
    assert (await home.storage.async_get_paused("garden"))["stream_type"] == "detect"


async def test_a_trusted_automation_asking_for_everything_gets_everything(home, monkeypatch):
    """The helper toggle in the README: the household member sees it on."""
    import custom_components.ha_frigate_privacy as integration

    async def actor(_hass, _call):
        return "automation"

    await home.admin_pause({"stream_type": "detect"})
    monkeypatch.setattr(integration, "async_require_privacy_actor", actor)
    await home.action("pause_camera", home.admin, stream_type="recordings", camera="garden")
    assert (await home.storage.async_get_paused("garden"))["stream_type"] == "detect", "a narrow request changes nothing"
    await home.action("pause_camera", home.admin, stream_type="all")
    assert home.running("garden") == home.running("hall") == []


@pytest.mark.parametrize(("first", "second", "kept"), [(60, 15, "first"), (15, 60, "second"), (15, None, None), (None, 15, None)])
async def test_the_later_end_wins(home, first, second, kept):
    await home.admin_pause({"stream_type": "detect"}, **({"duration_minutes": first} if first else {}))
    old = (await home.storage.async_get_paused("garden"))["ends_at"]
    await home.action("pause_camera", home.member, camera="garden", **({"duration_minutes": second} if second else {}))
    record = await home.storage.async_get_paused("garden")
    new = record["ends_at"]
    assert record["stream_type"] == "all"
    assert (new is None) if kept is None else (new == old) if kept == "first" else (new > old)


async def test_an_incomplete_pause_is_reported_everywhere_and_can_be_retried(home, hass_ws_client, hass_read_only_access_token):
    client = await hass_ws_client(home.hass, hass_read_only_access_token)
    home.refusing.update({"switch.garden_recordings", "camera.garden"})
    await home.admin_pause({"stream_type": "detect"})
    with pytest.raises(HomeAssistantError) as err:
        await home.action("pause_camera", home.member, camera="garden")
    assert err.value.translation_key == "household_pause_incomplete"
    with pytest.raises(HomeAssistantError):
        await home.press("privacy", "async_turn_on", home.member)
    assert home.state("privacy").state == "unknown"
    answer = (await _ws(client, 1, "household_pause", cameras=["garden"]))["result"]
    garden = answer["cameras"][0]
    assert answer["ok"] is False
    assert (garden["status"], garden["can_turn_on"], garden["partial_scope"]) == ("incomplete", True, False)
    assert home.turned_on == []
    home.refusing.clear()
    answer = (await _ws(client, 2, "household_pause", cameras=["garden"]))["result"]
    assert answer["ok"] is True and answer["cameras"][0]["status"] == "on" and home.running() == []
    # What did not obey at first was on before, so it comes back with the rest.
    assert (await _ws(client, 3, "household_resume", cameras=["garden"]))["result"]["ok"] is True
    assert len(home.running()) == len(home.targets())


async def test_card_commands_name_a_partial_pause_and_complete_it(home, hass_ws_client, hass_read_only_access_token):
    client = await hass_ws_client(home.hass, hass_read_only_access_token)
    await home.admin_pause({"stream_type": "live_view"})
    garden, hall = (await _ws(client, 1, "household_state"))["result"]["cameras"]
    assert (garden["private"], garden["partial_scope"], garden["status"], garden["can_turn_on"]) == (True, True, "limited", True)
    assert (hall["private"], hall["partial_scope"], hall["status"], hall["can_turn_on"]) == (False, False, "off", True)
    answer = (await _ws(client, 2, "household_pause", cameras=["garden", "hall"]))["result"]
    assert answer["ok"] is True and {item["status"] for item in answer["cameras"]} == {"on"}
    answer = (await _ws(client, 3, "household_resume", cameras=["garden", "hall"]))["result"]
    assert answer["ok"] is True and {item["status"] for item in answer["cameras"]} == {"off"}


async def test_two_requests_at_once_end_in_one_full_pause(home):
    await home.admin_pause({"stream_type": "detect"})
    await asyncio.gather(*(home.action("pause_camera", home.member, camera="garden") for _ in range(3)))
    assert home.running() == [] and home.turned_on == [] and home.state("privacy").state == "on"


async def test_a_pause_frigate_interrupted_is_refused_and_left_to_the_restart_guard(home):
    await home.admin_pause({"stream_type": "detect"})
    await home.storage.async_transition_paused("garden", "partial", interruption="frigate_unavailable", interrupted_from="paused")
    with pytest.raises(HomeAssistantError) as err:
        await home.action("pause_camera", home.member, camera="garden")
    assert err.value.translation_key == "household_pause_incomplete"
    assert (await home.storage.async_get_paused("garden"))["stream_type"] == "detect"
    # The scheduler read the interrupted part back off meanwhile: the next request goes through.
    await home.action("pause_camera", home.member, camera="garden")
    assert home.running() == [] and home.turned_on == []


async def test_a_restart_in_the_middle_keeps_everything_that_is_already_off(home):
    await home.admin_pause({"stream_type": "detect"})
    home.gate = asyncio.Event()
    task = home.hass.async_create_task(home.action("pause_camera", home.member, camera="garden"))
    for _ in range(50):
        await asyncio.sleep(0.01)
        if (await home.storage.async_get_paused("garden"))["phase"] == "pausing":
            break
    record = await home.storage.async_get_paused("garden")
    assert (record["phase"], record["stream_type"]) == ("pausing", "all")
    assert home.hass.states.get("switch.garden_detect").state == "off"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    home.gate = None
    await async_recover_transitions(home.hass, home.storage)
    record = await home.storage.async_get_paused("garden")
    assert record["phase"] == "partial" and "switch.garden_detect" in record["switches"]
    assert home.turned_on == []
    await home.action("pause_camera", home.member, camera="garden")
    assert home.running() == [] and home.turned_on == []


async def test_a_schedule_makes_a_partial_pause_full_and_a_member_cannot_end_it(home):
    await home.admin_pause({"stream_type": "detect"})
    events = []
    home.hass.bus.async_listen(EVENT_PAUSED, lambda event: events.append(event.data["scope"]))
    await async_pause_cameras(home.hass, home.storage, ["garden"], source="schedule", schedule_id="night")
    await home.hass.async_block_till_done()
    assert home.running() == [] and events == ["all"]
    assert home.state("privacy").state == "on"
    with pytest.raises(HomeAssistantError) as err:
        await home.press("privacy", "async_turn_off", home.member)
    assert err.value.translation_key == "household_schedule_active"


async def test_targets_that_were_off_before_stay_off_after_the_full_pause(home):
    home.set("switch.garden_snapshots", False)
    await home.admin_pause({"stream_type": "detect"})
    await home.action("pause_camera", home.member, camera="garden")
    assert home.running() == []
    await async_resume_cameras(home.hass, home.storage, ["garden"])
    assert "switch.garden_snapshots" not in home.running() and len(home.running()) == len(home.targets()) - 1


async def test_a_camera_that_cannot_be_seen_is_never_called_private(home):
    await home.admin_pause({"stream_type": "detect"})
    home.hass.states.async_set("camera.garden", "unavailable")
    with pytest.raises(HomeAssistantError):
        await home.action("pause_camera", home.member, camera="garden")
    assert home.state("privacy").state == "unknown"
    home.set("camera.garden", True)
    await home.action("pause_camera", home.member, camera="garden")
    assert home.running() == [] and home.state("privacy").state == "on"
    await home.action("resume_camera", home.member, camera="garden")
    assert len(home.running()) == len(home.targets())


async def test_a_paused_target_that_disappeared_is_not_taken_for_off(home):
    await home.admin_pause({"stream_type": "recordings"})
    home.hass.states.async_set("switch.garden_recordings", "unavailable")
    with pytest.raises(HomeAssistantError):
        await home.action("pause_camera", home.member, camera="garden")
    assert home.state("privacy").state == "unknown"
    home.set("switch.garden_recordings", False)
    await home.action("pause_camera", home.member, camera="garden")
    assert home.state("privacy").state == "on"
    await home.action("resume_camera", home.member, camera="garden")
    assert len(home.running()) == len(home.targets())


async def test_refusals_are_plain_for_a_member(home, monkeypatch):
    from custom_components.ha_frigate_privacy import hard_stop

    home.hass.data[DOMAIN]["recovery_ready"] = False
    for name in ("pause_camera", "resume_camera"):
        with pytest.raises(HomeAssistantError) as err:
            await home.action(name, home.member, camera="garden")
        assert err.value.translation_key == "household_not_ready"
    monkeypatch.setattr(hard_stop, "refuses_camera_requests", lambda _hass: True)
    with pytest.raises(HomeAssistantError) as err:
        await home.action("pause_camera", home.member, camera="garden")
    assert err.value.translation_key == "household_frigate_stopped"


async def test_a_failed_turn_off_is_not_silent(home):
    await home.action("pause_camera", home.member, camera="garden")
    home.refusing.add("switch.garden_detect")
    with pytest.raises(HomeAssistantError) as err:
        await home.action("resume_camera", home.member, camera="garden")
    assert err.value.translation_key == "household_resume_incomplete"


@pytest.mark.parametrize(("record", "status"), [
    (None, "off"),
    ({"phase": "active", "active": False}, "off"),
    ({"phase": "pausing"}, "starting"),
    ({"phase": "resuming"}, "ending"),
    ({"phase": "paused", "camera_toggled": True}, "on"),
    ({"phase": "paused", "camera_preexisting_off": True}, "on"),
    ({"phase": "paused", "switches": ["switch.garden_recordings"]}, "on"),
    ({"phase": "paused", "switches": ["switch.garden_detect"]}, "incomplete"),
    ({"phase": "paused", "camera_toggled": True, "resume_blocked": True}, "on"),
    ({"phase": "partial", "camera_toggled": True}, "incomplete"),
    ({"phase": "partial", "stream_type": "detect"}, "incomplete"),
    ({"phase": "error", "camera_toggled": True}, "incomplete"),
    ({"phase": "paused", "camera_toggled": True, "stream_type": "camera"}, "limited"),
    ({"phase": "paused", "features": ["camera"], "stream_type": "custom"}, "limited"),
    ({"phase": "paused", "camera_toggled": True, "stream_type": "detect", "extension": True}, "on"),
])
async def test_every_phase_has_one_true_name(home, record, status):
    from custom_components.ha_frigate_privacy.household import household_status

    for target in home.targets():
        home.set(target, False)
    assert household_status(home.hass, "garden", record) == status


@pytest.mark.parametrize("target", ["switch.garden_recordings", "camera.garden"])
async def test_something_turned_on_again_outside_is_not_called_on(home, target):
    from custom_components.ha_frigate_privacy.household import household_status

    await home.action("pause_camera", home.member, camera="garden")
    record = await home.storage.async_get_paused("garden")
    home.set(target, True)
    assert household_status(home.hass, "garden", record) == "incomplete"


async def test_a_check_started_before_the_full_pause_never_overwrites_its_result(home):
    """Seen on HA 2025.2.0: the scheduler wrote "partial" over a pause confirmed meanwhile."""
    scheduler = home.hass.data[DOMAIN]["scheduler"]
    home.refusing.add("switch.garden_recordings")
    with pytest.raises(HomeAssistantError):
        await home.action("pause_camera", home.member, camera="garden")
    stale = await home.storage.async_get_paused("garden")
    assert stale["phase"] == "partial"
    home.refusing.clear()
    await home.action("pause_camera", home.member, camera="garden")
    await scheduler._async_set_verifying("garden", stale, ["switch.garden_recordings"])
    checking = {**stale, "verifying_targets": ["switch.garden_recordings"], "verify_from": "partial"}
    await scheduler._async_end_verifying("garden", checking)
    await home.hass.async_block_till_done()
    record = await home.storage.async_get_paused("garden")
    assert (record["phase"], record.get("verifying_targets")) == ("paused", None)
    assert home.state("privacy").state == "on"


async def test_a_pause_being_restored_after_a_restart_is_not_called_on(home, monkeypatch):
    from custom_components.ha_frigate_privacy.household import household_status

    await home.action("pause_camera", home.member, camera="garden")
    record = await home.storage.async_get_paused("garden")
    assert household_status(home.hass, "garden", record) == "on"
    scheduler = home.hass.data[DOMAIN]["scheduler"]
    monkeypatch.setitem(scheduler._reapply, "garden", (None, None))
    assert household_status(home.hass, "garden", record) == "on", "read back off in this run"
    before_restart = {**record, "observed_at": "2026-01-01T00:00:00+00:00"}
    assert household_status(home.hass, "garden", before_restart) == "incomplete"


def test_logbook_never_calls_a_partial_pause_confirmed_privacy():
    from custom_components.ha_frigate_privacy.logbook import describe_event

    partial = describe_event(EVENT_PAUSED, {"camera_id": "garden", "scope": "detect"})["message"]
    assert "only part" in partial and "may still record" in partial and "confirmed" not in partial
    assert describe_event(EVENT_PAUSED, {"camera_id": "garden", "scope": "all"})["message"] == "privacy pause confirmed (scope: all)"


@pytest.mark.parametrize(("cut", "may_work"), [
    ({"status": "detached"}, False), ({"status": "not_applicable"}, False), ({"status": "partial"}, True),
    ({"status": "unsupported", "reason": "literal_credentials"}, True), ({"status": "unknown"}, True), (None, True)])
async def test_a_member_learns_only_whether_the_live_view_may_still_work(home, cut, may_work):
    await home.action("pause_camera", home.member, camera="garden")
    record = {**await home.storage.async_get_paused("garden"), "restream": cut}
    shown = household_camera(home.hass, {"camera_id": "garden", "name": "Garden"}, record)
    assert (shown["status"], shown["live_view_may_work"]) == ("on", may_work)
    assert "restream" not in shown and "literal" not in str(shown)
    assert household_camera(home.hass, {"camera_id": "garden"}, None)["live_view_may_work"] is False
