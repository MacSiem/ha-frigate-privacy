"""All-camera entities on the Frigate Privacy device, with synthetic HA only."""
import asyncio
import importlib.util
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / 'custom_components/ha_frigate_privacy'


class Unauthorized(Exception):
    pass


@pytest.fixture
def hub(monkeypatch):
    class Entity:
        def __init__(self):
            pass
        def async_on_remove(self, unsub):
            self.removers.append(unsub)
        def async_schedule_update_ha_state(self, force=False):
            self.updates.append(force)
    for modname, clsname in [('homeassistant.helpers.entity', 'Entity'),
                            ('homeassistant.components.switch', 'SwitchEntity'),
                            ('homeassistant.components.button', 'ButtonEntity'),
                            ('homeassistant.components.sensor', 'SensorEntity'),
                            ('homeassistant.components.binary_sensor', 'BinarySensorEntity')]:
        module = types.ModuleType(modname)
        setattr(module, clsname, Entity if clsname == 'Entity' else type(clsname, (Entity,), {}))
        if clsname == 'SensorEntity':
            module.SensorDeviceClass = types.SimpleNamespace(TIMESTAMP='timestamp', ENUM='enum')
            module.SensorStateClass = types.SimpleNamespace(MEASUREMENT='measurement')
        monkeypatch.setitem(sys.modules, modname, module)
    core = types.ModuleType('homeassistant.core')
    core.callback = lambda fn: fn
    core.HomeAssistant = object
    monkeypatch.setitem(sys.modules, 'homeassistant.core', core)
    const = types.ModuleType('homeassistant.const')
    const.EVENT_STATE_CHANGED = 'state_changed'
    monkeypatch.setitem(sys.modules, 'homeassistant.const', const)
    for modname in ('homeassistant.config_entries', 'homeassistant.helpers.entity_platform'):
        module = types.ModuleType(modname)
        module.ConfigEntry = object
        module.AddEntitiesCallback = object
        monkeypatch.setitem(sys.modules, modname, module)

    cameras = []
    control = types.ModuleType('hub_contract.control')
    control.ALL_SUFFIXES = ('_detect', '_recordings')
    control.DISCOVERY_SUFFIXES = ('_detect',)
    control.UNAVAILABLE_STATES = {'unknown', 'unavailable'}
    control.discover_frigate_cameras = lambda hass: [{'camera_id': cid, 'switches': []} for cid in cameras]
    control._is_frigate_entity = lambda hass, entity_id: False
    control._switches_for_base = lambda hass, base, suffixes: [{'entity_id': f'switch.{base}{s}', 'suffix': s} for s in suffixes]
    hard_stop = types.ModuleType('hub_contract.hard_stop')
    hard_stop.get_manager = lambda hass: (getattr(hass, 'data', {}) or {}).get('ha_frigate_privacy', {}).get('hard_stop')
    admin_calls = []

    async def require_admin(hass, call):
        admin_calls.append(call.context)
        if getattr(call.context, 'user_id', None) != 'admin':
            raise Unauthorized()

    package = types.ModuleType('hub_contract'); package.__path__ = [str(PKG)]
    package._async_require_admin = require_admin
    package.async_require_privacy_actor = require_admin
    package.household_allowed = lambda hass: False
    monkeypatch.setitem(sys.modules, 'hub_contract', package)
    monkeypatch.setitem(sys.modules, 'hub_contract.control', control)
    monkeypatch.setitem(sys.modules, 'hub_contract.hard_stop', hard_stop)
    result = {}
    for name in ('const', 'status', 'entity', 'hub_entity', 'switch', 'sensor', 'binary_sensor'):
        spec = importlib.util.spec_from_file_location('hub_contract.' + name, PKG / (name + '.py'))
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, mod)
        spec.loader.exec_module(mod)
        result[name] = mod
    return types.SimpleNamespace(cameras=cameras, admin_calls=admin_calls, **result)


class Bus:
    def __init__(self):
        self.listeners = []
    def async_listen(self, event, cb):
        item = (event, cb); self.listeners.append(item)
        def remove():
            self.listeners.remove(item)
        return remove
    def fire(self, event, data):
        for kind, cb in list(self.listeners):
            if kind == event:
                cb(types.SimpleNamespace(data=data))


