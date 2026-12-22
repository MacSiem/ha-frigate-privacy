"""Shared discovery and state subscription for Frigate privacy entities."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.const import EVENT_STATE_CHANGED as HA_EVENT_STATE_CHANGED
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity

from .const import (
    DATA_ENTITY_HUB, DATA_RECOVERY_READY, DATA_STORAGE, DOMAIN, EVENT_STATE_CHANGED,
)
from .control import ALL_SUFFIXES, DISCOVERY_SUFFIXES, UNAVAILABLE_STATES, discover_frigate_cameras


def _unavailable(state) -> bool:
    return state is None or getattr(state, "state", None) in UNAVAILABLE_STATES


class _EntityHub:
    """One HA state listener per config entry for discovery and availability.

    Platforms register their factories; entities register for availability.
    Unrelated state changes return before any registry or discovery scan.
    """

    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.platforms: list[tuple[object, set[str], object, object]] = []
        self.entities: set = set()
        self._unsubscribe = hass.bus.async_listen(HA_EVENT_STATE_CHANGED, self._handle)

    @staticmethod
    def relevant(entity_id: str) -> tuple[bool, bool]:
        """Return (availability-relevant, discovery-relevant) for an entity id."""
        if entity_id.startswith("camera."):
            return True, True
        if not entity_id.startswith("switch."):
            return False, False
        name = entity_id.split(".", 1)[1]
        if not any(name.endswith(suffix) for suffix in ALL_SUFFIXES):
            return False, False
        return True, any(name.endswith(suffix) for suffix in DISCOVERY_SUFFIXES)

    @callback
    def _handle(self, event) -> None:
        entity_id = event.data.get("entity_id", "")
        relevant, discovery = self.relevant(entity_id)
        if not relevant:
            return
        new_state, old_state = event.data.get("new_state"), event.data.get("old_state")
        if discovery and new_state is not None and old_state is None:
            self.discover()
        if _unavailable(old_state) != _unavailable(new_state):
            for entity in list(self.entities):
                entity.async_schedule_update_ha_state(True)

    def discover(self) -> None:
        cameras = None
        for add_entities, known, factory, storage in list(self.platforms):
            cameras = cameras if cameras is not None else discover_frigate_cameras(self.hass)
            for camera in cameras:
                cid = camera["camera_id"]
                if cid not in known:
                    known.add(cid)
                    add_entities(factory(storage, cid, camera.get("name")), True)

    def close(self) -> None:
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        self.platforms.clear()
        self.entities.clear()
        bucket = self.hass.data.get(DOMAIN, {})
        if bucket.get(DATA_ENTITY_HUB) is self:
            bucket.pop(DATA_ENTITY_HUB, None)


def _entity_hub(hass, entry) -> _EntityHub:
    bucket = hass.data.setdefault(DOMAIN, {})
    hub = bucket.get(DATA_ENTITY_HUB)
    if hub is None or hub.entry is not entry:
        if hub is not None:
            hub.close()
        hub = _EntityHub(hass, entry)
        bucket[DATA_ENTITY_HUB] = hub
        entry.async_on_unload(hub.close)
    return hub


async def async_setup_camera_entities(hass, entry, async_add_entities, factory):
    """Add persisted/discovered cameras once; one shared listener adds late cameras."""
    storage = hass.data[DOMAIN][DATA_STORAGE]
    records = await storage.async_get_paused(None) or {}
    cameras = {item['camera_id']: item for item in discover_frigate_cameras(hass)}
    known = set(records) | set(cameras)
    async_add_entities([entity for cid in sorted(known)
                        for entity in factory(storage, cid, cameras.get(cid, {}).get('name'))], True)
    _entity_hub(hass, entry).platforms.append((async_add_entities, known, factory, storage))


class FrigatePrivacyEntity(Entity):
    """Read durable records and propagate caller context through guarded services."""

    _attr_has_entity_name = True

    def __init__(self, storage, camera_id, name, key):
        self._storage = storage
        self._camera_id = camera_id
        self._record: dict[str, Any] | None = None
        self._attr_translation_key = key
        self._attr_unique_id = f'{DOMAIN}_{camera_id}_{key}'
        self._attr_suggested_object_id = f'{camera_id}_{key}'
        self._attr_device_info = {
            'identifiers': {(DOMAIN, camera_id)},
            'name': name or camera_id,
            'manufacturer': 'Frigate Privacy',
        }

    @property
    def available(self):
        if not self.hass.data.get(DOMAIN, {}).get(DATA_RECOVERY_READY, False):
            return False
        for camera in discover_frigate_cameras(self.hass):
            if camera['camera_id'] == self._camera_id:
                return any(item.get('state') not in {None, 'unknown', 'unavailable'}
                           for item in camera['switches'])
        return False

    @property
    def extra_state_attributes(self):
        return {'phase': (self._record or {}).get('phase', 'active')}

    async def async_update(self):
        self._record = await self._storage.async_get_paused(self._camera_id, include_inactive=True)

    async def async_added_to_hass(self):
        self.async_on_remove(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._changed))
        # Availability follows Frigate targets through the shared entry listener.
        hub = (getattr(self.hass, 'data', {}) or {}).get(DOMAIN, {}).get(DATA_ENTITY_HUB)
        if hub is not None:
            hub.entities.add(self)
            self.async_on_remove(lambda: hub.entities.discard(self))
        await self.async_update()

    @callback
    def _changed(self, event):
        if event.data.get('camera_id') in {None, self._camera_id}:
            self.async_schedule_update_ha_state(True)

    async def _call(self, service, **data):
        if 'stream_type' in data:
            # The default scope is an administrator's choice for their own use;
            # a household member always gets the full scope.
            from . import async_household_user  # noqa: PLC0415
            if await async_household_user(self.hass, getattr(self._context, 'user_id', None)):
                data.pop('stream_type')
        await self.hass.services.async_call(
            DOMAIN, service, {'camera': self._camera_id, **data},
            blocking=True, context=self._context,
        )

    def _scope_data(self):
        """Default scope chosen in select.<cam>_privacy_scope (omitted while it is ``all``)."""
        from .status import default_scope  # noqa: PLC0415
        scope = default_scope(self.hass, self._camera_id)
        return {'stream_type': scope} if scope != 'all' else {}


def finite_deadline(record):
    """Return an aware timestamp only for a live finite privacy record."""
    if not record or not record.get('active', True):
        return None
    try:
        value = datetime.fromisoformat(record.get('ends_at') or '')
        return value if value.tzinfo is not None else None
    except (ValueError, TypeError):
        return None
