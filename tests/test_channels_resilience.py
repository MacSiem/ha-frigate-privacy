"""Extra Frigate channels, capability detection, restart and profile resilience.

Uses the control/storage doubles from test_restart_recovery.py and a fake MQTT
broker that answers ``/set`` with a fresh ``/state`` message, like Frigate.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import types
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:  # system Python without PyYAML
    yaml = None

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "ha_frigate_privacy"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


rr = _load("fpr_channels_fixture", ROOT / "tests" / "test_restart_recovery.py")
control = rr.control
channels = sys.modules["fpr_recovery.channels"]
status = sys.modules["fpr_recovery.status"]
const = sys.modules["fpr_recovery.const"]
resilience = _load("fpr_recovery.resilience", PKG / "resilience.py")
logbook = _load("fpr_recovery.logbook", PKG / "logbook.py")

PREFIX = "frigate"
EXTRA = list(const.EXTRA_CHANNELS)


class _Entry:
    def __init__(self, entity_id: str) -> None:
        domain, slug = entity_id.split(".", 1)
        self.platform = "frigate"
        self.config_entry_id = "fe1"
        self.device_id = None
        self.unique_id = f"fe1:{domain}:{slug}"


class _Registry:
    def __init__(self, entity_ids) -> None:
        self.entries = {entity_id: _Entry(entity_id) for entity_id in entity_ids}

    def async_get(self, entity_id):
        return self.entries.get(entity_id)


class FakeMqtt:
    """Retained state per topic; ``/set`` answers with a fresh ``/state``."""

    def __init__(self, timeline: list, *, version: str = "0.18.3") -> None:
        self.timeline = timeline
        self.connected = True
        self.handlers: list[tuple[str, object]] = []
        self.retained: dict[str, str] = {f"{PREFIX}/available": "online", f"{PREFIX}/profile/state": "home"}
        for name in ("object_descriptions", "review_descriptions", "birdseye", "audio_transcription"):
            self.retained[f"{PREFIX}/front/{name}/state"] = "ON"
        # Frigate publishes per-camera notification state only on change.
        self.silent: set[str] = set()
        self.ignore_set: set[str] = set()

    @staticmethod
    def _match(pattern: str, topic: str) -> bool:
        parts, items = pattern.split("/"), topic.split("/")
        return len(parts) == len(items) and all(p in {"+", t} for p, t in zip(parts, items))

    async def subscribe(self, pattern, handler):
        self.handlers.append((pattern, handler))
        for topic, payload in list(self.retained.items()):
            if self._match(pattern, topic):
                handler(types.SimpleNamespace(topic=topic, payload=payload))
        return lambda: None

    def emit(self, topic: str, payload: str, *, retain: bool = True) -> None:
        if retain:
            self.retained[topic] = payload
        for pattern, handler in list(self.handlers):
            if self._match(pattern, topic):
                handler(types.SimpleNamespace(topic=topic, payload=payload))

    async def publish(self, topic, payload):
        self.timeline.append(("mqtt", topic, payload))
        base = topic.removesuffix("/set")
        if base in self.ignore_set:
            return
        asyncio.get_running_loop().call_soon(self.emit, f"{base}/state", payload)


def _frigate_config(version: str = "0.18.3", **camera_overrides):
    camera = {
        "objects": {"genai": {"enabled": True, "enabled_in_config": True}},
        "review": {"genai": {"enabled": True, "enabled_in_config": True}},
        "birdseye": {"enabled": True},
        "notifications": {"enabled": True, "enabled_in_config": True},
        "audio_transcription": {"enabled": True, "enabled_in_config": True},
    }
    camera.update(camera_overrides)
    return {"version": version, "mqtt": {"topic_prefix": PREFIX}, "birdseye": {"enabled": True}, "cameras": {"front": camera}}


def _setup(*, connected=True, version="0.18.3", config=True, **camera_overrides):
    hass = rr._Hass()
    hass.states.values["camera.front"].attributes["camera_name"] = "front"
    hass.entity_registry = _Registry(hass.states.values)
    timeline = hass.services.calls
    broker = FakeMqtt(timeline)
    broker.connected = connected
    bridge = channels.ChannelBridge(
        hass, subscribe=broker.subscribe, publish=broker.publish, is_connected=lambda: broker.connected
    )
    hass.data = {
        const.DOMAIN: {const.DATA_CHANNELS: bridge},
        "frigate": {"fe1": {"config": _frigate_config(version, **camera_overrides) if config else None, "model": f"5.15.7/{version}"}},
    }
    storage = rr._Storage()
    return hass, storage, broker, bridge


def _mqtt_calls(hass):
    return [call for call in hass.services.calls if call[0] == "mqtt"]


def _events(hass, kind):
    return [data for event_type, data in hass.bus.events if event_type == const.PUBLIC_EVENTS[kind]]


def test_capability_mqtt_unavailable_is_unsupported_and_never_stopped():
    async def scenario():
        hass, storage, broker, bridge = _setup(connected=False)
        caps = control.public_camera_channels(hass, "front")
        result = await control.async_pause_camera(hass, storage, "front", duration_minutes=30)
        return hass, storage, caps, result

    hass, storage, caps, result = asyncio.run(scenario())
    assert {name: cap["status"] for name, cap in caps.items()} == {name: "unsupported" for name in EXTRA}
    assert all(cap["reason"] == "mqtt_unavailable" for cap in caps.values())
    record = storage.paused["front"]
    assert record["channel_outcomes"] == {name: "unsupported" for name in EXTRA}
    assert not _mqtt_calls(hass)
    # Unsupported channels are not claimed as stopped by any surface.
    assert result["phase"] == "paused"
    assert all(value != "paused" for value in record["channel_outcomes"].values())


def test_explicit_unsupported_feature_is_partial_not_success():
    async def scenario():
        hass, storage, *_ = _setup(connected=False)
        return storage, await control.async_pause_camera(hass, storage, "front", features=["birdseye", "detect"])

    storage, result = asyncio.run(scenario())
    assert result["paused"] is False and result["phase"] == "partial"
    record = storage.paused["front"]
    assert record["channel_outcomes"] == {"birdseye": "unsupported"}
    assert record["target_outcomes"]["switch.front_detect"] == "paused"
    assert status.privacy_state(record) == "partial"
    assert status.privacy_enforced(record) is False


def test_capability_by_version_and_config():
    async def scenario():
        old_hass, *_ = _setup(version="0.16.0")
        old = control.public_camera_channels(old_hass, "front")
        no_config_hass, *_ = _setup(config=False)
        missing_hass, *_ = _setup(birdseye=None)
        return old, control.public_camera_channels(no_config_hass, "front"), control.public_camera_channels(missing_hass, "front")

    old, no_config, missing = asyncio.run(scenario())
    assert old["object_descriptions"] == {"status": "unsupported", "reason": "frigate_version", "via": None, "state": None}
    assert old["audio_transcription"]["reason"] == "frigate_version"
    assert old["birdseye"]["status"] == "supported" and old["birdseye"]["via"] == "mqtt"
    assert all(cap["status"] == "unknown" for cap in no_config.values())
    assert missing["birdseye"] == {"status": "unsupported", "reason": "not_available", "via": None, "state": None}


def test_pause_and_resume_order_readback_and_restore_only_unchanged():
    async def scenario():
        hass, storage, broker, bridge = _setup()
        await bridge.async_ensure(PREFIX)
        # Notification state is known only after a change was published.
        broker.emit(f"{PREFIX}/front/notifications/state", "ON")
        paused = await control.async_pause_camera(hass, storage, "front", duration_minutes=30)
        pause_calls = list(hass.services.calls)
        record = dict(storage.paused["front"])
        # Someone turns Birdseye back on in Frigate during the pause.
        broker.emit(f"{PREFIX}/front/birdseye/state", "ON")
        hass.services.calls.clear()
        resumed = await control.async_resume_camera(hass, storage, "front")
        return hass, storage, paused, pause_calls, record, resumed, broker

    hass, storage, paused, pause_calls, record, resumed, broker = asyncio.run(scenario())
    assert paused["phase"] == "paused" and paused["paused"] is True
    assert record["channel_outcomes"] == {name: "paused" for name in EXTRA}
    assert status.privacy_enforced(record) is True
    # Order: Frigate switches and channels first, the camera entity last.
    camera_off = pause_calls.index(("camera", "turn_off", "camera.front"))
    publishes = [i for i, call in enumerate(pause_calls) if call[0] == "mqtt"]
    assert publishes and max(publishes) < camera_off
    assert all(call[2] == "OFF" for call in pause_calls if call[0] == "mqtt")
    # Resume: camera on first, then channels; Birdseye was changed by someone else.
    calls = hass.services.calls
    camera_on = calls.index(("camera", "turn_on", "camera.front"))
    restores = [i for i, call in enumerate(calls) if call[0] == "mqtt"]
    assert restores and min(restores) > camera_on
    assert f"{PREFIX}/front/birdseye/set" not in [call[1] for call in calls]
    outcomes = resumed["channel_outcomes"]
    assert outcomes["birdseye"] == "overridden"
    assert {outcomes[name] for name in EXTRA if name != "birdseye"} == {"restored"}
    assert broker.retained[f"{PREFIX}/front/notifications/state"] == "ON"
    _assert_event(hass, "paused", source="manual")
    _assert_event(hass, "resumed", source="manual")


def _assert_event(hass, kind, **expected):
    events = _events(hass, kind)
    assert events, f"no {kind} event"
    data = events[-1]
    assert set(data) >= {"camera_id", "scope", "phase", "source", "ends_at", "operation_id"}
    for key, value in expected.items():
        assert data[key] == value
    return data


def test_readback_timeout_is_partial_and_preexisting_off_is_not_restored():
    async def scenario():
        hass, storage, broker, bridge = _setup()
        broker.retained[f"{PREFIX}/front/audio_transcription/state"] = "OFF"
        broker.ignore_set.add(f"{PREFIX}/front/birdseye")
        original = channels.READBACK_TIMEOUT
        channels.READBACK_TIMEOUT = 0.05
        try:
            result = await control.async_pause_camera(hass, storage, "front")
        finally:
            channels.READBACK_TIMEOUT = original
        record = dict(storage.paused["front"])
        hass.services.calls.clear()
        resumed = await control.async_resume_camera(hass, storage, "front")
        return hass, result, record, resumed

    hass, result, record, resumed = asyncio.run(scenario())
    assert record["channel_outcomes"]["birdseye"] == "readback_failed"
    assert record["channel_outcomes"]["audio_transcription"] == "preexisting_off"
    # Not announced by Frigate; its configuration says that they are on.
    assert record["channel_outcomes"]["notifications"] == "paused"
    assert result["phase"] == "partial" and result["paused"] is False
    assert status.privacy_enforced(record) is False
    published = [call[1] for call in hass.services.calls if call[0] == "mqtt"]
    # Told to go off but never seen off: the command may still arrive, so "on"
    # is sent after it. Pre-existing values are not touched.
    assert [call for call in hass.services.calls if call[1] == f"{PREFIX}/front/birdseye/set"] == [
        ("mqtt", f"{PREFIX}/front/birdseye/set", "ON")]
    assert f"{PREFIX}/front/audio_transcription/set" not in published
    assert ("mqtt", f"{PREFIX}/front/notifications/set", "ON") in hass.services.calls
    assert resumed["channel_outcomes"]["birdseye"] == "restored"


def test_frigate_restart_reports_partial_then_reapplies_non_persistent_channels():
    async def scenario():
        hass, storage, broker, bridge = _setup()
        guard = resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(PREFIX)
        broker.emit(f"{PREFIX}/front/notifications/state", "ON")
        await control.async_pause_camera(hass, storage, "front")
        hass.services.calls.clear()
        broker.emit(f"{PREFIX}/available", "offline")
        await asyncio.gather(*guard._tasks)
        during = dict(storage.paused["front"])
        # Frigate restarts with its config defaults; retained notification state is stale.
        hass.states.values["switch.front_detect"].state = "on"
        broker.emit(f"{PREFIX}/front/birdseye/state", "OFF")
        broker.emit(f"{PREFIX}/available", "online")
        await asyncio.gather(*guard._tasks)
        await guard.async_stop()
        return hass, storage, during, bridge

    hass, storage, during, bridge = asyncio.run(scenario())
    assert during["phase"] == "partial" and during["interruption"] == "frigate_unavailable"
    assert status.privacy_enforced(during) is False
    _assert_event(hass, "partial", reason="frigate_unavailable")
    record = storage.paused["front"]
    assert record["phase"] == "paused" and not record.get("interruption")
    assert record["last_interruption"]["confirmed"] is True
    assert record["reapply_outcomes"]["switch.front_detect"] == "reapplied"
    published = [call[1] for call in hass.services.calls if call[0] == "mqtt"]
    assert f"{PREFIX}/front/notifications/set" in published
    assert f"{PREFIX}/front/audio_transcription/set" in published
    # Persistent and still-off channels are verified, not re-sent.
    assert f"{PREFIX}/front/birdseye/set" not in published
    assert bridge.recently_disturbed(PREFIX)
    _assert_event(hass, "paused")


def test_profile_change_is_partial_with_reason_until_readback():
    async def scenario():
        hass, storage, broker, bridge = _setup()
        guard = resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(PREFIX)
        await control.async_pause_camera(hass, storage, "front")
        broker.ignore_set.add(f"{PREFIX}/front/birdseye")
        original = channels.READBACK_TIMEOUT
        channels.READBACK_TIMEOUT = 0.05
        try:
            broker.emit(f"{PREFIX}/front/birdseye/state", "ON")
            broker.emit(f"{PREFIX}/profile/state", "away")
            await asyncio.gather(*guard._tasks)
        finally:
            channels.READBACK_TIMEOUT = original
        failed = dict(storage.paused["front"])
        broker.ignore_set.clear()
        broker.emit(f"{PREFIX}/profile/state", "home")
        await asyncio.gather(*guard._tasks)
        await guard.async_stop()
        return hass, failed, storage.paused["front"]

    hass, failed, record = asyncio.run(scenario())
    assert failed["phase"] == "partial" and failed["reason"] == "profile_changed"
    assert failed["channel_outcomes"]["birdseye"] == "readback_failed"
    assert any(event.get("reason") == "profile_changed" for event in _events(hass, "partial"))
    assert status.privacy_enforced(failed) is False
    # A later complete readback returns the pause to its pre-interruption phase.
    assert record["phase"] == "paused" and record["channel_outcomes"]["birdseye"] == "paused"
    assert not record.get("interrupted_from") and record.get("reason") is None


def test_scheduler_does_not_end_pause_during_frigate_interruption():
    sched_tests = _load("fpr_sched_fixture", ROOT / "tests" / "test_scheduler_recovery.py")
    module = sched_tests.scheduler_module

    async def scenario():
        storage = sched_tests._Storage({"front": {
            "camera_id": "front", "phase": "partial", "active": True, "source": "manual",
            "switches": ["switch.front_detect"], "interruption": "frigate_unavailable",
            "frigate_prefix": PREFIX,
        }})
        hass = sched_tests._OverrideHass({"switch.front_detect": sched_tests._State("on")})
        hass.data = {}
        decisions = []
        previous = module.decide_manual_override
        module.decide_manual_override = lambda **kwargs: decisions.append(kwargs) or {
            "override": True, "in_grace": False, "on_switches": ["switch.front_detect"], "on_targets": ["switch.front_detect"]}
        try:
            await module.FrigatePrivacyScheduler(hass, storage)._async_handle_manual_overrides()
            interrupted = dict(storage.paused["front"])
            storage.paused["front"].pop("interruption")
            # A run that already read the pause back off (6.11.0 QA, O1).
            scheduler = module.FrigatePrivacyScheduler(hass, storage)
            scheduler._confirmed["front"] = storage.paused["front"].get("started_at")
            scheduler._user_on.add("switch.front_detect")  # a user's change (6.11.0 QA, D8)
            await scheduler._async_handle_manual_overrides()
        finally:
            module.decide_manual_override = previous
        return hass, interrupted, storage.paused["front"], decisions

    hass, interrupted, after, decisions = asyncio.run(scenario())
    assert not interrupted.get("overridden") and interrupted["phase"] == "partial"
    # The interrupted pause is evaluated only to be re-applied, never overridden.
    assert len(decisions) == 2
    assert after["overridden"] is True
    overridden = [data for event_type, data in hass.bus.events if event_type == const.EVENT_OVERRIDDEN]
    assert overridden and overridden[0]["camera_id"] == "front" and overridden[0]["phase"] == "overridden"


def test_status_projection_and_event_sources():
    assert status.privacy_state(None) == "active"
    assert status.privacy_state({"active": False, "phase": "active", "overridden": True}) == "overridden"
    assert status.privacy_state({"active": True, "phase": "bogus"}) == "error"
    base = {"active": True, "phase": "paused", "target_outcomes": {"switch.a_detect": "paused"}}
    assert status.privacy_enforced(base) is True
    assert status.privacy_enforced({**base, "target_outcomes": {"switch.a_detect": "readback_failed"}}) is False
    assert status.privacy_enforced({**base, "channel_outcomes": {"birdseye": "readback_failed"}}) is False
    assert status.privacy_enforced({**base, "interruption": "profile_changed"}) is False
    assert status.context_source(types.SimpleNamespace(user_id=None)) == "automation"
    assert status.context_source(types.SimpleNamespace(user_id="u")) == "manual"
    assert status.record_source({"source": "schedule"}) == "schedule"
    assert status.record_scope({"features": ["birdseye"], "stream_type": "custom"}) == "custom"
    hass = types.SimpleNamespace(data={const.DOMAIN: {const.DATA_DEFAULT_SCOPES: {"front": "detect", "back": "bogus"}}})
    assert status.default_scope(hass, "front") == "detect" and status.default_scope(hass, "back") == "all"


def test_automation_pause_fires_event_with_automation_source():
    async def scenario():
        hass, storage, *_ = _setup(connected=False)
        context = types.SimpleNamespace(user_id=None, id="run")
        await control.async_pause_camera(hass, storage, "front", context=context, operation_id="op-1")
        return hass

    data = _assert_event(asyncio.run(scenario()), "paused", source="automation", scope="all", camera_id="front")
    assert data["operation_id"].startswith("op-1") or data["operation_id"]


def test_logbook_descriptions_are_private():
    entry = logbook.describe_event(const.EVENT_PARTIAL, {"camera_id": "front", "scope": "all", "reason": "profile_changed", "operation_id": "secret"})
    assert entry["name"] == "Frigate Privacy front"
    assert "profile_changed" in entry["message"] and "secret" not in entry["message"]
    assert set(const.PUBLIC_EVENTS.values()) == {
        "ha_frigate_privacy_paused", "ha_frigate_privacy_resumed", "ha_frigate_privacy_partial",
        "ha_frigate_privacy_failed", "ha_frigate_privacy_overridden"}


def _load_yaml(text: str):
    """PyYAML when present, else a parser for the block subset services.yaml uses."""
    if yaml is not None:
        return yaml.safe_load(text)
    root: dict = {}
    stack: list[tuple[int, object]] = [(-1, root)]
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    for index, line in enumerate(lines):
        indent = len(line) - len(line.lstrip())
        item = line.strip()
        while stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        if item.startswith("- "):
            parent.append(item[2:].strip())
            continue
        key, _, value = item.partition(":")
        value = value.strip()
        if value:
            parent[key] = value
            continue
        following = lines[index + 1] if index + 1 < len(lines) else ""
        deeper = len(following) - len(following.lstrip()) > indent
        child = [] if deeper and following.strip().startswith("- ") else {}
        parent[key] = child if deeper else None
        stack.append((indent, child))
    return root


def test_translations_cover_services_entities_and_selectors():
    services = {name: spec or {} for name, spec in _load_yaml((PKG / "services.yaml").read_text()).items()}
    for name, spec in services.items():
        assert "name" not in spec and "description" not in spec, name
        for field in spec.get("fields", {}).values():
            assert "name" not in field and "description" not in field
    assert set(services) == {"pause_camera", "resume_camera", "extend_privacy", "get_status",
                             "stop_frigate", "start_frigate"}
    assert "features" in services["pause_camera"]["fields"]
    feature_options = services["pause_camera"]["fields"]["features"]["selector"]["select"]["options"]
    assert feature_options == list(const.FEATURES)
    stream_options = services["pause_camera"]["fields"]["stream_type"]["selector"]["select"]["options"]
    assert stream_options == list(const.STREAM_TYPES)
    for lang in ("en", "pl"):
        data = json.loads((PKG / "translations" / f"{lang}.json").read_text())
        for name, spec in services.items():
            translated = data["services"][name]
            assert translated["name"] and translated["description"]
            assert set(translated.get("fields", {})) == set(spec.get("fields", {})), (lang, name)
            assert all(item["name"] and item["description"] for item in translated.get("fields", {}).values())
        assert set(data["selector"]["stream_type"]["options"]) == set(const.STREAM_TYPES)
        assert set(data["selector"]["features"]["options"]) == set(const.FEATURES)
        entity = data["entity"]
        assert set(entity["binary_sensor"]) == {"privacy_active", "privacy_enforced", "privacy_problem",
                                                "frigate_hard_stop", "frigate_hard_stop_problem"}
        assert set(entity["switch"]) == {"privacy", "all_cameras_privacy"}
        assert {"cameras_paused", "next_privacy_end"} <= set(entity["sensor"])
        assert set(entity["sensor"]["privacy_state"]["state"]) == set(const.PRIVACY_STATES)
        assert set(entity["select"]["privacy_scope"]["state"]) == set(const.STREAM_TYPES)
        assert set(data["device_automation"]["trigger_type"]) == set(const.PUBLIC_EVENTS)
        assert "go2rtc" in data["config"]["step"]["user"]["description"]


def test_binary_sensor_has_no_name_override_and_keeps_unique_id():
    source = (PKG / "binary_sensor.py").read_text()
    assert "_attr_name" not in source
    entity_source = (PKG / "entity.py").read_text()
    assert "self._attr_unique_id = f'{DOMAIN}_{camera_id}_{key}'" in entity_source
    assert "'identifiers': {(DOMAIN, camera_id)}" in entity_source
    assert '"privacy_active"' in source
    manifest = json.loads((PKG / "manifest.json").read_text())
    assert "mqtt" in manifest["after_dependencies"] and manifest["version"] == const.VERSION


def test_restart_with_unavailable_camera_converges_on_fresh_enabled_off_retry():
    """After a Frigate restart the HA camera can stay unavailable; Frigate's own state proves it off."""
    async def scenario():
        hass, storage, broker, bridge = _setup()
        guard = resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(PREFIX)
        broker.emit(f"{PREFIX}/front/notifications/state", "ON")
        await control.async_pause_camera(hass, storage, "front")
        assert storage.paused["front"]["camera_toggled"] and storage.paused["front"]["phase"] == "paused"
        delay = resilience.REAPPLY_RETRY_DELAY
        resilience.REAPPLY_RETRY_DELAY = 0.01
        try:
            broker.emit(f"{PREFIX}/available", "offline")
            await asyncio.gather(*guard._tasks)
            # Retained from before the restart: not proof of the restarted Frigate.
            broker.emit(f"{PREFIX}/front/enabled/state", "OFF")
            hass.states.values["camera.front"].state = "unavailable"
            broker.emit(f"{PREFIX}/available", "online")
            await asyncio.gather(*guard._tasks)
            first = json.loads(json.dumps(storage.paused["front"]))
            pending_retry = PREFIX in guard._retries
            # Frigate publishes its restored camera state right after "online".
            broker.emit(f"{PREFIX}/front/enabled/state", "OFF")
            for _ in range(20):
                await asyncio.sleep(0.01)
                await asyncio.gather(*guard._tasks)
                if storage.paused["front"]["phase"] == "paused":
                    break
        finally:
            resilience.REAPPLY_RETRY_DELAY = delay
        retries_left = dict(guard._retries)
        await guard.async_stop()
        return first, pending_retry, storage.paused["front"], retries_left

    first, pending_retry, record, retries_left = asyncio.run(scenario())
    assert first["phase"] == "partial" and first["reapply_outcomes"]["camera.front"] == "unavailable"
    assert status.privacy_enforced(first) is False and pending_retry is True
    assert record["phase"] == "paused" and record["reapply_outcomes"]["camera.front"] == "verified"
    assert not record.get("interrupted_from") and record["last_interruption"]["confirmed"] is True
    assert status.privacy_enforced(record) is True
    assert retries_left == {}


