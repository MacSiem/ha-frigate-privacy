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
