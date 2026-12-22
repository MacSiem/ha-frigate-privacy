"""What people asked for a camera, in the order in which it came (6.11.0 S73-S75).

A command takes its place before it waits for anything. After waiting, and with
the camera lock held, it looks for a newer one that asks for the opposite and
gives way to it. Only the order counts, never the clock: that may be set back.
What a schedule or the integration does by itself takes no place.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class Order:
    """One command of a person for one camera."""

    def __init__(self, line: list[Order], covers: Callable[[dict[str, Any]], bool] | None, part: str | None, full: bool = False) -> None:
        self._line = line
        self.covers = covers  # for privacy: whether it asks for at least as much as a record has
        self.part = part  # turned on by hand
        self.full = full  # asks for all the privacy there is
        self.done = False

    @property
    def is_end(self) -> bool:
        return self.covers is None and self.part is None

    def newer(self) -> list[Order]:
        return self._line[self._line.index(self) + 1:] if self in self._line else []

    def older_end(self) -> bool:
        """Whether an end that was asked for before is still being carried out."""
        return self in self._line and any(
            order.is_end and not order.done for order in self._line[:self._line.index(self)])

    def older_privacy(self) -> bool:
        """Whether privacy that was asked for before still waits."""
        return self in self._line and any(
            order.covers and not order.done for order in self._line[:self._line.index(self)])

    def finish(self, counts: bool = True) -> None:
        """It was carried out. One that was not (``counts``) overrules nobody."""
        if self.done or self not in self._line:
            return
        self.done = True
        if not counts:
            self._line.remove(self)
        # Only commands that are still waiting need to know what came after them.
        while self._line and self._line[0].done:
            del self._line[0]


def _lines(storage: Any) -> dict[str, list[Order]]:
    lines = getattr(storage, "_orders", None)
    if lines is None:
        lines = {}
        setattr(storage, "_orders", lines)
    return lines


def take_place(
    storage: Any, camera: str, covers: Callable[[dict[str, Any]], bool] | None = None, full: bool = False
) -> Order:
    """The next command for a camera: privacy (``covers``) or its end."""
    line = _lines(storage).setdefault(camera, [])
    line.append(Order(line, covers, None, full))
    return line[-1]


def full_waits(storage: Any, camera: str) -> bool:
    """Whether someone waits for full privacy and nobody has said the opposite since: requests for less give way."""
    return any(order.full and not order.done and not any(newer.is_end or newer.part for newer in order.newer())
               for order in _lines(storage).get(camera, []))


def note_turned_on(storage: Any, parts: set[str]) -> None:
    """Someone turned parts on by hand: that is newer than all that waits now."""
    for line in _lines(storage).values():
        if line:
            for part in parts:
                order = Order(line, None, part)
                order.done = True
                line.append(order)
