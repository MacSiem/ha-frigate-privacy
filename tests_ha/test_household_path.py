"""The card's household path: a non-admin helper toggle drives a trusted automation."""
import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser
from custom_components.ha_frigate_privacy.const import DOMAIN, OPTION_HOUSEHOLD_CAN_PAUSE, STREAM_TYPES
from custom_components.ha_frigate_privacy import _async_require_admin


async def test_non_admin_helper_toggle_runs_only_through_trusted_automation(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=DOMAIN,
                            options={'trusted_actions': ['automation.frigate_privacy_household_toggle']})
    entry.add_to_hass(hass)
    hass.data[DOMAIN] = {'config_entry': entry}
    accepted = []

    async def probe(call):
        await _async_require_admin(hass, call)
        accepted.append((call.data.get('state'), call.context.user_id))
    hass.services.async_register(DOMAIN, 'probe', probe)
    MockUser(name='Owner', is_owner=True).add_to_hass(hass)
    member = await hass.auth.async_create_user('Household member', group_ids=['system-users'])
    assert not member.is_owner and not member.is_admin
    assert await async_setup_component(hass, 'input_boolean', {'input_boolean': {'frigate_privacy': {}}})
    # Same shape as the card's household automation, with the guarded action replaced by a probe.
    assert await async_setup_component(hass, 'automation', {'automation': [{
        'id': 'frigate-privacy-household', 'alias': 'Frigate Privacy household toggle',
        'triggers': [{'trigger': 'state', 'entity_id': 'input_boolean.frigate_privacy', 'to': ['on', 'off']}],
        'actions': [{'action': DOMAIN + '.probe', 'data': {'state': '{{ trigger.to_state.state }}'}}],
        'mode': 'single',
    }]})
    await hass.async_block_till_done()
    assert hass.states.get('automation.frigate_privacy_household_toggle') is not None

    for service in ('turn_on', 'turn_off'):
        await hass.services.async_call('input_boolean', service, {'entity_id': 'input_boolean.frigate_privacy'},
                                       blocking=True, context=Context(user_id=member.id))
        await hass.async_block_till_done()
    assert accepted == [('on', None), ('off', None)]

    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, 'probe', {}, blocking=True, context=Context(user_id=member.id))
    assert len(accepted) == 2, 'a household member cannot call the guarded action directly'


@pytest.fixture
def household_calls(hass: HomeAssistant, monkeypatch):
    """Real actions with the household option on; only the camera work is replaced."""
    import custom_components.ha_frigate_privacy as integration
    from custom_components.ha_frigate_privacy import websocket_api

    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=DOMAIN, options={OPTION_HOUSEHOLD_CAN_PAUSE: True})
    entry.add_to_hass(hass)
    hass.data[DOMAIN] = {"config_entry": entry, "storage": object(), "recovery_ready": True}
    calls = []

    async def pause(hass_, storage, refs, **kwargs):
        calls.append((refs, kwargs["stream_type"], kwargs.get("features")))
        return {"ok": True, "phase": "paused"}

    monkeypatch.setattr(integration, "async_pause_cameras", pause)
    monkeypatch.setattr(integration, "_require_frigate_running", lambda hass_: None)
    monkeypatch.setattr(websocket_api, "_kick_scheduler_watch", lambda hass_: None)
    integration._async_register_services(hass)
    return calls


@pytest.mark.parametrize("scope", [
    {"stream_type": scope} for scope in STREAM_TYPES if scope != "all"
] + [{"features": ["camera"]}])
async def test_household_action_refuses_a_partial_scope(hass, hass_read_only_user, hass_admin_user, household_calls, scope):
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, "pause_camera", {"camera": "bedroom", **scope},
                                       blocking=True, context=Context(user_id=hass_read_only_user.id))
    assert household_calls == []
    await hass.services.async_call(DOMAIN, "pause_camera", {"camera": "bedroom", **scope},
                                   blocking=True, context=Context(user_id=hass_admin_user.id))
    assert len(household_calls) == 1


@pytest.mark.parametrize("scope", [{}, {"stream_type": "all"}])
async def test_household_action_uses_the_full_scope(hass, hass_read_only_user, household_calls, scope):
    await hass.services.async_call(DOMAIN, "pause_camera", {"camera": "bedroom", **scope},
                                   blocking=True, context=Context(user_id=hass_read_only_user.id))
    assert household_calls == [(["bedroom"], "all", None)]


@pytest.mark.parametrize("kind", ["switch", "button"])
async def test_switch_and_button_use_the_full_scope_for_household_members(
    hass, hass_read_only_user, hass_admin_user, household_calls, monkeypatch, kind
):
    from custom_components.ha_frigate_privacy import status
    from custom_components.ha_frigate_privacy.button import FrigatePrivacyTimerButton
    from custom_components.ha_frigate_privacy.switch import FrigatePrivacySwitch

    monkeypatch.setattr(status, "default_scope", lambda hass_, camera_id: "camera")
    entity = (FrigatePrivacySwitch(object(), "bedroom", "Bedroom", "privacy") if kind == "switch"
              else FrigatePrivacyTimerButton(object(), "bedroom", "Bedroom", 15))
    entity.hass = hass
    press = entity.async_turn_on if kind == "switch" else entity.async_press
    entity._context = Context(user_id=hass_read_only_user.id)
    await press()
    entity._context = Context(user_id=hass_admin_user.id)
    await press()
    assert [scope for _, scope, _ in household_calls] == ["all", "camera"]
