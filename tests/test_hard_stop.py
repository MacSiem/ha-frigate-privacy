"""Opt-in hard stop of the Frigate add-on through the Supervisor.

Home Assistant services and the Supervisor are mocked: ``hassio.addon_stop`` /
``hassio.addon_start`` change a fake add-on state that the manager reads back.
Nothing here talks to a real Supervisor or Home Assistant instance.
"""

from __future__ import annotations

import asyncio
import sys
import types
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


auth = init_module = const = hard_stop = ServiceValidationError = HomeAssistantError = None


def _load_fixture() -> None:
    """Load lazily: the shared service fixture installs minimal homeassistant
    stubs, which must not shadow other test modules during collection."""
    global auth, init_module, const, hard_stop, ServiceValidationError, HomeAssistantError
    if auth is not None:
        return
    # Reuse the service fixture under its own package name, so its stubbed
    # control module never replaces the one test_service_auth_runtime uses.
    path = ROOT / "tests" / "test_service_auth_runtime.py"
    module = types.ModuleType("fpr_hard_stop_auth_fixture")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    source = path.read_text(encoding="utf-8").replace("fpr_service_auth", "fpr_hard_stop_service")
    exec(compile(source, str(path), "exec"), module.__dict__)  # noqa: S102 - repository test source
    auth = module
    init_module = auth.init_module
    const = auth.const_module
    hard_stop = sys.modules[init_module.HardStopManager.__module__]
    ServiceValidationError = init_module.ServiceValidationError
    HomeAssistantError = init_module.HomeAssistantError


SLUG = "ccab4aaf_frigate-fa"
T0 = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _fast_readback(monkeypatch):
    _load_fixture()
    monkeypatch.setattr(hard_stop, "VERIFY_DELAY", 0)
    monkeypatch.setattr(hard_stop, "VERIFY_ATTEMPTS", 3)
    monkeypatch.setattr(hard_stop, "START_RETRY_DELAY", 3600)
    monkeypatch.setattr(hard_stop, "RECONCILE_INTERVAL", 3600)


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


class Supervisor:
    """Fake Supervisor: add-on list, state readback and stop/start effects."""

    def __init__(self, addons=None, state="started", stop_state="stopped"):
        self.addons = addons if addons is not None else [
            {"slug": SLUG, "name": "Frigate (Full Access)", "state": state},
            {"slug": "core_mosquitto", "name": "Mosquitto broker", "state": "started"},
        ]
        self.states = {item["slug"]: item.get("state", "started") for item in self.addons}
        self.ignore: set[str] = set()
        self.fail: set[str] = set()
        self.stop_state = stop_state
        self.reads = 0

    async def state(self, slug):
        self.reads += 1
        return self.states.get(slug)

    def handle(self, service, slug):
        if service in self.fail:
            raise RuntimeError("supervisor refused")
        if service in self.ignore:
            return
        self.states[slug] = self.stop_state if service == "addon_stop" else "started"


class Services:
    def __init__(self, supervisor):
        self.supervisor = supervisor
        self.calls = []
        self.handlers = {}
        self.options = {}

    def async_register(self, domain, service, handler, **kwargs):
        self.handlers[(domain, service)] = handler
        self.options[(domain, service)] = kwargs

    async def async_call(self, domain, service, data, *, blocking=False, context=None, **_kwargs):
        self.calls.append((domain, service, deepcopy(data)))
        if domain == "hassio":
            self.supervisor.handle(service, data["addon"])


class Bus:
    def __init__(self):
        self.events = []

    def async_fire(self, event_type, data=None):
        self.events.append((event_type, deepcopy(data or {})))

    def of(self, event_type):
        return [data for kind, data in self.events if kind == event_type]


class Storage:
    def __init__(self, record=None):
        self.record = deepcopy(record)
        self.saved = []

    async def async_get_hard_stop(self):
        return deepcopy(self.record)

    async def async_set_hard_stop(self, record):
        self.record = deepcopy(record)
        self.saved.append(record.get("phase"))


class Auth:
    async def async_get_user(self, user_id):
        return types.SimpleNamespace(is_admin=True) if user_id == "admin" else None


