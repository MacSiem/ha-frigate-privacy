"""Real storage methods with isolated, synthetic HA persistence fixtures."""
import asyncio
import importlib.util
import json
import sys
import types
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import pytest

PKG = Path(__file__).resolve().parents[1] / 'custom_components/ha_frigate_privacy'


@pytest.fixture
def storage_module(monkeypatch):
    class CoreState:
        stopping = 'stopping'
    core = types.ModuleType('homeassistant.core')
    core.HomeAssistant = object
    core.CoreState = CoreState
    helper = types.ModuleType('homeassistant.helpers.storage')
    class Store:
        def __init__(self, hass, *args, **kwargs):
            self.hass = hass
            self.saved = None
            self.failure = None
            self.skipped = False
            self.old_hook = False
        async def async_load(self):
            return deepcopy(self.saved)
        async def async_save(self, data):
            if self.skipped:
                return
            try:
                await self._async_write_data(*(['synthetic-path',data] if self.old_hook else [data]))
            except OSError:
                pass
        async def _async_write_data(self, *args, **kwargs):
            if self.failure:
                raise OSError('synthetic IO failure')
            self.saved = deepcopy(args[-1])
    helper.Store = Store
    monkeypatch.setitem(sys.modules,'homeassistant.core',core)
    monkeypatch.setitem(sys.modules,'homeassistant.helpers.storage',helper)
    package = types.ModuleType('period_storage_test')
    package.__path__ = [str(PKG)]
    monkeypatch.setitem(sys.modules,'period_storage_test',package)
    for name in ('const','replay','periods','storage'):
        spec = importlib.util.spec_from_file_location('period_storage_test.'+name,PKG/(name+'.py'))
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules,spec.name,module)
        spec.loader.exec_module(module)
    async def snapshot(self):
        if self._store.saved is None:
            return None
        return json.dumps({'key': module.STORAGE_KEY, 'version': module.STORAGE_VERSION,
                           'data': self._store.saved}, sort_keys=True).encode()
    module.real_read_snapshot = module.FrigatePrivacyStorage._read_snapshot
    monkeypatch.setattr(module.FrigatePrivacyStorage, '_read_snapshot', snapshot)
    return module


def start(generation=1):
    return {'started_at':datetime.now(timezone.utc).isoformat(), 'generation':generation,
            'period_generation':generation, 'phase':'pausing','target_outcomes':{'switch.front_detect':'pending'}}


def test_actual_write_confirmation_stop_skip_swallowed_and_both_hook_shapes(storage_module):
    async def scenario():
        hass = types.SimpleNamespace(state='running')
        store = storage_module._ConfirmedStore(hass,1,'synthetic',private=True,atomic_writes=True)
        for old in (False,True):
            store.old_hook = old
            await store.async_save({'value':old})
            assert store.saved == {'value':old}
        for option in ('failure','skipped'):
            setattr(store,option,True)
            with pytest.raises(storage_module.StorageWriteError):
                await store.async_save({'unexpected':True})
            setattr(store,option,False)
        hass.state = 'stopping'
        with pytest.raises(storage_module.StorageWriteError):
            await store.async_save({'unexpected':True})
    asyncio.run(scenario())


def test_atomic_rollback_restart_and_reads_never_save(storage_module):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        await storage.async_load()
        await storage.async_set_paused('front',start())
        durable = deepcopy(storage._store.saved)
        storage._store.failure = True
        with pytest.raises(storage_module.StorageWriteError):
            await storage.async_transition_paused('front','partial',failed=['switch.front_detect'])
        assert await storage.async_load() == durable
        assert (await storage.async_get_periods())['durability'] == 'save_failed'
        storage._store.failure = False
        await storage.async_set_paused('front',start(3))
        serialized = json.loads(json.dumps(storage._store.saved))
        restarted = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        restarted._store.saved = serialized
        await restarted.async_load()
        before = deepcopy(restarted._store.saved)
        rows = await restarted.async_get_periods()
        assert len(rows['periods']) == 2
        assert await restarted.async_get_periods() == rows
        assert restarted._store.saved == before
        assert 'schedule_operation_filter' in before
    asyncio.run(scenario())


def test_corrupt_future_payload_preserved_while_control_saves(storage_module):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        storage._store.saved = {'privacy_periods':{'schema':99,'opaque':'keep'}, 'unknown':{'keep':True}}
        await storage.async_load()
        await storage.async_set_paused('front',start())
        assert storage._store.saved['privacy_periods'] == {'schema':99,'opaque':'keep'}
        assert storage._store.saved['unknown'] == {'keep':True}
        assert (await storage.async_get_periods())['status'] == 'unsupported'
    asyncio.run(scenario())


