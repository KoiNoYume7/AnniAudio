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

"""Async client for the mixer control API.

    async with MixerClient(port=8850) as mixer:
        state = await mixer.state()
        await mixer.update_group(10, volume=80)
        async for state in mixer.state_events():   # reconnects on its own
            ...

Requests raise ApiError (the mixer answered with an error) or
MixerUnavailable (no mixer listening / connection dropped).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import ssl
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx

from .models import (
    Application,
    Endpoint,
    Health,
    LogEntry,
    MicPathStatus,
    MixerState,
    SingleCableStatus,
    SoundTest,
)
from .paths import DEFAULT_PORT

# httpcore runs `import sniffio` on every request. When sniffio is not
# installed, each attempt searches sys.path on disk again (Python does not
# remember a failed import), on the event loop: tens of milliseconds per request
# on a laptop with antivirus, and the TUI stuttered. A None entry makes the
# import fail at once, and httpcore then assumes asyncio, which is right here.
if importlib.util.find_spec("sniffio") is None:
    sys.modules.setdefault("sniffio", None)  # type: ignore[arg-type]


class MixerError(Exception):
    pass


class MixerUnavailable(MixerError):  # noqa: N818
    """Nothing answered on the control port, or the connection dropped."""


class ApiError(MixerError):
    def __init__(self, status: int, message: str, method: str = "", path: str = ""):
        super().__init__(f"{method} {path} -> {status}: {message}".strip())
        self.status = status
        self.message = message


class MixerClient:
    def __init__(
        self,
        port: int = DEFAULT_PORT,
        host: str = "127.0.0.1",
        api_key: str | None = None,
        timeout: float = 5.0,
    ):
        self.port = port
        self.host = host
        self.base_url = f"http://{host}:{port}"
        headers = {"X-API-Key": api_key} if api_key else {}
        # Plain http to this PC: an empty TLS context saves loading the
        # certificate store twice at every start (it would refuse any https).
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._http = httpx.AsyncClient(
            base_url=self.base_url, timeout=timeout, headers=headers, verify=tls
        )
        # Streams get their own client: no read timeout, and they must not
        # occupy connections needed by ordinary requests.
        self._stream_http = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=httpx.Timeout(5.0, read=None),
            verify=tls,
        )

    async def __aenter__(self) -> MixerClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._http.aclose()
        await self._stream_http.aclose()

    # -- plumbing ---------------------------------------------------------
    async def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Like :meth:`request`, for endpoints that answer with a JSON object."""
        data = await self.request(method, path, body, params, timeout)
        return data if isinstance(data, dict) else {}

    async def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        extra: dict[str, Any] = {} if timeout is None else {"timeout": timeout}
        try:
            try:
                r = await self._http.request(method, path, json=body, params=params, **extra)
            except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError):
                # The mixer closed a kept-open connection just as it was reused
                # (it does so after 5 s idle): a read is simply asked again.
                if method != "GET":
                    raise
                r = await self._http.request(method, path, json=body, params=params, **extra)
        except httpx.TransportError as e:
            raise MixerUnavailable(
                f"mixer not reachable on {self.base_url} ({type(e).__name__})"
            ) from e
        if r.status_code >= 400:
            try:
                msg = r.json().get("error", r.text)
            except ValueError:
                msg = r.text or r.reason_phrase
            raise ApiError(r.status_code, msg, method, path)
        if r.status_code == 204 or not r.content:
            return None
        return r.json()

    # -- reads -------------------------------------------------------------
    async def health(self) -> Health:
        return Health.from_json(await self.request("GET", "/api/health"))

    async def state(self) -> MixerState:
        return MixerState.from_json(await self.request("GET", "/api/state"))

    async def endpoints(self) -> list[Endpoint]:
        j = await self.request("GET", "/api/endpoints")
        return [Endpoint.from_json(e) for e in j.get("endpoints", [])]

    async def applications(self) -> list[Application]:
        j = await self.request("GET", "/api/applications")
        return [Application.from_json(a) for a in j.get("applications", [])]

    # -- single-cable mode -------------------------------------------------
    async def single_cable(self) -> SingleCableStatus:
        return SingleCableStatus.from_json(await self.call("GET", "/api/single-cable"))

    async def set_single_cable(self, **fields: str | bool) -> SingleCableStatus:
        """device, defaultGroup, restoreDefault, keepDefault; an empty device turns the mode off."""
        return SingleCableStatus.from_json(await self.call("PUT", "/api/single-cable", fields))

    async def set_default_output(self, name: str) -> str:
        """Make `name` the Windows default output (system-wide!). Returns the previous one."""
        j = await self.call("POST", "/api/endpoints/default", {"name": name})
        return str(j.get("previous", ""))

    async def set_default_recording(self, name: str) -> str:
        """Make `name` the Windows default recording device (system-wide!).
        Returns the previous one."""
        j = await self.call("POST", "/api/endpoints/default", {"name": name, "capture": True})
        return str(j.get("previous", ""))

    async def mic_path(self) -> MicPathStatus:
        return MicPathStatus.from_json(await self.call("GET", "/api/mic-path"))

    async def set_mic_path(self, **fields: str) -> MicPathStatus:
        """Partial update: group, output, capture, restoreDefault (group "" = off)."""
        return MicPathStatus.from_json(await self.call("PUT", "/api/mic-path", fields))

    async def scenes(self) -> list[str]:
        j = await self.request("GET", "/api/scenes")
        return sorted(s["name"] for s in j.get("scenes", []))

    async def logs(
        self, since: int = 0, limit: int = 500, level: str | None = None
    ) -> list[LogEntry]:
        params: dict[str, Any] = {"since": since, "limit": limit}
        if level:
            params["level"] = level
        j = await self.request("GET", "/api/logs", params=params)
        return [LogEntry.from_json(e) for e in j.get("entries", [])]

    # -- inputs ------------------------------------------------------------
    async def add_input(
        self, name: str, source: str, type: str = "device", **fields: Any
    ) -> dict[str, Any]:
        return await self.call(
            "POST", "/api/inputs", {"name": name, "source": source, "type": type} | fields
        )

    async def update_input(self, input_id: int, **fields: Any) -> dict[str, Any]:
        return await self.call("PATCH", f"/api/inputs/{input_id}", fields)

    async def set_input_level(
        self, input_id: int, volume: float | None = None, muted: bool | None = None
    ) -> dict[str, Any]:
        """An input's own volume (0-200 %) and/or mute, applied in place."""
        body: dict[str, Any] = {}
        if volume is not None:
            body["volume"] = volume
        if muted is not None:
            body["muted"] = muted
        return await self.call("POST", f"/api/inputs/{input_id}/level", body)

    async def set_app_level(
        self, pid: int, volume: float | None = None, muted: bool | None = None
    ) -> dict[str, Any]:
        """Windows' own per-app volume (0-100 %) and/or mute of a running app."""
        body: dict[str, Any] = {"processId": pid}
        if volume is not None:
            body["volume"] = volume
        if muted is not None:
            body["muted"] = muted
        return await self.call("POST", "/api/applications/volume", body)

    async def set_direction(
        self, input_id: int, azimuth: float | None = None, elevation: float | None = None
    ) -> dict[str, Any]:
        body = {k: v for k, v in (("azimuth", azimuth), ("elevation", elevation)) if v is not None}
        return await self.call("POST", f"/api/inputs/{input_id}/direction", body)

    async def delete_input(self, input_id: int) -> None:
        await self.request("DELETE", f"/api/inputs/{input_id}")

    # -- groups ------------------------------------------------------------
    async def add_group(self, name: str, **fields: Any) -> dict[str, Any]:
        return await self.call("POST", "/api/groups", {"name": name} | fields)

    async def update_group(self, group_id: int, **fields: Any) -> dict[str, Any]:
        return await self.call("PATCH", f"/api/groups/{group_id}", fields)

    async def delete_group(self, group_id: int) -> None:
        await self.request("DELETE", f"/api/groups/{group_id}")

    # -- outputs -----------------------------------------------------------
    async def add_output(self, name: str) -> dict[str, Any]:
        return await self.call("POST", "/api/outputs", {"name": name})

    async def set_auto_output_device(self, device: str) -> dict[str, Any]:
        """The automatic output plays on this connected device now."""
        return await self.call("POST", "/api/outputs/auto", {"device": device})

    async def delete_output(self, name: str) -> None:
        await self.request("DELETE", "/api/outputs", {"name": name})

    async def set_master(
        self,
        name: str,
        volume: float | None = None,
        muted: bool | None = None,
        windows_volume: bool | None = None,
        latency_ms: int | None = None,
    ) -> dict[str, Any]:
        """Set an output's level/mute; `windows_volume` links it to the device's
        Windows volume (on by default) or gives it its own."""
        body: dict[str, Any] = {"name": name}
        if volume is not None:
            body["volume"] = volume
        if muted is not None:
            body["muted"] = muted
        if windows_volume is not None:
            body["windowsVolume"] = windows_volume
        if latency_ms is not None:
            body["latencyMs"] = latency_ms
        return await self.call("POST", "/api/outputs/master", body)

    async def sound_test(self, name: str, input: str = "", level: float = 30.0) -> SoundTest:
        """Play a short sweep on an output and time it with a mic (about 4 s).
        Makes a sound. A failed measurement comes back with ok False."""
        body: dict[str, Any] = {"name": name, "level": level}
        if input:
            body["input"] = input
        return SoundTest.from_json(
            await self.call("POST", "/api/outputs/sound-test", body, timeout=20.0)
        )

    # -- scenes / presets / lifecycle --------------------------------------
    async def save_scene(self, name: str) -> None:
        await self.request("POST", "/api/scenes/save", {"name": name})

    async def apply_scene(self, name: str) -> dict[str, Any]:
        return await self.call("POST", "/api/scenes/apply", {"name": name})

    async def save_preset(self, path: str = "") -> dict[str, Any]:
        return await self.call("POST", "/api/presets/save", {"path": path})

    async def load_preset(self, path: str) -> dict[str, Any]:
        return await self.call("POST", "/api/presets/load", {"path": path})

    async def shutdown(self) -> None:
        await self.request("POST", "/api/shutdown")

    # -- streams -----------------------------------------------------------
    async def _sse(
        self, path: str, params: dict[str, Any] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """One SSE connection; yields each `data:` payload. Ends when the server closes."""
        async for data in self._sse_data(path, params):
            yield json.loads(data)

    async def _sse_data(
        self, path: str, params: dict[str, Any] | None = None
    ) -> AsyncIterator[str]:
        try:
            async with self._stream_http.stream("GET", path, params=params) as r:
                if r.status_code >= 400:
                    raise ApiError(
                        r.status_code, (await r.aread()).decode(errors="replace"), "GET", path
                    )
                async for line in r.aiter_lines():
                    if line.startswith("data: "):
                        yield line[6:]
        except httpx.TransportError as e:
            raise MixerUnavailable(f"stream {path} dropped ({type(e).__name__})") from e

    async def _newest(self, path: str) -> AsyncIterator[dict[str, Any]]:
        """Like _sse for messages that each hold everything: a consumer that is
        slower than the mixer gets the newest one and never the ones it missed.
        Otherwise they queue up and the screen falls further and further behind."""
        newest: list[str] = []
        arrived = asyncio.Event()

        async def read() -> None:
            async for data in self._sse_data(path):
                newest[:] = [data]
                arrived.set()

        reader = asyncio.create_task(read())
        reader.add_done_callback(lambda _: arrived.set())
        try:
            while True:
                await arrived.wait()
                arrived.clear()
                if newest:
                    yield json.loads(newest.pop())
                elif reader.done():
                    await reader  # raises what ended the stream, if anything
                    return
                if reader.done():
                    arrived.set()
        finally:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, MixerError):
                await reader

    async def state_events(
        self,
        retry_delay: float = 1.0,
        on_status: Callable[[bool], Awaitable[None] | None] | None = None,
    ) -> AsyncIterator[MixerState]:
        """Live state, forever: reconnects with backoff when the mixer goes away.

        on_status(connected) is called on every connect/disconnect.
        """
        delay = retry_delay
        while True:
            try:
                first = True
                async for payload in self._newest("/api/events"):
                    if first:
                        first = False
                        delay = retry_delay
                        await _maybe_await(on_status, True)
                    yield MixerState.from_json(payload)
            except (MixerUnavailable, ApiError):
                pass
            await _maybe_await(on_status, False)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 10.0)

    async def log_events(
        self,
        since: int = 0,
        retry_delay: float = 1.0,
        on_status: Callable[[bool], Awaitable[None] | None] | None = None,
    ) -> AsyncIterator[LogEntry]:
        """Live log entries newer than `since`, resuming across reconnects.

        A restarted mixer starts its sequence numbers again from 1; that is
        detected via /api/health and the cursor is reset.
        """
        cursor = since
        delay = retry_delay
        while True:
            try:
                health = await self.health()
                if health.log_seq < cursor:  # mixer restarted
                    cursor = 0
                await _maybe_await(on_status, True)
                delay = retry_delay
                async for payload in self._sse("/api/logs/stream", {"since": cursor}):
                    entry = LogEntry.from_json(payload)
                    cursor = entry.seq
                    yield entry
            except (MixerUnavailable, ApiError):
                pass
            await _maybe_await(on_status, False)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 10.0)


