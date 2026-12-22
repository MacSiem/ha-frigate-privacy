"""go2rtc restream cut through Frigate's API: plan, detach, enforce, restore."""

from __future__ import annotations

import asyncio
import logging
from copy import deepcopy
from urllib.parse import unquote

import pytest

from test_restart_recovery import control, _Hass, _Storage

restream = control.restream_control

# Frigate keeps {FRIGATE_*} placeholders unresolved in raw_paths and resolves them itself.
SECRET = "rtsp://{FRIGATE_CAM_USER}:{FRIGATE_CAM_PASSWORD}@10.0.0.5:554/av_stream/ch0#rtsp_transport=tcp"
LITERAL = "rtsp://user:Sup3rSecret@10.0.0.5:554/av_stream/ch0#rtsp_transport=tcp"
MASKED = "rtsp://*:*@10.0.0.5:554/av_stream/ch0#rtsp_transport=tcp"


def _config(version="0.18-0"):
    return {
        "version": version,
        "go2rtc": {"streams": {
            "front": [MASKED],
            "front_opus": ["ffmpeg:front#video=copy#audio=opus"],
            "front_aac": ["ffmpeg:front#video=copy#audio=aac"],
            "back": [MASKED],
        }},
        "cameras": {
            "front": {"live": {"streams": {"front": "front"}},
                      "ffmpeg": {"inputs": [{"path": "rtsp://127.0.0.1:8554/front", "roles": ["record"]}]}},
            "back": {"live": {"streams": {"back": "back"}}, "ffmpeg": {"inputs": []}},
        },
        "camera_groups": {"bedrooms": {"cameras": ["front"], "order": 1}},
    }


def _instance(version=(0, 18, 4), config=None, camera="front"):
    return {"entry_id": "frigate-1", "camera": camera, "config": config or _config(),
            "camera_config": None, "prefix": "frigate", "version": version}


class _Go2rtc:
    """Frigate API + go2rtc runtime map, as seen through /api/go2rtc/*."""

    def __init__(self):
        self.sources = {"front": SECRET, "front_opus": "ffmpeg:front#video=copy#audio=opus",
                        "front_aac": "ffmpeg:front#video=copy#audio=aac", "back": SECRET}
        self.streams = {name: {"producers": [{"url": "masked"}], "consumers": []} for name in self.sources}
        self.streams["front"]["consumers"] = [{"remote_addr": "192.168.1.9"}]
        self.calls = []
        self.delete_status = 200
        self.delete_effective = True
        self.put_effective = True
        self.down = False
        self.raw_status = 200
        self.direct = False  # go2rtc's own API on port 1984 (not behind nginx)
        self.direct_calls = []

    def handle_direct(self, method, path, params):
        """go2rtc ``/api/streams``: name and src only in the query, no auth."""
        self.direct_calls.append((method, path, dict(params or {})))
        if not self.direct or self.down:
            raise OSError("connection refused")
        assert path == "api/streams"
        if method == "GET":
            return 200, deepcopy(self.streams)
        if method == "DELETE":
            self.streams.pop(params["src"], None)
            return 200, None
        if method == "PUT":
            assert params["src"] == self.sources[params["name"]]
            if self.put_effective:
                self.streams[params["name"]] = {"producers": [], "consumers": []}
            return 200, None
        return 400, None

    def handle(self, method, path, params):
        self.calls.append((method, path, dict(params or {})))
        if self.down:
            raise OSError("connection refused")
        if path == "api/go2rtc/streams" and method == "GET":
            return 200, deepcopy(self.streams)
        if path == "api/config/raw_paths" and method == "GET":
            return self.raw_status, {"cameras": {}, "go2rtc": {"streams": {k: [v] for k, v in self.sources.items()}}}
        if path.startswith("api/go2rtc/streams/"):
            name = unquote(path.rsplit("/", 1)[1])
            if method == "DELETE":
                if self.delete_effective:
                    self.streams.pop(name, None)
                return self.delete_status, None
            if method == "PUT":
                assert params and params.get("src")
                if self.put_effective:
                    self.streams[name] = {"producers": [{"url": "masked"}], "consumers": []}
                return 200, None
        return 404, None