def test_restart_reapply_retries_are_bounded_and_cancelled_on_stop():
    async def scenario():
        hass, storage, broker, bridge = _setup()
        guard = resilience.FrigateRestartGuard(hass, storage, bridge)
        await bridge.async_ensure(PREFIX)
        broker.emit(f"{PREFIX}/front/notifications/state", "ON")
        await control.async_pause_camera(hass, storage, "front")
        calls = []
        original = guard._reapply_record

        async def counted(record, prefix=None):
            calls.append(prefix)
            return await original(record, prefix)

        guard._reapply_record = counted
        delay = resilience.REAPPLY_RETRY_DELAY
        resilience.REAPPLY_RETRY_DELAY = 0.001
        try:
            broker.emit(f"{PREFIX}/available", "offline")
            await asyncio.gather(*guard._tasks)
            hass.states.values["camera.front"].state = "unavailable"
            broker.emit(f"{PREFIX}/available", "online")
            for _ in range(50):
                await asyncio.sleep(0.01)
                await asyncio.gather(*guard._tasks)
        finally:
            resilience.REAPPLY_RETRY_DELAY = delay
        exhausted, attempts = dict(guard._retries), len(calls)
        # A new failed re-apply arms a retry; stopping the integration cancels it.
        resilience.REAPPLY_RETRY_DELAY = 60
        try:
            await guard.async_reapply(PREFIX, "frigate_restarted")
            armed = dict(guard._retries)
            await guard.async_stop()
        finally:
            resilience.REAPPLY_RETRY_DELAY = delay
        return attempts, exhausted, armed, dict(guard._retries), storage.paused["front"]

    attempts, exhausted, armed, after_stop, record = asyncio.run(scenario())
    assert attempts == 1 + resilience.REAPPLY_RETRY_ATTEMPTS
    assert exhausted == {} and PREFIX in armed and after_stop == {}
    assert record["phase"] == "partial" and status.privacy_enforced(record) is False


