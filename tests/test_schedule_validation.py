"""Ambiguous schedule windows are rejected before any durable write."""

from __future__ import annotations

import asyncio
import types

import pytest

from test_storage_atomicity import _WorkingStore, storage_module

VALID = {
    "id": "evening",
    "days": [1, 2],
    "startHour": 18,
    "startMin": 0,
    "endHour": 20,
    "endMin": 0,
}


def _storage(data=None):
    storage = storage_module.FrigatePrivacyStorage(types.SimpleNamespace())
    storage._store = _WorkingStore(data or {"schedules": [], "paused": {}})
    return storage


@pytest.mark.parametrize(
    "change,code",
    [
        ({"endHour": 18, "endMin": 0}, "schedule_same_start_end"),
        ({"startHour": 0, "startMin": 0, "endHour": 0, "endMin": 0}, "schedule_same_start_end"),
        ({"days": []}, "schedule_no_days"),
        ({"days": [""]}, "schedule_no_days"),
        ({"days": None}, "schedule_no_days"),
    ],
)
@pytest.mark.parametrize("action", ["upsert", "replace_all"])
def test_ambiguous_schedule_is_rejected_without_a_write(change, code, action):
    async def scenario():
        storage = _storage()
        await storage.async_get_state()
        schedule = {**VALID, **change}
        kwargs = (
            {"schedule": schedule}
            if action == "upsert"
            else {"schedules": [VALID | {"id": "ok"}, schedule]}
        )
        with pytest.raises(storage_module.ScheduleValidationError) as caught:
            await storage.async_apply_schedule_operation(
                operation_id="op-1", action=action, **kwargs
            )
        assert caught.value.code == code
        assert storage._store.save_count == 0
        assert await storage.async_get_schedules() == []
        # The rejected request did not consume its operation id.
        result = await storage.async_apply_schedule_operation(
            operation_id="op-1", action="upsert", schedule=VALID
        )
        assert result["schedule"]["days"] == [1, 2]

    asyncio.run(scenario())


def test_direct_upsert_helpers_validate_too():
    async def scenario():
        storage = _storage()
        await storage.async_get_state()
        with pytest.raises(storage_module.ScheduleValidationError):
            await storage.async_upsert_schedule({**VALID, "days": []})
        with pytest.raises(storage_module.ScheduleValidationError):
            await storage.async_replace_schedules([{**VALID, "endHour": 18}])
        assert storage._store.save_count == 0

    asyncio.run(scenario())


def test_valid_and_overnight_windows_are_still_saved():
    async def scenario():
        storage = _storage()
        await storage.async_get_state()
        overnight = {**VALID, "id": "night", "startHour": 22, "endHour": 6}
        await storage.async_apply_schedule_operation(
            operation_id=None, action="replace_all", schedules=[VALID, overnight]
        )
        return await storage.async_get_schedules()

    saved = asyncio.run(scenario())
    assert [item["id"] for item in saved] == ["evening", "night"]


def test_omitted_days_keep_the_documented_weekday_default():
    clean = storage_module.FrigatePrivacyStorage._validated_schedule(
        {key: value for key, value in VALID.items() if key != "days"}
    )
    assert clean["days"] == [1, 2, 3, 4, 5]


def test_previously_saved_ambiguous_schedule_still_loads():
    async def scenario():
        legacy = {**VALID, "endHour": 18, "days": []}
        storage = _storage({"schedules": [legacy], "paused": {}})
        return await storage.async_get_schedules()

    loaded = asyncio.run(scenario())
    assert len(loaded) == 1 and loaded[0]["id"] == "evening"


def test_schedule_targets_are_optional_bounded_and_clean():
    clean = storage_module.FrigatePrivacyStorage._validated_schedule(
        {**VALID, "cameras": ["front", "front", "", 5, "back"], "camera_groups": "not-a-list"})
    assert clean["cameras"] == ["front", "back"]
    assert "camera_groups" not in clean
    assert "cameras" not in storage_module.FrigatePrivacyStorage._validated_schedule(VALID)
    many = storage_module.FrigatePrivacyStorage._validated_schedule(
        {**VALID, "camera_groups": [f"g{i}" for i in range(100)]})
    assert len(many["camera_groups"]) == 64

@pytest.mark.parametrize('operation', ['direct', 'id', 'no_id'])
def test_schedule_limit_rejects_new_without_write_and_allows_edit(operation):
    async def scenario():
        rows = [{**VALID, 'id': f's{i}'} for i in range(256)]
        storage = _storage({'schedules': rows, 'paused': {}})
        before = await storage._read_snapshot()
        for _ in range(2):
            with pytest.raises(ValueError, match='too many schedules'):
                if operation == 'direct':
                    await storage.async_upsert_schedule({**VALID, 'id': 'new'})
                else:
                    await storage.async_apply_schedule_operation(
                        operation_id='limit-op' if operation == 'id' else None,
                        action='upsert', schedule={**VALID, 'id': 'new'})
            assert await storage._read_snapshot() == before
            assert len(await storage.async_get_schedules()) == 256
        updated = {**VALID, 'id': 's0', 'startHour': 17}
        if operation == 'direct':
            await storage.async_upsert_schedule(updated)
        else:
            await storage.async_apply_schedule_operation(
                operation_id='limit-op' if operation == 'id' else None,
                action='upsert', schedule=updated)
        assert (await storage.async_get_schedules())[0]['startHour'] == 17
        assert len(await storage.async_get_schedules()) == 256
    asyncio.run(scenario())


def test_oversized_legacy_state_is_preserved_and_can_be_reduced():
    async def scenario():
        rows = [{**VALID, 'id': f's{i}'} for i in range(258)]
        storage = _storage({'schedules': rows, 'paused': {}})
        assert len(await storage.async_get_schedules()) == 258
        await storage.async_upsert_schedule({**VALID, 'id': 's257', 'startHour': 17})
        assert len(await storage.async_get_schedules()) == 258
        for i in range(3):
            assert await storage.async_delete_schedule(f's{i}')
        await storage.async_upsert_schedule({**VALID, 'id': 'new'})
        ids = {row['id'] for row in await storage.async_get_schedules()}
        assert len(ids) == 256 and 's257' in ids and 'new' in ids
    asyncio.run(scenario())


def test_invalid_candidate_is_rejected_before_save():
    async def scenario():
        storage = _storage()
        before = await storage._read_snapshot()
        for _ in range(2):
            with pytest.raises(storage_module.StorageWriteError):
                await storage.async_set_paused('front', {'phase': 'paused', 'generation': 'bad'})
            assert await storage._read_snapshot() == before
        assert await storage.async_get_paused() == {}
    asyncio.run(scenario())