def test_legacy_unknown_start_and_generation_remain_unknown_after_terminal_transition(storage_module):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        storage._store.saved = {'paused':{'front':{'phase':'paused','generation':7}}}
        await storage.async_load()
        await storage.async_mark_overridden('front',on_switches=['switch.front_detect'])
        row = (await storage.async_get_periods())['periods'][0]
        assert row['started_at'] is None and row['generation'] is None
        assert row['duration_seconds'] is None and row['verified_restore'] is False
        assert row['end_reason'] == 'manual_override'
    asyncio.run(scenario())


def test_successful_capture_after_a_projection_error_recovers_durability(storage_module, monkeypatch):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        await storage.async_load()
        original = storage_module.capture
        def fail(*args):
            raise ValueError('synthetic capture failure')
        monkeypatch.setattr(storage_module, 'capture', fail)
        await storage.async_set_paused('front',start())
        assert (await storage.async_get_periods())['durability'] == 'capture_failed'
        monkeypatch.setattr(storage_module, 'capture', original)
        await storage.async_transition_paused('front','partial',failed=['switch.front_detect'])
        assert (await storage.async_get_periods())['durability'] == 'confirmed'
        assert (await storage.async_get_periods())['periods']
    asyncio.run(scenario())


def test_first_capture_keeps_unchanged_legacy_camera_and_unknowns(storage_module):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        storage._store.saved = {'paused':{
            'front':{'phase':'paused','generation':7},
            'garden':{'phase':'paused','generation':3},
        }}
        await storage.async_load()
        before = (await storage.async_get_periods())['periods']
        garden_before = next(row for row in before if row['camera_id'] == 'garden')
        await storage.async_mark_overridden('front',on_switches=['switch.front_detect'])
        rows = (await storage.async_get_periods())['periods']
        assert {row['camera_id'] for row in rows} == {'front','garden'}
        garden = next(row for row in rows if row['camera_id'] == 'garden')
        assert garden == garden_before
        assert garden['started_at'] is None and garden['ended_at'] is None
        assert garden['generation'] is None and not garden['verified_restore']
        restarted = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        restarted._store.saved = deepcopy(storage._store.saved)
        await restarted.async_load()
        assert (await restarted.async_get_periods())['periods'] == rows
    asyncio.run(scenario())


def test_channel_override_is_recorded_on_the_terminal_record(storage_module):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        await storage.async_load()
        await storage.async_set_paused('front',{**start(),'phase':'paused','channel_outcomes':{'birdseye':'paused','notifications':'paused'}})
        record = await storage.async_mark_overridden('front',on_switches=[],on_channels=['birdseye'])
        assert record['overridden'] is True and record['active'] is False
        assert record['overridden_channels'] == ['birdseye']
        assert record['channel_outcomes'] == {'birdseye':'overridden','notifications':'paused'}
    asyncio.run(scenario())


def test_running_restore_corruption_and_recovery(storage_module, monkeypatch):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        await storage.async_set_paused('old', start())
        restored = {'paused': {'restored': {'phase': 'paused'}}, 'schedules': [], 'unknown': {'keep': True}}
        storage._store.saved = deepcopy(restored)
        assert 'restored' in await storage.async_get_paused()
        await storage.async_set_paused('new', start())
        assert set(storage._store.saved['paused']) == {'restored', 'new'}
        assert storage._store.saved['unknown'] == {'keep': True}
        corrupt = b'{broken'
        original = storage._read_snapshot
        async def broken(): return corrupt
        monkeypatch.setattr(storage, '_read_snapshot', broken)
        before = deepcopy(storage._store.saved)
        with pytest.raises(storage_module.StorageWriteError):
            await storage.async_set_paused('bad', start())
        assert storage._store.saved == before
        monkeypatch.setattr(storage, '_read_snapshot', original)
        await storage.async_set_paused('recovered', start())
        assert 'recovered' in storage._store.saved['paused']
        storage._store.saved = None
        with pytest.raises(storage_module.StorageWriteError):
            await storage.async_set_paused('missing', start())
        assert storage._store.saved is None
    asyncio.run(scenario())