def test_resume_after_frigate_restart_confirms_camera_by_fresh_enabled_on():
    async def scenario(fresh: bool):
        hass, storage, broker, bridge = _setup()
        await bridge.async_ensure(PREFIX)
        await control.async_pause_camera(hass, storage, "front")
        # Retained before resume: never accepted as proof that the camera is on.
        broker.emit(f"{PREFIX}/front/enabled/state", "ON")
        original = hass.services.async_call

        async def call(domain, service, data, **kwargs):
            await original(domain, service, data, **kwargs)
            if (domain, service) == ("camera", "turn_on"):
                # HA Frigate reports the camera unavailable until Frigate sees frames.
                hass.states.values["camera.front"].state = "unavailable"
                if fresh:
                    asyncio.get_running_loop().call_later(
                        0.05, broker.emit, f"{PREFIX}/front/enabled/state", "ON")

        hass.services.async_call = call
        attempts = control.CAMERA_ENABLE_ATTEMPTS
        control.CAMERA_ENABLE_ATTEMPTS = 25
        try:
            return await control.async_resume_camera(hass, storage, "front")
        finally:
            control.CAMERA_ENABLE_ATTEMPTS = attempts

    confirmed = asyncio.run(scenario(True))
    stale = asyncio.run(scenario(False))
    assert confirmed["resumed"] is True and confirmed["phase"] == "active"
    assert stale["resumed"] is False and "camera.front" in stale["decision"]["failed"]