def _setup(*, supervisor_install=True, options=None, supervisor=None, record=None, clock=None):
    supervisor = supervisor or Supervisor()
    hass = types.SimpleNamespace()
    hass.config = types.SimpleNamespace(components={"hassio"} if supervisor_install else set(), language="en")
    hass.services = Services(supervisor)
    hass.bus = Bus()
    hass.auth = Auth()
    hass.is_running = True
    storage = Storage(record)
    entry = types.SimpleNamespace(options={} if options is None else options)
    manager = hard_stop.HardStopManager(
        hass, storage, entry,
        addon_state=supervisor.state,
        installed_addons=lambda: supervisor.addons,
        now=clock or Clock(),
    )
    hass.data = {const.DOMAIN: {
        const.DATA_STORAGE: object(), const.DATA_RECOVERY_READY: True,
        const.DATA_HARD_STOP: manager, "config_entry": entry,
    }}
    init_module._async_register_services(hass)
    return hass, manager, storage, supervisor


def _call(**data):
    return types.SimpleNamespace(data=data, context=types.SimpleNamespace(user_id="admin"), return_response=False)


def _handler(hass, service):
    return hass.services.handlers[(const.DOMAIN, service)]


def _hassio_calls(hass):
    return [call for call in hass.services.calls if call[0] == "hassio"]


ENABLED = {"hard_stop_enabled": True}


def test_frigate_addon_slugs_are_recognised_and_proxy_is_not():
    for slug in ("ccab4aaf_frigate", "ccab4aaf_frigate-fa", "ccab4aaf_frigate-beta",
                 "ccab4aaf_frigate-fa-beta", "local_frigate", "a0d7b954_frigate-nvr"):
        assert hard_stop.is_frigate_addon_slug(slug), slug
    for slug in ("ccab4aaf_frigate-proxy", "core_mosquitto", "frigate", "ccab4aaf_notfrigate", None):
        assert not hard_stop.is_frigate_addon_slug(slug), slug


def test_unavailable_install_hides_capability_and_refuses_without_supervisor_calls():
    async def scenario():
        # Docker / Core install: no hassio component.
        hass, manager, storage, _ = _setup(supervisor_install=False, options=ENABLED)
        status = manager.status()
        assert status["available"] is False and status["allowed"] is False
        assert status["unavailable_reason"] == "not_supervisor"
        with pytest.raises(ServiceValidationError) as err:
            await _handler(hass, "stop_frigate")(_call(duration_minutes=30))
        assert err.value.translation_key == "hard_stop_not_supervisor"
        with pytest.raises(ServiceValidationError) as err:
            await _handler(hass, "start_frigate")(_call())
        assert err.value.translation_key == "hard_stop_not_supervisor"
        # Supervisor install, but Frigate runs elsewhere (no Frigate add-on).
        hass2, manager2, _, _ = _setup(options=ENABLED, supervisor=Supervisor(addons=[
            {"slug": "core_mosquitto", "name": "Mosquitto", "state": "started"},
            {"slug": "ccab4aaf_frigate-proxy", "name": "Frigate Proxy", "state": "started"},
        ]))
        assert manager2.status()["unavailable_reason"] == "no_frigate_addon"
        with pytest.raises(ServiceValidationError) as err:
            await _handler(hass2, "stop_frigate")(_call())
        assert err.value.translation_key == "hard_stop_no_frigate_addon"
        assert not _hassio_calls(hass) and not _hassio_calls(hass2)
        assert storage.saved == []
    asyncio.run(scenario())


def test_opt_in_off_and_unselected_addon_refuse():
    async def scenario():
        hass, manager, storage, _ = _setup(options={})
        assert manager.status()["available"] is True and manager.status()["allowed"] is False
        with pytest.raises(ServiceValidationError) as err:
            await _handler(hass, "stop_frigate")(_call())
        assert err.value.translation_key == "hard_stop_disabled"
        with pytest.raises(ServiceValidationError) as err:
            await _handler(hass, "start_frigate")(_call())
        assert err.value.translation_key == "hard_stop_disabled"
        two = Supervisor(addons=[{"slug": "ccab4aaf_frigate", "name": "Frigate", "state": "started"},
                                 {"slug": "ccab4aaf_frigate-beta", "name": "Frigate Beta", "state": "started"}])
        hass2, manager2, _, _ = _setup(options=ENABLED, supervisor=two)
        with pytest.raises(ServiceValidationError) as err:
            await _handler(hass2, "stop_frigate")(_call())
        assert err.value.translation_key == "hard_stop_addon_not_selected"
        manager2.entry.options = {**ENABLED, const.OPTION_HARD_STOP_ADDON: "ccab4aaf_frigate-beta"}
        assert manager2.status()["allowed"] is True and manager2.status()["addon"] == "ccab4aaf_frigate-beta"
        assert not _hassio_calls(hass) and not _hassio_calls(hass2) and storage.saved == []
    asyncio.run(scenario())


