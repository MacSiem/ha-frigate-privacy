"""One card source in a real core: an old Dashboard card (4.x) is taken over without any step.

The old card comes from HACS (``/hacsfiles``) or the Marketplace
(``/local/community``); the integration is added, the old entry is updated or
removed while it runs, Home Assistant restarts, the integration is reloaded,
disabled and removed. YAML and the administrator's own copies are never edited.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ha_frigate_privacy import frontend as card
from custom_components.ha_frigate_privacy.const import CARD_URL, DOMAIN, PANEL_URL_PATH, VERSION
from tests_ha.test_frontend import _setup

OWN = f"{CARD_URL}?v={VERSION}"
HACS = "/hacsfiles/ha-frigate-privacy/ha-frigate-privacy.js?hacstag=1181417"
COMMUNITY = "/local/community/ha-frigate-privacy/ha-frigate-privacy.js"
MARKETPLACE = f"{COMMUNITY}?v=1181-4.1.7"
BUNDLED_NAME = "/hacsfiles/ha-frigate-privacy/ha-frigate-privacy-card.js"
UNRELATED = "/hacsfiles/other-card/other-card.js"
# First lines as released: tag v4.1.7 kept the header of 4.1.3.
OLD_HEADER = "/* HA Tools split — ha-frigate-privacy v4.1.3 (2026-05-12) — single-tool standalone repo */"
NEW_HEADER = "/* Frigate Privacy v{} — integration-owned Home Assistant card */"
OLD_ON_DISK = f"{COMMUNITY}?v=4.1.3"


@pytest.fixture(autouse=True)
def config_dir(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)


@pytest.fixture(autouse=True)
def fast_reconcile(monkeypatch):
    # raising=False: the same tests also run against code without a follower.
    monkeypatch.setattr(card, "RECONCILE_DELAY", 0, raising=False)


def _download(hass, header, name="ha-frigate-privacy.js"):
    """Write or remove the Dashboard download, as HACS and the Marketplace do."""
    path = Path(hass.config.path("www", "community", "ha-frigate-privacy", name))
    if header is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{header}\n(function() {{}})();\n", encoding="utf-8")


def _newer():
    major, minor, patch_ = (int(part) for part in VERSION.split("."))
    return f"{major}.{minor}.{patch_ + 1}"


def _stored(hass_storage, *items):
    hass_storage["lovelace_resources"] = {
        "version": 1, "minor_version": 1, "key": "lovelace_resources",
        "data": {"items": [{"id": item_id, "type": "module", "url": url} for item_id, url in items]}}


def _items(hass):
    return [(item["id"], item["url"]) for item in hass.data["lovelace"].resources.async_items()]


def _urls(hass):
    return [url for _, url in _items(hass)]


def _extra_modules(hass):
    extra = hass.data.get(frontend.DATA_EXTRA_MODULE_URL)
    return [url for url in (getattr(extra, "urls", extra) or ()) if "frigate-privacy" in url]


def _panel_module(hass):
    panel = hass.data.get(frontend.DATA_PANELS, {}).get(PANEL_URL_PATH)
    return panel and panel.config["_panel_custom"]["module_url"]


async def _settle(hass):
    # The reconcile runs as a background task after the change notification.
    for _ in range(3):
        await hass.async_block_till_done(wait_background_tasks=True)


async def _remove_old_entry(hass):
    """Uninstall in HACS or the Marketplace: files first, then its resources."""
    _download(hass, None)
    resources = hass.data["lovelace"].resources
    for item in list(resources.async_items()):
        if item["url"].startswith(("/hacsfiles/ha-frigate-privacy/", "/local/community/ha-frigate-privacy/")):
            await resources.async_delete_item(item["id"])
    await _settle(hass)


@pytest.mark.parametrize("old", [HACS, MARKETPLACE])
async def test_removing_the_old_card_while_running_keeps_a_card(hass, hass_storage, old):
    """Defect 1: no card resource was left until the next restart."""
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("old", old), ("other", UNRELATED))
    await _setup(hass)
    await _remove_old_entry(hass)
    assert sorted(_urls(hass)) == sorted([OWN, UNRELATED])
    assert _panel_module(hass) == OWN


@pytest.mark.parametrize("old", [HACS, MARKETPLACE])
async def test_adding_the_integration_takes_over_the_old_card(hass, hass_storage, old):
    """Defect 2: dashboards stayed on 4.1.7. The resource now changes in place, with its ID."""
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("old", old), ("other", UNRELATED))
    await _setup(hass)
    assert _items(hass) == [("old", OWN), ("other", UNRELATED)]
    assert _panel_module(hass) == OWN, "panel and dashboards import the same module"
    assert _extra_modules(hass) == []


async def test_old_card_under_the_bundled_file_name_is_taken_over(hass, hass_storage):
    _download(hass, OLD_HEADER, "ha-frigate-privacy-card.js")
    _stored(hass_storage, ("old", BUNDLED_NAME))
    entry = await _setup(hass)
    assert _items(hass) == [("old", OWN)]
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert _items(hass) == [("old", "/local/community/ha-frigate-privacy/ha-frigate-privacy-card.js?v=4.1.3")]


@pytest.mark.parametrize("old", [HACS, MARKETPLACE])
async def test_both_resources_collapse_to_one(hass, hass_storage, old):
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("own", f"{CARD_URL}?v=6.9.1"), ("old", old))
    await _setup(hass)
    assert _items(hass) == [("own", OWN)]


@pytest.mark.parametrize("old", [HACS, MARKETPLACE])
async def test_updating_the_old_entry_keeps_one_card(hass, hass_storage, old):
    """The old entry is updated while the integration runs; it adds its resource again."""
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("old", old))
    await _setup(hass)
    resources = hass.data["lovelace"].resources
    # The same version as the integration: the integration's copy keeps serving.
    _download(hass, NEW_HEADER.format(VERSION))
    await resources.async_create_item({"res_type": "module", "url": old})
    await _settle(hass)
    assert _items(hass) == [("old", OWN)]
    # A newer one: its copy serves the dashboards and the panel.
    _download(hass, NEW_HEADER.format(_newer()))
    await resources.async_create_item({"res_type": "module", "url": f"{old}2"})
    await _settle(hass)
    assert _urls(hass) == [f"{old}2"]
    assert _panel_module(hass) == f"{old}2"
    # Removed: the integration's copy is back at once.
    await _remove_old_entry(hass)
    assert _urls(hass) == [OWN]
    assert _panel_module(hass) == OWN


@pytest.mark.parametrize("old", [HACS, MARKETPLACE])
async def test_old_entry_updated_first_then_integration_added_then_old_entry_removed(hass, hass_storage, old):
    """The Marketplace offers this release as an update of the old card; the user takes it first."""
    _download(hass, NEW_HEADER.format(VERSION))
    _stored(hass_storage, ("old", old), ("other", UNRELATED))
    await _setup(hass)
    assert _items(hass) == [("old", OWN), ("other", UNRELATED)]
    assert _panel_module(hass) == OWN
    await _remove_old_entry(hass)
    assert _items(hass) == [("old", OWN), ("other", UNRELATED)]
    assert _panel_module(hass) == OWN


async def test_newer_download_never_uses_a_resource_of_a_missing_file(hass, hass_storage):
    _download(hass, NEW_HEADER.format(_newer()))
    _stored(hass_storage, ("stale", BUNDLED_NAME))
    await _setup(hass)
    assert _items(hass) == [("stale", f"{COMMUNITY}?v={_newer()}")]


async def test_restart_and_reload_keep_the_taken_over_card(hass, hass_storage):
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("old", OWN))  # as stored after the takeover, before a restart
    entry = await _setup(hass)
    assert _items(hass) == [("old", OWN)]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    assert _items(hass) == [("old", OWN)]
    assert _panel_module(hass) == OWN
    # The old entry can still be removed after the reload.
    await _remove_old_entry(hass)
    assert _items(hass) == [("old", OWN)]


async def test_disabling_hands_the_card_back_and_enabling_takes_it_over(hass, hass_storage):
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("old", HACS))
    entry = await _setup(hass)
    assert await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await _settle(hass)
    assert _items(hass) == [("old", OLD_ON_DISK)]
    assert _panel_module(hass) is None
    assert await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    await _settle(hass)
    assert _items(hass) == [("old", OWN)]


@pytest.mark.parametrize("hacs", [True, False])
async def test_removing_the_integration_hands_the_card_back(hass, hass_storage, hacs):
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("old", HACS), ("other", UNRELATED))
    entry = await _setup(hass)
    if hacs:
        hass.config.components.add("hacs")
    assert await hass.config_entries.async_remove(entry.entry_id)
    await _settle(hass)
    back = "/hacsfiles/ha-frigate-privacy/ha-frigate-privacy.js?v=4.1.3" if hacs else OLD_ON_DISK
    assert _items(hass) == [("old", back), ("other", UNRELATED)]
    assert card.OWNERSHIP_KEY not in hass_storage


async def test_removing_the_integration_without_the_old_card_removes_only_its_resource(hass, hass_storage):
    _stored(hass_storage, ("switched", OWN), ("other", UNRELATED))
    entry = await _setup(hass)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await _settle(hass)
    assert _items(hass) == [("other", UNRELATED)]


async def test_removing_an_entry_whose_setup_failed_leaves_nothing_behind(hass, hass_storage):
    _stored(hass_storage, ("other", UNRELATED))
    assert await async_setup_component(hass, "lovelace", {})
    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    with patch.object(hass.config_entries, "async_forward_entry_setups", AsyncMock(side_effect=RuntimeError("no"))):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert await hass.config_entries.async_remove(entry.entry_id)
    await _settle(hass)
    assert _items(hass) == [("other", UNRELATED)]
    assert _panel_module(hass) is None
    # Stop what this deliberately broken setup started; no unload does it.
    bucket = hass.data[DOMAIN]
    await bucket["scheduler"].async_stop()
    await bucket["restart_guard"].async_stop()
    await bucket["hard_stop"].async_unload()
    await bucket["channels"].async_stop()
    await bucket["notifications"].async_stop()


async def test_failed_start_still_serves_the_stored_card(hass, hass_storage, hass_client):
    """After a restart the resource is stored already; without the file dashboards would only show an error."""
    _stored(hass_storage, ("old", OWN))
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "lovelace", {})
    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    with patch("custom_components.ha_frigate_privacy.FrigatePrivacyStorage.async_load",
               AsyncMock(side_effect=RuntimeError("disk"))):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    client = await hass_client()
    assert (await client.get(OWN)).status == 200


async def test_resource_deleted_meanwhile_is_skipped(hass, hass_storage):
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("a", HACS), ("b", MARKETPLACE), ("c", OWN))
    assert await async_setup_component(hass, "lovelace", {})
    resources = hass.data["lovelace"].resources
    await resources.async_get_info()
    delete, raced = resources.async_delete_item, []

    async def race(item_id):
        if not raced:
            raced.append("b")
            await delete("b")
        await delete(item_id)

    with patch.object(resources, "async_delete_item", race):
        entry = await _setup(hass)
    assert raced and entry.state is ConfigEntryState.LOADED
    assert _items(hass) == [("c", OWN)]


async def test_resource_deleted_just_before_the_switch_is_replaced(hass, hass_storage):
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("a", HACS))
    assert await async_setup_component(hass, "lovelace", {})
    resources = hass.data["lovelace"].resources
    await resources.async_get_info()
    update = resources.async_update_item

    async def race(item_id, changes):
        await resources.async_delete_item(item_id)
        return await update(item_id, changes)

    with patch.object(resources, "async_update_item", race):
        entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert _urls(hass) == [OWN]


@pytest.mark.parametrize(("version", "numbers"), [("6.12.0b1", (6, 12, 0)), ("6.12.0", (6, 12, 0)), ("dev", ())])
async def test_any_version_text_starts(hass, hass_storage, monkeypatch, version, numbers):
    monkeypatch.setattr(card, "VERSION", version)
    _download(hass, OLD_HEADER)
    _stored(hass_storage, ("old", HACS))
    assert card._own_version() == numbers
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    if numbers:
        assert _items(hass) == [("old", f"{CARD_URL}?v={version}")]


async def test_a_copy_at_another_path_is_left_to_the_administrator(hass, hass_storage):
    manual = "/local/my-cards/ha-frigate-privacy.js"
    _stored(hass_storage, ("manual", manual))
    entry = await _setup(hass)
    assert _items(hass) == [("manual", manual)], "nothing is added next to the administrator's copy"
    assert _panel_module(hass) == OWN
    assert _extra_modules(hass) == []
    assert await hass.config_entries.async_remove(entry.entry_id)
    await _settle(hass)
    assert _items(hass) == [("manual", manual)]


async def test_failed_resource_cleanup_does_not_block_unload(hass):
    entry = await _setup(hass)
    resources = hass.data["lovelace"].resources
    with patch.object(resources, "async_delete_item", AsyncMock(side_effect=OSError("disk"))):
        assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)
    assert _urls(hass) == [OWN]
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _urls(hass) == []


async def _yaml(hass, *urls):
    assert await async_setup_component(hass, "lovelace", {"lovelace": {
        "mode": "yaml", "resources": [{"url": url, "type": "module"} for url in urls]}})


@pytest.mark.parametrize("listed", [(), (COMMUNITY,), (HACS,)])
async def test_yaml_is_not_edited_and_an_old_card_does_not_win(hass, listed):
    if listed:
        _download(hass, OLD_HEADER)
    await _yaml(hass, *listed)
    entry = await _setup(hass)
    assert _extra_modules(hass) == [OWN] and _panel_module(hass) == OWN
    _download(hass, None)
    async_fire_time_changed(hass, dt_util.utcnow() + card.YAML_RECHECK_INTERVAL)
    await _settle(hass)
    assert _extra_modules(hass) == [OWN], "removing the old card changes nothing"
    assert _urls_yaml(hass) == list(listed)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await _settle(hass)
    assert _extra_modules(hass) == []
    assert _urls_yaml(hass) == list(listed)


def _urls_yaml(hass):
    return [item["url"] for item in hass.data["lovelace"].resources.async_items()]


async def test_yaml_newer_download_is_followed_on_disk(hass):
    _download(hass, NEW_HEADER.format(_newer()))
    await _yaml(hass, COMMUNITY)
    await _setup(hass)
    assert _extra_modules(hass) == [] and _panel_module(hass) == COMMUNITY
    _download(hass, None)
    async_fire_time_changed(hass, dt_util.utcnow() + card.YAML_RECHECK_INTERVAL)
    await _settle(hass)
    assert _extra_modules(hass) == [OWN] and _panel_module(hass) == OWN


@pytest.mark.parametrize("url", [OWN, "/local/my-cards/ha-frigate-privacy.js"])
async def test_yaml_listed_copy_gets_no_second_module(hass, url):
    path = Path(hass.config.path("www", "my-cards", "ha-frigate-privacy.js"))
    path.parent.mkdir(parents=True)
    path.write_text("// mine")
    await _yaml(hass, url)
    await _setup(hass)
    assert _extra_modules(hass) == []
    assert _panel_module(hass) == OWN