def test_unknown_channel_keeps_enforced_off_and_status_reports_override():
    async def scenario():
        hass, storage, broker, bridge = _setup()
        broker.retained.pop(f"{PREFIX}/available")  # nothing says that every state has come
        await bridge.async_ensure(PREFIX)
        paused = await control.async_pause_camera(hass, storage, "front")
        during = await control.async_status(hass, storage, ["front"])
        record = storage.paused["front"]
        record.update(overridden=True, active=False, phase="active", reason="manual_override")
        after = await control.async_status(hass, storage, ["front"])
        return paused, during, after

    paused, during, after = asyncio.run(scenario())
    front = during["cameras"]["front"]
    assert paused["phase"] == "partial" and front["state"] == "partial"
    assert front["channels"]["notifications"]["outcome"] == "unknown"
    assert front["enforced"] is False
    assert after["cameras"]["front"]["state"] == "overridden"
    assert after["cameras"]["front"]["enforced"] is False


def test_a_channel_that_went_off_late_returns_after_a_manual_override():
    async def scenario():
        hass, storage, broker, bridge = _setup()
        await bridge.async_ensure(PREFIX)
        broker.ignore_set.add(f"{PREFIX}/front/birdseye")
        paused = await control.async_pause_camera(hass, storage, "front")
        broker.ignore_set.clear()
        broker.emit(f"{PREFIX}/front/birdseye/state", "OFF")  # Frigate obeys late
        storage.paused["front"].update(active=False, overridden=True)
        results = await control.async_restore_after_override(
            hass, storage, "front", keep_on=["switch.front_detect"], keep_channels=[])
        return paused, results, broker.retained.get(f"{PREFIX}/front/birdseye/state")

    timeout, channels.READBACK_TIMEOUT = channels.READBACK_TIMEOUT, 0.05
    try:
        paused, results, value = asyncio.run(scenario())
    finally:
        channels.READBACK_TIMEOUT = timeout
    assert paused["phase"] == "partial" and paused["channel_outcomes"]["birdseye"] == "readback_failed"
    assert results["channel:birdseye"] == "restored" and value == "ON"


