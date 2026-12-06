"""Binary sensors for Frigate Privacy paused and enforced state."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DATA_STORAGE, DOMAIN, EVENT_STATE_CHANGED
from .entity import FrigatePrivacyEntity, async_setup_camera_entities
from .hub_entity import HUB_DEVICE_INFO, FrigatePrivacyHubEntity
from .hard_stop import get_manager
from .status import privacy_enforced, privacy_state


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary_sensor.<cam>_privacy_active and _privacy_enforced.

    Cameras added to Frigate after this integration loads are picked up by the
    shared entry listener in entity.py.
    """
    await async_setup_camera_entities(
        hass, entry, async_add_entities,
        lambda storage, cid, name: [
            FrigatePrivacyActiveSensor(storage, cid, name, "privacy_active"),
            FrigatePrivacyEnforcedSensor(storage, cid, name, "privacy_enforced"),
        ],
    )
    async_add_entities([FrigatePrivacyProblemSensor(hass.data[DOMAIN][DATA_STORAGE])], True)
    # The Frigate add-on hard stop exists only on Supervisor installs with a
    # Frigate add-on (or while an earlier hard stop is still active).
    manager = get_manager(hass)
    if manager is not None and (manager.availability()["supported"] or manager.active):
        async_add_entities([FrigateHardStopSensor(manager), FrigateHardStopProblemSensor(manager)])


class FrigatePrivacyActiveSensor(FrigatePrivacyEntity, BinarySensorEntity):
    """On while a per-camera privacy transition record, including errors, is active."""

    @property
    def available(self) -> bool:
        """Stay readable while Frigate is unavailable: the record is durable."""
        return True

    @property
    def is_on(self) -> bool:
        """Return true while a privacy transition, including errors, remains active."""
        return bool(self._record and self._record.get("active"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the minimum non-sensitive state needed for automation."""
        if not self._record or not self._record.get("active"):
            return {"phase": "active"}
        return {
            "phase": self._record.get("phase", "paused"),
            "resume_blocked": bool(self._record.get("resume_blocked")),
        }


class FrigatePrivacyEnforcedSensor(FrigatePrivacyActiveSensor):
    """On only while paused and every controlled target is confirmed."""

    @property
    def is_on(self) -> bool:
        return privacy_enforced(self._record)


class FrigateHardStopSensor(BinarySensorEntity):
    """On while Frigate Privacy keeps (or tries to keep) the Frigate add-on stopped."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "frigate_hard_stop"
    _attr_unique_id = f"{DOMAIN}_frigate_hard_stop"
    _attr_device_info = HUB_DEVICE_INFO

    def __init__(self, manager) -> None:
        self._manager = manager

    @property
    def available(self) -> bool:
        """The durable hard-stop record stays readable while Frigate is down."""
        return True

    @property
    def is_on(self) -> bool:
        return self._manager.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        status = self._manager.status()
        return {key: status.get(key) for key in ("phase", "addon", "ends_at", "stopped_at", "problem", "reason")}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._changed))

    @callback
    def _changed(self, _event) -> None:
        self.async_write_ha_state()


class FrigateHardStopProblemSensor(FrigateHardStopSensor):
    """On while a stop or start of the Frigate add-on was not confirmed."""

    _attr_device_class = "problem"  # BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "frigate_hard_stop_problem"
    _attr_unique_id = f"{DOMAIN}_frigate_hard_stop_problem"

    @property
    def is_on(self) -> bool:
        return self._manager.status()["problem"]


class FrigatePrivacyProblemSensor(FrigatePrivacyHubEntity, BinarySensorEntity):
    """On while any camera's privacy is partial, failed or blocked from resuming,
    or a Frigate hard stop or start was not confirmed."""

    _attr_device_class = "problem"  # BinarySensorDeviceClass.PROBLEM

    def __init__(self, storage) -> None:
        super().__init__(storage, "privacy_problem")

    def _problem_cameras(self) -> int:
        return sum(1 for record in self._records.values()
                   if privacy_state(record) in {"partial", "error"} or record.get("resume_blocked"))

    def _hard_stop_problem(self) -> bool:
        manager = get_manager(self.hass)
        return bool(manager is not None and manager.status().get("problem"))

    @property
    def is_on(self) -> bool:
        return self._problem_cameras() > 0 or self._hard_stop_problem()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"cameras": self._problem_cameras(), "hard_stop": self._hard_stop_problem()}
