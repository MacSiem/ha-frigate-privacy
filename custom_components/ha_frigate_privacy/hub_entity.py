"""Integration-wide entities on the Frigate Privacy device."""
from __future__ import annotations

from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.entity import Entity

from .const import DATA_ENTITY_HUB, DATA_RECOVERY_READY, DOMAIN, EVENT_STATE_CHANGED
from .control import discover_frigate_cameras


# The integration device that carries entry-wide entities (unchanged identifiers).
HUB_DEVICE_INFO = {'identifiers': {(DOMAIN, DOMAIN)}, 'name': 'Frigate Privacy'}
# Schema limit of the pause and resume actions.
_MAX_CAMERAS_PER_CALL = 64


class FrigatePrivacyHubEntity(Entity):
    """Integration-wide privacy state on the Frigate Privacy device.

    Reads the same durable records as the per-camera entities. The cameras in
    scope are the discovered Frigate cameras plus any camera that still has an
    active privacy record.
    """

    _attr_has_entity_name = True

    def __init__(self, storage, key):
        self._storage = storage
        self._records: dict[str, dict[str, Any]] = {}
        self._camera_ids: list[str] = []
        self._attr_translation_key = key
        self._attr_unique_id = f'{DOMAIN}_{key}'
        self._attr_device_info = HUB_DEVICE_INFO

    @property
    def available(self):
        return bool(self.hass.data.get(DOMAIN, {}).get(DATA_RECOVERY_READY, False))

    def _scope_ids(self) -> list[str]:
        return sorted(set(self._camera_ids) | set(self._records))

    async def async_update(self):
        records = await self._storage.async_get_paused(None) or {}
        self._records = {key: value for key, value in records.items()
                         if isinstance(value, dict) and value.get('active', True)}
        self._camera_ids = [item['camera_id'] for item in discover_frigate_cameras(self.hass)]

    async def async_added_to_hass(self):
        self.async_on_remove(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._changed))
        # Late cameras and availability changes come through the shared entry listener.
        hub = (getattr(self.hass, 'data', {}) or {}).get(DOMAIN, {}).get(DATA_ENTITY_HUB)
        if hub is not None:
            hub.entities.add(self)
            self.async_on_remove(lambda: hub.entities.discard(self))
        await self.async_update()

    @callback
    def _changed(self, _event):
        self.async_schedule_update_ha_state(True)

    async def _require_admin(self):
        """Same authority as the privacy actions, checked before any planning.

        With the administrator's household option on, an active non-admin user
        may pause or resume through these entities as well. Returns the actor.
        """
        import types  # noqa: PLC0415
        from . import async_require_privacy_actor  # noqa: PLC0415 - avoid import cycle

        context = self._context or types.SimpleNamespace(user_id=None, id=None)
        return await async_require_privacy_actor(self.hass, types.SimpleNamespace(context=context, data={}))

    async def _call_cameras(self, service, cameras, **data):
        """Forward to the guarded action with the caller's own context."""
        for start in range(0, len(cameras), _MAX_CAMERAS_PER_CALL):
            await self.hass.services.async_call(
                DOMAIN, service, {'cameras': cameras[start:start + _MAX_CAMERAS_PER_CALL], **data},
                blocking=True, context=self._context,
            )
