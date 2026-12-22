"""Frigate Privacy frontend registration in a real Home Assistant core."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.components import frontend
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_frigate_privacy import async_unload_entry
from custom_components.ha_frigate_privacy.const import (
    CARD_URL,
    DATA_STORAGE,
    DOMAIN,
    PANEL_URL_PATH,
    STORAGE_KEY,
    STORAGE_VERSION,
    VERSION,
)


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "lovelace", {})
    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_fresh_setup_registers_one_resource_and_admin_panel(hass: HomeAssistant) -> None:
    await _setup(hass)
    resources = list(hass.data["lovelace"].resources.async_items())
    assert [(item["url"], item["type"]) for item in resources] == [
        (f"{CARD_URL}?v={VERSION}", "module")
    ]
    panel = hass.data[frontend.DATA_PANELS][PANEL_URL_PATH]
    assert panel.require_admin is True
    assert panel.config["_panel_custom"]["name"] == "ha-frigate-privacy"


async def test_existing_hacs_resource_is_switched_in_place_not_duplicated(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    resources = hass.data["lovelace"].resources
    await resources.async_load()
    resources.loaded = True
    hacs_url = "/hacsfiles/ha-frigate-privacy/ha-frigate-privacy.js?hacstag=1"
    created = await resources.async_create_item({"res_type": "module", "url": hacs_url})
    await _setup(hass)
    assert [(item["id"], item["url"]) for item in resources.async_items()] == [
        (created["id"], f"{CARD_URL}?v={VERSION}")
    ]


async def test_upgrade_refreshes_versioned_resource(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    resources = hass.data["lovelace"].resources
    await resources.async_load()
    resources.loaded = True
    await resources.async_create_item({"res_type": "module", "url": f"{CARD_URL}?v=5.9.9"})
    await _setup(hass)
    assert [item["url"] for item in resources.async_items()] == [f"{CARD_URL}?v={VERSION}"]


async def test_withdrawn_source_session_is_not_applied_and_schedules_survive(hass, hass_storage, hass_ws_client):
    schedule = {
        "id": "evening", "enabled": False, "days": [1],
        "startHour": 18, "startMin": 0, "endHour": 20, "endMin": 0,
    }
    hass_storage[STORAGE_KEY] = {
        "version": STORAGE_VERSION, "minor_version": 1,
        "data": {
            "schedules": [schedule],
            "source_controls": {
                "bedroom": {"mode": "power", "session": {"before": "on", "phase": "paused"}},
            },
        },
    }
    controller = "switch.retired_camera_power"
    hass.states.async_set(controller, "off")
    switch_action = AsyncMock()
    for service in ("turn_on", "turn_off"):
        hass.services.async_register("switch", service, switch_action)

    entry = await _setup(hass)
    store = hass.data[DOMAIN][DATA_STORAGE]
    assert [item["id"] for item in await store.async_get_schedules()] == ["evening"]
    assert "source_controls" not in await store.async_load()
    await store.async_upsert_schedule(schedule)
    assert "source_controls" not in hass_storage[STORAGE_KEY]["data"]

    resource = list(hass.data["lovelace"].resources.async_items())[0]
    assert resource["url"] == f"{CARD_URL}?v={VERSION}"
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/set_source_privacy", "action": "resume", "cameras": ["bedroom"]})
    response = await client.receive_json()
    assert not response["success"] and response["error"]["code"] == "unknown_command"
    assert hass.states.get(controller).state == "off"
    switch_action.assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_taken_panel_path_survives_unload(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "frontend", {})
    frontend.async_register_built_in_panel(
        hass, "iframe", sidebar_title="Other", sidebar_icon="mdi:web",
        frontend_url_path=PANEL_URL_PATH, config={"url": "/x"},
    )
    entry = await _setup(hass)
    assert hass.data[frontend.DATA_PANELS][PANEL_URL_PATH].component_name == "iframe"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert PANEL_URL_PATH in hass.data[frontend.DATA_PANELS]


async def test_unload_removes_owned_resource_and_panel(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert PANEL_URL_PATH not in hass.data[frontend.DATA_PANELS]
    assert list(hass.data["lovelace"].resources.async_items()) == []


async def test_yaml_unload_removes_only_owned_extra_module(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "lovelace", {"lovelace": {"mode": "yaml"}})
    lovelace = hass.data["lovelace"]
    assert getattr(lovelace, "resource_mode", getattr(lovelace, "mode", None)) == "yaml"
    assert await async_setup_component(hass, "frontend", {})
    foreign = "/local/foreign-module.js"
    frontend.add_extra_js_url(hass, foreign)
    entry = await _setup(hass)
    urls = hass.data[frontend.DATA_EXTRA_MODULE_URL].urls
    assert f"{CARD_URL}?v={VERSION}" in urls
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert f"{CARD_URL}?v={VERSION}" not in hass.data[frontend.DATA_EXTRA_MODULE_URL].urls, "unload must remove the owned YAML module"
    assert foreign in hass.data[frontend.DATA_EXTRA_MODULE_URL].urls, "unload must preserve unrelated frontend modules"


async def test_failed_platform_unload_preserves_loaded_backend_and_frontend(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    with patch.object(hass.config_entries, "async_unload_platforms", return_value=False):
        assert not await async_unload_entry(hass, entry)
    assert PANEL_URL_PATH in hass.data[frontend.DATA_PANELS], "a failed unload must keep its panel"
    assert list(hass.data["lovelace"].resources.async_items()), "a failed unload must keep its resource"
    assert "storage" in hass.data[DOMAIN], "a failed unload must retain its backend storage"
    assert hass.services.has_service(DOMAIN, "pause_camera")
    assert await hass.config_entries.async_unload(entry.entry_id), "a later successful unload must clean up normally"
    assert PANEL_URL_PATH not in hass.data[frontend.DATA_PANELS]
