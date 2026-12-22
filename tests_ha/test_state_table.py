"""One table of privacy states: what must be true after each order of events (S1 to S25).

A simulated Frigate obeys in order, after ``lag`` seconds, on a virtual clock.
The real waiting times of the integration pass on that clock too, so a late
answer is late here exactly when it would be late at home.

What holds in every row: "on" is said only while nothing runs, what was off
before the first pause stays off, and the end brings back everything else.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ha_frigate_privacy import channels, control, resilience, restream
from custom_components.ha_frigate_privacy.const import DATA_CHANNELS, DOMAIN
from custom_components.ha_frigate_privacy.household import household_status
from tests_ha.test_household_full_privacy import home  # noqa: F401 - fixture

SWITCH, CAMERA, CHANNEL, STREAM = "switch.garden_recordings", "camera.garden", "channel:birdseye", "restream"
OTHER, OFF_BEFORE = "switch.garden_detect", "switch.garden_snapshots"
KINDS = {"switch": SWITCH, "camera": CAMERA, "channel": CHANNEL, "stream": STREAM}
WHOLE = "all of Frigate"  # every command is late, not only those for one target
TOPIC = "frigate/garden/birdseye"
SOURCE = "rtsp://10.0.0.5:554/garden"
real_sleep = asyncio.sleep


class World:
    """Frigate, go2rtc and Home Assistant around one camera."""

    def __init__(self, home, freezer, monkeypatch):  # noqa: F811
        self.home, self.hass, self.freezer = home, home.hass, freezer
        self.lag, self.dead, self.loses_on = {}, set(), set()
        self.queue, self.sent, self.messages, self.claims = [], [], [], []
        self.commands, self.missing = {}, set()
        self.channel, self.streams, self.config = "ON", {"garden"}, True
        self.mqtt_up = self.go2rtc_up = True
        self.gate = None
        self.start = datetime.now(timezone.utc)
        self.handlers = {}
        for domain in ("switch", "camera"):
            for service in ("turn_on", "turn_off"):
                self.hass.services.async_register(domain, service, self._service(service == "turn_on"))
        self.hass.bus.async_listen("call_service", lambda event: self.messages.append(
            event.data["service_data"]["message"]) if event.data["domain"] == "persistent_notification"
            and event.data["service"] == "create" else None)
        self._connect(monkeypatch)
        monkeypatch.setattr(asyncio, "sleep", self._sleep)
        monkeypatch.setattr(channels, "READBACK_TIMEOUT", 0)
        monkeypatch.setattr(channels, "RETAINED_WAIT", 0)
        self.write(OFF_BEFORE, False)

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
            status = await self.status()
            self.claims = [*self.claims, self.now] if status == "on" and self.running() else []
            # A channel is read once a minute, the stream every 30 seconds.
            limit = 0 if {SWITCH, CAMERA} & self.running() else 60
            cut = ((await self.record()).get("restream") or {}).get("status")
            if self.running() == {STREAM} and cut != "detached":
                continue  # the card says that the live view may still work
            assert len(self.claims) * step <= limit, f"called on while {self.running()} runs"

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
            ids = call.data["entity_id"]
            for entity_id in ids if isinstance(ids, list) else [ids]:
                if self.gate and self.gate[0] == entity_id:
                    await self.gate[1].wait()
                self._send(entity_id, on, call.context)
                await real_sleep(0)
        return handle

    def _publish_state(self, topic, payload):
        for handler_topic, handler in list(self.handlers.items()):
            if (handler_topic == "frigate/+/+/state") == topic.endswith("/state") and (
                    topic.endswith("/state") or handler_topic == topic):
                handler(type("Message", (), {"topic": topic, "payload": payload})())

    def _connect(self, monkeypatch):
        async def subscribe(topic, handler):
            self.handlers[topic] = handler
            return lambda: self.handlers.pop(topic, None)

        async def publish(topic, payload):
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

    def load_config(self, loaded=True):
        entry = next(item for item in self.hass.config_entries.async_entries("frigate"))
        self.hass.data["frigate"] = {entry.entry_id: {"config": {
            "version": "0.18.0", "mqtt": {"topic_prefix": "frigate"},
            "go2rtc": {"streams": {"garden": [SOURCE]}},
            "cameras": {"garden": {"birdseye": {}, "live": {"streams": {"garden": "garden"}}}, "hall": {}},
        }}} if loaded else {}

    async def connect_mqtt(self):
        bridge = self.hass.data[DOMAIN][DATA_CHANNELS]
        await bridge.async_ensure("frigate")
        self._publish_state("frigate/available", "online")
        self._publish_state(f"{TOPIC}/state", self.channel)
        await self.settle()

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

    async def user_turns_on(self, target):
        """A person turns something on in Home Assistant."""
        domain = target.split(".")[0]
        await self.hass.services.async_call(domain, "turn_on", {"entity_id": target}, blocking=True,
                                            context=Context(user_id=self.home.admin.id))
        await self.settle()

    async def restart_home_assistant(self, frigate_says_on=False, gone=()):
        targets = self.home.targets()
        before = {target: target in self.running() for target in targets}
        for target in targets:
            self.hass.states.async_set(target, "unavailable")
        assert await self.hass.config_entries.async_reload(self.home.entry.entry_id)
        await self.settle()
        await self.connect_mqtt()
        for target in targets:
            if target not in gone:
                self.write(target, True if frigate_says_on else before[target])
        await self.settle()

    async def cut_short(self, target, action, who):
        """Home Assistant stops in the middle of ``action``, at ``target``."""
        self.gate = (target, asyncio.Event())
        task = self.hass.async_create_task(getattr(self, action)(who))
        for _ in range(400):
            await real_sleep(0)
        assert not task.done(), "nothing was cut short"
        task.cancel()
        gate, self.gate = self.gate, None
        gate[1].set()  # Frigate itself goes on
        await asyncio.gather(task, return_exceptions=True)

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
        record = await self.record()
        shown = {key: record.get(key) for key in (
            "phase", "reason", "overridden", "target_outcomes", "channel_outcomes", "restream", "failed", "unavailable")}
        assert await self.status() == "on" and record["phase"] == "paused" and not self.running(), (
            self.running(), shown)

    async def is_not_confirmed(self):
        assert await self.status() == "incomplete", (await self.record()).get("phase")

    async def is_as_before(self, without=()):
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
    await built.connect_mqtt()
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
    if await world.status() != "off":
        assert await world.status() in {"on", "incomplete"}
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
    assert (await world.record())["phase"] == "error" and not world.running()
    assert any("could not be turned off" in message for message in world.messages)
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