class _Response:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def json(self, content_type=None):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


class _Session:
    def __init__(self, backend):
        self.backend = backend

    def request(self, method, url, *, params=None, headers=None, ssl=None, allow_redirects=True):
        assert allow_redirects is False
        hostport, path = url.split("://", 1)[1].split("/", 1)
        if hostport.endswith(":1984"):
            assert headers == {}, "no Frigate credential is sent to go2rtc"
            status, body = self.backend.handle_direct(method, path, params)
            return _Response(status, body)
        assert headers == {"Authorization": "Bearer t"}
        status, body = self.backend.handle(method, path, params)
        return _Response(status, body)


class _Client:
    def __init__(self, backend):
        self._host = "http://frigate.local:5000/"
        self._session = _Session(backend)
        self.validate_ssl = True

    async def get_auth_headers(self):
        return {"Authorization": "Bearer t"}


def _hass_with(backend):
    hass = _Hass()
    hass.data = {"frigate": {"frigate-1": {"client": _Client(backend), "config": _config()}}}
    return hass


def run(coro):
    return asyncio.run(coro)


def test_plan_cuts_only_restorable_roots_and_counts_derived_as_covered():
    planned = restream.plan(_instance())
    assert planned["status"] == "ready"
    assert planned["roots"] == ["front"]
    assert planned["covered"] == 3 and planned["uncovered"] == 0
    assert restream.plan(_instance(version=(0, 16, 4)))["status"] == "unsupported"
    assert restream.plan({})["status"] == "unknown"
    config = _config()
    config["go2rtc"]["streams"]["front"] = ["exec:ffmpeg -i x"]
    assert restream.plan(_instance(config=config)) == {
        **restream.plan(_instance(config=config)), "status": "unsupported", "reason": "source_not_restorable"}
    config = _config()
    config["go2rtc"]["streams"]["front"] = [MASKED, "ffmpeg:rtsp://cam#video=h264"]
    assert restream.plan(_instance(config=config))["status"] == "unsupported"
    config = _config()
    config["cameras"]["front"]["live"] = {}
    config["cameras"]["front"]["ffmpeg"] = {"inputs": [{"path": "rtsp://10.0.0.5/direct", "roles": ["record"]}]}
    config["go2rtc"]["streams"] = {"back": [MASKED]}
    assert restream.plan(_instance(config=config))["status"] == "not_applicable"


def test_detach_removes_root_reads_back_and_never_keeps_sources():
    backend = _Go2rtc()
    hass = _hass_with(backend)
    record = run(restream.async_detach(hass, None, _instance()))
    assert record["status"] == "detached"
    assert record["roots"] == ["front"]
    assert record["open_sessions"] == 1
    assert "front" not in backend.streams and "front_opus" in backend.streams and "back" in backend.streams
    assert [call[:2] for call in backend.calls] == [("GET", "api/go2rtc/streams"), ("GET", "api/config/raw_paths"),
                                                    ("DELETE", "api/go2rtc/streams/front"), ("GET", "api/go2rtc/streams")]
    assert "FRIGATE_CAM_PASSWORD" not in repr(record)
    public = restream.public(record)
    assert public == {"status": "detached", "reason": None, "cut": 1, "uncovered": 0, "open_sessions": 1,
                      "verified_at": record["verified_at"], "reapplied": 0, "via": "frigate"}
    assert "front" not in repr(public)


def test_delete_status_is_not_proof_only_readback_counts():
    backend = _Go2rtc()
    backend.delete_status = 400  # go2rtc removed the stream but could not write its file
    assert run(restream.async_detach(_hass_with(backend), None, _instance()))["status"] == "detached"
    backend = _Go2rtc()
    backend.delete_effective = False
    record = run(restream.async_detach(_hass_with(backend), None, _instance()))
    assert record["status"] == "failed" and record["roots"] == ["front"]


