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
    assert len([item for item in entities if item.domain=="switch"])==1
    assert len([item for item in entities if item.domain=="sensor"])==3
    assert len([item for item in entities if item.domain=="select"])==1
    assert len([item for item in entities if item.domain=="binary_sensor"])==2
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
