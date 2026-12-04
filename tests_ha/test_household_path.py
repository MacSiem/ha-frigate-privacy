"""The card's household path: a non-admin helper toggle drives a trusted automation."""
import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser
from custom_components.ha_frigate_privacy.const import DOMAIN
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
