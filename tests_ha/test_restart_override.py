"""A Home Assistant restart never ends privacy by itself (6.11.0 QA, O1).

Kit repro on 9916d6a (1 of 6 restarts): Frigate entities report their
defaults (everything on) after the start, the re-apply stays pending (no MQTT)
for the whole 120 s settle window, and the pause ended as a manual override.
"""

import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ha_frigate_privacy.const import DOMAIN
from custom_components.ha_frigate_privacy.scheduler import FrigatePrivacyScheduler
from custom_components.ha_frigate_privacy.storage import FrigatePrivacyStorage


class _PendingGuard:
    """The restart guard while Frigate's MQTT is not connected: nothing reads back off."""

    def __init__(self):
        self.calls = []

    async def async_reenforce(self, camera_id, reason):
        self.calls.append((camera_id, reason))
        return "pending"


async def test_reapply_pending_through_the_settle_window_never_ends_the_pause(
    hass: HomeAssistant, freezer, caplog
):
    caplog.set_level(logging.INFO)
    hass.states.async_set("switch.garden_detect", "on")
    hass.states.async_set("switch.garden_recordings", "on")
    hass.states.async_set("camera.garden", "streaming", {"supported_features": 2})
    storage = FrigatePrivacyStorage(hass)
    guard = _PendingGuard()
    hass.data.setdefault(DOMAIN, {})["restart_guard"] = guard
    start = dt_util.utcnow()
    # As in o1-run1-period.json: the stored pause began right after the start.
    await storage.async_set_paused("garden", {
        "phase": "paused", "source": "manual", "operation_id": "probe-o1",
        "camera_entity_id": "camera.garden", "camera_toggled": True,
        "switches": ["switch.garden_detect", "switch.garden_recordings"],
        "started_at": (start + timedelta(seconds=5)).isoformat(),
        "ends_at": (start + timedelta(minutes=45)).isoformat(),
    })
    scheduler = FrigatePrivacyScheduler(hass, storage)
    scheduler._handle_started(None)
    await hass.async_block_till_done()
    try:
        for _step in range(60):  # ten minutes, past the 120 s window and the 90 s grace
            freezer.tick(timedelta(seconds=10))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            await scheduler.async_tick()
            record = await storage.async_get_record("garden")
            assert record["active"] is True and not record.get("overridden"), record.get("reason")
        assert scheduler.reapplying() == ["garden"]
        assert guard.calls and {reason for _c, reason in guard.calls} == {"ha_restarted"}
        assert len(guard.calls) <= 10, "re-applied with backoff, not on every check"
        # Once a re-apply is read back off, a later re-enable is a real override.
        hass.states.async_set("switch.garden_detect", "off")
        hass.states.async_set("switch.garden_recordings", "off")
        hass.states.async_set("camera.garden", "idle", {"supported_features": 0})
        await hass.async_block_till_done()
        await scheduler.async_tick()
        assert scheduler.reapplying() == []
        hass.states.async_set("switch.garden_detect", "on")
        await hass.async_block_till_done()
        await scheduler.async_tick()
        record = await storage.async_get_record("garden")
        assert record.get("overridden") is True and record["reason"] == "manual_override"
    finally:
        await scheduler.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]
