"""The targets a privacy pause owns (owner decision 21.12, 6.11.0 D7).

Pure helpers without Home Assistant imports, shared by control, the restart
guard and the scheduler.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

try:
    from homeassistant.exceptions import HomeAssistantError
except ImportError:  # pragma: no cover - pure tests without Home Assistant
    HomeAssistantError = RuntimeError

from .const import CUSTOM_SCOPE, DOMAIN, FEATURE_SCOPES, FEATURES

# The pause tried to turn the target off, or was about to, and never saw it off.
UNFINISHED = frozenset({"pending", "readback_failed", "service_failed"})
CONFIRMED_OFF = frozenset({"paused", "preexisting_off"})
RESTREAM = "restream"  # restream.TARGET: the stream cut in ``failed`` and in re-apply outcomes
_SEEN = {"reapplied": "paused", "verified": "preexisting_off"}
# How long a new pause expects the "on" commands from the end of the last one.
RETURNING_FOR = timedelta(minutes=2)


def enforced_targets(record: dict[str, Any]) -> tuple[list[str], str | None]:
    """Every target a pause owns: the switches it turned off, those already off
    before it and those whose earlier state was unknown, plus the camera when
    its scope covers it (owner decision 21.12, 6.11.0 D7)."""
    switches = list(dict.fromkeys([
        *(record.get("switches") or []),
        *(record.get("preexisting_off") or []),
        *(record.get("unknown_prepause") or []),
    ]))
    camera = record.get("camera_entity_id")
    if not (camera and (record.get("camera_toggled") or record.get("camera_preexisting_off")
                        or record.get("camera_unknown_prepause"))):
        camera = None
    return switches, camera


def _parts(record: dict[str, Any]) -> set[str]:
    parts = set(record.get("features") or ()) or {
        "main": {"recordings", "snapshots"}, "sub": {"detect", "motion", "audio_detection"},
    }.get(str(record.get("stream_type")), {str(record.get("stream_type"))})
    return parts | ({"live_view"} if "camera" in parts else set())


def covers(stream_type: str, features: list[str] | None, record: dict[str, Any]) -> bool:
    """Whether a request for this scope asks for at least as much privacy as ``record`` has."""
    asked = {"stream_type": stream_type, "features": features}
    return full_scope(asked) or not full_scope(record) and _parts(asked) >= _parts(record)


def take_over_known_on(record: dict[str, Any]) -> dict[str, Any]:
    """Record updates for targets that were on when the pause tried to turn them off.

    The one rule for "was it on before": only a target that is on is ever
    planned, so a planned or failed target was on. It is turned on again when
    the pause ends, no matter when it went off or who finished the job. What
    the record already knows (off before the pause, or unknown since the
    migration of an older record) stays, also when someone turned the target
    on during the pause and it had to be turned off again.
    """
    outcomes = record.get("target_outcomes") or {}
    known = {*(record.get("preexisting_off") or []), *(record.get("unknown_prepause") or [])}
    switches = list(record.get("switches") or [])
    tried = [
        *(record.get("planned_switches") or []),
        *(record.get("extension_base_switches") or []),
        *(record.get("extension_planned_switches") or []),
        *(record.get("failed") or []),
        *(entity_id for entity_id, outcome in outcomes.items() if outcome in UNFINISHED),
    ]
    updates: dict[str, Any] = {}
    owned = list(dict.fromkeys([*switches, *(
        entity_id for entity_id in tried if entity_id.startswith("switch.") and entity_id not in known
    )]))
    if owned != switches:
        updates["switches"] = owned
    camera = record.get("camera_entity_id")
    if (
        camera
        and not (record.get("camera_toggled") or record.get("camera_preexisting_off")
                 or record.get("camera_unknown_prepause"))
        and (record.get("camera_planned") or record.get("camera_failed") or camera in tried)
    ):
        updates["camera_toggled"] = True
    return updates


def after_reapply(record: dict[str, Any], outcomes: dict[str, str]) -> dict[str, Any]:
    """Record updates once a re-apply has read the targets back (``outcomes``)."""
    updates = take_over_known_on(record)
    updates.update(adopt_unknown_targets({**record, **updates}, outcomes))
    current = {**record, **updates}
    done = {target for target, outcome in outcomes.items() if outcome in {"verified", "reapplied"}}
    stored = current.get("target_outcomes") or {}
    camera = current.get("camera_entity_id")
    off_before = {*(current.get("preexisting_off") or []), *([camera] if current.get("camera_preexisting_off") else [])}
    seen = {}
    for target, outcome in stored.items():
        if target in done and outcome not in CONFIRMED_OFF:
            seen[target] = "preexisting_off" if target in off_before else "paused"
        elif outcomes.get(target) in UNFINISHED:
            seen[target] = outcomes[target]  # it was off, but it is on now and does not obey
    if seen:
        updates["target_outcomes"] = {**stored, **seen}
    for field in ("failed", "unavailable"):
        values = list(current.get(field) or [])
        if any(target in done for target in values):
            updates[field] = [target for target in values if target not in done]
    if camera in done and current.get("camera_failed"):
        updates["camera_failed"] = False
    return updates


def never_off(record: dict[str, Any]) -> set[str]:
    """Targets this pause has not seen off yet (a channel as ``channel:<name>``).

    Finding one of them on proves nothing: it may never have gone off.
    """
    outcomes = {
        **(record.get("target_outcomes") or {}),
        **{f"channel:{name}": outcome for name, outcome in (record.get("channel_outcomes") or {}).items()},
    }
    return {
        *(record.get("failed") or []),
        *(target for target, outcome in outcomes.items() if outcome in UNFINISHED),
        *({
            *(record.get("unavailable") or []),
            *(target for target, outcome in outcomes.items() if outcome == "unavailable"),
        } - set(record.get("confirmed_off") or [])),  # seen off before it became unavailable
    }


class StorageWriteError(HomeAssistantError):
    """What privacy does next could not be stored, so it is not done."""

    def __init__(self, reason: str, key: str = "not_stored") -> None:
        super().__init__(reason)
        self.translation_domain, self.translation_key = DOMAIN, key


def severity(err: BaseException, level: int = logging.WARNING) -> int:
    """How to log ``err``. What closing refuses is no error: the next instance carries it on."""
    return logging.DEBUG if getattr(err, "translation_key", None) == "integration_closing" else level


def require_open(hass: Any, storage: Any) -> None:
    """Refuse to turn anything off once this instance of the integration closes.

    Nothing can be stored then, so nobody would know what to turn on again. A
    request that was cut short is carried on by the next instance instead.
    """
    if getattr(storage, "closing", False) or getattr(hass, "is_stopping", False):
        raise StorageWriteError("Frigate Privacy is closing", "integration_closing")


def asked_again(record: dict[str, Any]) -> dict[str, Any] | None:
    """A request for privacy that waited when Home Assistant stopped or the integration was
    loaded again, unless the time it asked for is over."""
    asked = record.get("asked_again")
    if not isinstance(asked, dict):
        return None
    ends_at = asked.get("ends_at")
    return asked if ends_at is None or datetime.fromisoformat(ends_at) > datetime.now(timezone.utc) else None


def person_asked_again(record: dict[str, Any]) -> dict[str, Any] | None:
    """The same, but not for a schedule: that asks again by itself while its window lasts."""
    asked = asked_again(record)
    return None if asked and asked.get("schedule") else asked


def restore_cut_short(record: dict[str, Any] | None) -> bool:
    """Whether the rest was being turned on again after a manual change when that was cut short."""
    return bool(record and not record.get("active", True) and record.get("override_restore") == "pending")


def asked_at(record: dict[str, Any]) -> datetime | None:
    """When privacy was asked for last: this overrules every command before it."""
    try:
        return datetime.fromisoformat(record.get("asked_at") or record["started_at"])
    except (KeyError, TypeError, ValueError):
        return None


def returning_targets(record: dict[str, Any], at: datetime | None = None) -> list[str]:
    """Targets of this pause that the end of the last one told to go on, moments ago.

    Frigate obeys late, but in order: that "on" can still arrive, before the
    "off" of this pause. For a short time it is no proof of a manual change.
    ``at``: when the target went on (default: now).
    """
    returning = record.get("returning") or {}
    try:
        expected = (at or datetime.now(timezone.utc)) < datetime.fromisoformat(returning["until"])
    except (KeyError, TypeError, ValueError):
        return []
    return list(returning.get("targets") or []) if expected else []


def told_off(record: dict[str, Any]) -> set[str]:
    """Targets that may still carry out an "off" after the pause has ended.

    Frigate obeys late, but in order. The pause (or a resume that failed and
    turned things off again) sent "off" and did not see it happen. Such a target
    needs an "on" at the end also when it reads as on.
    """
    outcomes = record.get("resume_target_outcomes") or {}
    late = never_off(record) | {
        target for target, outcome in outcomes.items() if str(outcome).startswith("re_pause_")}
    if (record.get("restream") or {}).get("status") in {"pending", "failed", "unavailable"}:
        late.add(RESTREAM)
    else:
        late.discard(RESTREAM)
    # Read back off, but maybe only from the "off" of the pause before this one.
    return late | set(returning_targets(record))


def wants_cut(record: dict[str, Any]) -> bool:
    """Whether the scope of the pause includes cutting the go2rtc stream."""
    return full_scope(record) or record.get("stream_type") == "camera" or "camera" in (record.get("features") or ())


_NO_CONFIG = "frigate_config_unavailable"


def cut_untried(record: dict[str, Any]) -> bool:
    """Whether the stream should be cut and Frigate's configuration was never there to try it."""
    cut = record.get("restream")
    return wants_cut(record) and (
        cut is None or (cut.get("status"), cut.get("reason")) == ("unknown", _NO_CONFIG))


