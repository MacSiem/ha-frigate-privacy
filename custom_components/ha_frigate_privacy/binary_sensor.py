"""Binary sensors for Frigate Privacy paused and enforced state."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import FrigatePrivacyEntity, async_setup_camera_entities
from .status import privacy_enforced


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