def test_external_change_during_operation_is_not_overwritten(storage_module, monkeypatch):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        await storage.async_set_paused('old', start())
        original = storage._read_snapshot
        count = 0
        async def changed():
            nonlocal count
            count += 1
            if count == 2:
                storage._store.saved = {'paused': {'restored': {'phase': 'paused'}}}
            return await original()
        monkeypatch.setattr(storage, '_read_snapshot', changed)
        with pytest.raises(storage_module.StorageWriteError):
            await storage.async_set_paused('new', start())
        assert set(storage._store.saved['paused']) == {'restored'}
        monkeypatch.setattr(storage, '_read_snapshot', original)
        assert 'restored' in await storage.async_get_paused()
    asyncio.run(scenario())


def test_real_file_restore_and_corruption(storage_module, tmp_path, monkeypatch):
    async def scenario():
        root = tmp_path / '.storage'
        root.mkdir()
        path = root / storage_module.STORAGE_KEY
        class Hass:
            state = 'running'
            config = types.SimpleNamespace(path=lambda *parts: str(tmp_path.joinpath(*parts)))
            async def async_add_executor_job(self, fn, *args): return fn(*args)
        monkeypatch.setattr(storage_module.FrigatePrivacyStorage, '_read_snapshot', storage_module.real_read_snapshot)
        storage = storage_module.FrigatePrivacyStorage(Hass())
        envelope = {'key': storage_module.STORAGE_KEY, 'version': storage_module.STORAGE_VERSION,
                    'data': {'paused': {'restored': {'phase': 'paused'}}}}
        path.write_text(json.dumps(envelope))
        assert 'restored' in await storage.async_get_paused()
        path.write_bytes(b'{broken')
        with pytest.raises(storage_module.StorageWriteError):
            await storage.async_set_paused('new', start())
        assert path.read_bytes() == b'{broken'
        path.write_text(json.dumps(envelope))
        assert 'restored' in await storage.async_get_paused()
        path.unlink()
        with pytest.raises(storage_module.StorageWriteError):
            await storage.async_load()
    asyncio.run(scenario())


@pytest.mark.parametrize('bad', [
    {'schedules': [{'id': 'bad', 'startHour': 'bad'}]},
    {'schedules': [{'id': 'bad', 'days': {'bad': 1}}]},
    {'paused': {'front': {'channel_set': {'birdseye': 'bad'}}}},
    {'paused': {'front': {'switches': 'bad'}}},
    {'paused': {'front': {'generation': 'bad'}}},
    {'hard_stop': 'bad'},
])
def test_invalid_restored_state_never_commits_partial_cache(storage_module, tmp_path, monkeypatch, bad):
    async def scenario():
        root = tmp_path / '.storage'
        root.mkdir()
        path = root / storage_module.STORAGE_KEY
        class Hass:
            state = 'running'
            config = types.SimpleNamespace(path=lambda *parts: str(tmp_path.joinpath(*parts)))
            async def async_add_executor_job(self, fn, *args): return fn(*args)
        monkeypatch.setattr(storage_module.FrigatePrivacyStorage, '_read_snapshot', storage_module.real_read_snapshot)
        storage = storage_module.FrigatePrivacyStorage(Hass())
        def contents(data):
            return json.dumps({'key': storage_module.STORAGE_KEY, 'version': storage_module.STORAGE_VERSION,
                               'data': data}).encode()
        valid = contents({'schedules': [{'id': 'valid', 'startHour': 12}], 'paused': {}})
        path.write_bytes(valid)
        assert (await storage.async_get_schedules())[0]['id'] == 'valid'
        damaged = contents(bad)
        path.write_bytes(damaged)
        for _ in range(3):
            with pytest.raises(storage_module.StorageWriteError):
                await storage.async_set_paused('new', start())
            assert path.read_bytes() == damaged
        path.write_bytes(valid)
        assert (await storage.async_get_schedules())[0]['id'] == 'valid'
    asyncio.run(scenario())


def test_restore_inside_store_save_before_lower_write(storage_module, monkeypatch):
    async def scenario():
        storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace(state='running'))
        await storage.async_set_paused('old', start())
        original = storage._read_snapshot
        count = 0
        async def changed():
            nonlocal count
            count += 1
            if count == 3:
                storage._store.saved = {'paused': {'restored': {'phase': 'paused'}}}
            return await original()
        monkeypatch.setattr(storage, '_read_snapshot', changed)
        with pytest.raises(storage_module.StorageWriteError):
            await storage.async_set_paused('new', start())
        assert set(storage._store.saved['paused']) == {'restored'}
        monkeypatch.setattr(storage, '_read_snapshot', original)
        assert 'restored' in await storage.async_get_paused()
    asyncio.run(scenario())