def test_refusal_old_frigate_and_missing_client_remove_nothing():
    backend = _Go2rtc()
    backend.delete_status = 403
    backend.delete_effective = False
    record = run(restream.async_detach(_hass_with(backend), None, _instance()))
    assert record["status"] == "unsupported" and record["reason"] == "frigate_admin_required" and record["roots"] == []
    backend = _Go2rtc()
    record = run(restream.async_detach(_hass_with(backend), None, _instance(version=(0, 16, 0))))
    assert record["status"] == "unsupported" and backend.calls == []
    hass = _Hass()
    hass.data = {"frigate": {"frigate-1": {"client": object()}}}
    assert run(restream.async_detach(hass, None, _instance()))["status"] == "unsupported"


def test_unreachable_frigate_keeps_intent_for_the_guard():
    backend = _Go2rtc()
    backend.down = True
    hass = _hass_with(backend)
    record = run(restream.async_detach(hass, None, _instance()))
    assert record["status"] == "unavailable" and record["roots"] == ["front"]
    assert restream.owns_streams(record)
    backend.down = False
    outcome, updated = run(restream.async_enforce(hass, None, record))
    assert outcome == "reapplied" and updated["status"] == "detached" and "front" not in backend.streams


def test_enforce_removes_a_returned_stream_after_go2rtc_restart():
    backend = _Go2rtc()
    hass = _hass_with(backend)
    record = run(restream.async_detach(hass, None, _instance()))
    assert run(restream.async_enforce(hass, None, record))[0] == "verified"
    backend.streams["front"] = {"producers": [], "consumers": []}  # go2rtc restarted
    outcome, updated = run(restream.async_enforce(hass, None, record))
    assert outcome == "reapplied" and updated["reapplied"] == 1 and "front" not in backend.streams
    backend.down = True
    assert run(restream.async_enforce(hass, None, updated))[0] == "unavailable"


def test_restore_uses_raw_source_once_and_logs_nothing_secret(caplog):
    caplog.set_level(logging.DEBUG)
    backend = _Go2rtc()
    hass = _hass_with(backend)
    record = run(restream.async_detach(hass, None, _instance()))
    restored = run(restream.async_restore(hass, record))
    assert restored["status"] == "restored" and "front" in backend.streams
    puts = [call for call in backend.calls if call[0] == "PUT"]
    assert puts == [("PUT", "api/go2rtc/streams/front", {"src": SECRET})], "only the placeholder leaves HA"
    assert "FRIGATE_CAM_PASSWORD" not in repr(restored)
    assert "FRIGATE_CAM_PASSWORD" not in caplog.text and "10.0.0.5" not in caplog.text
    assert not restream.owns_streams(restored)


def test_restore_failure_keeps_ownership():
    backend = _Go2rtc()
    hass = _hass_with(backend)
    record = run(restream.async_detach(hass, None, _instance()))
    backend.put_effective = False
    failed = run(restream.async_restore(hass, record))
    assert failed["status"] == "restore_failed" and restream.owns_streams(failed)
    backend.raw_status = 403
    assert run(restream.async_restore(hass, record))["reason"] == "frigate_config_unavailable"


def test_unrestored_roots_of_an_earlier_pause_stay_owned():
    backend = _Go2rtc()
    hass = _hass_with(backend)
    first = run(restream.async_detach(hass, None, _instance()))
    second = run(restream.async_detach(hass, None, _instance(), {**first, "status": "restore_failed"}))
    assert second["roots"] == ["front"] and second["status"] == "detached"
    # A root that was already absent for another reason is not claimed.
    backend = _Go2rtc()
    backend.streams.pop("front")
    record = run(restream.async_detach(_hass_with(backend), None, _instance()))
    assert record["roots"] == []


def _patch_instance(monkeypatch):
    monkeypatch.setattr(control, "frigate_instance", lambda hass, base: _instance())