def test_stop_confirmed_by_supervisor_readback():
    async def scenario():
        hass, manager, storage, supervisor = _setup(options=ENABLED)
        await _handler(hass, "stop_frigate")(_call(duration_minutes=30))
        assert _hassio_calls(hass) == [("hassio", "addon_stop", {"addon": SLUG})]
        # Intent saved before the add-on was touched, then the confirmed phase.
        assert storage.saved[:2] == ["stopping", "stopped"]
        assert storage.record["phase"] == "stopped"
        assert storage.record["ends_at"] == (T0 + timedelta(minutes=30)).isoformat()
        status = manager.status()
        assert status["active"] and status["frigate_stopped"] and not status["problem"]
        assert status["message"] == "Frigate stopped by Frigate Privacy"
        stopped = hass.bus.of(const.EVENT_FRIGATE_STOPPED)
        assert stopped == [{"addon": SLUG, "ends_at": storage.record["ends_at"], "source": "manual"}]
        assert not hass.bus.of(const.EVENT_HARD_STOP_FAILED)
        await manager.async_unload()
    asyncio.run(scenario())


def test_stop_ending_in_supervisor_error_state_is_a_confirmed_stop():
    # Frigate 0.18 exits non-zero on SIGTERM; the Supervisor then reports "error".
    async def scenario():
        hass, manager, storage, supervisor = _setup(options=ENABLED, supervisor=Supervisor(stop_state="error"))
        result = await manager.async_stop(5)
        assert result["ok"] is True and result["addon_state"] == "error"
        assert storage.record["phase"] == "stopped" and storage.record.get("reason") is None
        assert manager.status()["frigate_stopped"] is True and manager.status()["problem"] is False
        assert hass.bus.of(const.EVENT_FRIGATE_STOPPED) and not hass.bus.of(const.EVENT_HARD_STOP_FAILED)
        await _handler(hass, "start_frigate")(_call())
        assert supervisor.states[SLUG] == "started" and storage.record["phase"] == "idle"
        await manager.async_unload()

        # A stop recorded as failed earlier is corrected by readback of the error state.
        supervisor2 = Supervisor(state="error")
        hass2, manager2, storage2, _ = _setup(options=ENABLED, supervisor=supervisor2,
                                              record={"phase": "stop_failed", "addon": SLUG,
                                                      "reason": "stop_not_confirmed"})
        hass2.is_running = False  # load the saved record without running recovery
        await manager2.async_setup()
        await manager2.async_reconcile()
        assert storage2.record["phase"] == "stopped" and storage2.record.get("reason") is None
        await manager2.async_unload()

        # A restart in the middle of a stop that ended in the error state recovers as stopped.
        hass3, manager3, storage3, _ = _setup(options=ENABLED, supervisor=Supervisor(state="error"),
                                              record={"phase": "stopping", "addon": SLUG,
                                                      "ends_at": (T0 + timedelta(minutes=10)).isoformat()})
        hass3.is_running = False
        await manager3.async_setup()
        await manager3.async_recover()
        assert storage3.record["phase"] == "stopped"
        await manager3.async_unload()
    asyncio.run(scenario())


