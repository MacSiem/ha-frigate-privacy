"""Per-camera default privacy scope used by the privacy switch and timer buttons."""

from __future__ import annotations

import types

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DATA_DEFAULT_SCOPES, DOMAIN, STREAM_TYPES
from .entity import FrigatePrivacyEntity, async_setup_camera_entities
from .status import default_scope


async def async_setup_entry(hass, entry, async_add_entities):
    await async_setup_camera_entities(
        hass, entry, async_add_entities,
        lambda storage, cid, name: [FrigatePrivacyScopeSelect(storage, cid, name, "privacy_scope")],
    )


class FrigatePrivacyScopeSelect(FrigatePrivacyEntity, SelectEntity, RestoreEntity):
    """Restored across restarts; changing it does not touch any camera."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:tune-variant"
    _attr_options = list(STREAM_TYPES)

    @property
    def available(self):
        return True

    @property
    def current_option(self):
        return default_scope(self.hass, self._camera_id)

    @property
    def extra_state_attributes(self):
        return None

    async def async_added_to_hass(self):
        last = await self.async_get_last_state()
        scopes = self.hass.data.setdefault(DOMAIN, {}).setdefault(DATA_DEFAULT_SCOPES, {})
        if last is not None and last.state in STREAM_TYPES and self._camera_id not in scopes:
            scopes[self._camera_id] = last.state
        await super().async_added_to_hass()

    async def async_select_option(self, option: str) -> None:
        if option not in STREAM_TYPES:
            raise ValueError("invalid privacy scope")
        # Same authority as the privacy services: administrators or a trusted,
        # currently running automation/script.
        from . import _async_require_admin  # noqa: PLC0415 - avoid import cycle

        context = self._context or types.SimpleNamespace(user_id=None, id=None)
        await _async_require_admin(self.hass, types.SimpleNamespace(context=context))
        self.hass.data.setdefault(DOMAIN, {}).setdefault(DATA_DEFAULT_SCOPES, {})[self._camera_id] = option
        self.async_write_ha_state()