def test_pause_all_cuts_restream_after_camera_off_and_resume_restores_before_camera_on(monkeypatch):
    _patch_instance(monkeypatch)
    backend = _Go2rtc()
    hass, storage = _hass_with(backend), _Storage()
    order = []
    original = hass.services.async_call

    async def tracking(domain, service, data, **kwargs):
        order.append((domain, service))
        return await original(domain, service, data, **kwargs)

    hass.services.async_call = tracking
    handle = backend.handle

    def tracked(method, path, params):
        if method in {"DELETE", "PUT"}:
            order.append(("go2rtc", method))
        return handle(method, path, params)

    backend.handle = tracked

    result = run(control.async_pause_camera(hass, storage, "front", stream_type="all"))
    assert result["phase"] == "paused"
    assert result["restream"]["status"] == "detached" and result["restream"]["cut"] == 1
    assert order.index(("camera", "turn_off")) < order.index(("go2rtc", "DELETE"))
    assert storage.paused["front"]["restream"]["roots"] == ["front"]
    assert "FRIGATE_CAM_PASSWORD" not in repr(storage.paused)

    order.clear()
    resumed = run(control.async_resume_camera(hass, storage, "front"))
    assert resumed["resumed"] is True
    assert order.index(("go2rtc", "PUT")) < order.index(("camera", "turn_on"))
    assert storage.paused["front"]["restream"]["status"] == "restored"
    assert "front" in backend.streams


def test_failed_restream_restore_keeps_camera_private(monkeypatch):
    _patch_instance(monkeypatch)
    backend = _Go2rtc()
    hass, storage = _hass_with(backend), _Storage()
    run(control.async_pause_camera(hass, storage, "front", stream_type="all"))
    backend.put_effective = False
    resumed = run(control.async_resume_camera(hass, storage, "front"))
    assert resumed["resumed"] is False and resumed["fail_safe"] is True
    assert ("camera", "turn_on", "camera.front") not in hass.services.calls
    assert storage.paused["front"]["active"] is True
    assert restream.owns_streams(storage.paused["front"]["restream"])


def test_unreachable_frigate_makes_the_pause_partial(monkeypatch):
    _patch_instance(monkeypatch)
    backend = _Go2rtc()
    backend.down = True
    hass, storage = _hass_with(backend), _Storage()
    result = run(control.async_pause_camera(hass, storage, "front", stream_type="all"))
    assert result["phase"] == "partial"
    assert result["restream"]["status"] == "unavailable"


@pytest.mark.parametrize("scope,cut", [("all", True), ("camera", True), ("recordings", False), ("live_view", False)])
def test_only_camera_scopes_cut_the_restream(monkeypatch, scope, cut):
    _patch_instance(monkeypatch)
    backend = _Go2rtc()
    hass, storage = _hass_with(backend), _Storage()
    run(control.async_pause_camera(hass, storage, "front", stream_type=scope))
    assert ("front" not in backend.streams) is cut


def test_reclaim_cuts_again_when_a_failed_resume_left_the_stream_restored(monkeypatch):
    _patch_instance(monkeypatch)
    backend = _Go2rtc()
    hass, storage = _hass_with(backend), _Storage()
    run(control.async_pause_camera(hass, storage, "front", stream_type="all"))
    storage.paused["front"]["restream"]["status"] = "restored"
    backend.streams["front"] = {"producers": [], "consumers": []}
    assert run(control.async_reclaim_restream(hass, storage, "front")) == "reapplied"
    assert "front" not in backend.streams


def _load_resilience():
    import importlib.util
    import sys
    from test_restart_recovery import PKG
    name = "fpr_recovery.resilience"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, PKG / "resilience.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class _GuardStorage(_Storage):
    async def async_get_record(self, camera_id):
        return deepcopy(self.paused.get(camera_id))

    async def async_update_record(self, camera_id, **updates):
        self.paused[camera_id].update(deepcopy(updates))
        return deepcopy(self.paused[camera_id])


class _Bridge:
    def add_listener(self, listener):
        return lambda: None