def test_stop_not_confirmed_is_a_visible_failure_never_success():
    async def scenario():
        supervisor = Supervisor()
        supervisor.ignore.add("addon_stop")  # Supervisor accepts, add-on keeps running
        hass, manager, storage, _ = _setup(options=ENABLED, supervisor=supervisor)
        with pytest.raises(HomeAssistantError) as err:
            await _handler(hass, "stop_frigate")(_call())
        assert err.value.translation_key == "hard_stop_stop_not_confirmed"
        assert storage.record["phase"] == "stop_failed"
        assert storage.record["reason"] == "stop_not_confirmed"
        assert storage.record["addon_state"] == "started"
        assert manager.status()["problem"] is True and manager.status()["frigate_stopped"] is False
        assert not hass.bus.of(const.EVENT_FRIGATE_STOPPED)
        assert hass.bus.of(const.EVENT_HARD_STOP_FAILED) == [{
            "action": "stop", "addon": SLUG, "reason": "stop_not_confirmed", "addon_state": "started"}]
        # A Supervisor error is reported the same way, never as a stop.
        failing = Supervisor()
        failing.fail.add("addon_stop")
        hass2, _, storage2, _ = _setup(options=ENABLED, supervisor=failing)
        with pytest.raises(HomeAssistantError):
            await _handler(hass2, "stop_frigate")(_call())
        assert storage2.record["phase"] == "stop_failed" and storage2.record["reason"] == "supervisor_error"
        await manager.async_unload()
    asyncio.run(scenario())


def test_timer_expiry_starts_frigate_and_confirms_it():
    async def scenario():
        clock = Clock()
        hass, manager, storage, supervisor = _setup(options=ENABLED, clock=clock)
        await _handler(hass, "stop_frigate")(_call(duration_minutes=1))
        assert supervisor.states[SLUG] == "stopped"
        # Move the clock to just before the deadline and re-arm the real timer.
        clock.now = T0 + timedelta(minutes=1) - timedelta(seconds=0.05)
        manager._arm_deadline()
        clock.now = T0 + timedelta(minutes=1)
        await asyncio.sleep(0.3)
        assert ("hassio", "addon_start", {"addon": SLUG}) in _hassio_calls(hass)
        assert supervisor.states[SLUG] == "started"
        assert storage.record["phase"] == "idle"
        assert hass.bus.of(const.EVENT_FRIGATE_STARTED) == [{"addon": SLUG, "source": "deadline"}]
        assert manager.status()["active"] is False
        # Scheduler and per-camera work settle briefly after Frigate is back.
        assert manager.blocks_control() is True
        clock.now = clock.now + hard_stop.SETTLE_AFTER_START + timedelta(seconds=1)
        assert manager.blocks_control() is False
        await manager.async_unload()
    asyncio.run(scenario())


def test_replaced_deadline_does_not_start_frigate_early():
    async def scenario():
        clock = Clock()
        hass, manager, storage, _ = _setup(options=ENABLED, clock=clock)
        await _handler(hass, "stop_frigate")(_call(duration_minutes=1))
        await _handler(hass, "stop_frigate")(_call())  # now: until started
        clock.now = T0 + timedelta(minutes=5)
        result = await manager.async_start(source="deadline")
        assert result["ok"] and storage.record["phase"] == "stopped" and storage.record["ends_at"] is None
        assert [call[1] for call in _hassio_calls(hass)] == ["addon_stop"]
        await manager.async_unload()
    asyncio.run(scenario())


def test_restart_recovery_starts_frigate_when_deadline_expired():
    async def scenario():
        record = {"phase": "stopped", "addon": SLUG, "ends_at": (T0 - timedelta(minutes=5)).isoformat(),
                  "stopped_at": (T0 - timedelta(minutes=35)).isoformat()}
        supervisor = Supervisor(state="stopped")
        # Opt-in turned off meanwhile: recovery still never leaves Frigate stopped.
        hass, manager, storage, _ = _setup(options={}, supervisor=supervisor, record=record)
        await manager.async_setup()
        await asyncio.sleep(0)
        await asyncio.gather(*list(manager._tasks))
        assert _hassio_calls(hass) == [("hassio", "addon_start", {"addon": SLUG})]
        assert storage.record["phase"] == "idle"
        assert hass.bus.of(const.EVENT_FRIGATE_STARTED) == [{"addon": SLUG, "source": "deadline"}]
        await manager.async_unload()
    asyncio.run(scenario())


