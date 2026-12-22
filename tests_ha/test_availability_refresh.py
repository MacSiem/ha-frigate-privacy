"""Availability after a Frigate restart: one camera lookup for all entities, never a stale answer."""
import asyncio

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_frigate_privacy import control, entity
from custom_components.ha_frigate_privacy.const import DATA_ENTITY_HUB, DOMAIN
from tests_ha.test_frontend import _setup

SUFFIXES = ("detect", "recordings", "snapshots", "motion")
CAMERAS = tuple(f"yard{number}" for number in range(6))


def _frigate(hass, cameras=CAMERAS):
    source = MockConfigEntry(domain="frigate", data={}, unique_id="synthetic-frigate")
    source.add_to_hass(hass)
    registry = er.async_get(hass)
    return {camera: [registry.async_get_or_create(
        "switch", "frigate", f"{source.entry_id}:switch:{camera}_{suffix}",
        suggested_object_id=f"{camera}_{suffix}", config_entry=source).entity_id for suffix in SUFFIXES]
        for camera in cameras}


def _set(hass, targets, state):
    for entity_id in targets:
        hass.states.async_set(entity_id, state)


def _privacy_switch(hass, camera):
    entity_id = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{DOMAIN}_{camera}_privacy")
    return hass.states.get(entity_id).state


@pytest.fixture
def lookups(monkeypatch):
    """Count camera lookups made for the entities."""
    calls = []

    def counted(hass):
        calls.append(1)
        return control.discover_frigate_cameras(hass)

    monkeypatch.setattr(entity, "discover_frigate_cameras", counted)
    return calls


async def test_frigate_restart_looks_cameras_up_a_few_times_not_per_entity(hass: HomeAssistant, lookups):
    targets = _frigate(hass)
    every = [item for items in targets.values() for item in items]
    _set(hass, every, "on")
    await _setup(hass)
    assert {_privacy_switch(hass, camera) for camera in CAMERAS} == {"off"}
    for state, expected in (("unavailable", "unavailable"), ("on", "off")):
        lookups.clear()
        _set(hass, every, state)
        await hass.async_block_till_done()
        assert {_privacy_switch(hass, camera) for camera in CAMERAS} == {expected}
        # Before: switches x entities, here more than a thousand.
        assert 1 <= len(lookups) <= 3


async def test_cameras_that_appear_together_are_looked_up_together(hass: HomeAssistant, lookups):
    await _setup(hass)
    targets = _frigate(hass)
    lookups.clear()
    _set(hass, [item for items in targets.values() for item in items], "on")
    await hass.async_block_till_done()
    assert {_privacy_switch(hass, camera) for camera in CAMERAS} == {"off"}
    assert 1 <= len(lookups) <= 6


@pytest.mark.parametrize("passes", [0, 1, 2, 3])
@pytest.mark.parametrize("last", ["on", "unavailable"])
async def test_availability_is_true_after_quick_changes(hass: HomeAssistant, passes, last):
    """Also when the last change comes while the refresh of an earlier one runs."""
    targets = _frigate(hass, CAMERAS[:2])
    first, second = targets.values()
    _set(hass, [*first, *second], "on")
    await _setup(hass)
    for state in ("unavailable", "on", "unavailable", "on", "unavailable", last):
        for entity_id in first:
            hass.states.async_set(entity_id, state)
            for _ in range(passes):
                await asyncio.sleep(0)
    await hass.async_block_till_done()
    assert _privacy_switch(hass, CAMERAS[0]) == ("off" if last == "on" else "unavailable")
    assert _privacy_switch(hass, CAMERAS[1]) == "off"


async def test_a_change_in_the_same_loop_pass_is_seen_at_once(hass: HomeAssistant):
    targets = _frigate(hass, CAMERAS[:1])[CAMERAS[0]]
    _set(hass, targets, "on")
    await _setup(hass)
    hub = hass.data[DOMAIN][DATA_ENTITY_HUB]
    switch = next(item for item in hub.entities if item.unique_id == f"{DOMAIN}_{CAMERAS[0]}_privacy")
    assert switch.available
    _set(hass, targets, "unavailable")
    assert not switch.available
    hass.states.async_set(targets[-1], "on")
    assert switch.available


async def test_renamed_frigate_switches_still_drive_availability(hass: HomeAssistant):
    targets = _frigate(hass, CAMERAS[:1])[CAMERAS[0]]
    registry = er.async_get(hass)
    renamed = [registry.async_update_entity(item, new_entity_id=f"switch.my_own_name_{number}").entity_id
               for number, item in enumerate(targets)]
    _set(hass, renamed, "on")
    await _setup(hass)
    camera = control.discover_frigate_cameras(hass)[0]["camera_id"]
    assert _privacy_switch(hass, camera) == "off"
    _set(hass, renamed, "unavailable")
    await hass.async_block_till_done()
    assert _privacy_switch(hass, camera) == "unavailable"
    _set(hass, renamed, "on")
    await hass.async_block_till_done()
    assert _privacy_switch(hass, camera) == "off"
