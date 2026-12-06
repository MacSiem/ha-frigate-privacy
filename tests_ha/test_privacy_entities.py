"""Actual HA registration and entity-service authority, with synthetic targets."""
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest

from custom_components.ha_frigate_privacy.const import DOMAIN
from tests_ha.test_frontend import _setup


async def test_late_camera_adds_native_entities_with_unknown_deadline_and_guarded_actions(hass: HomeAssistant, hass_admin_user):
    # HA assigns owner rights to the first user of an empty auth store.
    # Seed the normal administrator before creating the household member.
    assert hass_admin_user.is_admin
    entry=await _setup(hass)
    source=MockConfigEntry(domain="frigate",data={},unique_id="synthetic-frigate")
    source.add_to_hass(hass)
    registry=er.async_get(hass)
    target=registry.async_get_or_create("switch","frigate",f"{source.entry_id}:switch:synthetic_front_detect",suggested_object_id="synthetic_front_detect",config_entry=source)
    hass.states.async_set(target.entity_id,"on",{"friendly_name":"Synthetic Front Detection"})
    await hass.async_block_till_done()
    entities=er.async_entries_for_config_entry(registry,entry.entry_id)
    own={item.unique_id:item for item in entities}
    assert len([item for item in entities if item.domain=="button"])==3
    # Per camera: switch, 2 sensors, select, 2 binary sensors. Integration-wide:
    # all-cameras switch, last outcome, cameras paused, next end, privacy problem.
    assert len([item for item in entities if item.domain=="switch"])==2
    assert len([item for item in entities if item.domain=="sensor"])==5
    assert len([item for item in entities if item.domain=="select"])==1
    assert len([item for item in entities if item.domain=="binary_sensor"])==3
    deadline=own[f"{DOMAIN}_synthetic_front_privacy_until"]
    assert hass.states.get(deadline.entity_id).state=="unknown"
    assert hass.states.get(own[f"{DOMAIN}_last_outcome"].entity_id).state=="unknown"
    button=own[f"{DOMAIN}_synthetic_front_privacy_15_minutes"]
    assert button.device_id==deadline.device_id
    # P1: the binary sensor is named by translation and lives on the camera device;
    # its unique_id is unchanged from earlier releases.
    active=own[f"{DOMAIN}_synthetic_front_privacy_active"]
    assert active.translation_key=="privacy_active" and active.device_id==deadline.device_id
    assert active.original_name=="Privacy active"
    assert hass.states.get(active.entity_id).attributes["friendly_name"].endswith("Privacy active")
    enforced=own[f"{DOMAIN}_synthetic_front_privacy_enforced"]
    assert enforced.device_id==deadline.device_id and hass.states.get(enforced.entity_id).state=="off"
    state=own[f"{DOMAIN}_synthetic_front_privacy_state"]
    assert hass.states.get(state.entity_id).state=="active"
    assert hass.states.get(state.entity_id).attributes["options"]==["active","pausing","paused","partial","resuming","error","overridden"]
    scope=own[f"{DOMAIN}_synthetic_front_privacy_scope"]
    assert hass.states.get(scope.entity_id).state=="all" and scope.device_id==deadline.device_id
    member=await hass.auth.async_create_user("Synthetic household")
    assert not member.is_admin
    before=await hass.data[DOMAIN]["storage"].async_get_state()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("button","press",{"entity_id":button.entity_id},blocking=True,context=Context(user_id=member.id))
    assert await hass.data[DOMAIN]["storage"].async_get_state()==before
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("select","select_option",{"entity_id":scope.entity_id,"option":"detect"},blocking=True,context=Context(user_id=member.id))
    assert hass.states.get(scope.entity_id).state=="all"
    await hass.services.async_call("select","select_option",{"entity_id":scope.entity_id,"option":"detect"},blocking=True,context=Context(user_id=hass_admin_user.id))
    assert hass.states.get(scope.entity_id).state=="detect"
    status=await hass.services.async_call(DOMAIN,"get_status",{"camera":"synthetic_front"},blocking=True,return_response=True,context=Context(user_id=hass_admin_user.id))
    front=status["cameras"]["synthetic_front"]
    assert front["state"]=="active" and front["enforced"] is False and front["default_scope"]=="detect"
    # Without Frigate config or MQTT no extra channel is ever reported as stopped.
    assert front["channels"] and all(item["status"]!="supported" for item in front["channels"].values())
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN,"get_status",{},blocking=True,return_response=True,context=Context(user_id=member.id))
    # No new entity may duplicate on another ordinary state event.
    hass.states.async_set(target.entity_id,"off")
    await hass.async_block_till_done()
    assert len(er.async_entries_for_config_entry(registry,entry.entry_id))==len(entities)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_default_scope_device_triggers_and_logbook(hass: HomeAssistant, hass_admin_user):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.setup import async_setup_component
    from custom_components.ha_frigate_privacy import device_trigger
    from custom_components.ha_frigate_privacy.const import PUBLIC_EVENTS

    entry=await _setup(hass)
    source=MockConfigEntry(domain="frigate",data={},unique_id="synthetic-frigate")
    source.add_to_hass(hass)
    registry=er.async_get(hass)
    target=registry.async_get_or_create("switch","frigate",f"{source.entry_id}:switch:synthetic_front_detect",suggested_object_id="synthetic_front_detect",config_entry=source)
    hass.states.async_set(target.entity_id,"on")
    await hass.async_block_till_done()
    own={item.unique_id:item for item in er.async_entries_for_config_entry(registry,entry.entry_id)}
    admin=Context(user_id=hass_admin_user.id)
    scope=own[f"{DOMAIN}_synthetic_front_privacy_scope"].entity_id
    await hass.services.async_call("select","select_option",{"entity_id":scope,"option":"detect"},blocking=True,context=admin)
    # The privacy switch and timer buttons use the default scope from the select.
    calls=[]
    async def capture(call):
        calls.append(dict(call.data))
    hass.services.async_register(DOMAIN,"pause_camera",capture)
    await hass.services.async_call("switch","turn_on",{"entity_id":own[f"{DOMAIN}_synthetic_front_privacy"].entity_id},blocking=True,context=admin)
    await hass.services.async_call("button","press",{"entity_id":own[f"{DOMAIN}_synthetic_front_privacy_15_minutes"].entity_id},blocking=True,context=admin)
    assert [item.get("stream_type") for item in calls]==["detect","detect"]
    assert calls[1]["duration_minutes"]==15
    # Device triggers exist only on per-camera devices, not on the hub device.
    devices=dr.async_get(hass)
    def device(identifier):
        # HA 2026.10 deprecates async_get_device; keep older cores working.
        if hasattr(devices,"async_get_device_by_identifier"):
            return devices.async_get_device_by_identifier(identifier,entry.entry_id)
        return devices.async_get_device(identifiers={identifier})
    camera_device=device((DOMAIN,"synthetic_front"))
    hub=device((DOMAIN,DOMAIN))
    triggers=await device_trigger.async_get_triggers(hass,camera_device.id)
    assert sorted(item["type"] for item in triggers)==sorted(PUBLIC_EVENTS)
    assert hub is None or await device_trigger.async_get_triggers(hass,hub.id)==[]
    fired=[]
    hass.services.async_register("test","record",lambda call: fired.append(dict(call.data)))
    assert await async_setup_component(hass,"automation",{"automation":{
        "trigger":{"platform":"device","domain":DOMAIN,"device_id":camera_device.id,"type":"partial"},
        "action":{"service":"test.record","data":{"reason":"{{ trigger.event.data.reason }}"}},
    }})
    await hass.async_block_till_done()
    hass.bus.async_fire(PUBLIC_EVENTS["partial"],{"camera_id":"other","reason":"x"})
    hass.bus.async_fire(PUBLIC_EVENTS["partial"],{"camera_id":"synthetic_front","reason":"profile_changed"})
    await hass.async_block_till_done()
    assert fired==[{"reason":"profile_changed"}]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_integration_wide_entities_count_pauses_and_guard_the_all_cameras_switch(hass: HomeAssistant, hass_admin_user):
    from homeassistant.helpers import device_registry as dr
    from custom_components.ha_frigate_privacy import diagnostics

    entry=await _setup(hass)
    source=MockConfigEntry(domain="frigate",data={},unique_id="synthetic-frigate")
    source.add_to_hass(hass)
    registry=er.async_get(hass)
    for camera in ("synthetic_front","synthetic_yard"):
        target=registry.async_get_or_create("switch","frigate",f"{source.entry_id}:switch:{camera}_detect",suggested_object_id=f"{camera}_detect",config_entry=source)
        hass.states.async_set(target.entity_id,"on")
    await hass.async_block_till_done()
    own={item.unique_id:item for item in er.async_entries_for_config_entry(registry,entry.entry_id)}
    switch=own[f"{DOMAIN}_all_cameras_privacy"]
    count=own[f"{DOMAIN}_cameras_paused"]
    end=own[f"{DOMAIN}_next_privacy_end"]
    problem=own[f"{DOMAIN}_privacy_problem"]
    assert [item.translation_key for item in (switch,count,end,problem)]==["all_cameras_privacy","cameras_paused","next_privacy_end","privacy_problem"]
    hub=own[f"{DOMAIN}_last_outcome"].device_id
    assert {item.device_id for item in (switch,count,end,problem)}=={hub}
    devices=dr.async_get(hass)
    assert (DOMAIN,DOMAIN) in devices.async_get(hub).identifiers
    assert hass.states.get(switch.entity_id).state=="off"
    assert hass.states.get(count.entity_id).state=="0"
    assert hass.states.get(count.entity_id).attributes["state_class"]=="measurement"
    assert hass.states.get(end.entity_id).state=="unknown"
    assert hass.states.get(problem.entity_id).state=="off"
    assert hass.states.get(problem.entity_id).attributes["device_class"]=="problem"
    assert hass.states.get(switch.entity_id).attributes["friendly_name"].endswith("All cameras privacy")
    # A household member cannot use the switch; nothing is planned or stored.
    member=await hass.auth.async_create_user("Synthetic household")
    calls=[]
    async def capture(call):
        calls.append((call.service,dict(call.data),call.context.user_id))
    hass.services.async_register(DOMAIN,"pause_camera",capture)
    hass.services.async_register(DOMAIN,"resume_camera",capture)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch","turn_on",{"entity_id":switch.entity_id},blocking=True,context=Context(user_id=member.id))
    assert calls==[]
    # An administrator: the same guarded pause action, with the caller's context.
    await hass.services.async_call("switch","turn_on",{"entity_id":switch.entity_id},blocking=True,context=Context(user_id=hass_admin_user.id))
    assert calls==[("pause_camera",{"cameras":["synthetic_front","synthetic_yard"]},hass_admin_user.id)]
    # Durable records drive the counts, the next end and the switch.
    storage=hass.data[DOMAIN]["storage"]
    await storage.async_load()
    data=storage._data  # synthetic records, as a pause would persist them
    data["paused"]["synthetic_front"]={"active":True,"phase":"paused","ends_at":"2030-01-01T12:00:00+00:00","stream_type":"all"}
    data["paused"]["synthetic_yard"]={"active":True,"phase":"paused","ends_at":None,"stream_type":"all"}
    hass.bus.async_fire(f"{DOMAIN}_state_changed",{"camera_id":"synthetic_front"})
    await hass.async_block_till_done()
    assert hass.states.get(switch.entity_id).state=="on"
    assert hass.states.get(count.entity_id).state=="2"
    assert hass.states.get(end.entity_id).state=="2030-01-01T12:00:00+00:00"
    calls.clear()
    await hass.services.async_call("switch","turn_off",{"entity_id":switch.entity_id},blocking=True,context=Context(user_id=hass_admin_user.id))
    assert calls==[("resume_camera",{"cameras":["synthetic_front","synthetic_yard"]},hass_admin_user.id)]
    data["paused"]["synthetic_yard"]["phase"]="partial"
    hass.bus.async_fire(f"{DOMAIN}_state_changed",{"camera_id":"synthetic_yard"})
    await hass.async_block_till_done()
    assert hass.states.get(problem.entity_id).state=="on"
    assert hass.states.get(switch.entity_id).state=="unknown"
    report=await diagnostics.async_get_config_entry_diagnostics(hass,entry)
    assert report["cameras"]["active_records"]==2 and report["cameras"]["by_state"]=={"paused":1,"partial":1}
    assert "synthetic" not in repr(report)
    assert await hass.config_entries.async_unload(entry.entry_id)