def channels_untried(record: dict[str, Any]) -> list[str]:
    """Channels of the pause that nobody could look at without Frigate's configuration."""
    return [name for name, item in (record.get("channel_capabilities") or {}).items()
            if isinstance(item, dict) and item.get("reason") == _NO_CONFIG]


def channels_unread(record: dict[str, Any]) -> list[str]:
    """Channels that Frigate has, but whose state had not come when the pause looked at them."""
    outcomes = record.get("channel_outcomes") or {}
    return [name for name, item in (record.get("channel_capabilities") or {}).items()
            if isinstance(item, dict) and item.get("status") == "supported" and outcomes.get(name) == "unknown"]


def config_missing(record: dict[str, Any]) -> bool:
    """Whether the stream or a channel may still work because nobody could look at it yet.

    Frigate's configuration was not there, or the state of a channel has not come.

    Not for a camera without a Frigate entry: nothing will ever be known about it.
    """
    cut = record.get("restream") or {}
    return bool(channels_untried(record) or channels_unread(record) or cut.get("entry_id") and cut_untried(record))


def cut_missing(record: dict[str, Any]) -> bool:
    """Whether the stream should be cut and nothing says yet that it is, or that it cannot be."""
    return wants_cut(record) and (record.get("restream") or {}).get("status") in {
        None, "pending", "failed", "unavailable"}


