"""Small helpers shared by the API tests."""

import time


def state(api) -> dict:
    return api.get("/api/state").json()


def find(items, **kw):
    for it in items:
        if all(it.get(k) == v for k, v in kw.items()):
            return it
    return None


def wait_for(pred, timeout=3.0, interval=0.05):
    """Poll pred() until truthy; returns its last value."""
    deadline = time.monotonic() + timeout
    val = pred()
    while not val and time.monotonic() < deadline:
        time.sleep(interval)
        val = pred()
    return val
