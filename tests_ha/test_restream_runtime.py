"""Restream cut against an HTTP stand-in for Frigate's API and go2rtc map."""

import logging
from copy import deepcopy

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_frigate_privacy import restream
from custom_components.ha_frigate_privacy.const import DOMAIN, OPTION_HOUSEHOLD_CAN_PAUSE
from custom_components.ha_frigate_privacy.websocket_api import async_register_commands

SECRET = "rtsp://{FRIGATE_CAM_USER}:{FRIGATE_CAM_PASSWORD}@10.0.0.5:554/av_stream/ch0#rtsp_transport=tcp"
LITERAL = "rtsp://user:Sup3rSecret@10.0.0.5:554/av_stream/ch0#rtsp_transport=tcp"
CONFIG = {
    "version": "0.18-0",
    "go2rtc": {"streams": {
        "bedroom": ["rtsp://*:*@10.0.0.5:554/av_stream/ch0#rtsp_transport=tcp"],
        "bedroom_opus": ["ffmpeg:bedroom#video=copy#audio=opus"],
        "hall": ["rtsp://*:*@10.0.0.6:554/av_stream/ch0"],
    }},
    "cameras": {
        "bedroom": {"live": {"streams": {"bedroom": "bedroom"}},
                    "ffmpeg": {"inputs": [{"path": "rtsp://127.0.0.1:8554/bedroom", "roles": ["record"]}]}},
        "hall": {"live": {"streams": {"hall": "hall"}}, "ffmpeg": {"inputs": []}},
    },
}


class FakeFrigate:
    """Frigate 0.18 routes used by Frigate Privacy, with go2rtc's runtime map."""

    def __init__(self):
        self.sources = {"bedroom": SECRET, "bedroom_opus": "ffmpeg:bedroom#video=copy#audio=opus",
                        "hall": "rtsp://u:p@10.0.0.6:554/av_stream/ch0"}
        self.streams = {name: {"producers": [{"url": "masked"}], "consumers": []} for name in self.sources}
        self.admin = True
        self.requests = []

    def app(self):
        app = web.Application()
        app.router.add_get("/api/go2rtc/streams", self.list)
        app.router.add_get("/api/config/raw_paths", self.raw)
        app.router.add_put("/api/go2rtc/streams/{name}", self.put)
        app.router.add_delete("/api/go2rtc/streams/{name}", self.delete)
        return app

    def _role(self, request):
        self.requests.append((request.method, request.path, request.headers.get("Authorization")))
        return self.admin

    async def list(self, request):
        self._role(request)
        return web.json_response(deepcopy(self.streams))

    async def raw(self, request):
        if not self._role(request):
            return web.json_response({"success": False}, status=403)
        return web.json_response({"cameras": {}, "go2rtc": {"streams": {k: [v] for k, v in self.sources.items()}}})

    async def put(self, request):
        if not self._role(request):
            return web.json_response({"success": False}, status=403)
        assert request.query["src"] == self.sources[request.match_info["name"]]
        self.streams[request.match_info["name"]] = {"producers": [], "consumers": []}
        return web.json_response({"success": True})

    async def delete(self, request):
        if not self._role(request):
            return web.json_response({"success": False}, status=403)
        self.streams.pop(request.match_info["name"], None)
        return web.json_response({"success": True})


class Client:
    """Shape of the Frigate integration's API client that Frigate Privacy reuses."""

    def __init__(self, session, host):
        self._session = session
        self._host = host
        self.validate_ssl = False

    async def get_auth_headers(self):
        return {"Authorization": "Bearer frigate-token"}


@pytest.fixture
async def frigate(hass: HomeAssistant, socket_enabled):
    fake = FakeFrigate()
    server = TestServer(fake.app(), host="127.0.0.1")
    await server.start_server()
    client = Client(async_get_clientsession(hass), str(server.make_url("/")))
    hass.data["frigate"] = {"frigate-entry": {"client": client, "config": deepcopy(CONFIG)}}
    yield fake
    await server.close()


def _instance(camera="bedroom"):
    return {"entry_id": "frigate-entry", "camera": camera, "config": deepcopy(CONFIG), "version": (0, 18, 4)}