def not_supported(record: dict[str, Any]) -> bool:
    """Whether an administrator chose a part that this Frigate does not have."""
    explicit = not record.get("extension") and bool(
        record.get("features") or record.get("stream_type") in FEATURE_SCOPES)
    channels = set((record.get("channel_outcomes") or {}).values())
    return bool(explicit and (record.get("skipped") or channels & {"unsupported", "unknown"}))


def can_finish(record: dict[str, Any]) -> bool:
    """Whether a check can finish an incomplete pause although every target is off.

    The stream still has to be cut, or everything is done and only the record
    does not say so yet. What Frigate does not support stays incomplete.
    """
    return record.get("phase") == "partial" and not config_missing(record) and bool(
        cut_missing(record) or RESTREAM in (record.get("failed") or ())
        or not (never_off(record) or not_supported(record))
    )


def incomplete(record: dict[str, Any]) -> bool:
    """Whether the stored evidence still names something the pause has not stopped."""
    channels = set((record.get("channel_outcomes") or {}).values())
    return bool(
        record.get("failed") or record.get("unavailable") or record.get("camera_failed")
        or set((record.get("target_outcomes") or {}).values()) - {*CONFIRMED_OFF, "missing"}
        or channels & {*UNFINISHED, "unavailable"}
        or not_supported(record)
        or cut_missing(record) or config_missing(record)
    )


