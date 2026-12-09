"""Shared fixtures: one sandbox mixer per test session.

The sandbox is a separate route_cli process on a free port with a temporary
config; it never touches the live mixer or config/mixers/main.json.
"""

import httpx
import pytest

from anniaudio_tui.sandbox import SandboxMixer


@pytest.fixture(scope="session")
def sandbox():
    sb = SandboxMixer(keep_dir=True)
    sb.start()
    yield sb
    code = sb.stop()
    # Graceful shutdown is part of the contract: POST /api/shutdown -> exit 0.
    assert code == 0, f"sandbox exited with {code}:\n{sb.output()}"


@pytest.fixture(scope="session")
def endpoints(sandbox):
    r = httpx.get(sandbox.base_url + "/api/endpoints", timeout=10)
    r.raise_for_status()
    return r.json()["endpoints"]


@pytest.fixture(scope="session")
def render_device(endpoints):
    """A render endpoint to use as a (muted) output. Prefers a non-default one."""
    renders = [e for e in endpoints if e["isRender"]]
    if not renders:
        pytest.skip("no render endpoint available")
    # Display (HDMI/DP) audio disappears whenever the monitor sleeps; prefer a
    # stable non-default device, then anything else.
    flaky = ("display audio", "hdmi", "displayport", "nvidia high definition")
    renders.sort(key=lambda e: (e["isDefault"], any(f in e["name"].lower() for f in flaky)))
    return renders[0]["name"]


@pytest.fixture(scope="session")
def second_render_device(endpoints, render_device):
    others = [e for e in endpoints if e["isRender"] and e["name"] != render_device]
    if not others:
        pytest.skip("needs two render endpoints")
    others.sort(key=lambda e: e["isDefault"])
    return others[0]["name"]


@pytest.fixture(scope="session")
def capture_device(endpoints):
    caps = [e for e in endpoints if not e["isRender"]]
    if not caps:
        pytest.skip("no capture endpoint available")
    caps.sort(key=lambda e: not e["isDefault"])
    return caps[0]["name"]