async def test_cut_enforce_and_restore_through_frigate_api(hass: HomeAssistant, frigate, caplog):
    caplog.set_level(logging.DEBUG)
    record = await restream.async_detach(hass, None, _instance())
    assert record["status"] == "detached" and record["roots"] == ["bedroom"]
    assert "bedroom" not in frigate.streams and "bedroom_opus" in frigate.streams and "hall" in frigate.streams
    assert all(auth == "Bearer frigate-token" for _m, _p, auth in frigate.requests)

    frigate.streams["bedroom"] = {"producers": [], "consumers": []}  # go2rtc restarted
    outcome, record = await restream.async_enforce(hass, None, record)
    assert outcome == "reapplied" and "bedroom" not in frigate.streams

    restored = await restream.async_restore(hass, record)
    assert restored["status"] == "restored" and "bedroom" in frigate.streams
    assert "Sup3rSecret" not in repr(restored)
    # Home Assistant's own log never carries the source. (The stand-in server's
    # access log does, exactly like Frigate's nginx log: documented in README.)
    ha_side = [r.getMessage() for r in caplog.records if r.name != "aiohttp.access"]
    assert not any("FRIGATE_CAM_PASSWORD" in line for line in ha_side)
    # Like Frigate's nginx, the stand-in logs the request line with its query:
    # only the placeholder appears there, never a password.
    access = " ".join(r.getMessage() for r in caplog.records if r.name == "aiohttp.access")
    assert "FRIGATE_CAM_PASSWORD" in access and "Sup3rSecret" not in access


async def test_literal_password_is_never_sent_to_frigates_log(hass: HomeAssistant, frigate, caplog):
    caplog.set_level(logging.DEBUG)
    frigate.sources["bedroom"] = LITERAL
    record = await restream.async_detach(hass, None, _instance())
    assert record["status"] == "unsupported" and record["reason"] == "literal_credentials"
    assert "bedroom" in frigate.streams
    assert [method for method, _path, _auth in frigate.requests] == ["GET", "GET"]
    assert "Sup3rSecret" not in caplog.text and "Sup3rSecret" not in repr(record)


async def test_non_admin_frigate_role_removes_nothing(hass: HomeAssistant, frigate):
    frigate.admin = False
    record = await restream.async_detach(hass, None, _instance())
    assert record["status"] == "unsupported" and record["reason"] == "frigate_admin_required"
    assert record["roots"] == [] and "bedroom" in frigate.streams


async def test_household_ws_pause_and_resume_only_with_option(
    hass: HomeAssistant, hass_ws_client, hass_read_only_access_token, hass_read_only_user, monkeypatch
):
    import custom_components.ha_frigate_privacy.websocket_api as ws

    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=DOMAIN, options={})
    entry.add_to_hass(hass)

    class Storage:
        records = {}

        async def async_get_paused(self, camera_id):
            return dict(self.records) if camera_id is None else self.records.get(camera_id)

    storage = Storage()
    hass.data[DOMAIN] = {"config_entry": entry, "storage": storage, "recovery_ready": True}
    calls = []

    async def pause(hass_, storage_, refs, **kwargs):
        calls.append(("pause", refs, kwargs["stream_type"], kwargs["context"].user_id))
        storage.records["bedroom"] = {"phase": "paused", "source": "manual", "stream_type": "all", "camera_toggled": True}
        return {"ok": True, "phase": "paused"}

    async def resume(hass_, storage_, refs, **kwargs):
        calls.append(("resume", refs, kwargs["context"].user_id))
        storage.records.clear()
        return {"ok": True, "phase": "active"}

    monkeypatch.setattr(ws, "async_pause_cameras", pause)
    monkeypatch.setattr(ws, "async_resume_cameras", resume)
    monkeypatch.setattr(ws, "discover_frigate_cameras", lambda hass_: [
        {"camera_id": "bedroom", "name": '<img src=x onerror="alert(1)">'}])
    async_register_commands(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    await client.send_json({"id": 1, "type": f"{DOMAIN}/household_pause", "cameras": ["bedroom"]})
    assert (await client.receive_json())["error"]["code"] == "unauthorized"
    assert calls == []

    hass.config_entries.async_update_entry(entry, options={OPTION_HOUSEHOLD_CAN_PAUSE: True})
    await client.send_json({"id": 2, "type": f"{DOMAIN}/household_pause", "cameras": ["bedroom"], "duration_minutes": 30})
    response = await client.receive_json()
    assert response["success"] is True
    assert calls == [("pause", ["bedroom"], "all", hass_read_only_user.id)]
    camera = response["result"]["cameras"][0]
    assert camera == {"camera_id": "bedroom", "name": '<img src=x onerror="alert(1)">', "private": True,
                      "partial_scope": False, "status": "on", "can_turn_on": False, "live_view_may_work": True,
                      "phase": "paused", "ends_at": None, "schedule": False}

    # Settings stay admin-only even with the option on.
    for msg_id, message in enumerate((
        {"type": f"{DOMAIN}/set_household", "enabled": False},
        {"type": f"{DOMAIN}/set_schedule", "action": "clear"},
        {"type": f"{DOMAIN}/get_state"},
    ), start=3):
        await client.send_json({"id": msg_id, **message})
        assert (await client.receive_json())["error"]["code"] == "unauthorized"

    storage.records["bedroom"] = {"phase": "paused", "source": "schedule"}
    await client.send_json({"id": 10, "type": f"{DOMAIN}/household_resume", "cameras": ["bedroom"]})
    assert (await client.receive_json())["error"]["code"] == "schedule_active"
    storage.records["bedroom"] = {"phase": "paused", "source": "manual"}
    await client.send_json({"id": 11, "type": f"{DOMAIN}/household_resume", "cameras": ["bedroom"]})
    assert (await client.receive_json())["success"] is True
    assert calls[-1] == ("resume", ["bedroom"], hass_read_only_user.id)


async def test_admin_switches_the_household_option(hass: HomeAssistant, hass_ws_client):
    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=DOMAIN, options={"notify_errors": True})
    entry.add_to_hass(hass)
    hass.data[DOMAIN] = {"config_entry": entry}
    async_register_commands(hass)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/set_household", "enabled": True})
    response = await client.receive_json()
    assert response["success"] is True
    assert entry.options == {"notify_errors": True, OPTION_HOUSEHOLD_CAN_PAUSE: True}