def test_guard_keeps_active_cuts_and_restores_cuts_left_by_ended_pauses(monkeypatch):
    _patch_instance(monkeypatch)
    resilience = _load_resilience()
    monkeypatch.setattr(resilience, "async_reclaim_restream", control.async_reclaim_restream)
    backend = _Go2rtc()
    hass, storage = _hass_with(backend), _GuardStorage()
    run(control.async_pause_camera(hass, storage, "front", stream_type="all"))
    guard = resilience.FrigateRestartGuard(hass, storage, _Bridge())

    backend.streams["front"] = {"producers": [], "consumers": []}  # go2rtc restarted
    assert run(guard.async_check_restream()) == {"front": "reapplied"}
    assert "front" not in backend.streams
    assert run(guard.async_check_restream()) == {"front": "verified"}

    # The pause ended outside a resume (manual override): the guard restores.
    storage.paused["front"].update(active=False, phase="active", overridden=True)
    assert run(guard.async_check_restream()) == {"front": "restored"}
    assert "front" in backend.streams
    assert storage.paused["front"]["restream"]["status"] == "restored"
    assert run(guard.async_check_restream()) == {}


@pytest.mark.parametrize("source,literal", [
    ("rtsp://user:Sup3rSecret@10.0.0.5/ch0", True),
    ("rtsp://admin:{FRIGATE_RTSP_PASSWORD}@10.0.0.5/ch0", False),  # Frigate's documented form
    ("rtsp://{FRIGATE_U}:{FRIGATE_P}@10.0.0.5/ch0", False),
    ("rtsp://admin:pre{FRIGATE_P}@10.0.0.5/ch0", True),
    ("tapo://Sup3rSecret@10.0.0.5", True),  # single-field secret
    ("tapo://{FRIGATE_TAPO}@10.0.0.5", False),
    ("rtsp://10.0.0.5/ch0", False),
    ("http://10.0.0.5/stream?user=a&password=Sup3rSecret", True),
    ("http://10.0.0.5/stream?user=a&password={FRIGATE_P}", False),
    ("rtsp://10.0.0.5/ch0#token=abc", True),
    (None, True),
])
def test_literal_credentials_are_recognised(source, literal):
    assert restream.literal_credentials(source) is literal


def _literal_backend():
    backend = _Go2rtc()
    backend.sources["front"] = LITERAL
    return backend


def _allow(hass, value=True):
    hass.data[restream.DOMAIN] = {"config_entry": __import__("types").SimpleNamespace(
        options={restream.OPTION_RESTREAM_LITERAL_CREDENTIALS: value})}
    return hass


def test_literal_password_is_not_cut_by_default_and_nothing_is_sent(caplog):
    caplog.set_level(logging.DEBUG)
    backend = _literal_backend()
    record = run(restream.async_detach(_hass_with(backend), None, _instance()))
    assert record["status"] == "unsupported" and record["reason"] == "literal_credentials"
    assert record["roots"] == [] and not restream.owns_streams(record)
    assert "front" in backend.streams
    assert [call[0] for call in backend.calls] == ["GET", "GET"]  # list + raw check, no DELETE/PUT
    assert "Sup3rSecret" not in repr(record) and "Sup3rSecret" not in caplog.text
    assert restream.public(record)["reason"] == "literal_credentials"


def test_administrator_opt_in_cuts_a_literal_password_stream():
    backend = _literal_backend()
    hass = _allow(_hass_with(backend))
    record = run(restream.async_detach(hass, None, _instance()))
    assert record["status"] == "detached" and "front" not in backend.streams
    assert run(restream.async_restore(hass, record))["status"] == "restored"
    assert ("PUT", "api/go2rtc/streams/front", {"src": LITERAL}) in backend.calls
    backend = _literal_backend()
    record = run(restream.async_detach(_allow(_hass_with(backend), "yes"), None, _instance()))
    assert record["reason"] == "literal_credentials", "only a real True opts in"


def test_raw_sources_unreadable_removes_nothing():
    backend = _Go2rtc()
    backend.raw_status = 403
    record = run(restream.async_detach(_hass_with(backend), None, _instance()))
    assert record["status"] == "unsupported" and record["reason"] == "frigate_admin_required"
    assert "front" in backend.streams and not any(call[0] == "DELETE" for call in backend.calls)


