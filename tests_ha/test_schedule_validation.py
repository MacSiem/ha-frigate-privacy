"""set_schedule rejects ambiguous windows through the real HA WebSocket API."""
import pytest

from custom_components.ha_frigate_privacy.const import DOMAIN
from tests_ha.test_frontend import _setup

VALID = {'id': 'evening', 'days': [1], 'startHour': 18, 'startMin': 0, 'endHour': 20, 'endMin': 0}


@pytest.mark.parametrize('change,code', [
    ({'endHour': 18}, 'schedule_same_start_end'),
    ({'days': []}, 'schedule_no_days'),
])
async def test_set_schedule_returns_validation_error(hass, hass_ws_client, change, code):
    entry = await _setup(hass)
    client = await hass_ws_client(hass)
    await client.send_json({'id': 1, 'type': DOMAIN + '/set_schedule', 'action': 'upsert',
                            'schedule': {**VALID, **change}, 'operation_id': 'bad-1'})
    response = await client.receive_json()
    assert not response['success']
    assert response['error']['code'] == code
    await client.send_json({'id': 2, 'type': DOMAIN + '/get_schedules'})
    assert (await client.receive_json())['result'] == {'schedules': []}
    await client.send_json({'id': 3, 'type': DOMAIN + '/set_schedule', 'action': 'upsert',
                            'schedule': VALID, 'operation_id': 'good-1'})
    response = await client.receive_json()
    assert response['success'] and response['result']['schedule']['id'] == 'evening'
    assert await hass.config_entries.async_unload(entry.entry_id)
