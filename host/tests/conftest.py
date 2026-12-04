"""Test hygiene: every Store a test opens is closed when the test ends, so the
suite does not leak SQLite connections (and runs clean under -W error::ResourceWarning)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from twig import store as _store  # noqa: E402


@pytest.fixture(autouse=True)
def _close_stores(monkeypatch):
    opened = []
    init = _store.Store.__init__

    def tracking_init(self, *a, **kw):
        init(self, *a, **kw)
        opened.append(self)
    monkeypatch.setattr(_store.Store, "__init__", tracking_init)
    yield
    for s in opened:
        s.close()