def test_guard_vets_an_unvetted_intent_before_cutting():
    backend = _literal_backend()
    hass = _hass_with(backend)
    intent = restream.pending(_instance())
    assert intent["vetted"] is False and restream.owns_streams(intent)
    outcome, updated = run(restream.async_enforce(hass, None, intent))
    assert outcome == "none" and updated["status"] == "unsupported" and updated["reason"] == "literal_credentials"
    assert "front" in backend.streams and not restream.owns_streams(updated)
    backend = _Go2rtc()
    outcome, updated = run(restream.async_enforce(_hass_with(backend), None, restream.pending(_instance())))
    assert outcome == "reapplied" and updated["vetted"] is True and "front" not in backend.streams


def test_pause_with_literal_password_still_pauses_and_says_why(monkeypatch):
    _patch_instance(monkeypatch)
    backend = _literal_backend()
    hass, storage = _hass_with(backend), _Storage()
    result = run(control.async_pause_camera(hass, storage, "front", stream_type="all"))
    assert result["phase"] == "paused"
    assert result["restream"]["status"] == "unsupported" and result["restream"]["reason"] == "literal_credentials"
    assert "front" in backend.streams
    resumed = run(control.async_resume_camera(hass, storage, "front"))
    assert resumed["resumed"] is True and not any(call[0] == "PUT" for call in backend.calls)


def test_direct_go2rtc_carries_a_literal_password_without_nginx():
    backend = _literal_backend()
    backend.direct = True
    hass = _hass_with(backend)
    record = run(restream.async_detach(hass, None, _instance()))
    assert record["status"] == "detached" and record["via"] == "go2rtc" and "front" not in backend.streams
    assert ("DELETE", "api/streams", {"src": "front"}) in backend.direct_calls
    restored = run(restream.async_restore(hass, record))
    assert restored["status"] == "restored"
    assert ("PUT", "api/streams", {"name": "front", "src": LITERAL}) in backend.direct_calls
    assert not any(call[0] in {"PUT", "DELETE"} for call in backend.calls), "nothing through Frigate's logged API"


def test_placeholder_source_is_restored_through_frigate_even_with_direct_go2rtc():
    backend = _Go2rtc()
    backend.direct = True
    hass = _hass_with(backend)
    record = run(restream.async_detach(hass, None, _instance()))
    run(restream.async_restore(hass, record))
    assert ("PUT", "api/go2rtc/streams/front", {"src": SECRET}) in backend.calls, "go2rtc cannot resolve {FRIGATE_*}"
    assert not any(call[0] == "PUT" for call in backend.direct_calls)


def test_literal_cut_is_never_restored_through_frigate_when_go2rtc_is_gone():
    backend = _literal_backend()
    backend.direct = True
    hass = _hass_with(backend)
    record = run(restream.async_detach(hass, None, _instance()))
    backend.direct = False
    held = run(restream.async_restore(hass, record))
    assert held["status"] == "restore_failed" and held["reason"] == "go2rtc_unreachable"
    assert restream.owns_streams(held) and "front" not in backend.streams
    assert not any(call[0] == "PUT" for call in backend.calls)


def _held_resume(monkeypatch):
    """A literal-password cut via go2rtc, then a resume while go2rtc's API is gone (QA D2)."""
    _patch_instance(monkeypatch)
    resilience = _load_resilience()
    monkeypatch.setattr(resilience, "async_reclaim_restream", control.async_reclaim_restream)
    backend = _literal_backend()
    backend.direct = True
    hass, storage = _hass_with(backend), _GuardStorage()
    paused = run(control.async_pause_camera(hass, storage, "front", stream_type="all"))
    assert paused["restream"]["status"] == "detached" and paused["restream"]["via"] == "go2rtc"
    backend.direct = False
    hass.services.calls.clear()
    resumed = run(control.async_resume_camera(hass, storage, "front"))
    return resilience, backend, hass, storage, resumed