class Storage:
    def __init__(self, records=None):
        self.records = records or {}
    async def async_get_paused(self, camera, **kwargs):
        return dict(self.records) if camera is None else self.records.get(camera)


def record(phase='paused', ends_at=None, **extra):
    return {'active': True, 'phase': phase, 'ends_at': ends_at, **extra}


def make_hass(**data):
    calls = []
    async def call(domain, service, payload, **kwargs):
        calls.append((domain, service, payload, kwargs))
    hass = types.SimpleNamespace(bus=Bus(), services=types.SimpleNamespace(async_call=call),
                                 data={'ha_frigate_privacy': {'recovery_ready': True, **data}})
    return hass, calls


def prepare(entity, hass, user='admin'):
    entity.hass = hass
    entity._context = types.SimpleNamespace(user_id=user, id='ctx-' + str(user))
    entity.removers = []
    entity.updates = []
    return entity


def test_hub_entities_use_translation_keys_and_stable_unique_ids(hub):
    storage = Storage()
    entities = [hub.switch.FrigatePrivacyAllCamerasSwitch(storage), hub.sensor.FrigatePrivacyPausedCount(storage),
                hub.sensor.FrigatePrivacyNextEnd(storage), hub.binary_sensor.FrigatePrivacyProblemSensor(storage)]
    assert [entity._attr_unique_id for entity in entities] == [
        'ha_frigate_privacy_all_cameras_privacy', 'ha_frigate_privacy_cameras_paused',
        'ha_frigate_privacy_next_privacy_end', 'ha_frigate_privacy_privacy_problem']
    assert [entity._attr_translation_key for entity in entities] == [
        'all_cameras_privacy', 'cameras_paused', 'next_privacy_end', 'privacy_problem']
    assert all(entity._attr_has_entity_name for entity in entities)
    # Same device as the existing integration-wide entities.
    assert all(entity._attr_device_info == {'identifiers': {('ha_frigate_privacy', 'ha_frigate_privacy')}, 'name': 'Frigate Privacy'}
               for entity in entities)
    assert hub.sensor.FrigatePrivacyOutcome._attr_device_info == entities[0]._attr_device_info
    assert entities[1]._attr_state_class == 'measurement'
    assert entities[2]._attr_device_class == 'timestamp'
    assert entities[3]._attr_device_class == 'problem'


def test_counts_deadline_and_all_switch_follow_durable_records(hub):
    async def scenario():
        hub.cameras[:] = ['front', 'garden', 'yard']
        storage = Storage()
        hass, _ = make_hass()
        switch = prepare(hub.switch.FrigatePrivacyAllCamerasSwitch(storage), hass)
        count = prepare(hub.sensor.FrigatePrivacyPausedCount(storage), hass)
        end = prepare(hub.sensor.FrigatePrivacyNextEnd(storage), hass)
        for entity in (switch, count, end):
            await entity.async_added_to_hass()
        assert switch.is_on is False and count.native_value == 0 and end.native_value is None
        assert count.extra_state_attributes == {'cameras': 3}

        storage.records = {'front': record(ends_at='2030-01-01T12:30:00+00:00'),
                           'garden': record(ends_at='2030-01-01T12:00:00+00:00'),
                           'old': {'active': False, 'phase': 'active', 'ends_at': '2029-01-01T00:00:00+00:00'}}
        hass.bus.fire('ha_frigate_privacy_state_changed', {'camera_id': 'front'})
        assert switch.updates == [True] and count.updates == [True]
        for entity in (switch, count, end):
            await entity.async_update()
        assert count.native_value == 2
        assert end.native_value == datetime(2030, 1, 1, 12, tzinfo=timezone.utc)
        assert switch.is_on is False, 'one camera still records'
        assert switch.extra_state_attributes == {'cameras': 3, 'paused': 2}

        storage.records['yard'] = record()
        await switch.async_update(); await count.async_update(); await end.async_update()
        assert switch.is_on is True and count.native_value == 3
        assert end.native_value == datetime(2030, 1, 1, 12, tzinfo=timezone.utc), 'an untimed pause has no end'

        storage.records['yard'] = record(phase='pausing')
        await switch.async_update(); await count.async_update()
        assert switch.is_on is None, 'unknown while a camera is in transition'
        assert count.native_value == 2

        hass.data['ha_frigate_privacy']['recovery_ready'] = False
        assert not switch.available and not count.available
        for entity in (switch, count, end):
            for remove in entity.removers:
                remove()
        assert not hass.bus.listeners
    asyncio.run(scenario())


