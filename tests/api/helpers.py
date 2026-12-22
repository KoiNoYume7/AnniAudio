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