def test_a_channel_off_before_the_pause_and_turned_on_during_it_stays_off_at_the_end():
    async def scenario():
        hass, storage, broker, bridge = _setup()
        await bridge.async_ensure(PREFIX)
        broker.emit(f"{PREFIX}/front/birdseye/state", "OFF")
        await control.async_pause_camera(hass, storage, "front")
        broker.emit(f"{PREFIX}/front/birdseye/state", "ON")
        hass.states.values["switch.front_recordings"].state = "on"
        await control.async_pause_camera(hass, storage, "front", complete=True)
        during = broker.retained.get(f"{PREFIX}/front/birdseye/state")
        await control.async_resume_camera(hass, storage, "front")
        return during, broker.retained.get(f"{PREFIX}/front/birdseye/state")

    during, after = asyncio.run(scenario())
    assert (during, after) == ("OFF", "OFF")


def test_a_channel_told_to_go_off_that_obeys_only_after_the_end_is_on_again():
    """Frigate carries out commands in order, but late."""
    async def scenario(end):
        hass, storage, broker, bridge = _setup()
        await bridge.async_ensure(PREFIX)
        topic, queue, answer = f"{PREFIX}/front/birdseye", [], broker.publish

        async def publish(target, payload):
            if target == f"{topic}/set":
                queue.append(payload)
            else:
                await answer(target, payload)

        bridge._publish = publish
        await control.async_pause_camera(hass, storage, "front")
        resumed = None
        if end == "resume":
            resumed = await control.async_resume_camera(hass, storage, "front")
        else:
            await storage.async_update_record("front", active=False, overridden=True)
            await control.async_restore_after_override(
                hass, storage, "front", keep_on=["switch.front_detect"], keep_channels=[])
        for payload in queue:
            broker.emit(f"{topic}/state", payload)
        return resumed, broker.retained[f"{topic}/state"], storage.paused["front"]

    timeout, channels.READBACK_TIMEOUT = channels.READBACK_TIMEOUT, 0.05
    try:
        for end in ("resume", "override"):
            resumed, value, record = asyncio.run(scenario(end))
            assert value == "ON", end
            assert record["check_after_end"]["targets"] == ["channel:birdseye"]
            assert resumed is None or not resumed.get("channel_restore_failed")
    finally:
        channels.READBACK_TIMEOUT = timeout
