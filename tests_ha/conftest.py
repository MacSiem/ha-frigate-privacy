"""Home Assistant runtime fixtures for Frigate Privacy."""

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components from this repository."""
    yield


@pytest.fixture(autouse=True)
def no_long_wait(monkeypatch):
    """A Frigate that never answers is not waited for in real time (test_state_table.py waits on its own clock)."""
    from custom_components.ha_frigate_privacy import control
    monkeypatch.setattr(control, "TURN_ON_WAIT", 0, raising=False)


@pytest.fixture(autouse=True)
def consistent_privacy_store(request, hass_storage, monkeypatch):
    """Keep the snapshot on the same backend as HA's mocked Store.

    Native persistence tests supply their own disk-backed Store fixture and
    exercise the production reader without this adapter.
    """
    if request.module.__name__.endswith('test_period_persistence'):
        return
    import json
    from custom_components.ha_frigate_privacy.const import STORAGE_KEY
    from custom_components.ha_frigate_privacy.storage import FrigatePrivacyStorage

    async def read_snapshot(_self):
        envelope = hass_storage.get(STORAGE_KEY)
        if envelope is None:
            return None
        return json.dumps({'key': STORAGE_KEY, **envelope}, sort_keys=True).encode()

    monkeypatch.setattr(FrigatePrivacyStorage, '_read_snapshot', read_snapshot)
