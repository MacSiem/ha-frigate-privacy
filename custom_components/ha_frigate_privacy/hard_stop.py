"""Optional hard stop: stop the whole Frigate add-on through the Supervisor.

A per-camera pause leaves the go2rtc restream (RTSP/WebRTC) and its audio
running, because go2rtc runs inside Frigate. On Supervisor installs (Home
Assistant OS or Supervised) with a Frigate add-on, an administrator can opt in
to stopping the add-on itself. That stops Frigate processing and its embedded
go2rtc restream and audio for every camera. The camera's own stream or app is
not affected.

Every stop and start is confirmed by reading the add-on state back from the
Supervisor. Nothing is reported as done without that readback, the intent is
saved before the add-on is touched, and a start that cannot be confirmed is
retried a bounded number of times and stays visible as a problem.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from .const import (
    DATA_HARD_STOP,
    DOMAIN,
    EVENT_FRIGATE_STARTED,
    EVENT_FRIGATE_STOPPED,
    EVENT_HARD_STOP_FAILED,
    EVENT_STATE_CHANGED,
    OPTION_HARD_STOP_ADDON,
    OPTION_HARD_STOP_ENABLED,
)

_LOGGER = logging.getLogger(__name__)

PHASE_IDLE = "idle"
PHASE_STOPPING = "stopping"
PHASE_STOPPED = "stopped"
PHASE_STARTING = "starting"
PHASE_STOP_FAILED = "stop_failed"
PHASE_START_FAILED = "start_failed"
PHASES = (PHASE_IDLE, PHASE_STOPPING, PHASE_STOPPED, PHASE_STARTING, PHASE_STOP_FAILED, PHASE_START_FAILED)
# Any phase other than idle may leave Frigate stopped: per-camera control waits.
ACTIVE_PHASES = frozenset(PHASES) - {PHASE_IDLE}
PROBLEM_PHASES = frozenset({PHASE_STOP_FAILED, PHASE_START_FAILED})
# Frigate is down on purpose (stop requested or confirmed, start in progress).
FRIGATE_DOWN_PHASES = frozenset({PHASE_STOPPING, PHASE_STOPPED, PHASE_STARTING})

# Readback: the Supervisor call returns once the container changed state, but
# the add-on state can lag a few seconds behind it.
VERIFY_ATTEMPTS = 10
VERIFY_DELAY = 3.0
# A start that cannot be confirmed is retried like an incomplete re-apply.
START_RETRY_ATTEMPTS = 4
START_RETRY_DELAY = 30.0
# While active, the add-on state is read back periodically, so a start from
# outside (Supervisor UI) or a missed deadline does not stay unnoticed.
RECONCILE_INTERVAL = 60.0
# Frigate needs time to load its cameras after the add-on reports started.
SETTLE_AFTER_START = timedelta(seconds=120)
MAX_DURATION_MINUTES = 1440
# After a requested stop the Supervisor reports "stopped", or "error" when the
# container exits with a non-zero code (Frigate 0.18 does on SIGTERM). Both mean
# the add-on is not running, so both confirm a stop.
ADDON_DOWN_STATES = frozenset({"stopped", "error"})

NOTIFICATION_ID = f"{DOMAIN}_frigate_hard_stop"

_FRIGATE_SLUG = re.compile(r"^[a-z0-9]+_frigate(?:[-_.][a-z0-9_.-]*)?$", re.IGNORECASE)


class HardStopError(Exception):
    """A hard-stop request was refused before any add-on control."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def is_frigate_addon_slug(slug: Any) -> bool:
    """Frigate add-ons: ``<repo>_frigate`` plus variants (-fa, -beta, -fa-beta).

    The Frigate Proxy add-on only forwards to a remote Frigate; stopping it
    would not stop Frigate or go2rtc, so it is never offered.
    """
    return isinstance(slug, str) and bool(_FRIGATE_SLUG.match(slug)) and "proxy" not in slug.lower()


def supervisor_available(hass: Any) -> bool:
    """True on Home Assistant OS / Supervised installs (hassio is loaded)."""
    try:
        from homeassistant.helpers.hassio import is_hassio  # noqa: PLC0415

        return bool(is_hassio(hass))
    except Exception:  # noqa: BLE001 - lightweight fixtures, older cores
        components = getattr(getattr(hass, "config", None), "components", None) or ()
        return "hassio" in components


