"""Cut and restore a camera's go2rtc restream through Frigate's own API.

Frigate 0.17+ exposes ``PUT``/``DELETE /api/go2rtc/streams/{name}`` (admin
role) and ``GET /api/config/raw_paths`` (admin, unmasked stream sources).
Deleting a stream removes it from go2rtc's runtime map: new RTSP, WebRTC and
MSE clients, Home Assistant's own go2rtc and derived ``ffmpeg:<stream>``
streams can no longer open it. go2rtc 1.9.x does not disconnect sessions that
were already open, and a go2rtc or Frigate restart recreates every stream from
the Frigate config, so an active pause is re-checked and re-applied.

Stream sources contain camera credentials. They are read from Frigate (admin
endpoint) only to check them before a cut and to restore the stream, and are
never stored, logged, returned or included in events. Only stream names and
counts are persisted.

Restoring is the one place a source leaves Home Assistant, and both APIs take
it only as the ``src`` query parameter (Frigate ``camera.py`` ``src: str``,
go2rtc ``internal/streams/api.go``). Two routes exist:

* go2rtc's own API on the Frigate host, port 1984 (``listen: ":1984"`` by
  default; the Home Assistant add-on keeps it unmapped but reachable on the
  internal add-on network). It is not behind nginx and go2rtc logs API
  requests only at trace level, so a literal password is not logged. It cannot
  resolve ``{FRIGATE_*}`` placeholders.
* Frigate's ``PUT /api/go2rtc/streams/<name>`` (admin), which resolves
  ``{FRIGATE_*}`` placeholders itself, but sits behind nginx whose ``main``
  log format writes ``$request`` (path and query string) to the add-on log.

So placeholders go through Frigate (only the placeholder is logged), a literal
password only through go2rtc directly. When go2rtc is not reachable, a stream
with a literal password is not cut unless the administrator explicitly allows
it (the password is then written to Frigate's add-on log at every restore).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlsplit
from weakref import WeakKeyDictionary

from .const import DOMAIN, OPTION_RESTREAM_LITERAL_CREDENTIALS
from .scope import require_open
from .stream_coverage import local_reference, owned_aliases

_LOGGER = logging.getLogger(__name__)

MIN_FRIGATE = (0, 17)
# Pseudo target id used in resume and re-apply outcomes.
TARGET = "restream"
REQUEST_TIMEOUT = 10.0
# Frigate's stream API accepts one source and rejects these source types.
RESTRICTED_SCHEMES = {"exec", "echo", "expr", "ffmpeg"}
# Records in these states may have restream roots removed by Frigate Privacy.
OWNED_STATES = {"pending", "detached", "partial", "failed", "unavailable", "restore_failed"}


_PLACEHOLDER = re.compile(r"\{FRIGATE_[A-Za-z0-9_]+\}")
_USERINFO = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://([^/?#]*)@")
_SECRET_PARAM = re.compile(
    r"(?:^|[?&#])(?:password|passwd|pass|pwd|token|access_token|apikey|api_key|key|secret|auth)=([^&#]*)",
    re.IGNORECASE,
)


def literal_credentials(source: Any) -> bool:
    """True when a stream source carries a secret written in plain text.

    A password (or a single-field secret such as ``tapo://<password>@``) or a
    secret-looking query parameter counts unless it is entirely made of
    ``{FRIGATE_*}`` placeholders. A plain user name is not treated as secret.
    Anything that is not a string is treated as secret (fail closed).
    """
    if not isinstance(source, str):
        return True
    text = _PLACEHOLDER.sub("", source)
    match = _USERINFO.match(text)
    if match:
        userinfo = match.group(1)
        user, colon, password = userinfo.partition(":")
        if (colon and password) or (not colon and user):
            return True
    return any(value for value in _SECRET_PARAM.findall(text))


def literal_allowed(hass: Any) -> bool:
    """The administrator's explicit opt-in to cut streams with literal passwords."""
    data = getattr(hass, "data", None)
    domain = data.get(DOMAIN) if isinstance(data, Mapping) else None
    entry = domain.get("config_entry") if isinstance(domain, Mapping) else None
    options = getattr(entry, "options", None)
    return isinstance(options, Mapping) and options.get(OPTION_RESTREAM_LITERAL_CREDENTIALS) is True


GO2RTC_PORT = 1984
PROBE_TIMEOUT = 3.0


def _go2rtc_base(client: Any) -> str | None:
    """go2rtc's API on the same host as the Frigate integration's URL."""
    try:
        host = urlsplit(client._host).hostname  # noqa: SLF001 - documented client attribute
    except (ValueError, AttributeError):
        return None
    if not host:
        return None
    return f"http://[{host}]:{GO2RTC_PORT}" if ":" in host else f"http://{host}:{GO2RTC_PORT}"


class _StreamList:
    """go2rtc's list of streams in one Frigate: go2rtc does not protect it, so requests go one at a time.

    Only a single request is inside, never the waiting for its effect. A request
    that gets no turn within the time limit of one request is given up like
    one without an answer: the pause or its end reads the list and tries again.
    """

    def __init__(self) -> None:
        self.turn = asyncio.Lock()
        self.base: str | None = None  # the last answer of _direct, and when it came
        self.asked_at = -1.0

    async def request(self, send: Callable[[], Awaitable[tuple[int | None, Any]]]) -> tuple[int | None, Any]:
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                await self.turn.acquire()
        except TimeoutError:
            return None, None
        try:
            return await send()
        finally:
            self.turn.release()


_LISTS: WeakKeyDictionary[Any, _StreamList] = WeakKeyDictionary()


def _list_of(client: Any) -> _StreamList:
    return _LISTS.setdefault(client, _StreamList())


async def _direct(client: Any) -> str | None:
    """The go2rtc API base when it answers with a stream map, else ``None``.

    No Frigate credential is sent to go2rtc.
    """
    base = _go2rtc_base(client)
    if base is None:
        return None
    streams, clock = _list_of(client), asyncio.get_running_loop().time
    since, answered = clock(), False

    async def ask() -> tuple[int | None, Any]:
        nonlocal answered
        if streams.asked_at < since:  # else another camera has asked meanwhile: a closed port is tried once
            status, body = await _http(client, "GET", f"{base}/api/streams", None, auth=False, timeout=PROBE_TIMEOUT)
            streams.base = base if status == 200 and isinstance(body, dict) else None
            streams.asked_at = clock()
        answered = True
        return None, None

    await streams.request(ask)
    # Without a turn nothing is known about the port. Taken as closed, a password
    # could go another way; as open, the next request fails and is tried again.
    return streams.base if answered else base


def _route(source: str, direct: str | None, allow: bool) -> str | None:
    """Which API may carry this source: ``frigate``, ``go2rtc`` or ``None``."""
    if _PLACEHOLDER.search(source):
        return "frigate"  # Frigate substitutes the placeholder; only it is logged
    if direct is not None:
        return "go2rtc"  # not behind nginx: nothing is logged
    if literal_credentials(source) and not allow:
        return None
    return "frigate"


async def _vet(
    hass: Any, client: Any, aliases: list[str], direct: str | None = None
) -> tuple[list[str], list[str], str | None]:
    """Split roots into those that may be cut and those with literal passwords.

    Returns ``(allowed, skipped, error)``; ``error`` is ``frigate_admin_required``
    or ``frigate_unreachable`` when the raw sources cannot be read (nothing may
    be cut then). The sources are dropped before returning.
    """
    if not aliases:
        return [], [], None
    status, raw = await _request(client, "GET", "api/config/raw_paths")
    if status in {401, 403}:
        return [], [], "frigate_admin_required"
    go2rtc = raw.get("go2rtc") if status == 200 and isinstance(raw, Mapping) else None
    streams = go2rtc.get("streams") if isinstance(go2rtc, Mapping) else None
    if not isinstance(streams, Mapping):
        return [], [], "frigate_unreachable" if status is None else "frigate_config_unavailable"
    allow = literal_allowed(hass)
    allowed: list[str] = []
    skipped: list[str] = []
    for alias in aliases:
        sources = _sources(streams.get(alias))
        ok = len(sources) == 1 and isinstance(sources[0], str) and _route(sources[0], direct, allow) is not None
        (allowed if ok else skipped).append(alias)
    streams = raw = go2rtc = None
    return allowed, skipped, None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sources(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        return [value.get("url")]
    return [value]


def _scheme(source: str) -> str:
    head, sep, _ = source.partition(":")
    return head.strip().lower() if sep else ""


def plan(instance: Mapping[str, Any] | None) -> dict[str, Any]:
    """Classify the camera's own restream aliases from the (masked) Frigate config.

    Returns ``status`` (``ready``, ``not_applicable``, ``unsupported`` or
    ``unknown``), the root aliases to remove and how many owned aliases stay
    uncovered. Derived aliases (``ffmpeg:<root>``, local RTSP references) lose
    their input when the root is removed and are never touched themselves.
    """
    instance = instance or {}
    config = instance.get("config")
    camera = instance.get("camera")
    version = instance.get("version")
    base = {"entry_id": instance.get("entry_id"), "camera": camera, "roots": [], "covered": 0, "uncovered": 0}
    if not isinstance(config, Mapping) or not instance.get("entry_id"):
        return {**base, "status": "unknown", "reason": "frigate_config_unavailable"}
    if not isinstance(camera, str):
        return {**base, "status": "unknown", "reason": "camera_not_in_config"}
    if version is not None and tuple(version[:2]) < MIN_FRIGATE:
        return {**base, "status": "unsupported", "reason": "frigate_version"}
    owned = owned_aliases(config, camera)
    if owned is None:
        return {**base, "status": "unknown", "reason": "stream_topology_unknown"}
    if not owned:
        return {**base, "status": "not_applicable", "reason": "no_restream"}
    go2rtc = config.get("go2rtc") if isinstance(config.get("go2rtc"), Mapping) else {}
    streams = go2rtc.get("streams") if isinstance(go2rtc.get("streams"), Mapping) else {}
    aliases = set(streams)
    parents: dict[str, set[str] | None] = {}
    for alias in owned:
        refs: set[str] = set()
        for source in _sources(streams.get(alias)):
            target = local_reference(source, aliases, go2rtc)
            if target is None or target == alias:
                refs = None  # a real (camera) source: this alias is a root
                break
            refs.add(target)
        parents[alias] = refs
    roots = sorted(alias for alias, refs in parents.items() if refs is None)
    eligible = []
    for alias in roots:
        sources = _sources(streams.get(alias))
        if len(sources) == 1 and isinstance(sources[0], str) and _scheme(sources[0]) not in RESTRICTED_SCHEMES and _scheme(sources[0]):
            eligible.append(alias)
    covered = set(eligible)
    changed = True
    while changed:
        changed = False
        for alias, refs in parents.items():
            if alias not in covered and refs and refs <= covered:
                covered.add(alias)
                changed = True
    uncovered = len(owned - covered)
    result = {**base, "roots": eligible, "covered": len(covered), "uncovered": uncovered}
    if not eligible:
        return {**result, "status": "unsupported", "reason": "source_not_restorable"}
    return {**result, "status": "ready", "reason": "source_not_restorable" if uncovered else None}


def _client(hass: Any, entry_id: str | None) -> Any:
    data = getattr(hass, "data", None)
    frigate = data.get("frigate") if isinstance(data, Mapping) else None
    entry = frigate.get(entry_id) if isinstance(frigate, Mapping) and entry_id else None
    client = entry.get("client") if isinstance(entry, Mapping) else None
    host = getattr(client, "_host", None)
    session = getattr(client, "_session", None)
    if (
        not isinstance(host, str)
        or not callable(getattr(session, "request", None))
        or not callable(getattr(client, "get_auth_headers", None))
        or type(getattr(client, "validate_ssl", None)) is not bool
    ):
        return None
    try:
        url = urlsplit(host)
    except ValueError:
        return None
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.query or url.fragment:
        return None
    return client


async def _request(client: Any, method: str, path: str, params: dict[str, str] | None = None) -> tuple[int | None, Any]:
    """One request to Frigate's API on the integration's session."""
    url = f"{client._host.rstrip('/')}/{path}"  # noqa: SLF001 - documented client attribute
    return await _http(client, method, url, params, auth=True)


async def _http(
    client: Any, method: str, url: str, params: dict[str, str] | None, *, auth: bool, timeout: float | None = None
) -> tuple[int | None, Any]:
    """One request on the Frigate integration's session; never logs URL, params or body."""
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT if timeout is None else timeout):
            headers = await client.get_auth_headers() if auth else {}
            async with client._session.request(  # noqa: SLF001
                method, url, params=params, headers=headers, ssl=client.validate_ssl,
                allow_redirects=False,
            ) as response:
                status = response.status
                body = None
                if status == 200 and method == "GET":
                    try:
                        body = await response.json(content_type=None)
                    except Exception:  # noqa: BLE001 - malformed reply is "unknown"
                        body = None
                return status, body
    except Exception as err:  # noqa: BLE001 - auth helper and session raise varied errors
        _LOGGER.debug("Frigate restream request failed (%s)", type(err).__name__)
        return None, None


async def _streams(client: Any, direct: str | None = None) -> dict[str, Any] | None:
    status, body = await _list_of(client).request(
        lambda: _http(client, "GET", f"{direct}/api/streams", None, auth=False) if direct is not None
        else _request(client, "GET", "api/go2rtc/streams"))
    return body if status == 200 and isinstance(body, dict) else None


async def _delete(client: Any, direct: str | None, alias: str) -> int | None:
    status, _ = await _list_of(client).request(
        lambda: _http(client, "DELETE", f"{direct}/api/streams", {"src": alias}, auth=False) if direct is not None
        else _request(client, "DELETE", f"api/go2rtc/streams/{quote(alias, safe='')}"))
    return status


async def _put(client: Any, route: str, direct: str | None, alias: str, source: str) -> None:
    # The source holds credentials: one request, nothing kept or logged.
    await _list_of(client).request(
        lambda: _http(client, "PUT", f"{direct}/api/streams", {"name": alias, "src": source}, auth=False)
        if route == "go2rtc" and direct is not None
        else _request(client, "PUT", f"api/go2rtc/streams/{quote(alias, safe='')}", params={"src": source}))


def _consumers(streams: Mapping[str, Any], aliases: list[str]) -> int:
    total = 0
    for alias in aliases:
        item = streams.get(alias)
        consumers = item.get("consumers") if isinstance(item, Mapping) else None
        total += len(consumers) if isinstance(consumers, list) else 0
    return total


def public(record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Admin-facing projection: status and counts, never stream names or sources."""
    if not isinstance(record, Mapping):
        return None
    return {
        "status": record.get("status"),
        "reason": record.get("reason"),
        "cut": len(record.get("roots") or []) if record.get("status") in {"detached", "partial"} else 0,
        "uncovered": int(record.get("uncovered") or 0),
        "open_sessions": record.get("open_sessions"),
        "verified_at": record.get("verified_at"),
        "reapplied": int(record.get("reapplied") or 0),
        "via": record.get("via") if record.get("via") in {"go2rtc", "frigate"} else None,
    }


def owns_streams(record: Mapping[str, Any] | None) -> bool:
    """True while Frigate Privacy is responsible for removed restream roots."""
    return isinstance(record, Mapping) and record.get("status") in OWNED_STATES and bool(record.get("roots"))


def held_orphan(record: Mapping[str, Any] | None) -> bool:
    """A restore that waits for go2rtc's own API (literal password, never via Frigate).

    The pause may end anyway: the guard restores the stream once go2rtc
    answers, or closes the record when a Frigate restart recreated it.
    """
    return (
        isinstance(record, Mapping)
        and record.get("status") == "restore_failed"
        and record.get("reason") == "go2rtc_unreachable"
        and owns_streams(record)
    )


def pending(instance: Mapping[str, Any] | None, previous: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The durable intent saved before any stream is removed (crash-safe)."""
    planned = plan(instance)
    roots = list(planned["roots"]) if planned["status"] == "ready" else []
    if owns_streams(previous) and previous.get("entry_id") == planned["entry_id"]:
        roots = sorted(set(roots) | {alias for alias in previous.get("roots") or [] if isinstance(alias, str)})
    return {
        "requested": True, "entry_id": planned["entry_id"], "camera": planned["camera"],
        "status": "pending" if roots else planned["status"], "reason": planned.get("reason"),
        "roots": roots, "uncovered": planned["uncovered"], "open_sessions": None,
        "verified_at": None, "reapplied": 0, "vetted": False,
    }


async def async_detach(
    hass: Any, storage: Any, instance: Mapping[str, Any] | None, previous: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Remove the camera's restream roots and read the stream list back.

    ``previous`` is the camera's last record: roots that an earlier pause
    removed and never restored stay owned and are restored on resume. A root
    that was already absent for another reason is not claimed.
    """
    planned = plan(instance)
    record = pending(instance, previous)
    if planned["status"] != "ready" and record["status"] != "pending":
        return record
    client = _client(hass, record["entry_id"])
    if client is None:
        # Nothing was removed: no stream is owned.
        return {**record, "roots": [], "status": "unsupported", "reason": "frigate_client_unavailable"}
    direct = await _direct(client)
    listed = await _streams(client, direct)
    if listed is None:
        # Keep the intent: the guard removes the roots once Frigate answers.
        return {**record, "status": "unavailable", "reason": "frigate_unreachable"}
    inherited = set(record["roots"]) - set(planned["roots"]) if planned["status"] == "ready" else set(record["roots"])
    if owns_streams(previous):
        inherited |= {alias for alias in previous.get("roots") or [] if isinstance(alias, str)}
    roots = [alias for alias in record["roots"] if alias in listed or alias in inherited]
    fresh = [alias for alias in roots if alias in listed and alias not in inherited]
    allowed, skipped, error = await _vet(hass, client, fresh, direct)
    if error is not None:
        roots = [alias for alias in roots if alias not in fresh]
        if error == "frigate_unreachable" and fresh:
            # Keep the unvetted intent: the guard checks and cuts once Frigate answers.
            return {**record, "roots": sorted(set(roots) | set(fresh)), "status": "unavailable",
                    "reason": "frigate_unreachable", "vetted": False}
        if not roots:
            return {**record, "roots": [], "status": "unsupported", "reason": error}
    roots = [alias for alias in roots if alias not in skipped]
    if skipped and not roots:
        # Nothing removed: restoring would put the camera password in Frigate's log.
        return {**record, "roots": [], "status": "unsupported", "reason": "literal_credentials",
                "uncovered": int(record.get("uncovered") or 0) + len(skipped)}
    record["uncovered"] = int(record.get("uncovered") or 0) + len(skipped)
    record["vetted"] = True
    record["roots"] = roots
    record["open_sessions"] = _consumers(listed, roots)
    for alias in roots:
        if alias not in listed:
            continue
        require_open(hass, storage)
        status = await _delete(client, direct, alias)
        if direct is None and status in {401, 403, 404, 405} and alias == roots[0]:
            reason = "frigate_admin_required" if status in {401, 403} else "frigate_api_unsupported"
            return {**record, "roots": [], "status": "unsupported", "reason": reason}
    after = await _streams(client, direct)
    if after is None:
        return {**record, "status": "unavailable", "reason": "frigate_unreachable"}
    record["via"] = "go2rtc" if direct is not None else "frigate"
    # The HTTP status of DELETE is not proof: only the read-back list counts.
    if any(alias in after for alias in roots):
        return {**record, "status": "failed", "reason": "readback_failed"}
    record["verified_at"] = _now()
    record["status"] = "partial" if record["uncovered"] else "detached"
    record["reason"] = ("literal_credentials" if skipped else "source_not_restorable") if record["uncovered"] else None
    return record


async def async_enforce(hass: Any, storage: Any, record: Mapping[str, Any] | None) -> tuple[str, dict[str, Any] | None]:
    """Keep the owned roots removed while the pause is active.

    Returns ``verified``, ``reapplied``, ``unavailable``, ``failed`` or
    ``none`` (nothing to enforce) with the updated restream record.
    """
    if not owns_streams(record):
        return "none", dict(record) if isinstance(record, Mapping) else None
    updated = dict(record)
    client = _client(hass, record.get("entry_id"))
    direct = await _direct(client) if client is not None else None
    listed = await _streams(client, direct) if client is not None else None
    if listed is None:
        return "unavailable", updated
    back = [alias for alias in record["roots"] if alias in listed]
    if back and record.get("vetted") is False:
        allowed, skipped, error = await _vet(hass, client, back, direct)
        if error is not None:
            return ("unavailable" if error == "frigate_unreachable" else "failed"), updated
        if skipped:
            # Never cut while the camera password is written literally; stop owning it.
            updated["roots"] = [alias for alias in record["roots"] if alias not in skipped]
            updated["uncovered"] = int(record.get("uncovered") or 0) + len(skipped)
            back = [alias for alias in back if alias not in skipped]
            if not updated["roots"]:
                updated.update(status="unsupported", reason="literal_credentials", vetted=True)
                return "none", updated
        updated["vetted"] = True
    if back:
        for alias in back:
            require_open(hass, storage)
            await _delete(client, direct, alias)
        listed = await _streams(client, direct)
        if listed is None or any(alias in listed for alias in back):
            updated.update(status="failed", reason="readback_failed")
            return "failed", updated
        updated["reapplied"] = int(record.get("reapplied") or 0) + 1
    updated["verified_at"] = _now()
    if updated.get("status") not in {"detached", "partial"} or updated.get("uncovered") != record.get("uncovered"):
        updated["status"] = "partial" if int(updated.get("uncovered") or 0) else "detached"
        if updated["status"] == "partial" and updated.get("reason") not in {"literal_credentials", "source_not_restorable"}:
            updated["reason"] = "literal_credentials" if updated.get("uncovered") != record.get("uncovered") else "source_not_restorable"
        elif updated["status"] == "detached":
            updated["reason"] = None
    return ("reapplied" if back else "verified"), updated


async def async_restore(
    hass: Any, record: Mapping[str, Any] | None, wait: float = 0, give_up: Callable[[], bool] = bool
) -> dict[str, Any] | None:
    """Recreate the owned roots from Frigate's own config and read them back.

    ``wait``: seconds a root may take to appear after the request, unless ``give_up()``.

    Returns the updated record with ``status`` ``restored`` or
    ``restore_failed``; a record without owned roots is returned unchanged.
    """
    if not owns_streams(record):
        return dict(record) if isinstance(record, Mapping) else None
    updated = dict(record)
    aliases = [alias for alias in record["roots"] if isinstance(alias, str)]
    client = _client(hass, record.get("entry_id"))
    direct = await _direct(client) if client is not None else None
    listed = await _streams(client, direct) if client is not None else None
    if listed is None:
        updated.update(status="restore_failed", reason="frigate_unreachable")
        return updated
    held = False
    missing = [alias for alias in aliases if alias not in listed]
    if missing:
        status, raw = await _request(client, "GET", "api/config/raw_paths")
        go2rtc = raw.get("go2rtc") if status == 200 and isinstance(raw, Mapping) else None
        streams = go2rtc.get("streams") if isinstance(go2rtc, Mapping) else None
        if not isinstance(streams, Mapping):
            updated.update(status="restore_failed", reason="frigate_config_unavailable")
            return updated
        allow = literal_allowed(hass)
        for alias in missing:
            sources = _sources(streams.get(alias))
            if len(sources) != 1 or not isinstance(sources[0], str) or not sources[0]:
                continue
            route = _route(sources[0], direct, allow)
            if route is None:
                # Only Frigate's logged API is reachable: never send a literal
                # password there. The camera stays private; a Frigate restart
                # or a reachable go2rtc brings the stream back.
                held = True
                continue
            await _put(client, route, direct, alias, sources[0])
        streams = raw = go2rtc = None
        listed = await _streams(client, direct)
        for _ in range(0 if held else int(wait)):
            if give_up() or listed is not None and all(alias in listed for alias in aliases):
                break
            await asyncio.sleep(1)
            listed = await _streams(client, direct)
    if listed is None or any(alias not in listed for alias in aliases):
        updated.update(status="restore_failed", reason="go2rtc_unreachable" if held else "readback_failed")
        return updated
    updated.update(status="restored", reason=None, verified_at=_now())
    return updated
