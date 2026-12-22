"""Capability detection and control of extra Frigate per-camera channels.

Object/review descriptions, Birdseye, notifications and live audio
transcription have no camera-level HA entity in a standard installation (the
Frigate description switches exist but are disabled by default). They are
controlled through Frigate's documented MQTT ``<prefix>/<camera>/<feature>/set``
topics and confirmed only by a fresh ``.../state`` message. A channel that
cannot be controlled or read back is reported as unsupported or unknown and is
never counted as stopped.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import callback

from .commands import async_command
from .const import DATA_CHANNELS, DOMAIN
from .scope import require_open, severity

_LOGGER = logging.getLogger(__name__)

READBACK_TIMEOUT = 5.0
# How long after subscribing the values that the broker keeps are waited for.
RETAINED_WAIT = 5.0
DISTURBANCE_WINDOW = 30.0
UNAVAILABLE_STATES = {"unavailable", "unknown"}

# Path of each channel inside Frigate's effective camera config and the first
# Frigate release that accepts its per-camera MQTT /set topic.
CHANNEL_CONFIG: dict[str, tuple[tuple[str, ...], tuple[int, int]]] = {
    "object_descriptions": (("objects", "genai"), (0, 17)),
    "review_descriptions": (("review", "genai"), (0, 17)),
    "birdseye": (("birdseye",), (0, 12)),
    "notifications": (("notifications",), (0, 14)),
    "audio_transcription": (("audio_transcription",), (0, 17)),
}


def parse_version(value: Any) -> tuple[int, int, int] | None:
    """Parse ``0.18.3``, ``0.18.3-abc`` or the HA ``integration/server`` model."""
    text = str(value or "")
    if "/" in text:
        text = text.rsplit("/", 1)[1]
    match = re.match(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not match:
        return None
    return int(match[1]), int(match[2]), int(match[3] or 0)


def instance_info(hass: Any, entry_id: str | None, camera: str | None) -> dict[str, Any]:
    """Return Frigate instance facts for one logical camera from hass.data."""
    data = getattr(hass, "data", None)
    frigate = data.get("frigate") if isinstance(data, dict) else None
    entry_data = frigate.get(entry_id) if isinstance(frigate, dict) and entry_id else None
    entry_data = entry_data if isinstance(entry_data, dict) else {}
    config = entry_data.get("config")
    config = config if isinstance(config, dict) else None
    mqtt_config = (config or {}).get("mqtt")
    prefix = mqtt_config.get("topic_prefix") if isinstance(mqtt_config, dict) else None
    cameras = (config or {}).get("cameras")
    camera_config = cameras.get(camera) if isinstance(cameras, dict) and camera else None
    version = None
    for candidate in ((config or {}).get("version"), entry_data.get("model")):
        version = parse_version(candidate)
        if version:
            break
    return {
        "entry_id": entry_id,
        "camera": camera,
        "config": config,
        "camera_config": camera_config if isinstance(camera_config, dict) else None,
        "prefix": prefix if isinstance(prefix, str) and prefix else None,
        "version": version,
    }


def normalize(value: Any) -> str | None:
    """Map HA/MQTT ON/OFF values to on/off; everything else is unknown."""
    text = str(value).strip().lower() if value is not None else ""
    if text in {"on", "true"}:
        return "on"
    if text in {"off", "false"}:
        return "off"
    return None


def get_bridge(hass: Any) -> "ChannelBridge | None":
    data = getattr(hass, "data", None)
    bucket = data.get(DOMAIN) if isinstance(data, dict) else None
    bridge = bucket.get(DATA_CHANNELS) if isinstance(bucket, dict) else None
    return bridge


def channel_capability(
    hass: Any,
    instance: dict[str, Any],
    channel: str,
    switch_entity: str | None,
    bridge: "ChannelBridge | None",
) -> dict[str, Any]:
    """Return supported/unsupported/unknown with the control path and state."""
    if switch_entity:
        state = hass.states.get(switch_entity)
        if state is not None and state.state not in UNAVAILABLE_STATES:
            return {"status": "supported", "reason": None, "via": "switch",
                    "entity_id": switch_entity, "topic": None, "prefix": None,
                    "state": normalize(state.state)}
    result = {"via": None, "entity_id": None, "topic": None, "prefix": None, "state": None}
    # Disconnected for a moment is not the same as no MQTT: a channel that was
    # read in this run exists, and the pause turns it off once MQTT is back.
    known = bridge is not None and bridge.current(
        f"{instance.get('prefix')}/{instance.get('camera')}/{channel}/state") is not None
    if bridge is None or not (bridge.available() or known or bridge.configured()):
        return {**result, "status": "unsupported", "reason": "mqtt_unavailable"}
    camera_config = instance.get("camera_config")
    if instance.get("config") is None:
        return {**result, "status": "unknown", "reason": "frigate_config_unavailable"}
    # Loaded, but it says nothing about this: looking again would not help.
    if not instance.get("camera") or camera_config is None:
        return {**result, "status": "unknown", "reason": "camera_not_in_config"}
    if not instance.get("prefix"):
        return {**result, "status": "unknown", "reason": "mqtt_prefix_unknown"}
    path, minimum = CHANNEL_CONFIG[channel]
    version = instance.get("version")
    if version is not None and tuple(version[:2]) < minimum:
        return {**result, "status": "unsupported", "reason": "frigate_version"}
    section: Any = camera_config
    for key in path:
        section = section.get(key) if isinstance(section, dict) else None
    if not isinstance(section, dict):
        return {**result, "status": "unsupported", "reason": "not_available"}
    global_birdseye = (instance.get("config") or {}).get("birdseye")
    if channel == "birdseye" and isinstance(global_birdseye, dict) and global_birdseye.get("enabled") is False:
        return {**result, "status": "unsupported", "reason": "disabled_in_config"}
    topic = f"{instance['prefix']}/{instance['camera']}/{channel}"
    state = normalize(bridge.current(f"{topic}/state"))
    # Frigate refuses ON when the feature is not enabled in its config, so that
    # value proves OFF. Any other config value may be stale runtime state.
    if state is None and section.get("enabled_in_config") is False:
        state = "off"
    # Frigate never announces some channels (notifications, live transcription)
    # until somebody changes them; then the config still says what they are.
    if state is None and getattr(bridge, "told_all", lambda _prefix: False)(instance["prefix"]):
        state = normalize(section.get("live_enabled" if channel == "audio_transcription" else "enabled"))
    return {**result, "status": "supported", "reason": None, "via": "mqtt",
            "topic": topic, "prefix": instance["prefix"], "state": state}


def public_capability(spec: dict[str, Any]) -> dict[str, Any]:
    """Return the capability without topics or entity ids."""
    return {key: spec.get(key) for key in ("status", "reason", "via", "state")}


async def _confirm_switch(hass: Any, entity_id: str, expected: str) -> bool:
    for attempt in range(21):
        state = hass.states.get(entity_id)
        if state is not None and state.state == expected:
            return True
        if attempt < 20:
            await asyncio.sleep(0.1)
    return False


def current_value(hass: Any, item: dict[str, Any], bridge: "ChannelBridge | None") -> str | None:
    """Return the last known on/off value of a stored channel target."""
    if item.get("via") == "switch" and item.get("entity_id"):
        state = hass.states.get(item["entity_id"])
        return normalize(state.state) if state is not None else None
    if item.get("via") == "mqtt" and item.get("topic") and bridge is not None:
        return normalize(bridge.current(f"{item['topic']}/state"))
    return None


async def async_set_channel(
    hass: Any,
    item: dict[str, Any],
    value: str,
    *,
    bridge: "ChannelBridge | None",
    context: Any | None = None,
    timeout: float | None = None,
    storage: Any = None,
) -> str:
    """Set one channel and read it back: confirmed, readback_failed, service_failed or unavailable.

    ``storage``: needed to turn one off, which is refused once the integration closes.
    """
    if value == "off":
        require_open(hass, storage)
    if item.get("via") == "switch" and item.get("entity_id"):
        try:
            await async_command(hass, item["entity_id"], value == "on", context)
        except Exception as err:  # noqa: BLE001 - reported per channel
            _LOGGER.log(severity(err), "Failed to set a Frigate channel (%s)", type(err).__name__)
            return "service_failed"
        return "confirmed" if await _confirm_switch(hass, item["entity_id"], value) else "readback_failed"
    if item.get("via") == "mqtt" and item.get("topic") and bridge is not None and bridge.available():
        try:
            confirmed = await bridge.async_set(
                item["topic"], "ON" if value == "on" else "OFF",
                READBACK_TIMEOUT if timeout is None else timeout,
            )
        except Exception as err:  # noqa: BLE001 - reported per channel
            _LOGGER.log(severity(err), "Failed to publish a Frigate channel (%s)", type(err).__name__)
            return "service_failed"
        return "confirmed" if confirmed else "readback_failed"
    return "unavailable"


async def async_read(items: Iterable[Any], bridge: "ChannelBridge | None") -> None:
    """Make sure that stored channel targets can be read, also when Frigate's
    configuration was not there yet when this integration was set up."""
    wanted: dict[str, list[str]] = {}
    for item in items:
        if isinstance(item, dict) and item.get("via") == "mqtt" and item.get("topic"):
            wanted.setdefault(item["topic"].rsplit("/", 2)[0], []).append(f"{item['topic']}/state")
    for prefix, topics in wanted.items() if bridge is not None else ():
        await bridge.async_ensure(prefix, topics)


class ChannelBridge:
    """Subscribe to Frigate MQTT state topics and confirm /set commands."""

    def __init__(
        self,
        hass: Any,
        *,
        subscribe: Callable[..., Any] | None = None,
        publish: Callable[..., Any] | None = None,
        is_connected: Callable[[], bool] | None = None,
    ) -> None:
        self.hass = hass
        self._subscribe = subscribe
        self._publish = publish
        self._is_connected = is_connected
        self._cache: dict[str, str] = {}
        self._waiters: dict[str, list[tuple[str, asyncio.Future]]] = {}
        self._subscriptions: dict[str, list[Callable[[], None]]] = {}
        self._subscribed_at: dict[str, float] = {}
        self._announced_at: dict[str, float] = {}
        self._listeners: list[Callable[..., None]] = []
        self._disturbed: dict[str, float] = {}
        self._seq: dict[str, int] = {}
        self._index = 0
        self._lock = asyncio.Lock()

    @staticmethod
    def _mqtt() -> Any:
        try:
            from homeassistant.components import mqtt  # noqa: PLC0415 - optional
        except Exception:  # noqa: BLE001 - MQTT is an optional after-dependency
            return None
        return mqtt

    def configured(self) -> bool:
        """Whether Home Assistant has the MQTT integration, also while that is not connected."""
        try:
            return bool(self.hass.config_entries.async_entries("mqtt", include_ignore=False, include_disabled=False))
        except Exception:  # noqa: BLE001
            return False

    def available(self) -> bool:
        """Return whether HA's MQTT client is loaded and connected."""
        if self._is_connected is not None:
            try:
                return bool(self._is_connected())
            except Exception:  # noqa: BLE001
                return False
        components = getattr(getattr(self.hass, "config", None), "components", ()) or ()
        if "mqtt" not in components:
            return False
        mqtt = self._mqtt()
        checker = getattr(mqtt, "is_connected", None) if mqtt else None
        try:
            return bool(checker(self.hass)) if checker else False
        except Exception:  # noqa: BLE001
            return False

    def known_prefixes(self) -> list[str]:
        data = getattr(self.hass, "data", None)
        frigate = data.get("frigate") if isinstance(data, dict) else None
        prefixes = []
        for entry_data in (frigate or {}).values() if isinstance(frigate, dict) else ():
            config = entry_data.get("config") if isinstance(entry_data, dict) else None
            mqtt_config = config.get("mqtt") if isinstance(config, dict) else None
            prefix = mqtt_config.get("topic_prefix") if isinstance(mqtt_config, dict) else None
            if isinstance(prefix, str) and prefix and prefix not in prefixes:
                prefixes.append(prefix)
        return prefixes

    async def async_start(self) -> None:
        """Subscribe to every Frigate known now; safe to repeat.

        Frigate's configuration and MQTT can both appear long after this
        integration was set up, so the restart guard calls this regularly.
        """
        for prefix in self.known_prefixes():
            await self.async_ensure(prefix)

    async def async_ensure(self, prefix: str | None, topics: Iterable[str] = ()) -> bool:
        """Subscribe once per Frigate topic prefix and wait until ``topics`` were read.

        The broker sends the values it keeps only after the subscription. Every
        caller waits for them, not only the one that subscribed, but no longer
        than RETAINED_WAIT after it: what has not come by then does not exist.
        """
        if not prefix or not self.available():
            return False
        async with self._lock:
            if not await self._subscribe_prefix(prefix):
                return False
        wanted = list(topics) or [f"{prefix}/available"]
        for _ in range(round(RETAINED_WAIT * 10)):
            if (all(topic in self._cache for topic in wanted)
                    or time.monotonic() - self._subscribed_at[prefix] >= RETAINED_WAIT):
                break
            await asyncio.sleep(0.1)
        return True

    async def _subscribe_prefix(self, prefix: str) -> bool:
        """Subscribe to one Frigate, unless that was done. The lock is held."""
        if prefix not in self._subscriptions:
            handler = self._handler(prefix)
            unsubscribes: list[Callable[[], None]] = []
            available_topic = f"{prefix}/available"
            try:
                for topic in (f"{prefix}/+/+/state", available_topic, f"{prefix}/profile/state"):
                    unsubscribes.append(await self._do_subscribe(topic, handler))
            except Exception as err:  # noqa: BLE001 - channels become unsupported
                _LOGGER.warning("Could not subscribe to Frigate MQTT state (%s)", type(err).__name__)
                for unsubscribe in unsubscribes:
                    unsubscribe()
                return False
            self._subscriptions[prefix] = unsubscribes
            self._subscribed_at[prefix] = time.monotonic()
        return True

    async def _do_subscribe(self, topic: str, handler: Callable[[Any], None]) -> Callable[[], None]:
        if self._subscribe is not None:
            return await self._subscribe(topic, handler)
        mqtt = self._mqtt()
        if mqtt is None:
            raise RuntimeError("mqtt unavailable")
        return await mqtt.async_subscribe(self.hass, topic, handler, qos=0)

    async def _do_publish(self, topic: str, payload: str) -> None:
        if self._publish is not None:
            await self._publish(topic, payload)
            return
        mqtt = self._mqtt()
        if mqtt is None:
            raise RuntimeError("mqtt unavailable")
        await mqtt.async_publish(self.hass, topic, payload, qos=0, retain=False)

    def _drop_waiter(self, topic: str, future: asyncio.Future) -> None:
        waiters = [item for item in self._waiters.get(topic, []) if item[1] is not future]
        if waiters:
            self._waiters[topic] = waiters
        else:
            self._waiters.pop(topic, None)
        if not future.done():
            future.cancel()

    def _handler(self, prefix: str) -> Callable[[Any], None]:
        seen: set[str] = set()

        @callback
        def handle(message: Any) -> None:
            topic = str(getattr(message, "topic", ""))
            payload = getattr(message, "payload", "")
            if isinstance(payload, (bytes, bytearray)):
                payload = payload.decode("utf-8", "replace")
            payload = str(payload).strip()
            previous = self._cache.get(topic)
            self._cache[topic] = payload
            self._index += 1
            self._seq[topic] = self._index
            remaining = []
            for expected, future in self._waiters.pop(topic, []):
                if future.done():
                    continue
                if expected in {"*", payload.upper()}:
                    future.set_result(True)
                else:
                    remaining.append((expected, future))
            if remaining:
                self._waiters[topic] = remaining
            kind = (
                "available" if topic == f"{prefix}/available"
                else "profile" if topic == f"{prefix}/profile/state"
                else None
            )
            if kind is None:
                return
            if kind == "available":
                self._announced_at.setdefault(prefix, time.monotonic())
            first = topic not in seen
            seen.add(topic)
            if not first and payload != previous:
                self._disturbed[prefix] = time.monotonic()
            for listener in list(self._listeners):
                try:
                    listener(prefix, kind, payload, previous, first)
                except Exception as err:  # noqa: BLE001 - never break MQTT dispatch
                    _LOGGER.warning("Frigate state listener failed (%s)", type(err).__name__)

        return handle

    def told_all(self, prefix: str) -> bool:
        """Whether every value that the broker keeps for this Frigate has come by now."""
        now = time.monotonic()
        return (prefix in self._announced_at and now - self._announced_at[prefix] >= 1
                and now - self._subscribed_at.get(prefix, now) >= RETAINED_WAIT)

    def current(self, topic: str) -> str | None:
        return self._cache.get(topic)

    def sequence(self, topic: str) -> int:
        """Arrival order of the latest message on ``topic`` (0 = none seen).

        Comparable across topics: a value above another topic's value means the
        message arrived later, e.g. after Frigate announced itself online.
        """
        return self._seq.get(topic, 0)

    def recently_disturbed(self, prefix: str | None, window: float = DISTURBANCE_WINDOW) -> bool:
        """True shortly after Frigate restarted or switched profile."""
        at = self._disturbed.get(prefix) if prefix else None
        return at is not None and time.monotonic() - at < window

    def add_listener(self, listener: Callable[..., None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    async def async_set(self, topic: str, value: str, timeout: float = READBACK_TIMEOUT) -> bool:
        """Publish ``<topic>/set`` and wait for a fresh matching ``<topic>/state``.

        A retained or cached value is never accepted as readback.
        """
        state_topic = f"{topic}/state"
        future = asyncio.get_running_loop().create_future()
        self._waiters.setdefault(state_topic, []).append((value.upper(), future))
        try:
            await self._do_publish(f"{topic}/set", value)
            try:
                return bool(await asyncio.wait_for(future, timeout))
            except asyncio.TimeoutError:
                return False
        finally:
            self._drop_waiter(state_topic, future)

    async def async_stop(self) -> None:
        for unsubscribes in self._subscriptions.values():
            for unsubscribe in unsubscribes:
                try:
                    unsubscribe()
                except Exception:  # noqa: BLE001
                    pass
        self._subscriptions.clear()
        for topic, waiters in list(self._waiters.items()):
            for _, future in waiters:
                if not future.done():
                    future.cancel()
        self._waiters.clear()
        self._listeners.clear()
