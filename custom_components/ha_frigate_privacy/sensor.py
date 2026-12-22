"""Durable deadline and last control outcome sensors."""
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.core import callback
from .const import DATA_RECOVERY_READY, DATA_STORAGE, DOMAIN, EVENT_STATE_CHANGED, PRIVACY_STATES
from .entity import FrigatePrivacyEntity, async_setup_camera_entities, finite_deadline
from .hub_entity import HUB_DEVICE_INFO, FrigatePrivacyHubEntity
from .household import household_status
from .status import privacy_state


async def async_setup_entry(hass, entry, async_add_entities):
    await async_setup_camera_entities(hass, entry, async_add_entities,
        lambda storage, cid, name: [FrigatePrivacyDeadline(storage, cid, name, 'privacy_until'),
                                    FrigatePrivacyState(storage, cid, name, 'privacy_state')])
    storage = hass.data[DOMAIN][DATA_STORAGE]
    async_add_entities([FrigatePrivacyOutcome(storage), FrigatePrivacyPausedCount(storage),
                        FrigatePrivacyNextEnd(storage)], True)


class FrigatePrivacyDeadline(FrigatePrivacyEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self):
        return finite_deadline(self._record)


class FrigatePrivacyState(FrigatePrivacyEntity, SensorEntity):
    """Durable privacy state per camera; readable while Frigate is unavailable."""
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(PRIVACY_STATES)

    @property
    def available(self):
        return bool(self.hass.data.get(DOMAIN, {}).get(DATA_RECOVERY_READY, False))

    @property
    def native_value(self):
        return privacy_state(self._record)

    @property
    def extra_state_attributes(self):
        # full_privacy: everything is paused and confirmed, not only a chosen part.
        return {'resume_blocked': bool((self._record or {}).get('active', True) and (self._record or {}).get('resume_blocked')),
                'full_privacy': household_status(self.hass, self._camera_id, self._record) == 'on'}


class FrigatePrivacyOutcome(SensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = 'last_outcome'
    _attr_unique_id = f'{DOMAIN}_last_outcome'
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ['confirmed', 'partial', 'error']
    _attr_device_info = HUB_DEVICE_INFO
    _attr_native_value = None

    def __init__(self, storage):
        self._storage = storage

    @property
    def available(self):
        return bool(self.hass.data.get(DOMAIN, {}).get(DATA_RECOVERY_READY, False))

    async def async_update(self):
        outcome = (await self._storage.async_get_state()).get('last_outcome')
        self._attr_native_value = outcome if outcome in self._attr_options else None

    async def async_added_to_hass(self):
        self.async_on_remove(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._changed))
        await self.async_update()

    @callback
    def _changed(self, event):
        self.async_schedule_update_ha_state(True)


class FrigatePrivacyPausedCount(FrigatePrivacyHubEntity, SensorEntity):
    """Number of cameras whose privacy pause is confirmed (privacy_state paused)."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, storage):
        super().__init__(storage, 'cameras_paused')

    @property
    def native_value(self):
        return sum(1 for record in self._records.values() if privacy_state(record) == 'paused')

    @property
    def extra_state_attributes(self):
        return {'cameras': len(self._scope_ids())}


class FrigatePrivacyNextEnd(FrigatePrivacyHubEntity, SensorEntity):
    """Earliest deadline of a finite privacy pause; unknown while none runs."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, storage):
        super().__init__(storage, 'next_privacy_end')

    @property
    def native_value(self):
        deadlines = [value for value in map(finite_deadline, self._records.values()) if value is not None]
        return min(deadlines) if deadlines else None
