"""Action errors reach API callers and automations as the translated message."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.ha_frigate_privacy.const import DOMAIN
from tests_ha.test_frontend import _setup

TRANSLATIONS = Path(__file__).resolve().parents[1] / "custom_components" / DOMAIN / "translations" / "en.json"


def _message(key: str) -> str:
    return json.loads(TRANSLATIONS.read_text(encoding="utf-8"))["exceptions"][key]["message"]


@pytest.mark.parametrize("service", ["stop_frigate", "start_frigate"])
async def test_hard_stop_without_supervisor_returns_translated_message(hass: HomeAssistant, hass_admin_user, service):
    await _setup(hass)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, service, {}, blocking=True, context=Context(user_id=hass_admin_user.id))
    assert err.value.translation_key == "hard_stop_not_supervisor"
    # Home Assistant drops the trailing full stop of a translated exception message.
    assert str(err.value) == _message("hard_stop_not_supervisor").rstrip(".")
