# AnniAudio - system-wide audio mixer for Windows 11
# Copyright (C) 2026 KoiNoYume7
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small helpers shared by the API tests."""

import base64
import contextlib
import json
import os
import socket
import struct
import time

import pytest

from anniaudio.paths import engine_path
from anniaudio.sandbox import in_live_use, is_test_cable, live_cable_use


def test_cable(endpoints) -> tuple[str, str]:
    """(the virtual cable the tests may play silence into, "") or ("", why there
    is none). Never one the live mixer uses; one that is the Windows default only
    if there is no other, since some tests need it not to be."""
    renders = sorted((e for e in endpoints if e["isRender"]), key=lambda e: e["isDefault"])
    wanted = os.environ.get("ANNI_TEST_CABLE")
    if wanted:
        names = [e["name"] for e in renders if e["name"] == wanted]
    else:
        names = [e["name"] for e in renders if is_test_cable(e["name"])]
    if not names:
        return "", "no virtual cable installed (set ANNI_TEST_CABLE to use another output)"
    used = live_cable_use()
    free = [n for n in names if not in_live_use(n, used)]
    if not free:
        return "", f"every virtual cable is in use by the live mixer: {', '.join(names)}"
    return free[0], ""


test_cable.__test__ = False  # not a test, whatever its name


def outputs_to_test(endpoints) -> list[str]:
    """The playback devices, those fit to be a (muted) test output first. Never a
    cable of the live mixer, also while it is stopped."""
    live = live_cable_use()
    found = [e for e in endpoints if e["isRender"] and not in_live_use(e["name"], live)]
    cable, _ = test_cable(endpoints)
    # Display (HDMI/DP) audio disappears whenever the monitor sleeps.
    flaky = ("display audio", "hdmi", "displayport", "nvidia high definition")

    def rank(e):
        name = e["name"].lower()
        # The test cable is for `cable_device`.
        return (name == cable.lower(), e["isDefault"], any(f in name for f in flaky))

    return [e["name"] for e in sorted(found, key=rank)]


def no_device(reason: str):
    """Skip a test for want of a sound device. Where devices are promised
    (ANNI_REQUIRE_DEVICES=1) that is a failure: otherwise a broken virtual
    cable would skip half the tests and stay green."""
    if os.environ.get("ANNI_REQUIRE_DEVICES"):
        pytest.fail(f"no device: {reason}")
    pytest.skip(reason)


def memory_checker() -> bool:
    """Is this an engine built with ANNI_ASAN? (Its library lies beside it.)"""
    return any(engine_path().parent.glob("clang_rt.asan*.dll"))


def state(api) -> dict:
    return api.get("/api/state").json()


def find(items, **kw):
    for it in items:
        if all(it.get(k) == v for k, v in kw.items()):
            return it
    return None


def read_config(sandbox) -> dict:
    """The sandbox's autosaved config. The engine replaces the file atomically;
    on Windows a read that lands in that instant fails with a sharing violation,
    so retry briefly."""
    deadline = time.monotonic() + 1.0
    while True:
        try:
            return json.loads(sandbox.config_path.read_text(encoding="utf-8"))
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.02)


class WsClient:
    """A small WebSocket client for /api/ws. Unlike a library it can stop
    reading (receive_buffer makes that show quickly), as a frozen program does."""

    def __init__(self, port, headers=None, receive_buffer=None, timeout=10.0):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if receive_buffer:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_buffer)
        self.sock.settimeout(timeout)
        self.sock.connect(("127.0.0.1", port))
        lines = [
            "GET /api/ws HTTP/1.1",
            f"Host: 127.0.0.1:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            "Sec-WebSocket-Version: 13",
            "Sec-WebSocket-Key: " + base64.b64encode(os.urandom(16)).decode(),
            *(f"{k}: {v}" for k, v in (headers or {}).items()),
        ]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        self.stream = self.sock.makefile("rb")
        status = self.stream.readline().decode().strip()
        while self.stream.readline().strip():
            pass
        if " 101 " not in status:
            self.close()
            raise ConnectionError(status)

    def state(self) -> dict:
        """The next state message."""
        while True:
            first, size = self._read(2)
            if size == 126:
                (size,) = struct.unpack(">H", self._read(2))
            elif size == 127:
                (size,) = struct.unpack(">Q", self._read(8))
            data = self._read(size)
            if first & 0x0F == 1:
                return json.loads(data)
            if first & 0x0F == 8:
                raise ConnectionError("closed by the server")

    def read_until_closed(self) -> None:
        """Read what was sent before the server ended the connection."""
        with contextlib.suppress(ConnectionError):  # a timeout is not one
            while True:
                self.state()

    def _read(self, n):
        data = self.stream.read(n)
        if len(data) < n:
            raise ConnectionError("connection ended")
        return data

    def close(self):
        self.stream.close()
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def wait_for(pred, timeout=3.0, interval=0.05):
    """Poll pred() until truthy; returns its last value."""
    deadline = time.monotonic() + timeout
    val = pred()
    while not val and time.monotonic() < deadline:
        time.sleep(interval)
        val = pred()
    return val


# -- the TUI, driven by Textual's Pilot ------------------------------------------------


async def until(pilot, cond, timeout=5.0):
    """Wait until cond() is true: a number of short pauses, so a slow PC gets more time."""
    for _ in range(int(timeout / 0.05)):
        if cond():
            return True
        await pilot.pause(0.05)
    app = pilot.app
    said = [n.message for n in app._notifications]
    raise AssertionError(
        f"condition not met in time; on {app.screen}, focus {app.focused}, said {said}"
    )


async def focus(pilot, widget):
    """Focus a widget and wait for it, so the next key goes there. The app focuses
    its first view by itself shortly after the start; on a slow PC that came
    after the test's own focus and the keys went elsewhere."""
    await until(pilot, lambda: pilot.app.focused is not None)
    widget.focus()
    await until(pilot, lambda: pilot.app.focused is widget)