def adopt_unknown_targets(record: dict[str, Any], outcomes: dict[str, str]) -> dict[str, Any]:
    """Record updates for targets whose state before the pause was unknown.

    Seen on by a re-apply, such a target is turned on again when the pause ends
    (like the switches the pause turned off), also when it did not obey at
    once; seen off it stays off (like a target that was already off).
    """
    updates: dict[str, Any] = {}
    # Targets added by the migration of an older record: seen on after a
    # restart says nothing about their state before the pause (owner decision
    # 21.12), so they stay unknown and are left off when the pause ends.
    migrated = set(record.get("migrated_unknown") or [])
    unknown = [entity_id for entity_id in record.get("unknown_prepause") or [] if entity_id not in migrated]
    switches = list(record.get("switches") or [])
    preexisting = list(record.get("preexisting_off") or [])
    left = []
    for entity_id in unknown:
        outcome = outcomes.get(entity_id)
        if outcome == "reapplied" or outcome in UNFINISHED:
            switches.append(entity_id)
        elif outcome == "verified":
            preexisting.append(entity_id)
        else:
            left.append(entity_id)
    target_outcomes = dict(record.get("target_outcomes") or {})
    unavailable = list(record.get("unavailable") or [])
    if left != unknown:
        updates.update(switches=list(dict.fromkeys(switches)), preexisting_off=list(dict.fromkeys(preexisting)),
                       unknown_prepause=[*left, *(e for e in record.get("unknown_prepause") or [] if e in migrated)])
        for entity_id in unknown:
            if entity_id not in left:
                target_outcomes[entity_id] = _SEEN.get(outcomes[entity_id], outcomes[entity_id])
    camera = record.get("camera_entity_id")
    if record.get("camera_unknown_prepause") and camera and not record.get("camera_migrated_unknown"):
        outcome = outcomes.get(camera)
        if outcome == "reapplied" or outcome in UNFINISHED:
            updates.update(camera_toggled=True, camera_unknown_prepause=False)
            target_outcomes[camera] = _SEEN.get(outcome, outcome)
        elif outcome == "verified":
            updates.update(camera_preexisting_off=True, camera_unknown_prepause=False)
            target_outcomes[camera] = "preexisting_off"
    if updates:
        seen = {entity_id for entity_id in unknown if entity_id not in left}
        if updates.get("camera_unknown_prepause") is False:
            seen.add(camera)
        updates["target_outcomes"] = target_outcomes
        updates["unavailable"] = [entity_id for entity_id in unavailable if entity_id not in seen]
    return updates


def full_scope(record: dict[str, Any]) -> bool:
    """Whether a pause covers everything, not a part an administrator chose.

    A pause that a schedule took over (``extension``) was widened to the full
    scope; records written before 6.11.0 kept the narrower scope name then.
    """
    if record.get("extension"):
        return True
    features = record.get("features")
    if features or record.get("stream_type") == CUSTOM_SCOPE:
        return set(features or ()) >= set(FEATURES) - {"live_view"}
    return (record.get("stream_type") or "all") == "all"


def all_returned(record: dict[str, Any]) -> bool:
    """Whether everything an ended pause had turned off was read back on."""
    owned = {*(record.get("switches") or []), *([record.get("camera_entity_id")] if record.get("camera_toggled") else [])}
    channels = (record.get("channel_resume_outcomes") or {}).values()
    return not (
        owned - set(record.get("resume_completed") or [])
        or record.get("check_after_end")  # a late "off" may still arrive
        or record.get("unknown_prepause") or record.get("camera_unknown_prepause")
        or any(value == "unknown" or str(value).startswith("restore_") for value in channels)
        or (record.get("restream") or {}).get("status") == "restore_failed"
    )


def can_complete(record: dict[str, Any]) -> bool:
    """Whether a settled pause may be taken to the full scope now.

    Not while Frigate itself is interrupted: the restart guard owns the pause
    then. A target that did not obey the guard's own attempt may be tried again.
    """
    return (record.get("phase") or "paused") in {"paused", "partial"} and not record.get("interruption")


def schedule_holds(record: dict[str, Any]) -> bool:
    """Whether a schedule keeps this pause on now.

    Not one whose window is over and whose end failed: only a person ends that.
    """
    return bool(record.get("active_schedule_ids")
                or record.get("source") == "schedule" and not record.get("resume_blocked"))


def kept_after_failed_end(
    record: dict[str, Any], outcomes: dict[str, str], channels: list[str]
) -> dict[str, Any]:
    """Record updates that make a pause whose end failed an incomplete pause like any other.

    ``outcomes``: how turning things off again went. What did not go off is not
    off yet; what the end told to go on (also ``channels``) may still obey late.
    """
    owned = {*(record.get("switches") or []), *([record.get("camera_entity_id")] if record.get("camera_toggled") else [])}
    told = [*(target for target in outcomes if target in owned), *(f"channel:{name}" for name in channels)]
    returning = list(dict.fromkeys([*returning_targets(record), *told]))
    channel_set = record.get("channel_set") or {}
    return {
        "target_outcomes": {**(record.get("target_outcomes") or {}), **{
            target: "readback_failed" for target, outcome in outcomes.items() if outcome != "repaused"}},
        "channel_outcomes": {**(record.get("channel_outcomes") or {}), **dict.fromkeys(channels, "readback_failed")},
        "channel_set": {**channel_set, **{name: {**channel_set[name], "confirmed": False} for name in channels}},
        "returning": {
            "targets": returning, "until": (datetime.now(timezone.utc) + RETURNING_FOR).isoformat(),
        } if returning else None,
        "reason": "pause_incomplete", "last_verified_state": "partial",
        "verifying_targets": None, "verify_from": None, "reason_before_verify": None,
    }
