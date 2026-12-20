"""Non-administrators are refused by every websocket command and service."""

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from pytest_homeassistant_custom_component.common import MockUser

from custom_components.ha_frigate_privacy import _async_register_services
from custom_components.ha_frigate_privacy.const import DOMAIN
from custom_components.ha_frigate_privacy.websocket_api import async_register_commands

# One minimal schema-valid message per registered command (schema runs before the admin gate).
WS_MESSAGES = [
    {"type": f"{DOMAIN}/list_cameras"},
    {"type": f"{DOMAIN}/get_schedules"},
    {"type": f"{DOMAIN}/set_schedule", "action": "clear"},
    {"type": f"{DOMAIN}/pause_camera", "cameras": ["front_door"], "duration_minutes": 5},
    {"type": f"{DOMAIN}/resume_camera", "cameras": ["front_door"]},
    {"type": f"{DOMAIN}/extend_privacy", "cameras": ["front_door"], "duration_minutes": 5},
    {"type": f"{DOMAIN}/get_state"},
    {"type": f"{DOMAIN}/get_periods", "days": 7},
    {"type": f"{DOMAIN}/test_notification"},
    {"type": f"{DOMAIN}/stop_frigate", "duration_minutes": 5},
    {"type": f"{DOMAIN}/start_frigate"},
    {"type": f"{DOMAIN}/set_household", "enabled": True},
    {"type": f"{DOMAIN}/set_restream_literal", "enabled": True},
    # Household commands refuse non-admins while the administrator's option is off.
    {"type": f"{DOMAIN}/household_pause", "cameras": ["front_door"]},
    {"type": f"{DOMAIN}/household_resume", "cameras": ["front_door"]},
]
# Read-only household view: answers "not allowed" instead of an error.
HOUSEHOLD_READ = {"type": f"{DOMAIN}/household_state"}
SERVICE_DATA = {
    "pause_camera": {"cameras": ["front_door"], "duration_minutes": 5},
    "resume_camera": {"cameras": ["front_door"]},
    "extend_privacy": {"cameras": ["front_door"], "duration_minutes": 5},
    "get_status": {},
    "stop_frigate": {"duration_minutes": 5},
    "start_frigate": {},
}


@pytest.mark.parametrize("message", WS_MESSAGES, ids=lambda m: m["type"].split("/")[1])
async def test_websocket_command_refuses_non_admin(hass: HomeAssistant, hass_ws_client, hass_read_only_access_token, message):
    async_register_commands(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json({"id": 1, **message})
    response = await client.receive_json()
    assert response["success"] is False
    assert response["error"]["code"] == "unauthorized"


def test_every_registered_websocket_command_is_covered():
    import custom_components.ha_frigate_privacy.websocket_api as module
    from unittest.mock import patch
    registered = []
    with patch.object(module.websocket_api, "async_register_command", lambda hass, handler: registered.append(handler)):
        async_register_commands(None)
    assert len(registered) == len(WS_MESSAGES) + 1


async def test_household_state_reveals_nothing_while_the_option_is_off(hass: HomeAssistant, hass_ws_client, hass_read_only_access_token):
    async_register_commands(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json({"id": 1, **HOUSEHOLD_READ})
    response = await client.receive_json()
    assert response["success"] is True
    assert response["result"] == {"allowed": False}


@pytest.mark.parametrize("service", sorted(SERVICE_DATA))
async def test_service_refuses_non_admin(hass: HomeAssistant, service):
    _async_register_services(hass)
    MockUser(name="Owner", is_owner=True).add_to_hass(hass)  # the first user would otherwise become owner
    member = await hass.auth.async_create_user("Household member", group_ids=["system-users"])
    assert not member.is_admin
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, service, SERVICE_DATA[service], blocking=True,
                                       context=Context(user_id=member.id), return_response=service == "get_status")


async def test_service_refuses_user_less_context_without_trusted_automation(hass: HomeAssistant):
    _async_register_services(hass)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, "pause_camera", SERVICE_DATA["pause_camera"], blocking=True, context=Context())
