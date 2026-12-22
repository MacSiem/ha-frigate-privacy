"""One table of privacy states: what must be true after each order of events (S1 to S57).

A simulated Frigate obeys in order, after ``lag`` seconds, on a virtual clock.
The real waiting times of the integration pass on that clock too, so a late
answer is late here exactly when it would be late at home.

What holds in every row: "on" is said only while nothing runs, what was off
before the first pause stays off, and the end brings back everything else.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant import core as ha_core
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Context, CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar, device_registry as dr, entity_registry as er, floor_registry as fr, label_registry as lr,
)
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ha_frigate_privacy import channels, control, resilience, restream
from custom_components.ha_frigate_privacy.const import DATA_CHANNELS, DOMAIN
from custom_components.ha_frigate_privacy.household import household_status
from custom_components.ha_frigate_privacy.status import privacy_state
from tests_ha.test_household_full_privacy import home  # noqa: F401 - fixture

SWITCH, CAMERA, CHANNEL, STREAM = "switch.garden_recordings", "camera.garden", "channel:birdseye", "restream"
OTHER, OFF_BEFORE = "switch.garden_detect", "switch.garden_snapshots"
KINDS = {"switch": SWITCH, "camera": CAMERA, "channel": CHANNEL, "stream": STREAM}
WHOLE = "all of Frigate"  # every command is late, not only those for one target
TOPIC = "frigate/garden/birdseye"
HALL_TOPIC = "frigate/hall/birdseye"
SOURCE = "rtsp://10.0.0.5:554/garden"
real_sleep = asyncio.sleep


class World:
    """Frigate, go2rtc and Home Assistant around one camera."""

    def __init__(self, home, freezer, monkeypatch):  # noqa: F811
        self.home, self.hass, self.freezer = home, home.hass, freezer
        self.lag, self.dead, self.loses_on = {}, set(), set()
        self.queue, self.sent, self.messages = [], [], []
        self.claimed, self.wrong, self.cannot_stop = None, [], set()
        self.picked = None
        self.commands, self.missing = {}, set()
        self.channel, self.streams, self.config = "ON", {"garden"}, True
        self.mqtt_up = self.go2rtc_up = True
        self.gate = None
        self.start = datetime.now(timezone.utc)
        self.handlers = {}
        # What the broker keeps, and when a new subscriber gets it.
        self.retained = {"frigate/available": "online", f"{TOPIC}/state": "ON", f"{HALL_TOPIC}/state": "ON"}
        self.deliveries, self.broker = [], 0.5
        for domain in ("switch", "camera"):
            for service in ("turn_on", "turn_off"):
                self.hass.services.async_register(domain, service, self._service(service == "turn_on"))
        self.notes = {}
        self.hass.bus.async_listen("call_service", self._note)
        self._connect(monkeypatch)
        monkeypatch.setattr(asyncio, "sleep", self._sleep)
        monkeypatch.setattr(channels, "READBACK_TIMEOUT", 0)
        self.write(OFF_BEFORE, False)

    def _note(self, event):
        """What Home Assistant shows under notifications now, and everything it ever showed."""
        if event.data["domain"] != "persistent_notification":
            return
        data = event.data["service_data"]
        if event.data["service"] == "create":
            self.messages.append(data["message"])
            self.notes[data["notification_id"]] = data["message"]
        elif event.data["service"] == "dismiss":
            self.notes.pop(data["notification_id"], None)

    def told(self, text):
        return any(text in message for message in self.notes.values())

    # --- the clock ---
    @property
    def now(self):
        return (datetime.now(timezone.utc) - self.start).total_seconds()

    async def _sleep(self, seconds, result=None):
        if seconds > 0:
            self.freezer.tick(seconds)
            self._land_due()
        for _ in range(3):
            await real_sleep(0)
        self.look(grace=3)  # also while the integration itself is waiting for Frigate
        return result

    async def settle(self):
        await self.hass.async_block_till_done()

    async def wait(self, seconds, step=1):
        """Time passes: commands land, timers fire, and every claim is checked."""
        end = self.now + seconds
        while self.now < end:
            self.freezer.tick(step)
            self._land_due()
            async_fire_time_changed(self.hass, datetime.now(timezone.utc))
            await self.settle()
            self.look()
        self.nothing_wrong()

    def look(self, grace=0):
        """Nobody is told that privacy is on while something still runs."""
        storage = (self.hass.data.get(DOMAIN) or {}).get("storage")
        if storage is None or not storage._data:
            return
        record = (storage._data.get("paused") or {}).get("garden")
        runs = self.running() - self.cannot_stop
        if not runs or not record or household_status(self.hass, "garden", record) != "on":
            self.claimed = None
            return
        self.claimed = self.claimed or self.now
        # A channel is read once a minute, the stream every 30 seconds.
        limit = grace if {SWITCH, CAMERA} & runs else 60
        if self.now - self.claimed > limit or not limit:
            self.wrong.append((self.now, sorted(runs)))

    def nothing_wrong(self):
        assert not self.wrong, f"called on while this runs: {self.wrong[:3]}"

    async def until(self, moment):
        if moment > self.now:
            await self.wait(moment - self.now)

    # --- Frigate ---
    def _send(self, target, on, context=None):
        self.sent.append((target, on))
        self.commands[target] = (self.now, context)
        if target in self.dead or target in self.missing:
            return
        late = self.lag.get(target, self.lag.get(WHOLE, 0) if target != STREAM else 0)
        due = max([self.now + late, *(
            item[0] for item in self.queue if item[1] == target or WHOLE in self.lag and item[1] != STREAM != target)])
        self.queue.append((due, target, on))
        self._land_due()

    def _land_due(self):
        for item in [item for item in self.deliveries if item[0] <= self.now + 0.001]:
            self.deliveries.remove(item)
            if self.handlers.get(item[1]) is item[2]:
                for topic, payload in list(self.retained.items()):
                    if self._matches(item[1], topic):
                        item[2](type("Message", (), {"topic": topic, "payload": payload})())
        for item in [item for item in self.queue if item[0] <= self.now + 0.001]:
            self.queue.remove(item)
            _due, target, on = item
            if on and target in self.loses_on:
                continue
            self.write(target, on, self._context(target))

    def _context(self, target):
        """Home Assistant gives a change the context of the last command for 5 seconds."""
        at, context = self.commands.get(target, (None, None))
        return context if at is not None and self.now - at <= 5 else None

    def write(self, target, on, context=None):
        if target == CAMERA:
            self.hass.states.async_set(target, "streaming" if on else "idle", {
                "supported_features": 3 if on else 0, "camera_name": "garden"}, context=context)
        elif target == CHANNEL:
            self.channel = "ON" if on else "OFF"
            self._publish_state(f"{TOPIC}/state", self.channel)
        elif target == STREAM:
            (self.streams.add if on else self.streams.discard)("garden")
        else:
            self.hass.states.async_set(target, "on" if on else "off", context=context)

    def _service(self, on):
        async def handle(call):
            ids = self.picked or call.data["entity_id"]
            for entity_id in ids if isinstance(ids, list) else [ids]:
                if self.gate and self.gate[0] == entity_id:
                    await self.gate[1].wait()
                self._send(entity_id, on, call.context)
                await real_sleep(0)
        return handle

    @staticmethod
    def _matches(subscribed, topic):
        return topic.count("/") == 3 if subscribed == "frigate/+/+/state" else subscribed == topic

    def _publish_state(self, topic, payload):
        self.retained[topic] = payload
        for handler_topic, handler in list(self.handlers.items()):
            if self._matches(handler_topic, topic):
                handler(type("Message", (), {"topic": topic, "payload": payload})())

    def _connect(self, monkeypatch):
        async def subscribe(topic, handler):
            self.handlers[topic] = handler
            self.deliveries.append((self.now + self.broker, topic, handler))
            return lambda: self.handlers.pop(topic, None)

        async def publish(topic, payload):
            if topic == f"{HALL_TOPIC}/set":
                self._publish_state(f"{HALL_TOPIC}/state", payload)
            if topic != f"{TOPIC}/set":
                return
            if self.gate and self.gate[0] == CHANNEL:
                await self.gate[1].wait()
            self._send(CHANNEL, payload == "ON")
            for _ in range(50):  # the integration waits 5 s for the answer
                if (self.channel == payload) and not any(item[1] == CHANNEL for item in self.queue):
                    return
                await self._sleep(0.1)

        real_bridge = channels.ChannelBridge
        monkeypatch.setattr(channels, "ChannelBridge", lambda hass: real_bridge(
            hass, subscribe=subscribe, publish=publish, is_connected=lambda: self.mqtt_up))
        self.new_bridge = channels.ChannelBridge

        async def nothing(*_args):
            return None

        async def names(*_args):
            return {name: {"consumers": []} for name in self.streams} if self.go2rtc_up else None

        async def delete(*_args):
            if self.gate and self.gate[0] == STREAM:
                await self.gate[1].wait()
            self._send(STREAM, False)
            return 200

        async def put(*_args):
            if self.gate and self.gate[0] == STREAM:
                await self.gate[1].wait()
            self._send(STREAM, True)

        async def request(*_args, **_kwargs):
            return (200, {"go2rtc": {"streams": {"garden": [SOURCE]}}}) if self.go2rtc_up else (None, None)

        for name, value in (("_client", lambda *_args: object()), ("_direct", nothing), ("_streams", names),
                            ("_delete", delete), ("_put", put), ("_request", request)):
            monkeypatch.setattr(restream, name, value)
        self.load_config()

    def load_config(self, loaded=True, version="0.18.0"):
        entry = next(item for item in self.hass.config_entries.async_entries("frigate"))
        self.hass.data["frigate"] = {entry.entry_id: {"config": {
            "version": version, "mqtt": {"topic_prefix": "frigate"},
            "go2rtc": {"streams": {"garden": [SOURCE]}},
            "cameras": {"garden": {"birdseye": {}, "live": {"streams": {"garden": "garden"}}}, "hall": {"birdseye": {}}},
        }}} if loaded else {}

    # --- people ---
    async def pause(self, who, **scope):
        user = self.home.member if who == "member" else self.home.admin
        self.last = Context(user_id=user.id)
        if who == "schedule":
            await control.async_pause_cameras(self.hass, self.home.storage, ["garden"], stream_type="all",
                                              source="schedule", schedule_id="gone")
        else:
            try:
                await self.hass.services.async_call(
                    DOMAIN, "pause_camera", {"camera": "garden", **scope}, blocking=True, context=self.last)
            except HomeAssistantError:
                pass  # not confirmed yet
        await self.settle()

    async def end(self, who):
        try:
            await self.home.action("resume_camera", self.home.member if who == "member" else self.home.admin,
                                   camera="garden")
        except HomeAssistantError:
            pass
        await self.settle()

    async def user_turns_on(self, target, service="turn_on"):
        """A person turns something on (or off) in Home Assistant."""
        domain = target.split(".")[0]
        await self.hass.services.async_call(domain, service, {"entity_id": target}, blocking=True,
                                            context=Context(user_id=self.home.admin.id))
        await self.settle()

    def new_camera_token(self):
        """Every five minutes Home Assistant writes the camera's state again, for nobody."""
        state = self.hass.states.get(CAMERA)
        self.hass.states.async_set(CAMERA, state.state, {**state.attributes, "access_token": str(self.now)},
                                   context=Context())

    async def stop_home_assistant(self):
        """The real stop: running tasks are cancelled in its order, and no integration is unloaded."""
        with pytest.MonkeyPatch.context() as patch:  # the same process goes on afterwards
            patch.setattr(ha_core, "shutdown_run_callback_threadsafe", lambda _loop: None)
            patch.setattr(self.hass.import_executor, "shutdown", lambda: None)
            await self.hass.async_stop(force=True)
        await self.settle()

    async def restart_home_assistant(self, frigate_says_on=False, gone=(), meanwhile=None):
        targets = self.home.targets()
        entry = self.home.entry.entry_id
        await self.stop_home_assistant()
        assert await self.hass.config_entries.async_unload(entry)
        self.hass.data[DOMAIN].pop("commands", None)  # what is kept only while Home Assistant runs
        if meanwhile:
            await meanwhile()
        before = {target: target in self.running() for target in targets}
        for target in targets:
            self.hass.states.async_set(target, "unavailable")
        self.hass.set_state(CoreState.starting)
        assert await self.hass.config_entries.async_setup(entry)
        for target in targets:
            if target not in gone:
                self.write(target, True if frigate_says_on else before[target])
        self.hass.set_state(CoreState.running)
        self.hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await self.settle()

    async def cut_short(self, target, action, who):
        """Home Assistant stops in the middle of ``action``, at ``target``."""
        gate = self._reach(target)
        # As a command from a card runs: a background task of Home Assistant.
        task = self.hass.async_create_background_task(getattr(self, action)(who), "a card")
        await self._held(task)
        await self.stop_home_assistant()
        gate.set()  # Frigate itself goes on
        await asyncio.gather(task, return_exceptions=True)

    async def broken_off(self, target, action, who):
        """The request is given up in the middle of ``action``; Home Assistant goes on."""
        gate = self._reach(target)
        task = self.hass.async_create_task(getattr(self, action)(who))
        await self._held(task)
        task.cancel()
        self.gate = None
        gate.set()
        await asyncio.gather(task, return_exceptions=True)

    def _reach(self, target):
        self.gate = (target, asyncio.Event())
        return self.gate[1]

    async def _held(self, task):
        for _ in range(400):
            await real_sleep(0)
        assert not task.done(), "nothing was cut short"

    async def during(self, seconds, task=None):
        """Let what is going on run for ``seconds``, or until ``task`` is done."""
        end = self.now + seconds
        for _ in range(60000):
            if self.now >= end or task is not None and task.done():
                return
            await real_sleep(0)
        raise AssertionError(f"stuck at {self.now}, waited for {end}")

    async def ends_by_itself(self, how, *cameras):
        """The time of a pause, or the window of its schedule, is over."""
        for camera in cameras or ("garden",):
            await self.home.storage.async_update_record(camera, **(
                {"ends_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()} if how == "deadline"
                else {"source": "schedule", "active_schedule_ids": ["gone"]}))
        self.scheduler.async_request_tick()

    @property
    def scheduler(self):
        return self.hass.data[DOMAIN]["scheduler"]

    # --- what can be seen ---
    def running(self):
        found = {target for target in self.home.targets()
                 if self.hass.states.get(target).state in {"on", "streaming"}}
        return found | ({CHANNEL} if self.channel == "ON" else set()) | ({STREAM} if self.streams else set())

    @property
    def before(self):
        return {*self.home.targets(), CHANNEL, STREAM} - {OFF_BEFORE}

    async def record(self):
        return await self.home.storage.async_get_record("garden") or {}

    async def status(self):
        return household_status(self.hass, "garden", await self.home.storage.async_get_paused("garden"))

    async def is_private(self):
        self.nothing_wrong()
        record = await self.record()
        shown = {key: record.get(key) for key in (
            "phase", "reason", "overridden", "target_outcomes", "channel_outcomes", "restream", "failed", "unavailable")}
        assert await self.status() == "on" and record["phase"] == "paused" and not self.running(), (
            self.running(), shown)

    async def end_failed(self, shown=True):
        """Whether the card, the problem entity and the notification say so."""
        record = await self.record()
        said = (bool(record.get("active") and record.get("resume_blocked")),
                privacy_state(record) == "error", self.told("could not be turned off"))
        assert said == (shown, shown, shown), (said, record.get("phase"), self.notes)

    async def is_not_confirmed(self):
        assert await self.status() == "incomplete", (await self.record()).get("phase")

    async def is_as_before(self, without=()):
        self.nothing_wrong()
        record = await self.record()
        assert await self.status() == "off", (record.get("phase"), record.get("reason"), record.get("failed"))
        assert self.running() == self.before - set(without)


@pytest.fixture
async def world(home, freezer, monkeypatch, no_long_wait):  # noqa: F811
    monkeypatch.setattr(control, "TURN_ON_WAIT", 30.0, raising=False)
    freezer.move_to(datetime.now(timezone.utc).replace(second=1, microsecond=0))
    built = World(home, freezer, monkeypatch)
    # The integration starts on the virtual clock, with the simulated Frigate behind it.
    assert await home.hass.config_entries.async_reload(home.entry.entry_id)
    await built.settle()
    built.write(CAMERA, True)
    await built.wait(130)
    built.sent.clear()
    built.messages.clear()
    assert built.running() == built.before
    return built


who = pytest.mark.parametrize("who", ["admin", "member"])
every_kind_and_all = pytest.mark.parametrize("target", [*KINDS.values(), WHOLE], ids=[*KINDS, "all"])
every_kind = pytest.mark.parametrize("target", KINDS.values(), ids=KINDS)
entity_kinds = pytest.mark.parametrize("target", [SWITCH, CAMERA], ids=["switch", "camera"])
mqtt_kinds = pytest.mark.parametrize("target", [SWITCH, CAMERA, CHANNEL], ids=["switch", "camera", "channel"])


@who
async def test_s1_everything_answers(world, who):
    await world.pause(who)
    await world.is_private()
    await world.wait(180)
    await world.is_private()


@who
@every_kind_and_all
async def test_s2_a_late_answer(world, who, target):
    world.lag[target] = 12
    await world.pause(who)
    await world.is_not_confirmed()
    await world.wait(120)
    await world.is_private()


@who
@every_kind
async def test_s3_no_answer(world, who, target):
    world.dead.add(target)
    await world.pause(who)
    for _ in range(10):
        await world.wait(30)
        await world.is_not_confirmed()
    assert world.sent.count((target, False)) >= 4, "keeps trying"
    world.dead.clear()
    await world.wait(330)
    await world.is_private()


@who
@every_kind_and_all
@pytest.mark.parametrize("lag", [0, 12])
async def test_s4_end_after_the_confirmation(world, who, target, lag):
    world.lag[target] = lag
    await world.pause(who)
    await world.wait(120)
    await world.is_private()
    await world.end(who)
    await world.wait(120)
    await world.is_as_before()


@who
@every_kind_and_all
async def test_s5_end_before_the_answer(world, who, target):
    world.lag[target] = 12
    await world.pause(who)
    await world.end(who)
    await world.wait(150)
    await world.is_as_before()


async def _late_on_in_the_next_pause(world, who, target, late, restart=False):
    """On, off, on again; the "on" of the end arrives ``late`` seconds after the last request."""
    world.lag[target] = 30
    await world.pause(who)
    await world.end(who)
    if restart:
        await world.restart_home_assistant()
    lands = max(due for due, item, on in world.queue if item == target and on)
    if target == STREAM:
        world.lag[target] = 0
    await world.until(lands - late - 1)
    await world.pause(who)
    # The "off" of this pause gets lost: only another try can turn it off.
    world.queue = [item for item in world.queue if item[1] != target or item[0] <= lands]
    world.lag.clear()
    await world.until(lands + 1)


@who
@mqtt_kinds
async def test_s6_a_late_on_within_five_seconds(world, who, target):
    await _late_on_in_the_next_pause(world, who, target, 2)
    await world.wait(150)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@mqtt_kinds
async def test_s7_a_late_on_after_ten_seconds(world, who, target):
    await _late_on_in_the_next_pause(world, who, target, 14)
    await world.wait(150)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@every_kind_and_all
@pytest.mark.parametrize("last", ["on", "off"])
@pytest.mark.parametrize("lag", [4, 12])
async def test_s8_many_quick_changes(world, who, target, last, lag):
    world.lag[target] = lag
    for _ in range(3):
        await world.pause(who)
        await world.wait(3)
        await world.end(who)
        await world.wait(3)
    if last == "on":
        await world.pause(who)
        await world.wait(180)
        await world.is_private()
        await world.end(who)
    await world.wait(180)
    await world.is_as_before()


@pytest.mark.parametrize("who", ["schedule", "member"])  # README: an administrator's own request changes nothing here
@every_kind
async def test_s9_a_narrow_pause_then_a_full_one(world, who, target):
    world.lag[target] = 12
    await world.pause("admin", stream_type="detect")
    await world.wait(5)
    await world.pause(who)
    await world.wait(120)
    record = await world.record()
    assert record["phase"] == "paused" and not world.running(), record
    world.lag.clear()
    await world.wait(60)  # the window of the schedule is over; the pause of the administrator is not
    await world.end("admin" if who == "schedule" else who)
    await world.wait(90)
    await world.is_as_before()


async def test_s9_an_administrators_own_request_leaves_the_narrow_pause(world):
    await world.pause("admin", stream_type="detect")
    await world.pause("admin")
    await world.wait(90)
    assert await world.status() == "limited" and SWITCH in world.running()
    await world.end("admin")
    await world.wait(90)
    await world.is_as_before()


@every_kind
@pytest.mark.parametrize("narrow_ends", [False, True])
async def test_s10_a_quick_end_a_narrow_pause_and_a_full_one(world, target, narrow_ends):
    world.lag[target] = 20
    await world.pause("member")
    await world.end("member")
    await world.until(max([due for due, item, on in world.queue if item == target and not on], default=0) + 1)
    await world.pause("admin", stream_type="detect")
    if narrow_ends:
        await world.end("admin")
    await world.pause("member")
    await world.wait(150)
    await world.is_private()
    world.lag.clear()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


@who
async def test_s11_a_narrower_request_changes_nothing(world, who):
    await world.pause(who)
    await world.pause("admin", stream_type="detect")
    await world.wait(90)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@every_kind
async def test_s12_a_restart_while_turning_on(world, who, target):
    await world.cut_short(target, "pause", who)
    await world.restart_home_assistant()
    await world.wait(180)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@pytest.mark.parametrize("lag", [0, 12])
async def test_s13_a_restart_and_frigate_says_on(world, who, lag):
    await world.pause(who)
    world.lag = dict.fromkeys([SWITCH, CAMERA], lag)
    world.write(CHANNEL, True)
    world.write(STREAM, True)
    await world.restart_home_assistant(frigate_says_on=True)
    await world.wait(300)
    await world.is_private()
    world.lag.clear()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@every_kind
async def test_s14_a_restart_while_ending(world, who, target):
    await world.pause(who)
    await world.cut_short(target, "end", who)
    await world.restart_home_assistant()
    await world.wait(180)
    await world.is_as_before()  # finished without anyone
    await world.end_failed(False)
    assert not world.messages, world.messages


@who
@every_kind
async def test_s14_an_end_that_was_broken_off(world, who, target):
    """Not by a restart: only the request that asked for it was given up."""
    await world.pause(who)
    await world.broken_off(target, "end", who)
    await world.wait(120)
    if target != CHANNEL:  # the last one: everything else is on by then, so it had ended
        await world.is_private()
        await world.end_failed()
        await world.end(who)
        await world.wait(90)
    await world.is_as_before()


@who
@every_kind
@pytest.mark.parametrize("lost", [False, True])
async def test_s14_a_restart_before_the_check_after_the_end(world, who, target, lost):
    world.lag[target] = 12
    await world.pause(who)
    if lost and target != STREAM:
        world.loses_on.add(target)
    await world.end(who)
    await world.restart_home_assistant()
    await world.wait(200)
    if lost and target != STREAM:
        await world.is_as_before(without=[target])
        assert any("did not turn on again" in message for message in world.messages), world.messages
    else:
        await world.is_as_before()


@who
@mqtt_kinds
@pytest.mark.parametrize("late", [2, 14])
async def test_s15_a_restart_between_the_end_and_the_next_pause(world, who, target, late):
    await _late_on_in_the_next_pause(world, who, target, late, restart=True)
    await world.wait(200)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@pytest.mark.parametrize("lag", [0, 12])
async def test_s16_frigate_restarts(world, who, lag):
    await world.pause(who)
    world._publish_state("frigate/available", "offline")
    for target in world.home.targets():
        world.hass.states.async_set(target, "unavailable")
    await world.wait(20)
    assert await world.status() == "incomplete"
    world.lag = dict.fromkeys([SWITCH, CAMERA, CHANNEL], lag)
    world._publish_state("frigate/available", "online")
    for target in [*world.home.targets(), CHANNEL, STREAM]:
        world.write(target, True)
    await world.wait(300)
    await world.is_private()
    world.lag.clear()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@entity_kinds
@pytest.mark.parametrize("lag", [0, 8])
async def test_s17_a_person_turns_something_on(world, who, target, lag):
    await world.pause(who)
    await world.wait(60)
    world.lag[target] = lag
    await world.user_turns_on(target)
    await world.wait(lag + 15)
    assert (await world.record()).get("overridden") is True
    await world.wait(90)
    await world.is_as_before()
    assert any(target in message for message in world.messages), world.messages


@who
@entity_kinds
@pytest.mark.parametrize("lag", [0, 8])
async def test_s18_a_person_wins_over_an_incomplete_pause(world, who, target, lag):
    world.dead.add(OTHER)
    await world.pause(who)
    await world.wait(20)
    await world.is_not_confirmed()
    world.lag[target] = lag
    await world.user_turns_on(target)
    await world.wait(200)
    assert target in world.running() and (await world.record()).get("overridden") is True


@who
@entity_kinds
@pytest.mark.parametrize("lag", [0, 8])
@pytest.mark.parametrize("late", [2, 14])
async def test_s18_a_person_wins_right_after_a_quick_change(world, who, target, late, lag):
    await _late_on_in_the_next_pause(world, who, target, late)
    await world.wait(25)
    assert target not in world.running()
    world.lag[target] = lag
    await world.user_turns_on(target)
    await world.wait(120)
    assert (await world.record()).get("overridden") is True
    await world.is_as_before()


@who
@mqtt_kinds
@pytest.mark.parametrize("stays", [True, False])
async def test_s19_a_change_in_frigate_itself(world, who, target, stays):
    await world.pause(who)
    await world.wait(60)
    world.write(target, True)
    await world.wait(5)
    if not stays:
        world.write(target, False)
    await world.wait(120)
    if stays:
        assert (await world.record()).get("overridden") is True
        await world.is_as_before()
    else:
        await world.is_private()


@who
@every_kind
async def test_s20_unavailable_when_turning_on(world, who, target):
    if target == CHANNEL:
        world.mqtt_up = False
    elif target == STREAM:
        world.go2rtc_up = False
    else:
        world.hass.states.async_set(target, "unavailable")
        world.missing.add(target)
    await world.pause(who)
    await world.wait(45)
    await world.is_not_confirmed()
    world.mqtt_up = world.go2rtc_up = True
    world.missing.clear()
    if target in world.home.targets():
        world.write(target, True)
    await world.wait(330)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@entity_kinds
@pytest.mark.parametrize("try_again", [False, True])
async def test_s21_confirmed_and_unavailable_at_the_end(world, who, target, try_again):
    await world.pause(who)
    await world.wait(30)
    world.hass.states.async_set(target, "unavailable")
    world.missing.add(target)
    if try_again:
        await world.pause("member")
    await world.end(who)
    await world.wait(60)
    assert await world.status() != "off", "privacy waits"
    world.missing.clear()
    world.write(target, False)
    await world.wait(60)
    if await world.status() != "off":
        await world.end(who)
        await world.wait(90)
    await world.is_as_before()


@who
@entity_kinds
async def test_s22_never_confirmed_and_unavailable_at_the_end(world, who, target):
    world.dead.add(target)
    await world.pause(who)
    world.hass.states.async_set(target, "unavailable")
    await world.wait(30)
    await world.end(who)
    await world.wait(60)
    await world.is_as_before(without=[target])
    assert any(target in message for message in world.messages), world.messages


@pytest.mark.parametrize("how", ["deadline", "schedule"])
@every_kind_and_all
@pytest.mark.parametrize("after", [1, 14, 120])
async def test_s23_an_end_by_itself(world, how, target, after):
    """``after`` seconds: before the answer, right after it, and long after it."""
    world.lag[target] = 12
    await world.pause("member" if how == "deadline" else "admin")
    await world.wait(after)
    now = datetime.now(timezone.utc)
    await world.home.storage.async_update_record("garden", **(
        {"ends_at": (now - timedelta(seconds=1)).isoformat()} if how == "deadline"
        else {"source": "schedule", "active_schedule_ids": ["gone"]}))
    await world.hass.data[DOMAIN]["scheduler"].async_tick()
    await world.wait(200)
    await world.is_as_before()


@who
async def test_s24_a_pause_of_6_9_1_and_a_late_frigate(world, who):
    for target in world.before:
        world.write(target, False)
    world.write(STREAM, True)
    planned = [item for item in world.home.targets() if item not in {CAMERA, OFF_BEFORE}]
    now = datetime.now(timezone.utc).isoformat()
    await world.home.storage.async_set_paused("garden", {
        "camera_id": "garden", "camera_entity_id": CAMERA, "phase": "paused", "active": True, "source": "manual",
        "stream_type": "all", "features": None, "started_at": now, "ends_at": None, "operation_id": "from-6-9-1",
        "switches": planned, "planned_switches": planned, "preexisting_off": [OFF_BEFORE], "unavailable": [],
        "failed": [], "camera_toggled": True, "camera_failed": False, "camera_planned": True, "reason": None,
        "target_outcomes": {item: "paused" for item in [*planned, CAMERA]},
    })
    world.load_config(False)
    await world.restart_home_assistant()
    await world.wait(70)
    assert world.streams == {"garden"}
    world.load_config()
    await world.wait(130)
    assert not world.streams and world.sent.count((STREAM, False)) == 1
    await world.wait(130)
    assert world.sent.count((STREAM, False)) == 1
    await world.end(who)
    await world.wait(90)
    await world.is_as_before(without=[CHANNEL])  # a version without this channel did not turn it off


@who
async def test_s25_the_stream_cannot_be_cut(world, who):
    world.go2rtc_up = False
    await world.pause(who)
    await world.wait(90)
    await world.is_not_confirmed()
    assert restream.public((await world.record())["restream"])["status"] == "unavailable"


@who
async def test_s25_the_stream_cannot_be_restored(world, who):
    """README: the camera stays private and the card says so; the next try ends it."""
    await world.pause(who)
    world.go2rtc_up = False
    await world.end(who)
    await world.wait(60)
    assert not world.running()
    await world.end_failed()
    world.go2rtc_up = True
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
async def test_s25_a_stream_left_cut_by_a_manual_change_comes_back(world, who):
    await world.pause(who)
    await world.wait(30)
    world.go2rtc_up = False
    await world.user_turns_on(SWITCH)
    await world.wait(60)
    assert (await world.record()).get("overridden") is True and not world.streams
    world.go2rtc_up = True
    await world.wait(60)
    await world.is_as_before()


every_failure = pytest.mark.parametrize("target", [SWITCH, CAMERA, WHOLE], ids=["switch", "camera", "all"])


async def _failed_end(world, who, target, lands_after=15, lost=True):
    """Privacy was on; its end gave up waiting and the "on" arrives ``lands_after`` seconds later."""
    await world.pause("member" if who == "deadline" else who)
    await world.wait(30)
    await world.is_private()
    world.lag[target] = 30 + lands_after
    if who == "deadline":
        await world.home.storage.async_update_record(
            "garden", ends_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    if who in {"deadline", "schedule"}:
        await world.hass.data[DOMAIN]["scheduler"].async_tick()
        await world.settle()
    else:
        await world.end(who)
    assert await world.status() != "off" and any(on for _due, _item, on in world.queue), world.queue
    if lost:  # the "off" that followed never arrives: only another try can turn it off
        world.queue = [item for item in world.queue if item[2]]
    world.lag.clear()
    world.sent.clear()
    await world.end_failed()


@who
@every_failure
@pytest.mark.parametrize("lost", [True, False])
@pytest.mark.parametrize("lands_after", [6, 15, 80])
async def test_s26_a_late_on_after_an_end_that_failed(world, who, target, lost, lands_after):
    await _failed_end(world, who, target, lands_after, lost)
    lands = world.queue[0][0]
    await world.until(lands + 1)
    assert world.running(), "the late command arrived"
    await world.is_not_confirmed()
    await world.wait(120)
    await world.is_private()
    await world.end_failed()  # still true: nobody turned privacy off
    await world.wait(300)
    await world.is_private()
    assert not any(on for _target, on in world.sent), "only a person ends it"
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()
    await world.end_failed(False)


@every_failure
@pytest.mark.parametrize("how", ["deadline", "schedule"])
async def test_s26_an_end_by_itself_that_failed(world, how, target):
    await _failed_end(world, how, target)
    await world.wait(300)
    await world.is_private()
    await world.end_failed()
    assert not any(on for _target, on in world.sent), "only a person ends it"
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()
    await world.end_failed(False)


@who
@entity_kinds
async def test_s26_a_person_turns_something_on_after_an_end_that_failed(world, who, target):
    await _failed_end(world, who, target)
    await world.wait(180)
    await world.is_private()
    await world.user_turns_on(target)
    await world.wait(60)
    assert (await world.record()).get("overridden") is True
    await world.is_as_before()
    await world.end_failed(False)


@pytest.mark.parametrize("channel_too", [False, True])
async def test_s26_the_end_could_not_be_saved(world, monkeypatch, channel_too):
    """Everything was on again, then the end was not stored: all of it goes off again."""
    await world.pause("member")
    await world.wait(30)

    async def fails(*_args, **_kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(world.home.storage, "async_mark_active", fails)
        if channel_too:
            world.lag[CHANNEL] = 3
        await world.end("member")
    world.lag.clear()
    await world.wait(120)
    await world.is_private()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


@pytest.mark.parametrize("how", ["admin", "deadline", "schedule"])
@pytest.mark.parametrize("asks", ["admin", "member"])
@every_failure
@pytest.mark.parametrize("arrived", [False, True])
async def test_s27_privacy_again_after_an_end_that_failed(world, how, asks, target, arrived):
    await _failed_end(world, how, target)
    if arrived:
        await world.until(world.queue[0][0])
        world.sent.clear()
        on = world.running()
        assert on
    await world.pause(asks)
    if arrived:
        assert {(item, False) for item in on} <= set(world.sent), world.sent
        await world.is_private()
    await world.end_failed(False)
    await world.wait(150)
    await world.is_private()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


async def test_s27_the_new_request_decides_when_it_ends(world):
    await _failed_end(world, "deadline", CAMERA)
    await world.pause("member", duration_minutes=5)
    await world.wait(240)
    await world.is_private()
    await world.wait(120)
    await world.is_as_before()


async def test_s27_a_part_asked_for_again_stays_a_part(world):
    await world.pause("admin", stream_type="detect")
    world.lag[OTHER] = 45
    await world.end("admin")
    await world.end_failed()
    world.queue = [item for item in world.queue if item[2]]
    world.lag.clear()
    await world.until(world.queue[0][0])
    assert OTHER in world.running()
    await world.pause("admin", stream_type="detect")
    assert world.running() == world.before - {OTHER} and await world.status() == "limited"
    await world.end_failed(False)
    await world.end("admin")
    await world.wait(90)
    await world.is_as_before()


@who
@every_failure
@pytest.mark.parametrize("restarts", ["ha", "ha_says_on", "frigate"])
async def test_s28_a_restart_after_an_end_that_failed(world, who, target, restarts):
    await _failed_end(world, who, target, 90)
    if restarts == "frigate":
        world.queue.clear()
        world._publish_state("frigate/available", "offline")
        for item in world.home.targets():
            world.hass.states.async_set(item, "unavailable")
        await world.wait(20)
        world._publish_state("frigate/available", "online")
        for item in [*world.home.targets(), CHANNEL, STREAM]:
            world.write(item, True)
    else:
        await world.restart_home_assistant(frigate_says_on=restarts == "ha_says_on")
    await world.wait(300)
    await world.is_private()
    assert not any(on for _target, on in world.sent), "only a person ends it"
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


async def test_s28_a_failed_end_of_an_earlier_version_is_looked_after(world):
    """Before 6.11.0 every failed end left the pause alone, in ``error``."""
    await _failed_end(world, "member", CAMERA)
    record = await world.record()
    for key in ("returning", "asked_at"):
        record.pop(key, None)
    await world.home.storage.async_set_paused("garden", {
        **record, "phase": "error", "reason": None, "target_outcomes": dict.fromkeys(record["target_outcomes"], "paused")})
    await world.restart_home_assistant()
    await world.wait(200)
    await world.is_private()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


async def test_s28_targets_that_cannot_be_found_are_not_guessed(world):
    await _failed_end(world, "member", CAMERA)
    world.queue.clear()
    record = await world.record()
    await world.home.storage.async_set_paused("garden", {
        **record, "phase": "error", "resume_blocked_reason": "invalid_persisted_targets",
        "switches": [*record["switches"], "switch.someone_elses"]})
    world.write(CAMERA, True)
    await world.wait(200)
    assert not world.sent and (await world.record())["phase"] == "error"
    await world.is_not_confirmed()


@entity_kinds
@pytest.mark.parametrize("lag", [0, 12])
@pytest.mark.parametrize("service", ["turn_off", "toggle"])
@pytest.mark.parametrize("restart", [False, True])
async def test_s29_a_person_turns_it_off_after_the_end(world, target, lag, service, restart):
    world.lag[target] = 12  # so that it is looked at after the end
    await world.pause("member")
    await world.end("member")
    if restart:
        await world.restart_home_assistant()
    await world.wait(30)
    assert target in world.running()
    world.lag[target] = lag
    if service == "toggle":
        if target == CAMERA:
            pytest.skip("Home Assistant's cameras have no toggle")
        world.hass.services.async_register("switch", "toggle", world._service(False))
    await world.user_turns_on(target, service)
    await world.wait(lag + 5)
    world.new_camera_token()
    await world.wait(120)
    await world.is_as_before(without=[target])
    assert not world.notes, world.notes
    # It is theirs in the next pause as well: off before, off after.
    world.lag.clear()
    await world.pause("member")
    await world.wait(60)
    await world.end("member")
    await world.wait(90)
    await world.is_as_before(without=[target])


@entity_kinds
@pytest.mark.parametrize("asks", ["admin", "member"])
@pytest.mark.parametrize("lost", [False, True])
async def test_s30_privacy_asked_for_after_a_person_turned_something_on(world, target, asks, lost):
    await world.pause("member")
    await world.wait(30)
    world.lag[WHOLE] = 8
    await world.user_turns_on(target)
    await world.wait(3)
    world.sent.clear()
    await world.pause(asks)
    assert (target, False) in world.sent, "told to go off although it reads as off"
    if lost:
        world.queue = [item for item in world.queue if item[2]]
    world.lag.clear()
    await world.wait(120)
    assert not (await world.record()).get("overridden")
    await world.is_private()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


@pytest.mark.parametrize("lost", [False, True])
async def test_s30_a_part_was_paused_then_full_privacy(world, lost):
    await world.pause("admin", stream_type="detect")
    await world.wait(30)
    world.lag[WHOLE] = 8
    await world.user_turns_on(OTHER)
    await world.wait(3)
    await world.pause("member")
    if lost:
        world.queue = [item for item in world.queue if item[2] or item[1] != OTHER]
    world.lag.clear()
    await world.wait(150)
    await world.is_private()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


@entity_kinds
@pytest.mark.parametrize("lost", [False, True])
async def test_s30_turned_on_before_any_privacy(world, target, lost):
    world.write(target, False)
    await world.wait(30)
    world.lag[target] = 8
    await world.user_turns_on(target)
    await world.wait(3)
    await world.pause("member")
    if lost:
        world.queue = [item for item in world.queue if item[2]]
    world.lag.clear()
    await world.wait(120)
    await world.is_private()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()  # the person wanted it on


@who
@entity_kinds
@pytest.mark.parametrize("lag", [4, 8])
@pytest.mark.parametrize("lost", [False, True])
async def test_s31_on_and_off_again(world, who, target, lag, lost):
    await world.pause(who)
    await world.wait(30)
    world.lag[target] = lag
    await world.user_turns_on(target)
    await world.wait(2)
    await world.user_turns_on(target, "turn_off")
    if lost:
        world.queue = [item for item in world.queue if item[2]]
    world.lag.clear()
    await world.wait(120)
    assert not (await world.record()).get("overridden")
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@pytest.mark.parametrize("how", ["admin", "deadline", "schedule"])
@pytest.mark.parametrize("asks", ["admin", "member"])
@every_kind
@pytest.mark.parametrize("lands", [None, 25])
async def test_s32_privacy_while_an_end_waits(world, how, asks, target, lands):
    await world.pause("member")
    await world.wait(30)
    if lands:
        world.lag[target] = lands
    else:
        world.dead.add(target)
    if how == "admin":
        end = asyncio.ensure_future(world.end("admin"))
    else:
        await world.ends_by_itself(how)
        end = None
    await world.during(3)
    world.dead.clear()
    world.sent.clear()
    asked = world.now
    request = asyncio.ensure_future(world.pause(asks))
    await world.during(4, request)
    if target in {SWITCH, CAMERA} and lands:
        assert any(not on for _target, on in world.sent), "told to go off at once"
    await world.during(60, request)
    assert request.done() and world.now - asked < 20, world.now - asked
    if end:
        await end
    await world.end_failed(False)
    assert not any("could not be turned off" in message for message in world.messages), world.messages
    world.lag.clear()
    await world.wait(150)
    await world.is_private()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


@who
async def test_s32_privacy_while_the_rest_comes_back_after_a_manual_end(world, who):
    await world.pause("member")
    await world.wait(30)
    world.dead.update({*world.home.targets()} - {SWITCH})
    await world.hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True, context=Context(user_id=world.home.admin.id))
    await world.during(1)
    assert (await world.record()).get("overridden") is True
    world.dead.clear()
    asked = world.now
    request = asyncio.ensure_future(world.pause(who))
    await world.during(60, request)
    assert request.done() and world.now - asked < 20, world.now - asked
    await world.wait(150)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@pytest.mark.parametrize("how", ["deadline", "schedule"])
async def test_s33_an_end_that_waits_holds_nothing_else_up(world, how):
    hall = "switch.hall_recordings"
    await control.async_pause_cameras(world.hass, world.home.storage, ["garden", "hall"], stream_type="all")
    await world.wait(30)
    world.dead.update(world.home.targets())
    world.sent.clear()
    await world.ends_by_itself(how)
    await world.during(2)
    ending = (await world.record())["phase"]
    began = world.now
    await world.hass.services.async_call(
        "switch", "turn_on", {"entity_id": hall}, blocking=True, context=Context(user_id=world.home.admin.id))
    for _ in range(2000):
        await real_sleep(0)
        if (await world.home.storage.async_get_record("hall")).get("overridden"):
            break
    assert world.now - began < 5, world.now - began
    assert ending == "resuming" == (await world.record())["phase"], "the other end still waits"
    for _ in range(3):
        await world.scheduler.async_tick()
    assert world.sent.count((CAMERA, True)) == 1, "ended once"
    await world.settle()
    assert world.sent.count((CAMERA, True)) == 1


async def test_s33_many_ends_at_once_and_a_schedule(world):
    storage = world.home.storage
    await control.async_pause_cameras(world.hass, storage, ["garden", "hall"], stream_type="all")
    await world.wait(30)
    world.dead.update({*world.home.targets(), *world.home.targets("hall")})
    world.sent.clear()
    began = world.now
    await world.ends_by_itself("deadline", "garden", "hall")
    await world.during(4)
    assert {("camera.garden", True), ("camera.hall", True)} <= set(world.sent), (world.now - began, world.sent)
    # Nothing is left behind when Home Assistant stops now.
    scheduler = world.scheduler
    await scheduler.async_stop()
    assert not scheduler._owned_tasks


async def test_s23_two_cameras_end_and_someone_wants_one_private(world):
    storage = world.home.storage
    await control.async_pause_cameras(world.hass, storage, ["garden", "hall"], stream_type="all")
    await world.wait(30)
    world.lag[WHOLE] = 12
    await world.ends_by_itself("deadline", "garden", "hall")
    await world.during(3)
    await world.pause("member")
    world.lag.clear()
    await world.wait(200)
    await world.is_private()
    assert not (await storage.async_get_record("hall")).get("active", True)
    assert sorted(world.home.running("hall")) == sorted(world.home.targets("hall"))
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


@pytest.mark.parametrize("again", [["hall"], ["garden", "hall"], None])
@who
async def test_s38_all_end_and_someone_wants_privacy_again(world, who, again):
    """The first camera does not answer; the end of the second one must not come after the new request."""
    storage, hall = world.home.storage, set(world.home.targets("hall"))
    await control.async_pause_cameras(world.hass, storage, ["garden", "hall"], stream_type="all")
    await world.wait(30)
    world.dead.update(world.home.targets())
    world.lag[WHOLE] = 12
    end = asyncio.ensure_future(control.async_resume_cameras(
        world.hass, storage, ["garden", "hall"], context=Context(user_id=world.home.admin.id)))
    await world.during(3)
    asked = world.now
    request = asyncio.ensure_future(control.async_pause_cameras(
        world.hass, storage, again, stream_type="all", complete=who == "member",
        context=Context(user_id=world.home.admin.id)))
    await world.during(60, request)
    assert request.done() and world.now - asked < 30, world.now - asked
    world.dead.clear()
    world.lag.clear()
    await end
    await world.wait(200)
    assert not hall & set(world.home.running("hall"))
    record = await storage.async_get_paused("hall")
    assert record and record["phase"] == "paused" and not record.get("resume_blocked")
    if again != ["hall"]:
        await world.is_private()


@entity_kinds
@pytest.mark.parametrize("lag", [0, 8])
@pytest.mark.parametrize("person", [False, True])
async def test_s34_the_same_run_turns_something_on_later(world, target, lag, person):
    context = Context(user_id=world.home.admin.id if person else None)
    await control.async_pause_cameras(world.hass, world.home.storage, ["garden"], stream_type="all", context=context)
    await world.wait(400)
    await world.is_private()
    world.lag[target] = lag
    await world.hass.services.async_call(
        target.split(".")[0], "turn_on", {"entity_id": target}, blocking=True, context=context)
    await world.wait(lag + 15)
    assert (await world.record()).get("overridden") is True
    await world.wait(90)
    await world.is_as_before()


def _reach(world, way, target):
    """Service data that reaches ``target`` without naming it."""
    hass, entities = world.hass, er.async_get(world.hass)
    floor = fr.async_get(hass).async_create("Ground")
    area = ar.async_get(hass).async_create("Garden", floor_id=floor.floor_id)
    label = lr.async_get(hass).async_create("Outside")
    source = next(item for item in hass.config_entries.async_entries("frigate"))
    device = dr.async_get(hass).async_get_or_create(config_entry_id=source.entry_id, identifiers={("frigate", "garden")})
    entities.async_update_entity(target, name="Outside", area_id=area.id, labels={label.label_id}, device_id=device.id)
    hass.states.async_set("group.outside", "off", {"entity_id": [target]})
    return {"area": {"area_id": [area.id]}, "device": {"device_id": device.id}, "label": {"label_id": [label.label_id]},
            "floor": {"floor_id": floor.floor_id}, "group": {"entity_id": "group.outside"}}[way]


@entity_kinds
@pytest.mark.parametrize("way", ["area", "device", "label", "floor", "group"])
@pytest.mark.parametrize("when", ["complete", "incomplete", "quick"])
async def test_s35_a_person_turns_it_on_by_its_place(world, target, way, when):
    data = _reach(world, way, target)
    if when == "quick":
        await _late_on_in_the_next_pause(world, "member", target, 14)
    else:
        if when == "incomplete":
            world.dead.add(OTHER)
        await world.pause("member")
    await world.wait(25)
    assert target not in world.running()
    world.lag[target], world.picked = 8, target
    asked = world.now
    call = world.hass.services.async_call(target.split(".")[0], "turn_on", data, blocking=True,
                                          context=Context(user_id=world.home.admin.id))
    await call
    world.picked = None
    await world.until(asked + 9)
    assert (await world.record()).get("overridden") is True, "at once, like any change a person makes"
    world.dead.clear()
    await world.wait(60)
    assert target in world.running() and await world.status() == "off"


@pytest.mark.parametrize("how", ["deadline", "schedule"])
@every_kind_and_all
@pytest.mark.parametrize("slow_start", [False, True])
async def test_s36_a_restart_while_a_pause_ends_by_itself(world, how, target, slow_start):
    await world.pause("member")
    await world.wait(30)
    world.lag[target] = 12
    await world.ends_by_itself(how)
    await world.during(2)
    assert (await world.record())["phase"] == "resuming"
    await world.restart_home_assistant(gone=world.home.targets() if slow_start else ())
    world.lag.clear()
    if slow_start:
        await world.wait(20)
        for item in world.home.targets():
            world.write(item, item == CAMERA)
    await world.wait(200)
    await world.is_as_before()
    await world.end_failed(False)
    assert not world.messages, world.messages


async def test_s36_the_end_after_the_restart_fails(world):
    """That is an end that failed: only a person tries again."""
    await world.pause("member")
    await world.wait(30)
    world.dead.update(world.home.targets())
    await world.ends_by_itself("deadline")
    await world.during(2)
    await world.restart_home_assistant()
    await world.wait(200)
    await world.end_failed()
    sent = world.sent.count((CAMERA, True))
    await world.wait(300)
    assert world.sent.count((CAMERA, True)) == sent
    await world.is_private()


@who
async def test_s37_frigates_configuration_is_not_there(world, who):
    world.load_config(False)
    await world.pause(who)
    for _ in range(4):
        await world.wait(30)
        await world.is_not_confirmed()
    storage, writes = world.home.storage, []
    save = storage._save_locked

    async def counted(*args, **kwargs):
        writes.append(world.now)
        return await save(*args, **kwargs)

    storage._save_locked = counted
    await world.wait(600)
    assert len(writes) <= 10, "nothing new to store"
    world.load_config()
    await world.wait(130)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


async def test_s37_a_stream_that_can_never_be_cut(world):
    """README: privacy is on and the card says that the live view may still work."""
    world.load_config(version="0.16.0")
    world.cannot_stop = {STREAM}
    await world.pause("member")
    await world.wait(120)
    assert await world.status() == "on" and world.running() == {STREAM}


async def test_what_did_not_turn_on_again_is_taken_back_with_the_next_pause(world):
    world.lag[SWITCH] = 12
    world.loses_on.add(SWITCH)
    await world.pause("member")
    await world.end("member")
    await world.wait(120)
    assert world.told("did not turn on again")
    await world.pause("member")
    assert not world.notes, world.notes


@who
@pytest.mark.parametrize("target", [OFF_BEFORE, CAMERA], ids=["switch", "camera"])
@pytest.mark.parametrize("way", ["once", "part first", "twice"])
async def test_s39_frigate_refuses_what_someone_turned_on(world, who, target, way):
    """It is told to go on again at the end, but without an answer it holds nothing up."""
    world.write(target, False)
    world.loses_on.add(target)
    await world.user_turns_on(target)
    await world.wait(20)
    if way == "part first":
        await world.pause("admin", stream_type="detect")
    await world.pause("member" if way == "part first" else who)
    await world.wait(30)
    await world.is_private()
    if way == "twice":
        await world.end(who)
        await world.pause(who)
        await world.wait(30)
        await world.is_private()
    world.sent.clear()
    world.messages.clear()
    await world.end(who)
    assert (target, True) in world.sent and await world.status() == "off"
    await world.wait(130)
    await world.is_as_before(without={target})
    await world.end_failed(False)
    assert world.told("did not turn on again")


async def _update_after_a_failed_end(world, on, stored=None, **restart):
    """An end failed before 6.11.0, weeks ago; since then a person turned ``on`` on. Now comes the update."""
    await world.pause("member")
    await world.wait(30)

    storage, record = world.home.storage, await world.record()

    async def by_the_earlier_version():
        for key in ("returning", "asked_at", "restream", "kept_private", "maybe_on"):  # not known then
            record.pop(key, None)
        await storage.async_set_paused("garden", {
            **record, "phase": "error", "reason": None, "resume_blocked": True,
            "resume_blocked_reason": "readback_failed",
            "started_at": (datetime.now(timezone.utc) - timedelta(days=20)).isoformat(), **(stored or {})})
        for target in {*on, STREAM}:
            world.write(target, True)
        world.sent.clear()
        world.messages.clear()
        return world.running()

    await world.restart_home_assistant(meanwhile=by_the_earlier_version, **restart)


@pytest.mark.parametrize("slow_start", [False, True])
@pytest.mark.parametrize("still_off", [(), (SWITCH, OTHER), (CAMERA,), (CHANNEL,)], ids=["none", "switches", "camera", "channel"])
async def test_s40_the_update_turns_nothing_off(world, still_off, slow_start):
    on = world.before - set(still_off)
    await _update_after_a_failed_end(world, on, gone=world.home.targets() if slow_start else ())
    if slow_start:
        await world.wait(200)
        assert not world.sent and not world.messages, "nothing can be read yet"
        for target in world.home.targets():
            world.write(target, target in on)
    await world.wait(300)
    assert not any(not to for _target, to in world.sent), world.sent
    assert world.running() == on
    record = await world.record()
    if not still_off:
        assert record["overridden"] is True and record["reason"] == "manual_override"
        assert not world.messages, world.messages
        await world.is_as_before()
        await world.end_failed(False)
        return
    assert await world.status() in {"limited", "incomplete"} and record["resume_blocked"] is True
    assert len(world.messages) == 1 and "still off" in world.messages[0], world.messages
    await world.restart_home_assistant()
    await world.wait(200)
    assert len(world.messages) == 1 and world.running() == on
    mine = SWITCH if CAMERA in still_off else CAMERA
    await world.user_turns_on(mine, "turn_off")  # not looked after any more
    await world.user_turns_on(mine)
    await world.wait(60)
    await world.end("admin")
    await world.wait(90)
    await world.is_as_before()
    assert not world.notes, world.notes


@pytest.mark.parametrize("asks", ["admin", "member", "schedule"])
@pytest.mark.parametrize("early", [False, True])
async def test_s40_privacy_asked_for_after_the_update(world, asks, early):
    await _update_after_a_failed_end(world, {CAMERA, SWITCH})
    if not early:
        await world.wait(200)
    await world.pause(asks)
    await world.wait(150)
    assert not world.running()
    if asks != "schedule":
        await world.is_private()
        await world.end_failed(False)
        await world.end("member")
        await world.wait(90)
        await world.is_as_before()


async def test_s40_another_try_that_fails_leaves_the_rest_on(world):
    on = world.before - {SWITCH, OTHER}
    await _update_after_a_failed_end(world, on)
    await world.wait(200)
    world.dead.add(SWITCH)
    await world.end("admin")
    await world.wait(200)
    assert world.running() == on
    await world.end_failed()
    world.dead.clear()
    await world.end("admin")
    await world.wait(90)
    await world.is_as_before()


async def test_s40_the_next_schedule_takes_a_part_to_full_privacy(world):
    await _update_after_a_failed_end(world, world.before - {SWITCH})
    await world.wait(200)
    await world.home.storage.async_update_record("garden", source="schedule", active_schedule_ids=["gone"])
    await world.wait(70)
    record = await world.record()
    assert (record["source"], record["active_schedule_ids"]) == ("manual", [])
    await world.pause("schedule")
    await world.wait(60)
    assert not world.running() and await world.status() == "on"


@pytest.mark.parametrize("how", ["admin", "deadline", "schedule"])
@pytest.mark.parametrize("fails", [False, True])
async def test_s41_a_part_asked_for_while_full_privacy_ends(world, how, fails):
    await world.pause("member")
    await world.wait(30)
    if fails:
        world.dead.add(SWITCH)
    else:
        world.lag[SWITCH] = 12
    if how == "admin":
        end = asyncio.ensure_future(world.end("admin"))
    else:
        await world.ends_by_itself(how)
        end = None
    await world.during(3)
    request = asyncio.ensure_future(world.pause("admin", stream_type="detect"))
    await world.during(90, request)
    if end:
        await end
    world.dead.clear()
    world.lag.clear()
    await world.wait(200)
    if fails:
        await world.is_private()
        await world.end_failed()
        answer = await control.async_pause_camera(world.hass, world.home.storage, "garden", stream_type="detect")
        assert (answer["paused"], answer["reason"]) == (False, "wider_privacy_not_ended")
        await world.end_failed()
    else:
        assert await world.status() == "limited"
        assert world.running() == world.before - {OTHER}
        await world.end_failed(False)
    await world.end("admin")
    await world.wait(90)
    await world.is_as_before()


async def test_s41_the_same_part_asked_for_while_it_ends(world):
    await world.pause("admin", stream_type="detect")
    await world.wait(30)
    world.dead.add(OTHER)
    end = asyncio.ensure_future(world.end("admin"))
    await world.during(3)
    world.dead.clear()
    asked = world.now
    request = asyncio.ensure_future(world.pause("admin", features=["detect", "motion"]))
    await world.during(60, request)
    await end
    assert world.now - asked < 20
    await world.wait(150)
    assert await world.status() == "limited" and OTHER not in world.running()
    await world.end_failed(False)


@who
@entity_kinds
@pytest.mark.parametrize("answers", ["never", "late"])
async def test_s42_a_person_turns_on_what_did_not_go_off_yet(world, who, target, answers):
    if answers == "never":
        world.dead.add(target)
    else:
        world.lag[target] = 40
    await world.pause(who)
    await world.wait(5)
    assert target in world.running()
    await world.user_turns_on(target)
    world.dead.clear()
    await world.wait(2)
    assert (await world.record()).get("overridden") is True
    await world.wait(150)
    await world.is_as_before()


@pytest.mark.parametrize("asks", ["admin", "member"])
@entity_kinds
@pytest.mark.parametrize("moment", ["before", "after", *range(0, 60, 6)])
async def test_s43_privacy_at_the_moment_of_a_manual_change(world, asks, target, moment):
    """The request is the newer one: privacy is on, and its end brings everything back."""
    await world.pause("member")
    await world.wait(30)
    requests, storage = [], world.home.storage
    marked = storage.async_mark_overridden

    async def meanwhile(*args, **kwargs):
        done = await marked(*args, **kwargs) if moment == "after" else None
        if not requests:
            requests.append(asyncio.ensure_future(world.pause(asks)))
        for _ in range(6):
            await real_sleep(0)
        return done if moment == "after" else await marked(*args, **kwargs)

    if isinstance(moment, str):
        storage.async_mark_overridden = meanwhile
        await world.user_turns_on(target)
        storage.async_mark_overridden = marked
    else:
        change = asyncio.ensure_future(world.hass.services.async_call(
            target.split(".")[0], "turn_on", {"entity_id": target}, blocking=True,
            context=Context(user_id=world.home.admin.id)))
        for _ in range(moment):
            await real_sleep(0)
        requests += [change, asyncio.ensure_future(world.pause(asks))]
    assert requests
    await world.during(120, asyncio.ensure_future(asyncio.wait(requests)))
    await world.settle()
    await world.wait(150)
    await world.is_private()
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


@who
@entity_kinds
async def test_s43_privacy_while_a_change_in_frigate_is_being_judged(world, who, target):
    await world.pause("member")
    await world.wait(30)
    world.write(target, True)
    await world.wait(3)
    await world.pause(who)
    await world.wait(60)
    await world.is_private()
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@who
@pytest.mark.parametrize("missing", ["camera", "prefix"])
async def test_s44_frigates_configuration_does_not_know_the_camera(world, who, missing):
    config = next(iter(world.hass.data["frigate"].values()))["config"]
    if missing == "camera":
        del config["cameras"]["garden"]
        world.cannot_stop = {STREAM, CHANNEL}
    else:
        config["mqtt"] = {}
        world.cannot_stop = {CHANNEL}
    await world.pause(who)
    await world.wait(70)
    storage, writes = world.home.storage, []
    save = storage._save_locked

    async def counted(*args, **kwargs):
        writes.append(world.now)
        return await save(*args, **kwargs)

    storage._save_locked = counted
    await world.wait(300)
    assert await world.status() == "on" and world.running() == world.cannot_stop
    # The stream guard notes every check of a stream that it keeps cut.
    assert len(writes) <= (0 if missing == "camera" else 10), writes
    assert {item["reason"] for item in (await world.record())["channel_capabilities"].values()} == {
        "camera_not_in_config" if missing == "camera" else "mqtt_prefix_unknown"}
    await world.end(who)
    await world.wait(90)
    await world.is_as_before()


@pytest.mark.parametrize("how", ["admin", "deadline"])
@entity_kinds
async def test_s45_more_time_while_privacy_ends(world, how, target):
    await world.pause("member", duration_minutes=5)
    await world.wait(30)
    old = datetime.fromisoformat((await world.record())["ends_at"])
    world.lag[target] = 12
    if how == "admin":
        end = asyncio.ensure_future(world.end("admin"))
    else:
        await world.ends_by_itself(how)
        end = None
    await world.during(3)
    asked = datetime.now(timezone.utc)
    request = asyncio.ensure_future(
        world.home.action("extend_privacy", world.home.admin, camera="garden", duration_minutes=15))
    await world.during(60, request)
    await request
    if end:
        await end
    world.lag.clear()
    until = datetime.fromisoformat((await world.record())["ends_at"])
    assert abs(until - (old if how == "admin" else asked) - timedelta(minutes=15)) < timedelta(seconds=30)
    await world.wait(100)
    await world.is_private()
    await world.end_failed(False)
    assert not world.messages, world.messages
    await world.wait((until - datetime.now(timezone.utc)).total_seconds() + 120, step=5)
    await world.is_as_before()


@pytest.mark.parametrize("part", [False, True])
async def test_s45_more_time_when_privacy_has_just_ended(world, part):
    """Too late to stop the end: privacy starts again, as wide as it was."""
    await world.pause("admin", duration_minutes=5, **({"features": ["detect"]} if part else {}))
    await world.wait(30)
    storage, requests = world.home.storage, []
    ended = storage.async_mark_active

    async def meanwhile(*args, **kwargs):
        requests.append(asyncio.ensure_future(
            world.home.action("extend_privacy", world.home.admin, camera="garden", duration_minutes=15)))
        for _ in range(6):
            await real_sleep(0)
        return await ended(*args, **kwargs)

    storage.async_mark_active = meanwhile
    await world.end("admin")
    storage.async_mark_active = ended
    await asyncio.gather(*requests)
    await world.wait(90)
    if part:
        assert await world.status() == "limited" and world.running() == world.before - {OTHER}
    else:
        await world.is_private()
    await world.wait(15 * 60, step=5)
    await world.is_as_before()


async def test_s45_more_time_for_privacy_without_an_end_changes_nothing(world):
    await world.pause("member")
    await world.wait(30)
    world.lag[SWITCH] = 12
    end = asyncio.ensure_future(world.end("admin"))
    await world.during(3)
    request = asyncio.ensure_future(
        world.home.action("extend_privacy", world.home.admin, camera="garden", duration_minutes=15))
    await world.during(60, request)
    await asyncio.gather(request, end)
    await world.wait(90)
    await world.is_as_before()


@pytest.mark.parametrize("how", ["admin", "deadline"])
@pytest.mark.parametrize("steps", [3, 60])
@pytest.mark.parametrize("another", [False, True])
async def test_s46_the_request_that_stopped_an_end_is_gone(world, how, steps, another):
    await world.pause("member")
    await world.wait(30)
    world.dead.add(SWITCH)
    if how == "admin":
        end = asyncio.ensure_future(world.end("admin"))
    else:
        await world.ends_by_itself(how)
        end = None
    await world.during(3)
    world.dead.clear()
    request = asyncio.ensure_future(world.pause("member"))
    other = asyncio.ensure_future(world.pause("admin")) if another else None
    for _ in range(steps):
        await real_sleep(0)
        if (await world.record()).get("resume_blocked_reason") == "overruled":
            break
    request.cancel()
    await asyncio.gather(request, *([end] if end else []), *([other] if other else []), return_exceptions=True)
    await world.wait(120)
    await world.is_private()
    await world.end_failed(not another)
    assert len(world.messages) == (0 if another else 1), world.messages
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


# What 6.9.1 stored when Frigate was missing for five minutes after a restart of Home Assistant.
NEVER_ENDED = {"reason": "recovery_targets_missing", "desired_state": "paused", "resume_blocked_reason": None}
AGAIN = "It is fully on again now"


@pytest.mark.parametrize("slow_start", [False, True])
@pytest.mark.parametrize("missed", [False, True], ids=["seen", "missing"])
@pytest.mark.parametrize("on", ["all", "part", "channel", "none"])
async def test_s47_nobody_ended_privacy_before_the_update(world, on, missed, slow_start):
    on = {"all": world.before, "part": {CAMERA, SWITCH}, "channel": {CHANNEL}, "none": set()}[on]
    stored = {**NEVER_ENDED, **({"target_outcomes": dict.fromkeys(world.home.targets(), "missing_after_startup")}
                                if missed else {})}
    await _update_after_a_failed_end(world, on, stored, gone=world.home.targets() if slow_start else ())
    if slow_start:
        await world.wait(200)
        for target in world.home.targets():
            world.write(target, target in on)
    await world.wait(300)
    await world.is_private()
    assert not any(to for _target, to in world.sent), "only a person ends it"
    record = await world.record()
    assert not record.get("resume_blocked") and record["stream_type"] == "all"
    assert len(world.messages) == bool(on) and all(AGAIN in message for message in world.messages), world.messages
    await world.restart_home_assistant(frigate_says_on=True)
    await world.wait(200)
    await world.is_private()
    assert len(world.messages) == bool(on), "said once"
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()
    assert not world.notes, world.notes


async def test_s47_it_is_said_only_when_it_is_true(world):
    world.hass.config.language = "pl"
    await _update_after_a_failed_end(world, {CAMERA, SWITCH}, NEVER_ENDED)
    world.dead.add(SWITCH)
    await world.wait(300)
    await world.is_not_confirmed()
    assert CAMERA not in world.running() and not world.messages, world.messages
    world.dead.clear()
    await world.wait(330)
    await world.is_private()
    assert len(world.messages) == 1 and "teraz znowu działa w pełni" in world.messages[0], world.messages


async def test_s47_one_part_that_stays_away_does_not_keep_the_rest_on(world):
    await _update_after_a_failed_end(world, world.before, NEVER_ENDED, gone={OTHER})
    await world.wait(300)
    assert not world.running() and not world.messages
    await world.is_not_confirmed()
    world.write(OTHER, True)
    await world.wait(330)
    await world.is_private()
    assert len(world.messages) == 1, world.messages


@pytest.mark.parametrize("how", ["deadline", "schedule"])
@pytest.mark.parametrize("on", ["all", "part", "none"])
@pytest.mark.parametrize("slow_start", [False, True])
async def test_s47_its_time_is_over(world, how, on, slow_start):
    on = {"all": world.before, "part": {CAMERA, SWITCH}, "none": set()}[on]
    await _update_after_a_failed_end(world, on, {**NEVER_ENDED, **(
        {"ends_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()} if how == "deadline"
        else {"source": "schedule", "schedule_id": "gone", "active_schedule_ids": ["gone"]})},
        gone=world.home.targets() if slow_start else ())
    if slow_start:
        await world.wait(300)
        assert not world.sent and not world.messages, "nothing can be read yet"
        for target in world.home.targets():
            world.write(target, target in on)
    await world.wait(300)
    assert not any(not to for _target, to in world.sent), world.sent
    await world.is_as_before()
    assert not world.messages, world.messages


async def test_s47_its_time_is_not_over_yet(world):
    await _update_after_a_failed_end(world, {CAMERA, SWITCH}, {
        **NEVER_ENDED, "ends_at": (datetime.now(timezone.utc) + timedelta(seconds=400)).isoformat()})
    await world.wait(300)
    await world.is_private()
    await world.wait(200)
    await world.is_as_before()
    assert not world.notes, world.notes


@pytest.mark.parametrize("answer", ["in order", "off is lost", "while another part waits"])
@pytest.mark.parametrize("target", [OFF_BEFORE, CAMERA], ids=["switch", "camera"])
@pytest.mark.parametrize("then", ["late", "never"])
async def test_s48_what_did_come_on_is_waited_for_at_the_end(world, target, answer, then):
    """S39 holds only for a part that Frigate may never have turned on."""
    world.write(target, False)
    world.lag[target] = 15
    if answer == "while another part waits":
        world.dead.add(OTHER)
    await world.user_turns_on(target)
    await world.wait(1)
    await world.pause("member")
    if answer == "off is lost":
        world.queue = [item for item in world.queue if item[2]]
    world.dead.clear()
    await world.wait(100)
    world.lag.clear()
    await world.wait(330)
    await world.is_private()
    if then == "late":
        world.lag[target] = 10
        await world.end("member")
        assert target in world.running(), "called off while a part was still off"
        await world.wait(90)
        assert await world.status() == "off" and world.running() == world.before | {target}
        return
    world.dead.add(target)
    await world.end("member")
    assert await world.status() != "off"
    await world.end_failed()


@pytest.mark.parametrize("asks", ["admin", "member"])
async def test_s47_someone_asks_for_privacy_right_after_the_update(world, asks):
    await _update_after_a_failed_end(world, {CAMERA, SWITCH}, NEVER_ENDED)
    await world.pause(asks)
    await world.wait(150)
    await world.is_private()
    assert not world.messages, "they turned it on themselves"
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()


async def _asks(world, how):
    if how == "more time":
        await world.hass.services.async_call(
            DOMAIN, "extend_privacy", {"camera": "garden", "duration_minutes": 15}, blocking=True,
            context=Context(user_id=world.home.admin.id))
    else:
        await world.pause(how)


@pytest.mark.parametrize("how", ["deadline", "schedule"])
@pytest.mark.parametrize("asks", ["admin", "member", "more time"])
async def test_s53_privacy_asked_for_while_an_end_is_cut_short(world, how, asks):
    """Both are cut short by the same stop: the last word was "private"."""
    if asks == "more time" and how == "schedule":
        return  # README: the window of a schedule cannot be moved
    await world.pause("admin", duration_minutes=30)
    await world.wait(30)
    gate = world._reach(SWITCH)
    await world.ends_by_itself(how)
    for _ in range(400):
        await real_sleep(0)
    assert (await world.record())["phase"] == "resuming"
    request = world.hass.async_create_background_task(_asks(world, asks), "a card")
    await world._held(request)
    await world.stop_home_assistant()
    gate.set()
    await asyncio.gather(request, return_exceptions=True)
    await world.restart_home_assistant()
    await world.wait(240)
    await world.is_private()
    await world.end("admin")
    await world.wait(90)
    await world.is_as_before()


@mqtt_kinds
@pytest.mark.parametrize("asks", ["member", "more time"])
async def test_s53_an_answer_to_an_end_is_cut_short(world, target, asks):
    """The end has given way already; the stop comes while everything goes off again."""
    await world.pause("admin", duration_minutes=30)
    await world.wait(30)
    world.dead.add(SWITCH)
    await world.ends_by_itself("deadline")
    await world.during(3)
    world.dead.clear()
    gate = world._reach(target)
    request = world.hass.async_create_background_task(_asks(world, asks), "a card")
    for _ in range(3000):
        await real_sleep(0)
    held = not request.done()
    await world.stop_home_assistant()
    gate.set()
    await asyncio.gather(request, return_exceptions=True)
    await world.restart_home_assistant()
    await world.wait(240)
    assert held or target == CHANNEL  # it may have been off all the time
    await world.is_private()


@pytest.mark.parametrize("target", [OTHER, CHANNEL], ids=["switch", "channel"])
async def test_s53_a_stop_while_the_rest_comes_back_after_a_manual_change(world, target):
    await world.pause("member")
    await world.wait(60)
    world.lag[target] = 12
    gate = world._reach(target)
    await world.hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True,
                                         context=Context(user_id=world.home.admin.id))
    for _ in range(40):
        world.freezer.tick(1)
        async_fire_time_changed(world.hass, datetime.now(timezone.utc))
        for _ in range(100):
            await real_sleep(0)
    assert (await world.record()).get("overridden") is True
    await world.stop_home_assistant()
    gate.set()
    await world.restart_home_assistant()
    await world.wait(240)
    await world.is_as_before()


@who
@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("ends", ["person", "manual change"])
async def test_s54_frigates_configuration_comes_after_the_start(world, who, when, ends):
    await world.pause(who)
    await world.wait(30)
    await world.is_private()
    world.load_config(False)
    await world.restart_home_assistant()
    await world.wait(70)
    if when == "before":
        world.load_config()
        await world.wait(60)
        await world.is_private()
    if ends == "person":
        await world.end(who)
    else:
        await world.wait(130)
        await world.user_turns_on(SWITCH)
    await world.wait(20)
    world.load_config()
    await world.wait(100)
    await world.is_as_before()
    assert not any("did not turn on again" in message for message in world.messages), world.messages


async def test_s54_someone_turns_a_channel_on_after_a_late_configuration(world):
    await world.pause("member")
    world.load_config(False)
    await world.restart_home_assistant()
    await world.wait(60)
    world.load_config()
    await world.wait(200)
    await world.is_private()
    world.write(CHANNEL, True)
    await world.wait(120)
    assert (await world.record()).get("overridden") is True
    await world.is_as_before()


@pytest.mark.parametrize("away", ["no answer", "no mqtt"])
async def test_s54_a_channel_that_does_not_come_back_is_named(world, away):
    await world.pause("member")
    world.load_config(False)
    if away == "no mqtt":
        world.mqtt_up = False
        world.retained.clear()
    else:
        world.dead.add(CHANNEL)
    await world.restart_home_assistant()
    await world.wait(60)
    await world.end("member")
    await world.wait(800)
    assert len(world.messages) == 1 and "did not turn on again" in world.messages[0], world.messages
    assert ("cannot be read" in world.messages[0]) == (away == "no mqtt")
    await world.is_as_before(without=[CHANNEL])


@who
@pytest.mark.parametrize("broker", [0.5, 3, 20])
async def test_s55_two_cameras_right_after_a_late_configuration(world, who, broker):
    world.load_config(False)
    await world.restart_home_assistant()
    await world.wait(200)
    world.broker = broker
    world.load_config()
    user = world.home.member if who == "member" else world.home.admin
    both = {"cameras": ["garden", "hall"]} if who == "admin" else None
    if both:
        await world.home.action("pause_camera", user, **both)
    else:
        await asyncio.gather(*(
            world.home.action("pause_camera", user, camera=camera) for camera in ("garden", "hall")),
            return_exceptions=True)
    if broker < 5:
        assert world.channel == "OFF" and world.retained[f"{HALL_TOPIC}/state"] == "OFF"
        assert await world.status() == "on"
    await world.wait(120)
    assert world.retained[f"{HALL_TOPIC}/state"] == "OFF"
    assert household_status(world.hass, "hall", await world.home.storage.async_get_paused("hall")) == "on"
    await world.is_private()
    for camera in ("garden", "hall"):
        await world.home.action("resume_camera", world.home.admin, camera=camera)
    await world.wait(120)
    assert world.retained[f"{HALL_TOPIC}/state"] == "ON"
    await world.is_as_before()


@pytest.mark.parametrize("how", ["admin", "member", "deadline", "schedule"])
async def test_s56_everyone_learns_that_the_end_has_begun(world, how):
    await world.pause("member")
    await world.wait(30)
    seen = []

    def changed(event):
        record = (world.home.storage._data["paused"]).get("garden") or {}
        if event.data.get("camera_id") == "garden":
            seen.append(record.get("phase"))

    world.hass.bus.async_listen(f"{DOMAIN}_state_changed", ha_core.callback(changed))
    world.dead.add(SWITCH)
    end = None
    if how in {"admin", "member"}:
        end = asyncio.ensure_future(world.end(how))
    else:
        await world.ends_by_itself(how)
    await world.during(5)
    assert seen == ["resuming"]
    shown = [state for state in world.hass.states.async_all("sensor") if "garden" in state.entity_id]
    assert "resuming" in {state.state for state in shown}, shown  # what a household card watches
    world.dead.clear()
    if end:
        await asyncio.gather(end, return_exceptions=True)


@pytest.mark.parametrize("slow_start", [False, True])
async def test_s57_the_update_finds_everything_still_off(world, slow_start):
    await _update_after_a_failed_end(world, set(), gone=world.home.targets() if slow_start else ())
    if slow_start:
        await world.wait(200)
        assert not world.messages, "nothing can be read yet"
        for target in world.home.targets():
            world.write(target, False)
    await world.wait(300)
    assert not any(to for _target, to in world.sent), world.sent
    await world.is_private()
    await world.end_failed()
    assert len(world.messages) == 1, world.messages
    await world.restart_home_assistant()
    await world.wait(300)
    assert len(world.messages) == 1, world.messages
    await world.end("member")
    await world.wait(90)
    await world.is_as_before()
    await world.end_failed(False)