def _read_installed_addons(hass: Any) -> list[dict[str, Any]]:
    """Installed add-ons from the Supervisor data HA already keeps in memory."""
    try:
        from homeassistant.components import hassio  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return []
    for getter in ("get_addons_list", "get_apps_list"):
        function = getattr(hassio, getter, None)
        if function is None:
            continue
        try:
            items = function(hass)
        except Exception:  # noqa: BLE001 - Supervisor data not ready yet
            continue
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    function = getattr(hassio, "get_supervisor_info", None)
    if function is not None:
        try:
            items = (function(hass) or {}).get("addons")
        except Exception:  # noqa: BLE001
            items = None
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    function = getattr(hassio, "get_addons_info", None)
    if function is not None:
        try:
            info = function(hass) or {}
        except Exception:  # noqa: BLE001
            info = {}
        return [{"slug": slug, **(value or {})} for slug, value in info.items()]
    return []


async def _read_addon_state(hass: Any, slug: str) -> str | None:
    """Fresh add-on state from the Supervisor API; None when it cannot be read."""
    try:
        from homeassistant.components import hassio  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None
    client_getter = getattr(hassio, "get_supervisor_client", None)
    if client_getter is not None:
        try:
            info = await client_getter(hass).addons.addon_info(slug)
        except Exception as err:  # noqa: BLE001 - reported as unknown, never as done
            _LOGGER.debug("Reading the Frigate add-on state failed (%s)", type(err).__name__)
            return None
        state = getattr(info, "state", None)
        return str(getattr(state, "value", state)) if state is not None else None
    # Older cores without the Supervisor client: event-updated cached state.
    getter = getattr(hassio, "get_addons_info", None)
    if getter is None:
        return None
    try:
        info = (getter(hass) or {}).get(slug) or {}
    except Exception:  # noqa: BLE001
        return None
    state = info.get("state")
    return str(state) if state is not None else None


