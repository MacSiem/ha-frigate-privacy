"""Shared settings of the unit tests."""
import sys

import pytest


@pytest.fixture(autouse=True)
def no_long_wait(monkeypatch):
    """A Frigate that never answers is not waited for in real time."""
    for name, module in list(sys.modules.items()):
        # Several tests load their own copy of the module.
        for item in (module, vars(module).get("control")) if name.startswith("test_") or name.endswith("control") else ():
            if hasattr(item, "TURN_ON_WAIT"):
                monkeypatch.setattr(item, "TURN_ON_WAIT", 0)
