"""Runtime authorization and recovery-gate checks for HA services."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "ha_frigate_privacy"


def _load_init():
    if "voluptuous" not in sys.modules:
        vol = types.ModuleType("voluptuous")
        vol.Required = lambda key, **_kwargs: key
        vol.Optional = lambda key, **_kwargs: key
        vol.Schema = lambda value: value
        vol.Any = lambda *values: values[0] if values else object
        vol.All = lambda *values: values[0] if values else object
        vol.Length = lambda **_kwargs: object
        vol.Coerce = lambda value: value
        vol.Range = lambda **_kwargs: object
        vol.In = lambda values: values
        sys.modules["voluptuous"] = vol
    components = sys.modules.setdefault(
        "homeassistant.components", types.ModuleType("homeassistant.components")
    )
    components.__path__ = getattr(components, "__path__", [])
    frontend = sys.modules.setdefault(
        "homeassistant.components.frontend",
        types.ModuleType("homeassistant.components.frontend"),
    )
    frontend.add_extra_js_url = lambda *_args, **_kwargs: None
    http = sys.modules.setdefault(
        "homeassistant.components.http",
        types.ModuleType("homeassistant.components.http"),
    )
    http.StaticPathConfig = getattr(http, "StaticPathConfig", object)
    config_entries = sys.modules.setdefault(
        "homeassistant.config_entries",
        types.ModuleType("homeassistant.config_entries"),
    )
    config_entries.ConfigEntry = getattr(config_entries, "ConfigEntry", object)
    ha_const = sys.modules.setdefault(
        "homeassistant.const", types.ModuleType("homeassistant.const")
    )
    ha_const.Platform = types.SimpleNamespace(BINARY_SENSOR="binary_sensor", SWITCH="switch", BUTTON="button", SENSOR="sensor", SELECT="select")
    core = sys.modules.setdefault(
        "homeassistant.core", types.ModuleType("homeassistant.core")
    )
    core.HomeAssistant = getattr(core, "HomeAssistant", object)
    core.ServiceCall = getattr(core, "ServiceCall", object)
    core.SupportsResponse = getattr(
        core, "SupportsResponse", types.SimpleNamespace(NONE="none", OPTIONAL="optional", ONLY="only")
    )
    exceptions = sys.modules.setdefault(
        "homeassistant.exceptions",
        types.ModuleType("homeassistant.exceptions"),
    )

    class Unauthorized(Exception):
        pass

    class HomeAssistantError(Exception):
        def __init__(self, *args, translation_domain=None, translation_key=None, **_kwargs):
            super().__init__(*args)
            self.translation_domain = translation_domain
            self.translation_key = translation_key

    class ServiceValidationError(HomeAssistantError):
        pass

    exceptions.Unauthorized = Unauthorized
    exceptions.HomeAssistantError = HomeAssistantError
    exceptions.ServiceValidationError = ServiceValidationError

    package = types.ModuleType("fpr_service_auth")
    package.__path__ = [str(PKG)]
    sys.modules["fpr_service_auth"] = package

    const_spec = importlib.util.spec_from_file_location(
        "fpr_service_auth.const", PKG / "const.py"
    )
    const_module = importlib.util.module_from_spec(const_spec)
    sys.modules["fpr_service_auth.const"] = const_module
    assert const_spec and const_spec.loader
    const_spec.loader.exec_module(const_module)

    calls = []
    control = types.ModuleType("fpr_service_auth.control")

    async def pause(*args, **kwargs):
        calls.append(("pause", args, kwargs))
        return {"ok": False, "phase": "partial", "results": [{
            "camera_id": "front", "phase": "partial", "paused": False, "reason": "channel_unsupported",
            "operation_id": "op", "target_outcomes": {"switch.front_detect": "paused"},
            "channel_outcomes": {"birdseye": "unsupported"}, "camera_entity_id": "camera.front",
            "restore_snapshot": {"private": True},
        }]}

    async def status(*args, **kwargs):
        calls.append(("status", args, kwargs))
        return {"cameras": {"front": {"state": "active"}}}

    async def resume(*args, **kwargs):
        calls.append(("resume", args, kwargs))

    async def extend(*args, **kwargs):
        calls.append(("extend", args, kwargs))

    control.async_extend_privacy = extend
    control.async_pause_cameras = pause
    control.async_resume_cameras = resume
    control.async_status = status
    control._resolve_camera_ref = lambda _hass, ref: ref
    sys.modules["fpr_service_auth.control"] = control

    scheduler = types.ModuleType("fpr_service_auth.scheduler")
    scheduler.FrigatePrivacyScheduler = object
    sys.modules["fpr_service_auth.scheduler"] = scheduler
    storage = types.ModuleType("fpr_service_auth.storage")
    storage.FrigatePrivacyStorage = object
    sys.modules["fpr_service_auth.storage"] = storage
    websocket = types.ModuleType("fpr_service_auth.websocket_api")
    websocket.async_register_commands = lambda *_args, **_kwargs: None
    websocket._kick_scheduler_watch = lambda *_args, **_kwargs: None
    sys.modules["fpr_service_auth.websocket_api"] = websocket

    frontend_module = types.ModuleType("fpr_service_auth.frontend")
    async def _noop(*_args, **_kwargs):
        return None
    frontend_module.async_register_card = _noop
    frontend_module.async_register_panel = _noop
    frontend_module.async_register_static = _noop
    frontend_module.async_remove_card_resources = _noop
    frontend_module.async_remove_ownership_if_empty = _noop
    frontend_module.async_unregister_card = _noop
    frontend_module.async_unregister_panel = lambda *_args, **_kwargs: None
    sys.modules["fpr_service_auth.frontend"] = frontend_module

    spec = importlib.util.spec_from_file_location(
        "fpr_service_auth.__init__", PKG / "__init__.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["fpr_service_auth.__init__"] = module
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module, const_module, calls, Unauthorized, HomeAssistantError


init_module, const_module, control_calls, Unauthorized, HomeAssistantError = (
    _load_init()
)


class _Services:
    def __init__(self):
        self.handlers = {}
        self.options = {}

    def async_register(self, domain, service, handler, **kwargs):
        self.handlers[(domain, service)] = handler
        self.options[(domain, service)] = kwargs


class _Auth:
    def __init__(self, users):
        self.users = users

    async def async_get_user(self, user_id):
        return self.users.get(user_id)


class _Hass:
    def __init__(self, *, ready, users):
        self.data = {
            const_module.DOMAIN: {
                const_module.DATA_STORAGE: object(),
                const_module.DATA_RECOVERY_READY: ready,
            }
        }
        self.services = _Services()
        self.auth = _Auth(users)


def _call(user_id, **data):
    return types.SimpleNamespace(
        data=data,
        context=types.SimpleNamespace(user_id=user_id),
    )


def test_service_denies_non_admin_and_recovery_pending_before_side_effects():
    async def scenario():
        control_calls.clear()
        users = {
            "member": types.SimpleNamespace(is_admin=False),
            "admin": types.SimpleNamespace(is_admin=True),
        }
        hass = _Hass(ready=False, users=users)
        init_module._async_register_services(hass)
        pause = hass.services.handlers[
            (const_module.DOMAIN, const_module.SERVICE_PAUSE_CAMERA)
        ]

        for call, expected in (
            (_call("member", camera="front"), Unauthorized),
            (_call("missing-user", camera="front"), Unauthorized),
            (_call(None, camera="front"), Unauthorized),
            (_call("admin", camera="front"), HomeAssistantError),
        ):
            try:
                await pause(call)
            except expected:
                pass
            else:
                raise AssertionError(f"{expected.__name__} was not raised")
        return hass

    asyncio.run(scenario())
    assert control_calls == []


def test_authorized_service_propagates_context_and_operation_id():
    async def scenario():
        control_calls.clear()
        hass = _Hass(
            ready=True,
            users={"admin": types.SimpleNamespace(is_admin=True)},
        )
        init_module._async_register_services(hass)
        pause = hass.services.handlers[
            (const_module.DOMAIN, const_module.SERVICE_PAUSE_CAMERA)
        ]
        call = _call(
            "admin",
            camera="front",
            stream_type="all",
            operation_id="pause-service-1",
        )
        await pause(call)
        return call

    call = asyncio.run(scenario())

    assert len(control_calls) == 1
    action, _args, kwargs = control_calls[0]
    assert action == "pause"
    assert kwargs["context"] is call.context
    assert kwargs["operation_id"] == "pause-service-1"
    assert kwargs["source"] == "manual"


def test_extend_service_uses_admin_recovery_and_context_guards():
    async def scenario():
        control_calls.clear()
        hass = _Hass(ready=False, users={'admin':types.SimpleNamespace(is_admin=True), 'member':types.SimpleNamespace(is_admin=False)})
        init_module._async_register_services(hass)
        handler = hass.services.handlers[(const_module.DOMAIN, const_module.SERVICE_EXTEND_PRIVACY)]
        for user, expected in [('member', Unauthorized), (None, Unauthorized), ('admin', HomeAssistantError)]:
            try:
                await handler(_call(user, camera='front', duration_minutes=15))
            except expected:
                pass
            else:
                raise AssertionError('guard bypassed')
        assert control_calls == []
        hass.data[const_module.DOMAIN][const_module.DATA_RECOVERY_READY] = True
        call = _call('admin', cameras=['front'], duration_minutes=15, operation_id='extend-service')
        await handler(call)
        assert control_calls[-1][0] == 'extend'
        assert control_calls[-1][1][2] == ['front']
        assert control_calls[-1][2]['context'] is call.context
        assert control_calls[-1][2]['operation_id'] == 'extend-service'
    asyncio.run(scenario())


def test_extend_service_accepts_only_configured_running_system_context():
    async def scenario():
        control_calls.clear()
        hass = _Hass(ready=True, users={})
        bucket = hass.data[const_module.DOMAIN]
        bucket['config_entry'] = types.SimpleNamespace(options={'trusted_actions':['automation.reviewed']})
        run_context = types.SimpleNamespace(id='active-run')
        script = types.SimpleNamespace(is_running=True, _runs=[types.SimpleNamespace(_context=run_context)])
        automation = types.SimpleNamespace(is_on=True, action_script=script)
        hass.data['automation'] = types.SimpleNamespace(get_entity=lambda entity_id: automation)
        init_module._async_register_services(hass)
        handler = hass.services.handlers[(const_module.DOMAIN, const_module.SERVICE_EXTEND_PRIVACY)]
        call = _call(None, camera='front', duration_minutes=15)
        call.context.id = 'different-run'
        try:
            await handler(call)
        except Unauthorized:
            pass
        else:
            raise AssertionError('unregistered run context accepted')
        assert not control_calls
        call.context.id = 'active-run'
        await handler(call)
        assert control_calls[-1][2]['context'] is call.context
        script.is_running = False
        try:
            await handler(call)
        except Unauthorized:
            pass
        else:
            raise AssertionError('stopped script accepted')
    asyncio.run(scenario())


def test_pause_features_and_optional_response_are_sanitized():
    async def scenario():
        control_calls.clear()
        hass = _Hass(ready=True, users={"admin": types.SimpleNamespace(is_admin=True)})
        init_module._async_register_services(hass)
        key = (const_module.DOMAIN, const_module.SERVICE_PAUSE_CAMERA)
        assert hass.services.options[key]["supports_response"] == init_module.SupportsResponse.OPTIONAL
        pause = hass.services.handlers[key]
        try:
            await pause(_call("admin", camera="front", stream_type="all", features=["birdseye"]))
        except init_module.ServiceValidationError as err:
            # A validation error (HTTP 400, no ERROR log) with a translated message.
            assert err.translation_domain == const_module.DOMAIN
            assert err.translation_key == "stream_type_and_features"
        else:
            raise AssertionError("stream_type and features were both accepted")
        assert control_calls == []
        call = _call("admin", camera="front", features=["birdseye", "detect"])
        call.return_response = True
        response = await pause(call)
        kwargs = control_calls[-1][2]
        assert kwargs["features"] == ["birdseye", "detect"] and kwargs["stream_type"] == "all"
        assert response["ok"] is False and response["phase"] == "partial"
        item = response["results"][0]
        assert item["targets"] == {"switch.front_detect": "paused"}
        assert item["channels"] == {"birdseye": "unsupported"}
        assert "restore_snapshot" not in item and "camera_entity_id" not in item
        no_response = await pause(_call("admin", camera="front"))
        assert no_response is None
        assert "features" not in control_calls[-1][2]
    asyncio.run(scenario())


def test_get_status_is_response_only_and_admin_guarded():
    async def scenario():
        control_calls.clear()
        hass = _Hass(ready=False, users={"admin": types.SimpleNamespace(is_admin=True), "member": types.SimpleNamespace(is_admin=False)})
        init_module._async_register_services(hass)
        key = (const_module.DOMAIN, const_module.SERVICE_GET_STATUS)
        assert hass.services.options[key]["supports_response"] == init_module.SupportsResponse.ONLY
        handler = hass.services.handlers[key]
        for user in ("member", None):
            try:
                await handler(_call(user, camera="front"))
            except Unauthorized:
                pass
            else:
                raise AssertionError("status guard bypassed")
        assert control_calls == []
        result = await handler(_call("admin", cameras=["front"]))
        assert result == {"cameras": {"front": {"state": "active"}}}
        assert control_calls[-1][0] == "status" and control_calls[-1][1][2] == ["front"]
    asyncio.run(scenario())


class _HouseholdStorage:
    def __init__(self, records):
        self.records = records

    async def async_get_paused(self, camera_id):
        return dict(self.records) if camera_id is None else self.records.get(camera_id)


def _household_hass(enabled, records=None):
    users = {
        "member": types.SimpleNamespace(is_admin=False, is_active=True, system_generated=False),
        "inactive": types.SimpleNamespace(is_admin=False, is_active=False, system_generated=False),
        "system": types.SimpleNamespace(is_admin=False, is_active=True, system_generated=True),
    }
    hass = _Hass(ready=True, users=users)
    hass.data[const_module.DOMAIN]["config_entry"] = types.SimpleNamespace(
        options={const_module.OPTION_HOUSEHOLD_CAN_PAUSE: enabled})
    hass.data[const_module.DOMAIN][const_module.DATA_STORAGE] = _HouseholdStorage(records or {})
    init_module._async_register_services(hass)
    return hass


async def _expect(handler, call, error):
    try:
        await handler(call)
    except error:
        return
    raise AssertionError(f"{error.__name__} was not raised")


def test_household_option_allows_only_pause_and_resume():
    async def scenario():
        control_calls.clear()
        handlers = lambda hass, name: hass.services.handlers[(const_module.DOMAIN, name)]
        off = _household_hass(False)
        await _expect(handlers(off, const_module.SERVICE_PAUSE_CAMERA), _call("member", camera="front"), Unauthorized)
        await _expect(handlers(off, const_module.SERVICE_RESUME_CAMERA), _call("member", camera="front"), Unauthorized)
        assert control_calls == []

        on = _household_hass(True)
        # The double confirms only a part: a member is told so, never left with silence.
        await _expect(handlers(on, const_module.SERVICE_PAUSE_CAMERA),
                      _call("member", camera="front", duration_minutes=30), HomeAssistantError)
        await handlers(on, const_module.SERVICE_RESUME_CAMERA)(_call("member", camera="front"))
        assert [item[0] for item in control_calls] == ["pause", "resume"]
        assert control_calls[0][2]["context"].user_id == "member"
        control_calls.clear()
        # Everything else stays admin-only, and so do advanced feature combos.
        for name, call in (
            (const_module.SERVICE_PAUSE_CAMERA, _call("member", camera="front", features=["recordings"])),
            (const_module.SERVICE_EXTEND_PRIVACY, _call("member", camera="front", duration_minutes=5)),
            (const_module.SERVICE_GET_STATUS, _call("member")),
            (const_module.SERVICE_STOP_FRIGATE, _call("member")),
            (const_module.SERVICE_PAUSE_CAMERA, _call("inactive", camera="front")),
            (const_module.SERVICE_PAUSE_CAMERA, _call("system", camera="front")),
            (const_module.SERVICE_PAUSE_CAMERA, _call(None, camera="front")),
        ):
            await _expect(handlers(on, name), call, Unauthorized)
        assert control_calls == []

    asyncio.run(scenario())


def test_household_cannot_end_a_schedule_window():
    async def scenario():
        control_calls.clear()
        hass = _household_hass(True, {"front": {"source": "schedule", "phase": "paused"},
                                      "back": {"source": "manual", "phase": "paused"}})
        resume = hass.services.handlers[(const_module.DOMAIN, const_module.SERVICE_RESUME_CAMERA)]
        try:
            await resume(_call("member", camera="front"))
        except HomeAssistantError as err:
            assert err.translation_key == "household_schedule_active"
        else:
            raise AssertionError("schedule window was ended by a household member")
        try:
            await resume(_call("member"))  # "all" includes the scheduled camera
        except HomeAssistantError as err:
            assert err.translation_key == "household_schedule_active"
        else:
            raise AssertionError("resume-all ended a schedule window")
        await resume(_call("member", camera="back"))
        assert [item[0] for item in control_calls] == ["resume"]

    asyncio.run(scenario())
