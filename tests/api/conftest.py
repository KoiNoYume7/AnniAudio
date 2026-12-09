"""Fixtures for the mixer control API suite.

Every test talks to a sandbox mixer (own process, free port, temp config); the
live mixer on 8850 and config/mixers/main.json are never touched. Outputs are
added muted at 0% master, so nothing is audible.
"""

from __future__ import annotations

import httpx
import pytest



def reset(client: httpx.Client) -> None:
    s = client.get("/api/state").json()
    for g in s["groups"]:
        client.delete(f"/api/groups/{g['id']}")
    for i in s["inputs"]:
        client.delete(f"/api/inputs/{i['id']}")
    for o in s["outputs"]:
        client.request("DELETE", "/api/outputs", json={"name": o["name"]})


@pytest.fixture
def api(sandbox):
    """HTTP client against a sandbox whose state is empty at test start."""
    with httpx.Client(base_url=sandbox.base_url, timeout=10) as client:
        reset(client)
        yield client
    assert sandbox.alive(), f"mixer died during the test:\n{sandbox.output()}"


@pytest.fixture
def out(api, render_device):
    """A muted output at 0% master."""
    r = api.post("/api/outputs", json={"name": render_device})
    assert r.status_code == 201, r.text
    r = api.post("/api/outputs/master", json={"name": render_device, "volume": 0, "muted": True})
    assert r.status_code == 200, r.text
    return render_device