async def _maybe_await(cb: Callable[..., object] | None, *args: object) -> None:
    if cb is None:
        return
    res = cb(*args)
    if asyncio.iscoroutine(res):
        await res


class LatestWins:
    """Coalesces rapid writes to the same key (e.g. a volume being dragged).

    At most one request per key is in flight; while it runs, newer values
    replace each other and only the last one is sent afterwards. Errors go to
    on_error instead of being raised into the UI.
    """

    def __init__(self, on_error: Callable[[Exception], None] | None = None):
        self._pending: dict[Any, Callable[[], Awaitable[Any]]] = {}
        self._running: set[Any] = set()
        self._on_error = on_error
        self._tasks: set[asyncio.Task[None]] = set()

    def submit(self, key: Any, send: Callable[[], Awaitable[Any]]) -> None:
        self._pending[key] = send
        if key not in self._running:
            self._running.add(key)
            task = asyncio.get_running_loop().create_task(self._drain(key))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    def busy(self, key: Any) -> bool:
        return key in self._running

    async def _drain(self, key: Any) -> None:
        try:
            while key in self._pending:
                send = self._pending.pop(key)
                try:
                    await send()
                except Exception as e:  # reported, never raised into the event loop
                    if self._on_error:
                        self._on_error(e)
        finally:
            self._running.discard(key)

    async def flush(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
