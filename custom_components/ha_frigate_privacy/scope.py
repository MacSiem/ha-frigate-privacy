"""The targets a privacy pause owns (owner decision 21.12, 6.11.0 D7).

Pure helpers without Home Assistant imports, shared by control, the restart
guard and the scheduler.
"""

from __future__ import annotations

from typing import Any

from .const import CUSTOM_SCOPE, FEATURES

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


def adopt_unknown_targets(record: dict[str, Any], outcomes: dict[str, str]) -> dict[str, Any]:
    """Record updates for targets whose state before the pause was unknown.

    Seen on and turned off by a re-apply, such a target is turned on again when
    the pause ends (like the switches the pause turned off); seen off it stays
    off (like a target that was already off).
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
        if outcome == "reapplied":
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
                target_outcomes[entity_id] = "paused" if outcomes.get(entity_id) == "reapplied" else "preexisting_off"
    camera = record.get("camera_entity_id")
    if record.get("camera_unknown_prepause") and camera and not record.get("camera_migrated_unknown"):
        outcome = outcomes.get(camera)
        if outcome == "reapplied":
            updates.update(camera_toggled=True, camera_unknown_prepause=False)
            target_outcomes[camera] = "paused"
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


def can_complete(record: dict[str, Any]) -> bool:
    """Whether a settled pause may be taken to the full scope now.

    Not while Frigate itself is interrupted: the restart guard owns the pause
    then. A target that did not obey the guard's own attempt may be tried again.
    """
    return (record.get("phase") or "paused") in {"paused", "partial"} and not (
        record.get("resume_blocked") or record.get("interruption")
    )