def test_resume_ends_the_pause_when_go2rtc_is_unreachable_and_keeps_an_orphan(monkeypatch):
    resilience, backend, hass, storage, resumed = _held_resume(monkeypatch)
    assert resumed["resumed"] is True and resumed.get("fail_safe") is not True
    assert resumed["restream"]["status"] == "restore_failed" and resumed["restream"]["reason"] == "go2rtc_unreachable"
    assert ("camera", "turn_on", "camera.front") in hass.services.calls
    record = storage.paused["front"]
    assert record["active"] is False and record["phase"] == "active"
    assert record["restream"]["status"] == "restore_failed" and record["restream"]["reason"] == "go2rtc_unreachable"
    assert restream.owns_streams(record["restream"])
    assert "front" not in backend.streams
    assert not any(call[0] == "PUT" for call in backend.calls), "never through Frigate's logged API"
    resumed_events = [data for kind, data in hass.bus.events if kind.endswith("_resumed")]
    assert resumed_events and resumed_events[-1].get("reason") == "restream_not_restored"


def test_guard_never_cuts_an_orphan_and_restores_it_once_go2rtc_answers(monkeypatch):
    resilience, backend, hass, storage, _ = _held_resume(monkeypatch)
    guard = resilience.FrigateRestartGuard(hass, storage, _Bridge())
    hass.bus.events.clear()
    calls_before = list(backend.calls)
    assert run(guard.async_check_restream()) == {"front": "restore_failed"}
    assert run(guard.async_check_restream()) == {"front": "restore_failed"}
    assert hass.bus.events == [], "an unchanged orphan does not spam state events"
    assert not any(call[0] in {"PUT", "DELETE"} for call in backend.calls[len(calls_before):])
    assert storage.paused["front"]["restream"]["reason"] == "go2rtc_unreachable"

    backend.direct = True
    assert run(guard.async_check_restream()) == {"front": "restored"}
    assert "front" in backend.streams
    assert ("PUT", "api/streams", {"name": "front", "src": LITERAL}) in backend.direct_calls
    assert not any(call[0] == "PUT" for call in backend.calls)
    assert storage.paused["front"]["restream"]["status"] == "restored"
    assert run(guard.async_check_restream()) == {}


def test_frigate_restart_recreating_the_stream_closes_the_orphan_as_restored(monkeypatch):
    resilience, backend, hass, storage, _ = _held_resume(monkeypatch)
    guard = resilience.FrigateRestartGuard(hass, storage, _Bridge())
    backend.streams["front"] = {"producers": [{"url": "masked"}], "consumers": []}  # Frigate restarted
    seen, direct_seen = len(backend.calls), len(backend.direct_calls)
    assert run(guard.async_check_restream()) == {"front": "restored"}
    assert "front" in backend.streams, "an ended pause is never cut again"
    assert not any(call[0] in {"PUT", "DELETE"} for call in backend.calls[seen:])
    assert not any(call[0] in {"PUT", "DELETE"} for call in backend.direct_calls[direct_seen:])
    assert storage.paused["front"]["restream"]["status"] == "restored"


class _SlowGo2rtc(_Go2rtc):
    """Answers after ``delay`` seconds; ``hangs``: methods that never answer. Remembers who asked at the same time."""

    def __init__(self, cameras, delay=0.01, hangs=(), direct=True, no_direct_answer=False):
        super().__init__()
        self.sources = {name: SECRET for name in cameras}
        self.streams = {name: {"producers": [], "consumers": []} for name in cameras}
        self.direct, self.delay, self.hangs = direct, delay, set(hangs)
        self.no_direct_answer, self.busy, self.together = no_direct_answer, 0, 0

    async def answer(self, method, path, direct):
        on_the_list = "streams" in path
        if on_the_list:
            self.busy += 1
            self.together = max(self.together, self.busy)
        try:
            await asyncio.sleep(3600 if method in self.hangs or direct and self.no_direct_answer else self.delay)
        finally:
            if on_the_list:
                self.busy -= 1