def test_all_switch_pauses_only_open_cameras_by_default_scope_with_caller_context(hub):
    async def scenario():
        hub.cameras[:] = ['front', 'garden', 'yard', 'porch']
        storage = Storage({'front': record(ends_at='2030-01-01T12:00:00+00:00')})
        hass, calls = make_hass(default_scopes={'yard': 'detect', 'porch': 'detect'})
        switch = prepare(hub.switch.FrigatePrivacyAllCamerasSwitch(storage), hass)
        await switch.async_turn_on()
        assert [(service, payload) for _, service, payload, _ in calls] == [
            ('pause_camera', {'cameras': ['garden']}),
            ('pause_camera', {'cameras': ['yard', 'porch'], 'stream_type': 'detect'}),
        ], 'the running timer on front is kept; no duration, like the per-camera switch'
        assert all(kwargs == {'blocking': True, 'context': switch._context} for *_, kwargs in calls)
        calls.clear()
        storage.records.update({'garden': record(), 'ghost': record(phase='error')})
        await switch.async_turn_off()
        assert [(service, payload) for _, service, payload, _ in calls] == [
            ('resume_camera', {'cameras': ['front', 'garden', 'ghost']})]
        assert calls[0][3]['context'] is switch._context
    asyncio.run(scenario())


def test_all_switch_refuses_household_members_before_any_action(hub):
    async def scenario():
        hub.cameras[:] = ['front']
        storage = Storage({'garden': record()})
        hass, calls = make_hass()
        switch = prepare(hub.switch.FrigatePrivacyAllCamerasSwitch(storage), hass, user='member')
        with pytest.raises(Unauthorized):
            await switch.async_turn_on()
        with pytest.raises(Unauthorized):
            await switch.async_turn_off()
        assert calls == []
        assert [context.user_id for context in hub.admin_calls] == ['member', 'member']
        # An automation context (no user) is checked by the same trusted-action rule.
        switch._context = None
        with pytest.raises(Unauthorized):
            await switch.async_turn_on()
        assert hub.admin_calls[-1].user_id is None
    asyncio.run(scenario())


def test_all_switch_splits_large_requests_at_the_action_limit(hub):
    async def scenario():
        hub.cameras[:] = [f'cam{index:03d}' for index in range(70)]
        hass, calls = make_hass()
        switch = prepare(hub.switch.FrigatePrivacyAllCamerasSwitch(Storage()), hass)
        await switch.async_turn_on()
        assert [len(payload['cameras']) for _, _, payload, _ in calls] == [64, 6]
    asyncio.run(scenario())


def test_problem_sensor_reports_camera_failures_and_hard_stop_problems(hub):
    async def scenario():
        hub.cameras[:] = ['front', 'garden']
        storage = Storage({'front': record()})
        manager = types.SimpleNamespace(problem=False)
        manager.status = lambda: {'problem': manager.problem, 'phase': 'idle'}
        hass, _ = make_hass(hard_stop=manager)
        problem = prepare(hub.binary_sensor.FrigatePrivacyProblemSensor(storage), hass)
        await problem.async_added_to_hass()
        assert problem.is_on is False
        assert problem.extra_state_attributes == {'cameras': 0, 'hard_stop': False}
        for phase in ('partial', 'error', 'unexpected'):
            storage.records = {'front': record(phase=phase)}
            await problem.async_update()
            assert problem.is_on is True, phase
        storage.records = {'front': record(resume_blocked=True)}
        await problem.async_update()
        assert problem.is_on is True and problem.extra_state_attributes == {'cameras': 1, 'hard_stop': False}
        storage.records = {'front': record(phase='pausing')}
        await problem.async_update()
        assert problem.is_on is False
        manager.problem = True
        assert problem.is_on is True and problem.extra_state_attributes['hard_stop'] is True
        hass.data['ha_frigate_privacy'].pop('hard_stop')
        assert problem.is_on is False
    asyncio.run(scenario())