def test_restart_recovery_keeps_future_deadline_and_retries_failed_start():
    async def scenario():
        record = {"phase": "stopped", "addon": SLUG, "ends_at": (T0 + timedelta(minutes=10)).isoformat()}
        hass, manager, _, _ = _setup(options=ENABLED, supervisor=Supervisor(state="stopped"), record=record)
        await manager.async_setup()
        await asyncio.gather(*list(manager._tasks))
        assert not _hassio_calls(hass) and manager.phase == "stopped"
        assert manager._deadline is not None
        await manager.async_unload()

        supervisor = Supervisor(state="stopped")
        supervisor.ignore.add("addon_start")
        hass2, manager2, storage2, _ = _setup(options=ENABLED, supervisor=supervisor,
                                              record={"phase": "start_failed", "addon": SLUG})
        await manager2.async_setup()
        await asyncio.gather(*list(manager2._tasks))
        assert storage2.record["phase"] == "start_failed"
        assert manager2.status()["problem"] is True
        assert manager2._retry is not None, "an unconfirmed start is retried"
        failed = hass2.bus.of(const.EVENT_HARD_STOP_FAILED)
        assert failed and failed[-1]["action"] == "start"
        assert ("persistent_notification", "create") in {call[:2] for call in hass2.services.calls}
        with pytest.raises(HomeAssistantError) as err:
            await _handler(hass2, "start_frigate")(_call())
        assert err.value.translation_key == "hard_stop_start_not_confirmed"
        supervisor.ignore.clear()
        await _handler(hass2, "start_frigate")(_call())
        assert storage2.record["phase"] == "idle"
        assert ("persistent_notification", "dismiss") in {call[:2] for call in hass2.services.calls}
        await manager2.async_unload()
    asyncio.run(scenario())


def test_per_camera_requests_are_refused_during_hard_stop_and_status_says_why():
    async def scenario():
        hass, manager, _, _ = _setup(options=ENABLED)
        await _handler(hass, "stop_frigate")(_call())
        auth.control_calls.clear()
        for service, data in (("pause_camera", {"camera": "front", "duration_minutes": 15}),
                              ("resume_camera", {"camera": "front"}),
                              ("extend_privacy", {"camera": "front", "duration_minutes": 15})):
            with pytest.raises(ServiceValidationError) as err:
                await _handler(hass, service)(_call(**data))
            assert err.value.translation_key == "frigate_hard_stopped", service
        assert auth.control_calls == [], "no camera was touched"
        result = await _handler(hass, "get_status")(_call())
        assert result["hard_stop"]["frigate_stopped"] is True
        assert result["hard_stop"]["message"] == "Frigate stopped by Frigate Privacy"
        assert result["cameras"]["front"]["frigate_stopped"] is True
        assert hard_stop.blocks_control(hass) and hard_stop.frigate_down_on_purpose(hass)
        await _handler(hass, "start_frigate")(_call())
        await _handler(hass, "pause_camera")(_call(camera="front", duration_minutes=15))
        assert [call[0] for call in auth.control_calls] == ["status", "pause"]
        await manager.async_unload()
    asyncio.run(scenario())


def test_start_or_stop_from_outside_is_reconciled_honestly():
    async def scenario():
        hass, manager, storage, supervisor = _setup(options=ENABLED)
        await _handler(hass, "stop_frigate")(_call())
        supervisor.states[SLUG] = "started"  # someone started it in the Supervisor UI
        await manager.async_reconcile()
        assert storage.record["phase"] == "idle" and storage.record["reason"] == "started_outside"
        assert hass.bus.of(const.EVENT_FRIGATE_STARTED)[-1] == {"addon": SLUG, "source": "external"}
        await manager.async_unload()
    asyncio.run(scenario())


def test_stop_and_start_services_and_events_are_registered_and_documented():
    hass, _, _, _ = _setup(options=ENABLED)
    assert (const.DOMAIN, "stop_frigate") in hass.services.handlers
    assert (const.DOMAIN, "start_frigate") in hass.services.handlers
    assert const.EVENT_FRIGATE_STOPPED == "ha_frigate_privacy_frigate_stopped"
    assert const.EVENT_FRIGATE_STARTED == "ha_frigate_privacy_frigate_started"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for event in const.HARD_STOP_EVENTS.values():
        assert f"`{event}`" in readme, event
    assert "ha_frigate_privacy.stop_frigate" in readme


def test_hassio_service_names_match_home_assistant():
    """addon_stop/addon_start with an ``addon`` field, as in HA 2026.11 hassio/services.py."""
    source = (ROOT / "custom_components" / "ha_frigate_privacy" / "hard_stop.py").read_text()
    assert '"hassio", service, {"addon": slug}' in source
    assert 'self._call("addon_stop", slug, context)' in source
    assert 'self._call("addon_start", slug, context)' in source
