"""Who told a Frigate target what, and when: the last command wins.

Frigate obeys in order, but sometimes many seconds late, and Home Assistant
then no longer says whose command a change was. Every command sent through
Home Assistant is therefore remembered here for a short time: the
integration's own ones and everyone else's (a person, an automation).
"""

from __future__ import annotations

from collections.abc import Iterable
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple

from .const import DATA_COMMANDS, DOMAIN
from .scope import RETURNING_FOR, require_open

# Home Assistant gives every change of an entity the context of the last
# command for 5 seconds, so a late change can look like the newest command.
OWN_ECHO = timedelta(seconds=10)
_SERVICES = {"turn_on", "turn_off", "toggle"}
_OFF = {"off", "idle"}
# The integration's command that Home Assistant announces next. It is used up by
# that announcement: whatever the command sets off is not the integration's.
_own: ContextVar[list[str]] = ContextVar("frigate_privacy_own_command")


class Command(NamedTuple):
    """The last command someone else gave to one target."""

    on: bool
    at: datetime
    person: bool
    context_id: str | None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def targeted(hass: Any, domain: str, service: str, data: dict[str, Any]) -> set[str]:
    """Every switch and camera a command reaches, also through a group, device, area, floor or label."""
    try:
        try:
            from homeassistant.helpers import target  # noqa: PLC0415 - since Home Assistant 2025.7
        except ImportError:
            from homeassistant.core import ServiceCall  # noqa: PLC0415
            from homeassistant.helpers import service as helper  # noqa: PLC0415

            found = helper.async_extract_referenced_entity_ids(hass, ServiceCall(hass, domain, service, data))
        else:
            selection = getattr(target, "TargetSelection", None) or target.TargetSelectorData
            found = target.async_extract_referenced_entity_ids(hass, selection(data))
        ids = {*found.referenced, *found.indirectly_referenced}
    except Exception:  # noqa: BLE001 - what is named directly is still known
        ids = data.get("entity_id") or []
        ids = {ids} if isinstance(ids, str) else set(ids)
    if "all" in ids:
        ids = set(hass.states.async_entity_ids(domain))
    return {item for item in ids if item.startswith(("switch.", "camera."))}


class Commands:
    """The last commands of this Home Assistant run."""

    def __init__(self) -> None:
        self._sent: dict[str, dict[str, datetime]] = {}  # target: context: when
        self._others: dict[str, Command] = {}
        self._told_on: dict[str, datetime] = {}
        self._people: dict[str, datetime] = {}
        self._under_way: list[tuple[str, str | None]] = []  # own commands that Home Assistant still carries out

    def begin_own(self, target: str, context: Any | None) -> None:
        self._under_way.append((target, getattr(context, "id", None)))
        self.note_own(target, context)

    def end_own(self, target: str, context: Any | None) -> None:
        """Its answer may come only now, however long Home Assistant held the command."""
        done = (target, getattr(context, "id", None))
        if done in self._under_way:
            del self._under_way[self._under_way.index(done)]
        self.note_own(target, context)

    def note_own(self, target: str, context: Any | None) -> None:
        now = _now()
        self._sent[target] = {key: at for key, at in self._sent.get(target, {}).items() if now - at < OWN_ECHO}
        if context_id := getattr(context, "id", None):
            self._sent[target][context_id] = now

    def note(self, hass: Any, data: dict[str, Any], context: Any | None) -> set[str]:
        """Remember a command from outside the integration; returns what it turns off."""
        context_id, now = getattr(context, "id", None), _now()
        person = bool(getattr(context, "user_id", None)) or getattr(context, "parent_id", None) in self._people
        if person and context_id:
            self._people[context_id] = now
            for key in sorted(self._people, key=self._people.get)[:-256]:
                del self._people[key]
        domain, service = data.get("domain"), data.get("service")
        if own := _own.get(None):
            own.clear()
            return set()
        if domain not in {"switch", "camera", "homeassistant"} or service not in _SERVICES:
            return set()
        off = set()
        for target in targeted(hass, domain, service, data.get("service_data") or {}):
            state = getattr(hass.states.get(target), "state", None)
            on = service == "turn_on" or service == "toggle" and state in _OFF
            self._others[target] = Command(on, now, person, context_id)
            if on:
                self._told_on[target] = now
            else:
                off.add(target)
        return off

    def turned_on(self, context: Any | None) -> set[str]:
        """Targets that a person told to go on with the command of this context."""
        context_id = getattr(context, "id", None)
        return {target for target, command in self._others.items()
                if context_id and command.on and command.person and command.context_id == context_id}

    def by_person(self, context: Any | None) -> bool:
        """Whether a person is behind a context, also through an automation or script they ran."""
        return bool(getattr(context, "user_id", None)) or getattr(context, "parent_id", None) in self._people

    def told_on(self, target: str, since: datetime | None) -> Command | None:
        """The last word on ``target`` when it was someone's "on" after ``since``, moments ago."""
        command = self._others.get(target)
        if command and command.on and (since is None or command.at > since) and _now() - command.at < RETURNING_FOR:
            return command
        return None

    def overruled(self, target: str, since: datetime | None) -> bool:
        """Whether an "on" that something newer (an "off", or privacy at ``since``) replaced may still arrive."""
        at = self._told_on.get(target)
        return bool(at and _now() - at < RETURNING_FOR and not self.told_on(target, since))

    def on_its_way(self, hass: Any, targets: Iterable[str], since: datetime | None = None) -> list[str]:
        """Targets that someone told to go on (after ``since``) and that have not answered yet."""
        found = []
        for target in targets:
            command, state = self.told_on(target, since), hass.states.get(target)
            changed = getattr(state, "last_changed", None)
            if command and getattr(state, "state", None) in _OFF and (changed is None or changed <= command.at):
                found.append(target)
        return found

    def known(self, target: str, context_id: str | None) -> bool:
        """Whether a change only carries the context of a command that is already judged here."""
        command = self._others.get(target)
        return self.echo(target, context_id) or bool(context_id and command and command.context_id == context_id)

    def echo(self, target: str, context_id: str | None) -> bool:
        """Whether a change carries the context of a command the integration sent moments ago."""
        if context_id and (target, context_id) in self._under_way:
            return True
        at = self._sent.get(target, {}).get(context_id)
        return bool(at and _now() - at < OWN_ECHO)


def commands(hass: Any) -> Commands:
    data = getattr(hass, "data", None)
    if not isinstance(data, dict):
        return Commands()
    return data.setdefault(DOMAIN, {}).setdefault(DATA_COMMANDS, Commands())


async def async_turn_off(hass: Any, storage: Any, target: str, context: Any | None = None) -> None:
    """The only way in which the integration turns a switch or a camera off."""
    require_open(hass, storage)
    await async_command(hass, target, False, context)


async def async_command(hass: Any, target: str, on: bool, context: Any | None = None) -> None:
    """Send one command of the integration itself."""
    announced = [target]
    token = _own.set(announced)
    known = commands(hass)
    known.begin_own(target, context)
    try:
        await hass.services.async_call(
            target.split(".", 1)[0], "turn_on" if on else "turn_off", {"entity_id": target}, blocking=True,
            **({"context": context} if context is not None else {}),
        )
    finally:
        known.end_own(target, context)
        announced.clear()
        _own.reset(token)