def _slow_hass(backend, cameras):
    hass = _hass_with(backend)
    client = hass.data["frigate"]["frigate-1"]["client"]
    real = client._session.request

    class Answer:
        def __init__(self, *args, **kwargs):
            self.args, self.kwargs = args, kwargs

        async def __aenter__(self):
            await backend.answer(self.args[0], self.args[1], ":1984" in self.args[1])
            return real(*self.args, **self.kwargs)

        async def __aexit__(self, *_):
            return False

    client._session.request = Answer
    return hass


def _many(cameras):
    config = {**_config(), "go2rtc": {"streams": {name: [MASKED] for name in cameras}},
              "cameras": {name: {"live": {"streams": {name: name}}, "ffmpeg": {"inputs": []}} for name in cameras}}
    return [_instance(config=config, camera=name) for name in cameras]


CAMERAS = ["one", "two", "three", "four", "five", "six"]


@pytest.mark.parametrize("direct", [True, False])
def test_s52_only_one_request_at_a_time_reaches_the_stream_list(direct):
    backend = _SlowGo2rtc(CAMERAS, direct=direct)
    hass = _slow_hass(backend, CAMERAS)

    async def all_at_once():
        records = await asyncio.gather(*(restream.async_detach(hass, None, item) for item in _many(CAMERAS)))
        assert [record["status"] for record in records] == ["detached"] * 6 and not backend.streams
        back = await asyncio.gather(*(restream.async_restore(hass, record, 5) for record in records))
        assert [record["status"] for record in back] == ["restored"] * 6 and len(backend.streams) == 6

    run(all_at_once())
    assert backend.together == 1


def test_s52_waiting_for_a_stream_to_come_back_holds_nobody_up():
    backend = _SlowGo2rtc(CAMERAS)
    hass = _slow_hass(backend, CAMERAS)

    async def go():
        first, second, *_ = _many(CAMERAS)
        record = await restream.async_detach(hass, None, first)
        backend.put_effective = False
        waiting = asyncio.ensure_future(restream.async_restore(hass, record, 3))
        await asyncio.sleep(0.2)
        started = asyncio.get_running_loop().time()
        assert (await restream.async_detach(hass, None, second))["status"] == "detached"
        assert asyncio.get_running_loop().time() - started < 0.5 and not waiting.done()
        assert (await waiting)["status"] == "restore_failed"

    run(go())


@pytest.mark.parametrize("hangs", ["DELETE", "GET"])
def test_s52_a_request_without_an_answer_holds_the_others_for_one_time_limit(monkeypatch, hangs):
    monkeypatch.setattr(restream, "REQUEST_TIMEOUT", 0.3)
    monkeypatch.setattr(restream, "PROBE_TIMEOUT", 0.1)
    backend = _SlowGo2rtc(CAMERAS, hangs=[hangs])
    hass = _slow_hass(backend, CAMERAS)

    async def go():
        started = asyncio.get_running_loop().time()
        records = await asyncio.gather(*(restream.async_detach(hass, None, item) for item in _many(CAMERAS)))
        # A camera sends four such requests; each waits at most once for its turn and once for its answer.
        assert asyncio.get_running_loop().time() - started < 4 * 2 * 0.3
        assert {record["status"] for record in records} <= {"unavailable", "failed", "detached"}, "tried again later"
        backend.hangs.clear()
        for record in records:
            assert (await restream.async_enforce(hass, None, record))[1]["status"] == "detached"

    run(go())
    assert backend.together == 1 and not backend.streams


def test_s52_a_closed_port_is_tried_once_for_cameras_that_ask_together(monkeypatch):
    """go2rtc's own port often is not reachable: that must not add up over the cameras."""
    monkeypatch.setattr(restream, "PROBE_TIMEOUT", 0.3)
    backend = _SlowGo2rtc(CAMERAS, delay=0.001, no_direct_answer=True)
    hass = _slow_hass(backend, CAMERAS)

    async def go():
        started = asyncio.get_running_loop().time()
        records = await asyncio.gather(*(restream.async_detach(hass, None, item) for item in _many(CAMERAS)))
        assert asyncio.get_running_loop().time() - started < 0.6
        assert {(record["status"], record["via"]) for record in records} == {("detached", "frigate")}

    run(go())