async def test_literal_password_goes_only_to_go2rtc_directly(hass: HomeAssistant, frigate, caplog, monkeypatch):
    """With go2rtc's own API reachable, nothing with the password touches Frigate's logged API."""
    caplog.set_level(logging.DEBUG)
    frigate.sources["bedroom"] = LITERAL
    direct_calls = []

    async def streams(request):
        direct_calls.append((request.method, dict(request.query), request.headers.get("Authorization")))
        if request.method == "DELETE":
            frigate.streams.pop(request.query["src"], None)
        elif request.method == "PUT":
            assert request.query["src"] == LITERAL
            frigate.streams[request.query["name"]] = {"producers": [], "consumers": []}
        return web.json_response(deepcopy(frigate.streams))

    app = web.Application()
    app.router.add_route("*", "/api/streams", streams)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    try:
        monkeypatch.setattr(restream, "_go2rtc_base", lambda client: str(server.make_url("")).rstrip("/"))
        record = await restream.async_detach(hass, None, _instance())
        assert record["status"] == "detached" and record["via"] == "go2rtc"
        restored = await restream.async_restore(hass, record)
        assert restored["status"] == "restored" and "bedroom" in frigate.streams
        assert all(auth is None for _m, _q, auth in direct_calls), "no Frigate token to go2rtc"
        assert [m for m, _p, _a in frigate.requests if m in {"PUT", "DELETE"}] == []
        ha_side = [r.getMessage() for r in caplog.records if r.name != "aiohttp.access"]
        assert not any("Sup3rSecret" in line for line in ha_side)
    finally:
        await server.close()


class _GuardStorage:
    """The storage calls the restream guard makes, over one in-memory record."""

    def __init__(self, records):
        self.records = records

    async def async_get_paused(self, camera_id, *, include_inactive=False):
        if camera_id is None:
            return {k: deepcopy(v) for k, v in self.records.items() if include_inactive or v.get("active", True)}
        record = self.records.get(camera_id)
        return deepcopy(record) if record and (include_inactive or record.get("active", True)) else None

    async def async_get_record(self, camera_id):
        return deepcopy(self.records.get(camera_id))

    async def async_transition_paused(self, camera_id, phase, **updates):
        self.records[camera_id].update(deepcopy(updates), phase=phase)
        return deepcopy(self.records[camera_id])

    async def async_update_record(self, camera_id, **updates):
        self.records[camera_id].update(deepcopy(updates))
        return deepcopy(self.records[camera_id])


class _NoMqtt:
    async def async_start(self):
        """Nothing to subscribe to."""

    def add_listener(self, _listener):
        return lambda: None


async def test_restream_guard_runs_every_30_s_in_the_event_loop(hass: HomeAssistant, frigate, caplog):
    """QA D1: the periodic check ran in the executor and failed; it must cut a returned stream again."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from custom_components.ha_frigate_privacy.resilience import RESTREAM_CHECK_SECONDS, FrigateRestartGuard

    caplog.set_level(logging.INFO)
    cut = await restream.async_detach(hass, None, _instance())
    assert cut["status"] == "detached" and "bedroom" not in frigate.streams
    storage = _GuardStorage({"bedroom": {"camera_id": "bedroom", "phase": "paused", "active": True, "restream": cut}})
    guard = FrigateRestartGuard(hass, storage, _NoMqtt())
    guard.async_start_restream_watch()
    await hass.async_block_till_done()
    try:
        for cycle in (1, 2):
            # go2rtc or Frigate restarted outside Home Assistant: the stream is back.
            frigate.streams["bedroom"] = {"producers": [], "consumers": []}
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=RESTREAM_CHECK_SECONDS * cycle + 1))
            await hass.async_block_till_done()
            task = guard._restream_task  # a background task: block_till_done does not wait for it
            assert task is not None, "the interval callback started a check in the event loop"
            await task
            assert "bedroom" not in frigate.streams, f"cycle {cycle}: the guard cut the returned restream again"
            assert storage.records["bedroom"]["restream"]["reapplied"] == cycle
    finally:
        await guard.async_stop()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], [r.getMessage() for r in errors]
    assert not any("no current event loop" in r.getMessage() for r in caplog.records)
