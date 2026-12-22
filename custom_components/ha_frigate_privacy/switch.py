"""Guarded per-camera and all-camera privacy switches."""
from homeassistant.components.switch import SwitchEntity
from .const import DATA_STORAGE, DOMAIN, SERVICE_PAUSE_CAMERA, SERVICE_RESUME_CAMERA
from .entity import FrigatePrivacyEntity, async_setup_camera_entities
from .hub_entity import FrigatePrivacyHubEntity
from .household import household_status


def _household_mode(hass):
    """With the household option on, "on" must mean complete privacy for everyone.

    A narrower or unconfirmed pause then reads as unknown, and Home Assistant
    offers both "on" (take it to the full scope) and "off".
    """
    from . import household_allowed  # noqa: PLC0415 - avoid import cycle
    return household_allowed(hass)


async def async_setup_entry(hass, entry, async_add_entities):
    await async_setup_camera_entities(hass, entry, async_add_entities,
        lambda storage, cid, name: [FrigatePrivacySwitch(storage, cid, name, 'privacy')])
    async_add_entities([FrigatePrivacyAllCamerasSwitch(hass.data[DOMAIN][DATA_STORAGE])], True)


class FrigatePrivacySwitch(FrigatePrivacyEntity, SwitchEntity):

    @property
    def is_on(self):
        if self._record and self._record.get('active', True):
            if _household_mode(self.hass):
                return True if household_status(self.hass, self._camera_id, self._record) == 'on' else None
            return True if self._record.get('phase') == 'paused' else None
        return False

    async def async_turn_on(self, **kwargs):
        await self._call(SERVICE_PAUSE_CAMERA, **self._scope_data())

    async def async_turn_off(self, **kwargs):
        await self._call(SERVICE_RESUME_CAMERA)


class FrigatePrivacyAllCamerasSwitch(FrigatePrivacyHubEntity, SwitchEntity):
    """On while every camera in scope is paused; unknown while any is in transition."""

    def __init__(self, storage):
        super().__init__(storage, 'all_cameras_privacy')

    def _status(self, cid):
        return household_status(self.hass, cid, self._records.get(cid))

    @property
    def is_on(self):
        ids = self._scope_ids()
        if not ids:
            return False
        if _household_mode(self.hass):
            states = {self._status(cid) for cid in ids}
            return None if states - {'on', 'off'} else states == {'on'}
        if any((self._records.get(cid) or {}).get('phase', 'paused') != 'paused'
               for cid in ids if cid in self._records):
            return None
        return all(cid in self._records for cid in ids)

    @property
    def extra_state_attributes(self):
        return {'cameras': len(self._scope_ids()),
                'paused': sum(1 for record in self._records.values() if record.get('phase', 'paused') == 'paused')}

    async def async_turn_on(self, **kwargs):
        """Pause every camera that is not private yet, each with its default scope.

        Like the per-camera switch: no deadline, cameras already in privacy keep
        their own timer and scope. A household member always gets the full
        scope, also for a camera that is paused only in part.
        """
        from .status import default_scope  # noqa: PLC0415

        actor = await self._require_admin()
        await self.async_update()
        if actor == 'household':
            cameras = [cid for cid in self._camera_ids if self._status(cid) != 'on']
            if cameras:
                await self._call_cameras(SERVICE_PAUSE_CAMERA, cameras)
            return
        groups: dict[str, list[str]] = {}
        for cid in self._camera_ids:
            if cid not in self._records:
                groups.setdefault(default_scope(self.hass, cid), []).append(cid)
        for scope, cameras in groups.items():
            await self._call_cameras(SERVICE_PAUSE_CAMERA, cameras, **({'stream_type': scope} if scope != 'all' else {}))

    async def async_turn_off(self, **kwargs):
        """Safely resume every camera that has an active privacy record."""
        await self._require_admin()
        await self.async_update()
        if self._records:
            await self._call_cameras(SERVICE_RESUME_CAMERA, sorted(self._records))