def test_hub_entities_are_added_once_per_platform_setup(hub):
    async def scenario():
        hub.cameras[:] = ['front']
        storage = Storage()
        hass, _ = make_hass(storage=storage)
        hass.loop = asyncio.get_running_loop()
        hass.states = types.SimpleNamespace(async_entity_ids=lambda domain=None: [])
        entry = types.SimpleNamespace(async_on_unload=lambda fn: None)
        found = {}
        for platform in ('switch', 'sensor', 'binary_sensor'):
            added = []
            await getattr(hub, platform).async_setup_entry(hass, entry, lambda items, *args: added.extend(items))
            found[platform] = sorted(entity._attr_unique_id for entity in added if not getattr(entity, '_camera_id', None))
        assert found['switch'] == ['ha_frigate_privacy_all_cameras_privacy']
        assert found['sensor'] == ['ha_frigate_privacy_cameras_paused', 'ha_frigate_privacy_last_outcome',
                                   'ha_frigate_privacy_next_privacy_end']
        assert found['binary_sensor'] == ['ha_frigate_privacy_privacy_problem']
    asyncio.run(scenario())


def test_icons_cover_every_translated_entity_and_action():
    import json
    import re
    icons = json.loads((PKG / 'icons.json').read_text())
    for lang in ('en', 'pl'):
        translations = json.loads((PKG / 'translations' / f'{lang}.json').read_text())
        for platform, items in translations['entity'].items():
            assert set(items) == set(icons['entity'][platform]), (lang, platform)
    services = re.findall(r'^([a-z_]+):', (PKG / 'services.yaml').read_text(), re.M)
    assert set(icons['services']) == set(services)
    for group in (*icons['entity'].values(), {name: {'default': item['service']} for name, item in icons['services'].items()}):
        for item in group.values():
            assert all(value.startswith('mdi:') for value in [item['default'], *item.get('state', {}).values()])
    # Icons come from icons.json, not from code overrides.
    assert not [path.name for path in PKG.glob('*.py') if '_attr_icon' in path.read_text()]


def test_diagnostics_are_counts_and_flags_without_identifiers(hub, monkeypatch):
    async def scenario():
        hub.cameras[:] = ['bedroom_cam', 'front']
        state = {'paused': {'bedroom_cam': record(phase='partial', ends_at='2030-01-01T12:00:00+00:00', stream_type='main',
                                                  camera_entity_id='camera.bedroom_cam', name='Bedroom', resume_blocked=True)},
                 'schedules': [{'id': 's1', 'label': 'Night at home', 'enabled': True}, {'id': 's2', 'label': 'x', 'enabled': False}],
                 'last_outcome': 'partial'}
        storage = types.SimpleNamespace(async_get_state=lambda: _value(state))
        manager = types.SimpleNamespace(status=lambda: {'phase': 'idle', 'active': False, 'problem': False, 'available': True,
                                                        'allowed': False, 'addon': 'ccab4aaf_frigate', 'addon_name': 'Frigate'})
        hass, _ = make_hass(storage=storage, hard_stop=manager)
        entry = types.SimpleNamespace(version=1, options={'notify_destination': 'notify.mobile_app_phone', 'notify_errors': True,
                                                          'trusted_actions': ['automation.night'], 'hard_stop_addon': 'ccab4aaf_frigate'})
        spec = importlib.util.spec_from_file_location('hub_contract.diagnostics', PKG / 'diagnostics.py')
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
        result = await module.async_get_config_entry_diagnostics(hass, entry)
        assert result['cameras'] == {'discovered': 2, 'active_records': 1, 'by_state': {'error': 1}, 'by_scope': {'main': 1},
                                     'by_source': {'manual': 1}, 'enforced': 0, 'resume_blocked': 1, 'timed': 1}
        assert result['schedules'] == {'total': 2, 'enabled': 1}
        assert result['options']['notify_errors'] is True and result['options']['trusted_actions'] == 1
        assert result['options']['notifications_configured'] is True and result['options']['hard_stop_addon_selected'] is True
        assert result['hard_stop'] == {'phase': 'idle', 'active': False, 'problem': False, 'available': True, 'allowed': False}
        text = repr(result)
        for secret in ('bedroom', 'Bedroom', 'camera.', 'front', 'notify.', 'automation.', 'Night at home', 'ccab4aaf', 'http', '://'):
            assert secret not in text, secret
    asyncio.run(scenario())


async def _value(value):
    return value
