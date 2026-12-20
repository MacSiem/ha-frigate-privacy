"""Cut and restore a camera's go2rtc restream through Frigate's own API.

Frigate 0.17+ exposes ``PUT``/``DELETE /api/go2rtc/streams/{name}`` (admin
role) and ``GET /api/config/raw_paths`` (admin, unmasked stream sources).
Deleting a stream removes it from go2rtc's runtime map: new RTSP, WebRTC and
MSE clients, Home Assistant's own go2rtc and derived ``ffmpeg:<stream>``
streams can no longer open it. go2rtc 1.9.x does not disconnect sessions that
were already open, and a go2rtc or Frigate restart recreates every stream from
the Frigate config, so an active pause is re-checked and re-applied.

Stream sources contain camera credentials. They are read from Frigate only at
restore time, sent back to Frigate in one request and never stored, logged,
returned or included in events. Only stream names and counts are persisted.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlsplit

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
    if not isinstance(config, Mapping) or not isinstance(camera, str) or not instance.get("entry_id"):
        return {**base, "status": "unknown", "reason": "frigate_config_unavailable"}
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
    """One request on the Frigate integration's session; never logs URL, params or body."""
    url = f"{client._host.rstrip('/')}/{path}"  # noqa: SLF001 - documented client attribute
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT):
            headers = await client.get_auth_headers()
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


async def _streams(client: Any) -> dict[str, Any] | None:
    status, body = await _request(client, "GET", "api/go2rtc/streams")
    return body if status == 200 and isinstance(body, dict) else None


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
    }


def owns_streams(record: Mapping[str, Any] | None) -> bool:
    """True while Frigate Privacy is responsible for removed restream roots."""
    return isinstance(record, Mapping) and record.get("status") in OWNED_STATES and bool(record.get("roots"))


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
        "verified_at": None, "reapplied": 0,
    }


async def async_detach(
    hass: Any, instance: Mapping[str, Any] | None, previous: Mapping[str, Any] | None = None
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
    listed = await _streams(client)
    if listed is None:
        # Keep the intent: the guard removes the roots once Frigate answers.
        return {**record, "status": "unavailable", "reason": "frigate_unreachable"}
    inherited = set(record["roots"]) - set(planned["roots"]) if planned["status"] == "ready" else set(record["roots"])
    if owns_streams(previous):
        inherited |= {alias for alias in previous.get("roots") or [] if isinstance(alias, str)}
    roots = [alias for alias in record["roots"] if alias in listed or alias in inherited]
    record["roots"] = roots
    record["open_sessions"] = _consumers(listed, roots)
    for alias in roots:
        if alias not in listed:
            continue
        status, _ = await _request(client, "DELETE", f"api/go2rtc/streams/{quote(alias, safe='')}")
        if status in {401, 403, 404, 405} and alias == roots[0]:
            reason = "frigate_admin_required" if status in {401, 403} else "frigate_api_unsupported"
            return {**record, "roots": [], "status": "unsupported", "reason": reason}
    after = await _streams(client)
    if after is None:
        return {**record, "status": "unavailable", "reason": "frigate_unreachable"}
    # The HTTP status of DELETE is not proof: only the read-back list counts.
    if any(alias in after for alias in roots):
        return {**record, "status": "failed", "reason": "readback_failed"}
    record["verified_at"] = _now()
    record["status"] = "partial" if planned["uncovered"] else "detached"
    record["reason"] = "source_not_restorable" if planned["uncovered"] else None
    return record


async def async_enforce(hass: Any, record: Mapping[str, Any] | None) -> tuple[str, dict[str, Any] | None]:
    """Keep the owned roots removed while the pause is active.

    Returns ``verified``, ``reapplied``, ``unavailable``, ``failed`` or
    ``none`` (nothing to enforce) with the updated restream record.
    """
    if not owns_streams(record):
        return "none", dict(record) if isinstance(record, Mapping) else None
    updated = dict(record)
    client = _client(hass, record.get("entry_id"))
    listed = await _streams(client) if client is not None else None
    if listed is None:
        return "unavailable", updated
    back = [alias for alias in record["roots"] if alias in listed]
    if back:
        for alias in back:
            await _request(client, "DELETE", f"api/go2rtc/streams/{quote(alias, safe='')}")
        listed = await _streams(client)
        if listed is None or any(alias in listed for alias in back):
            updated.update(status="failed", reason="readback_failed")
            return "failed", updated
        updated["reapplied"] = int(record.get("reapplied") or 0) + 1
    updated["verified_at"] = _now()
    if updated.get("status") not in {"detached", "partial"}:
        updated["status"] = "partial" if int(updated.get("uncovered") or 0) else "detached"
        updated["reason"] = "source_not_restorable" if updated["status"] == "partial" else None
    return ("reapplied" if back else "verified"), updated


async def async_restore(hass: Any, record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Recreate the owned roots from Frigate's own config and read them back.

    Returns the updated record with ``status`` ``restored`` or
    ``restore_failed``; a record without owned roots is returned unchanged.
    """
    if not owns_streams(record):
        return dict(record) if isinstance(record, Mapping) else None
    updated = dict(record)
    aliases = [alias for alias in record["roots"] if isinstance(alias, str)]
    client = _client(hass, record.get("entry_id"))
    listed = await _streams(client) if client is not None else None
    if listed is None:
        updated.update(status="restore_failed", reason="frigate_unreachable")
        return updated
    missing = [alias for alias in aliases if alias not in listed]
    if missing:
        status, raw = await _request(client, "GET", "api/config/raw_paths")
        go2rtc = raw.get("go2rtc") if status == 200 and isinstance(raw, Mapping) else None
        streams = go2rtc.get("streams") if isinstance(go2rtc, Mapping) else None
        if not isinstance(streams, Mapping):
            updated.update(status="restore_failed", reason="frigate_config_unavailable")
            return updated
        for alias in missing:
            sources = _sources(streams.get(alias))
            if len(sources) != 1 or not isinstance(sources[0], str) or not sources[0]:
                continue
            # The source holds credentials: one request to Frigate, nothing kept.
            await _request(
                client, "PUT", f"api/go2rtc/streams/{quote(alias, safe='')}", params={"src": sources[0]}
            )
        streams = raw = go2rtc = None
        listed = await _streams(client)
    if listed is None or any(alias not in listed for alias in aliases):
        updated.update(status="restore_failed", reason="readback_failed")
        return updated
    updated.update(status="restored", reason=None, verified_at=_now())
    return updated