def _parse(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def get_manager(hass: Any) -> "HardStopManager | None":
    return (getattr(hass, "data", None) or {}).get(DOMAIN, {}).get(DATA_HARD_STOP)


def refuses_camera_requests(hass: Any) -> bool:
    """Per-camera pause/resume/extend is refused while a hard stop is active."""
    manager = get_manager(hass)
    return bool(manager and manager.active)


def blocks_control(hass: Any) -> bool:
    """Scheduler: no schedule, deadline or override work while Frigate is down
    on purpose and shortly after it started again."""
    manager = get_manager(hass)
    return bool(manager and manager.blocks_control())


def frigate_down_on_purpose(hass: Any) -> bool:
    manager = get_manager(hass)
    return bool(manager and manager.phase in FRIGATE_DOWN_PHASES)


class HardStopManager:
    """Own the hard-stop record, the Supervisor calls, timers and recovery."""

    def __init__(
        self,
        hass: Any,
        storage: Any,
        entry: Any,
        *,
        addon_state: Callable[[str], Awaitable[str | None]] | None = None,
        installed_addons: Callable[[], list[dict[str, Any]]] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.hass = hass
        self.storage = storage
        self.entry = entry
        self._addon_state = addon_state or (lambda slug: _read_addon_state(hass, slug))
        self._installed = installed_addons or (lambda: _read_installed_addons(hass))
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._record: dict[str, Any] = {"phase": PHASE_IDLE}
        self._lock = asyncio.Lock()
        self._deadline: asyncio.TimerHandle | None = None
        self._retry: asyncio.TimerHandle | None = None
        self._reconcile: asyncio.TimerHandle | None = None
        self._tasks: set[asyncio.Future] = set()
        self._start_attempts = 0
        self._unsub_started = None
        self._closed = False

    # ------------------------------------------------------------------ state
    @property
    def record(self) -> dict[str, Any]:
        return dict(self._record)

    @property
    def phase(self) -> str:
        phase = self._record.get("phase")
        return phase if phase in PHASES else PHASE_IDLE

    @property
    def active(self) -> bool:
        return self.phase in ACTIVE_PHASES

    def blocks_control(self) -> bool:
        if self.active:
            return True
        started = _parse(self._record.get("started_at"))
        return bool(started and self._now() < started + SETTLE_AFTER_START)

    def _options(self) -> dict[str, Any]:
        return dict(getattr(self.entry, "options", None) or {})

    def addons(self) -> list[dict[str, str]]:
        if not supervisor_available(self.hass):
            return []
        found: dict[str, dict[str, str]] = {}
        for item in self._installed() or []:
            slug = item.get("slug")
            if is_frigate_addon_slug(slug):
                found[slug] = {"slug": slug, "name": str(item.get("name") or slug)}
        return [found[slug] for slug in sorted(found)]

    def availability(self) -> dict[str, Any]:
        """Whether the capability exists here, is opted in, and which add-on."""
        if not supervisor_available(self.hass):
            return {"supported": False, "allowed": False, "reason": "not_supervisor", "addon": None, "addons": []}
        addons = self.addons()
        if not addons:
            return {"supported": False, "allowed": False, "reason": "no_frigate_addon", "addon": None, "addons": []}
        options = self._options()
        chosen = options.get(OPTION_HARD_STOP_ADDON)
        slugs = [item["slug"] for item in addons]
        addon = chosen if chosen in slugs else slugs[0] if len(slugs) == 1 else None
        if not options.get(OPTION_HARD_STOP_ENABLED):
            reason = "disabled"
        elif addon is None:
            reason = "addon_not_selected"
        else:
            reason = None
        return {"supported": True, "allowed": reason is None, "reason": reason, "addon": addon, "addons": addons}

    def status(self) -> dict[str, Any]:
        """Public, non-sensitive hard-stop state for get_status, WS and entities."""
        availability = self.availability()
        record = self._record
        phase = self.phase
        addon = record.get("addon") if phase in ACTIVE_PHASES else availability["addon"]
        names = {item["slug"]: item["name"] for item in availability["addons"]}
        stopped = phase in FRIGATE_DOWN_PHASES
        return {
            "available": availability["supported"],
            "allowed": availability["allowed"],
            "unavailable_reason": availability["reason"],
            "addons": availability["addons"],
            "addon": addon,
            "addon_name": names.get(addon, addon),
            "phase": phase,
            "active": phase in ACTIVE_PHASES,
            "problem": phase in PROBLEM_PHASES,
            "frigate_stopped": stopped,
            "message": "Frigate stopped by Frigate Privacy" if stopped else None,
            "ends_at": record.get("ends_at") if phase in ACTIVE_PHASES else None,
            "stopped_at": record.get("stopped_at") if phase in ACTIVE_PHASES else None,
            "started_at": record.get("started_at") if phase == PHASE_IDLE else None,
            "addon_state": record.get("addon_state"),
            "reason": record.get("reason"),
        }

    # -------------------------------------------------------------- lifecycle
    async def async_setup(self) -> None:
        loaded = await self.storage.async_get_hard_stop()
        if isinstance(loaded, dict) and loaded.get("phase") in PHASES:
            self._record = loaded
        if not self.active:
            return
        if getattr(self.hass, "is_running", True):
            self._track(self.async_recover())
        else:
            bus = getattr(self.hass, "bus", None)
            if bus is not None and hasattr(bus, "async_listen_once"):
                async def _on_started(_event: Any) -> None:
                    await self.async_recover()

                self._unsub_started = bus.async_listen_once("homeassistant_started", _on_started)

    async def async_unload(self) -> None:
        """Stop timers only; the durable record resumes them after a reload."""
        self._closed = True
        if self._unsub_started:
            try:
                self._unsub_started()
            except Exception:  # noqa: BLE001 - already fired
                pass
            self._unsub_started = None
        self._cancel_timers()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def async_recover(self) -> None:
        """After an HA restart: never leave Frigate stopped past its deadline."""
        self._unsub_started = None
        phase = self.phase
        if phase in {PHASE_STARTING, PHASE_START_FAILED}:
            await self.async_start(source="recovery")
            return
        if phase == PHASE_STOPPING:
            async with self._lock:
                slug = self._record.get("addon")
                observed = await self._addon_state(slug) if slug else None
                if observed in ADDON_DOWN_STATES:
                    await self._save({**self._record, "phase": PHASE_STOPPED, "addon_state": observed,
                                      "stopped_at": self._iso(), "reason": None})
                else:
                    await self._save({**self._record, "phase": PHASE_STOP_FAILED, "addon_state": observed,
                                      "reason": "restart_during_stop"})
                    self._fire(EVENT_HARD_STOP_FAILED, {"action": "stop", "reason": "restart_during_stop",
                                                         "addon_state": observed})
            self._notify()
        if self.phase in {PHASE_STOPPED, PHASE_STOP_FAILED}:
            ends = _parse(self._record.get("ends_at"))
            if ends is not None and ends <= self._now():
                await self.async_start(source="deadline")
                return
            self._arm_deadline()
            self._arm_reconcile()

    # ---------------------------------------------------------------- control
    async def async_stop(
        self, duration_minutes: int | None = None, *, context: Any = None, source: str = "manual"
    ) -> dict[str, Any]:
        if duration_minutes is not None and (
            isinstance(duration_minutes, bool) or not isinstance(duration_minutes, int)
            or not 1 <= duration_minutes <= MAX_DURATION_MINUTES
        ):
            raise HardStopError("invalid_duration")
        if self._lock.locked():
            raise HardStopError("busy")
        async with self._lock:
            availability = self.availability()
            if not availability["allowed"]:
                raise HardStopError(availability["reason"] or "disabled")
            if self.phase in {PHASE_STOPPING, PHASE_STARTING}:
                raise HardStopError("busy")
            slug = self._record.get("addon") if self.active and self._record.get("addon") else availability["addon"]
            now = self._now()
            ends_at = (now + timedelta(minutes=duration_minutes)).isoformat() if duration_minutes else None
            self._cancel_timers()
            self._start_attempts = 0
            # The intent is durable before the add-on is touched: a restart in
            # the middle of a stop is recovered from this record.
            await self._save({
                "phase": PHASE_STOPPING, "addon": slug, "requested_at": now.isoformat(),
                "ends_at": ends_at, "duration_minutes": duration_minutes, "source": source,
                "stopped_at": self._record.get("stopped_at") if self.phase == PHASE_STOPPED else None,
                "addon_state": None, "reason": None,
            })
            self._notify()
            error = None
            observed = await self._addon_state(slug)
            if observed != "stopped":
                error = await self._call("addon_stop", slug, context)
                observed = await self._wait_for(slug, ADDON_DOWN_STATES, attempts=1 if error else VERIFY_ATTEMPTS)
            if observed in ADDON_DOWN_STATES:
                record = await self._save({**self._record, "phase": PHASE_STOPPED, "addon_state": observed,
                                           "stopped_at": self._record.get("stopped_at") or self._iso(),
                                           "reason": None})
                self._fire(EVENT_FRIGATE_STOPPED, {"addon": slug, "ends_at": ends_at, "source": source})
                ok = True
            else:
                reason = error or "stop_not_confirmed"
                record = await self._save({**self._record, "phase": PHASE_STOP_FAILED,
                                           "addon_state": observed, "reason": reason})
                self._fire(EVENT_HARD_STOP_FAILED, {"action": "stop", "addon": slug, "reason": reason,
                                                     "addon_state": observed})
                ok = False
            self._arm_deadline()
            self._arm_reconcile()
        self._notify()
        return {"ok": ok, "phase": record.get("phase"), "addon": slug, "addon_state": observed,
                "ends_at": ends_at, "reason": record.get("reason")}

    async def async_start(
        self, *, context: Any = None, source: str = "manual", user_request: bool = False
    ) -> dict[str, Any]:
        if user_request and self._lock.locked():
            raise HardStopError("busy")
        async with self._lock:
            if self._closed and not user_request:
                return {"ok": False, "phase": self.phase, "reason": "unloaded"}
            if source == "deadline" and self.active:
                # A deadline that waited for the lock may have been replaced
                # by a newer stop (new or no deadline): only a due one starts.
                ends = _parse(self._record.get("ends_at"))
                if ends is None or ends > self._now():
                    return {"ok": True, "phase": self.phase, "addon": self._record.get("addon")}
            availability = self.availability()
            if self.active:
                slug = self._record.get("addon") or availability["addon"]
            elif user_request:
                # Nothing to undo: an explicit start still needs the opt-in, and
                # an add-on that already runs is reported without any change.
                if not availability["allowed"]:
                    raise HardStopError(availability["reason"] or "disabled")
                slug = availability["addon"]
                observed = await self._addon_state(slug)
                if observed == "started":
                    return {"ok": True, "phase": self.phase, "addon": slug, "addon_state": observed}
            else:
                return {"ok": True, "phase": self.phase, "addon": self._record.get("addon")}
            self._cancel_timers()
            base = dict(self._record) if self.active else {"addon": slug}
            await self._save({**base, "phase": PHASE_STARTING, "addon": slug, "reason": None})
            self._notify()
            error = None
            observed = None
            if not slug or not supervisor_available(self.hass):
                error = "supervisor_unavailable"
            else:
                observed = await self._addon_state(slug)
                if observed != "started":
                    error = await self._call("addon_start", slug, context)
                    observed = await self._wait_for(slug, "started", attempts=1 if error else VERIFY_ATTEMPTS)
            if observed == "started":
                previous = self._record
                record = await self._save({
                    "phase": PHASE_IDLE, "addon": slug, "started_at": self._iso(), "source": source,
                    "last_stopped_at": previous.get("stopped_at"), "addon_state": observed, "reason": None,
                })
                self._start_attempts = 0
                self._fire(EVENT_FRIGATE_STARTED, {"addon": slug, "source": source})
                await self._dismiss_notification()
                self._kick_scheduler_after_settle()
                ok = True
            else:
                reason = error or "start_not_confirmed"
                self._start_attempts += 1
                record = await self._save({**self._record, "phase": PHASE_START_FAILED, "addon_state": observed,
                                           "reason": reason, "start_attempts": self._start_attempts})
                self._fire(EVENT_HARD_STOP_FAILED, {"action": "start", "addon": slug, "reason": reason,
                                                     "addon_state": observed})
                await self._create_notification()
                if self._start_attempts <= START_RETRY_ATTEMPTS:
                    self._arm_start_retry()
                self._arm_reconcile()
                ok = False
        self._notify()
        return {"ok": ok, "phase": record.get("phase"), "addon": slug, "addon_state": observed,
                "reason": record.get("reason")}

    async def async_reconcile(self) -> None:
        """Periodic readback while active; corrects outside changes honestly."""
        if not self.active or self._lock.locked():
            return
        phase = self.phase
        slug = self._record.get("addon")
        if phase in {PHASE_STOPPED, PHASE_STOP_FAILED}:
            ends = _parse(self._record.get("ends_at"))
            if ends is not None and ends <= self._now():
                await self.async_start(source="deadline")
                return
        observed = await self._addon_state(slug) if slug else None
        async with self._lock:
            if self.phase != phase:
                return
            if phase == PHASE_STOPPED and observed in {"started", "startup"}:
                await self._save({"phase": PHASE_IDLE, "addon": slug, "started_at": self._iso(),
                                  "source": "external", "last_stopped_at": self._record.get("stopped_at"),
                                  "addon_state": observed, "reason": "started_outside"})
                self._cancel_timers()
                self._fire(EVENT_FRIGATE_STARTED, {"addon": slug, "source": "external"})
                self._kick_scheduler_after_settle()
            elif phase == PHASE_STOP_FAILED and observed in ADDON_DOWN_STATES:
                await self._save({**self._record, "phase": PHASE_STOPPED, "addon_state": observed,
                                  "stopped_at": self._iso(), "reason": None})
                self._fire(EVENT_FRIGATE_STOPPED, {"addon": slug, "ends_at": self._record.get("ends_at"),
                                                   "source": "readback"})
            elif phase == PHASE_START_FAILED and observed == "started":
                await self._save({"phase": PHASE_IDLE, "addon": slug, "started_at": self._iso(),
                                  "source": "external", "last_stopped_at": self._record.get("stopped_at"),
                                  "addon_state": observed, "reason": "started_outside"})
                self._cancel_timers()
                self._start_attempts = 0
                self._fire(EVENT_FRIGATE_STARTED, {"addon": slug, "source": "external"})
                await self._dismiss_notification()
                self._kick_scheduler_after_settle()
            else:
                self._arm_reconcile()
                return
        self._notify()
        if self.active:
            self._arm_reconcile()

    # ---------------------------------------------------------------- helpers
    def _iso(self) -> str:
        return self._now().isoformat()

    async def _save(self, record: dict[str, Any]) -> dict[str, Any]:
        record = {key: value for key, value in record.items() if value is not None or key == "ends_at"}
        record["updated_at"] = self._iso()
        previous = self._record
        self._record = record
        try:
            await self.storage.async_set_hard_stop(record)
        except Exception:
            if record.get("phase") == PHASE_STOPPING and previous.get("phase") != PHASE_STOPPING:
                # Never stop the add-on without a durable intent.
                self._record = previous
                raise
            _LOGGER.warning("Frigate hard-stop state could not be saved; keeping it in memory")
        return record

    async def _call(self, service: str, slug: str, context: Any) -> str | None:
        """Call hassio.addon_stop/addon_start; return an error code or None."""
        try:
            await self.hass.services.async_call(
                "hassio", service, {"addon": slug}, blocking=True, context=context
            )
        except Exception as err:  # noqa: BLE001 - confirmed only by readback
            _LOGGER.warning("Supervisor %s for the Frigate add-on failed (%s)", service, type(err).__name__)
            return "supervisor_error"
        return None

    async def _wait_for(self, slug: str, wanted: str | frozenset[str], *, attempts: int) -> str | None:
        accepted = {wanted} if isinstance(wanted, str) else wanted
        observed = None
        for attempt in range(max(1, attempts)):
            observed = await self._addon_state(slug)
            if observed in accepted:
                return observed
            if attempt + 1 < attempts:
                await asyncio.sleep(VERIFY_DELAY)
        return observed

    def _fire(self, event_type: str, data: dict[str, Any]) -> None:
        bus = getattr(self.hass, "bus", None)
        if bus is not None:
            bus.async_fire(event_type, {key: value for key, value in data.items() if value is not None or key == "ends_at"})

    def _notify(self) -> None:
        bus = getattr(self.hass, "bus", None)
        if bus is not None:
            bus.async_fire(EVENT_STATE_CHANGED, {})

    def _track(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _later(self, delay: float, factory: Callable[[], Any]) -> asyncio.TimerHandle | None:
        if self._closed:
            return None
        return asyncio.get_running_loop().call_later(max(0.0, delay), lambda: self._track(factory()))

    def _cancel_timers(self) -> None:
        for name in ("_deadline", "_retry", "_reconcile"):
            handle = getattr(self, name)
            if handle is not None:
                handle.cancel()
                setattr(self, name, None)

    def _arm_deadline(self) -> None:
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None
        ends = _parse(self._record.get("ends_at"))
        if ends is None or self.phase not in {PHASE_STOPPED, PHASE_STOP_FAILED}:
            return
        delay = (ends - self._now()).total_seconds()
        self._deadline = self._later(delay, lambda: self.async_start(source="deadline"))

    def _arm_start_retry(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
        self._retry = self._later(START_RETRY_DELAY, lambda: self.async_start(source="retry"))

    def _arm_reconcile(self) -> None:
        if self._reconcile is not None:
            self._reconcile.cancel()
            self._reconcile = None
        if self.active:
            self._reconcile = self._later(RECONCILE_INTERVAL, self.async_reconcile)

    def _kick_scheduler_after_settle(self) -> None:
        scheduler = (getattr(self.hass, "data", None) or {}).get(DOMAIN, {}).get("scheduler")
        if scheduler is None or not hasattr(scheduler, "async_request_tick"):
            return
        if not self._closed:
            asyncio.get_running_loop().call_later(
                SETTLE_AFTER_START.total_seconds() + 1, scheduler.async_request_tick
            )

    def _language_pl(self) -> bool:
        return str(getattr(getattr(self.hass, "config", None), "language", "") or "").startswith("pl")

    async def _create_notification(self) -> None:
        pl = self._language_pl()
        message = (
            "Frigate Privacy nie potwierdziło ponownego uruchomienia dodatku Frigate. "
            "Frigate może nadal być zatrzymany: nie nagrywa i nie wykrywa. Integracja ponowi próbę; "
            "możesz też uruchomić Frigate na karcie Frigate Privacy lub w Ustawienia → Dodatki."
            if pl else
            "Frigate Privacy could not confirm that the Frigate add-on started again. Frigate may "
            "still be stopped: no recording or detection. The integration retries; you can also "
            "start Frigate from the Frigate Privacy card or under Settings → Add-ons."
        )
        try:
            await self.hass.services.async_call(
                "persistent_notification", "create",
                {"notification_id": NOTIFICATION_ID, "title": "Frigate Privacy", "message": message},
                blocking=False,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Could not create the hard-stop notification (%s)", type(err).__name__)

    async def _dismiss_notification(self) -> None:
        try:
            await self.hass.services.async_call(
                "persistent_notification", "dismiss", {"notification_id": NOTIFICATION_ID}, blocking=False
            )
        except Exception:  # noqa: BLE001 - nothing to dismiss
            pass
