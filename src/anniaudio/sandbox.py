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

"""Throwaway mixer instances for tests and experiments.

A sandbox runs its own engine process on a free port, with an empty config
in a temporary directory. It never touches config/mixers/main.json, the live
mixer's port, or the user's scenes, and starts with no outputs, so nothing is
rendered until a caller adds one (tests add them muted).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

from . import tempdirs
from .paths import engine_path, live_config_path, repo_root


class SandboxError(RuntimeError):
    pass


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# The latency a copy of the live config gets: the whole device buffer. A low
# latency can open a device with short periods, and the period is shared by
# every stream on the device, the live mixer's included.
SAFE_LATENCY_MS = 200


TEST_CABLES = ("virtual audio cable", "vb-audio", "cable input")


def is_test_cable(name: str) -> bool:
    """Could tests play into this device, going by its name? Only a virtual cable."""
    return any(hint in name.lower() for hint in TEST_CABLES)


def one_device(a: str, b: str) -> bool:
    """VB-CABLE's two playback sides ("Speakers" and "CABLE In 16 Ch") are one
    device: Windows opens only one of them at a time."""
    return all("vb-audio virtual cable" in n.lower() for n in (a, b))


def in_live_use(name: str, used: set[str]) -> bool:
    """Is this device one of `used` (see live_cable_use), or another side of one?"""
    return name.lower() in used or any(one_device(name, u) for u in used)


def live_cable_use(live: str = "http://127.0.0.1:8850") -> set[str]:
    """The cables the live mixer relies on: its single cable, its mic cable and every
    cable it plays into (a group can feed the mic without the mic path being set: such
    a cable counted as free until 0.13.15.1). Real speakers are not listed.
    Tests and measurements leave them alone: a test player on the live single
    cable would be added to the live mixer, and test audio on the mic cable would
    reach apps as the user's mic. Read-only: a GET of the live state, or while no
    mixer runs (the user rebuilding it) or it wants a key the live config file, so a stopped mixer's
    cables are left alone too (until 0.13.9 they counted as free)."""
    try:
        r = httpx.get(live + "/api/state", timeout=2)
        if r.status_code != 200:  # it wants a key
            raise ValueError(r.status_code)
        s = r.json()
    except (httpx.HTTPError, ValueError):
        try:
            s = json.loads(live_config_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return set()
    if not isinstance(s, dict):
        return set()
    used: set[str] = set()
    for key, field in (("singleCable", "device"), ("micPath", "output")):
        name = (s.get(key) or {}).get(field, "")
        if name:
            used.add(name.lower())
    for o in s.get("outputs") or []:
        # The state has the device too; an output in the config can be just a name.
        name = (o.get("device") or o.get("name") or "") if isinstance(o, dict) else str(o)
        if is_test_cable(name):
            used.add(name.lower())
    return used


def safe_copy_of_live(cfg: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """A live mixer config made safe to run beside the live mixer, and what was
    changed (in words). Its devices are opened for real, so: every output is
    muted at 0 % and leaves the Windows volume alone, with the most robust
    latency; one-cable mode and the mic path are off (they change Windows
    default devices); the control port, bind address, API key and allowed web
    pages are dropped (the sandbox has its own port, loopback only). Inputs, groups, routing,
    DSP and levels are kept."""
    out = json.loads(json.dumps(cfg))  # a deep copy, JSON types only
    notes: list[str] = []
    outputs = out.get("outputs") or []
    for o in outputs:
        o["muted"] = True
        o["master"] = 0.0
        o["windowsVolume"] = False
        o["latencyMs"] = SAFE_LATENCY_MS
    if outputs:
        notes.append(
            f"{len(outputs)} output(s) muted at 0 %, not following the Windows volume, "
            f"latency {SAFE_LATENCY_MS} ms"
        )
    if (out.get("singleCable") or {}).get("device"):
        notes.append("one-cable mode off (it changes the Windows default output)")
    out["singleCable"] = {"device": "", "defaultGroup": "", "restoreDefault": ""}
    if (out.get("micPath") or {}).get("group"):
        notes.append("mic path off (it changes the Windows default recording device)")
    out["micPath"] = {"group": "", "output": "", "capture": "", "restoreDefault": ""}
    for key in ("controlPort", "bindAddress", "apiKey", "allowedOrigins"):
        out.pop(key, None)
    out.pop("running", None)
    return out, notes


class SandboxMixer:
    """Start with `with SandboxMixer() as sb:` or call start()/stop()."""

    def __init__(
        self,
        exe: Path | None = None,
        port: int | None = None,
        config: dict[str, Any] | None = None,
        keep_dir: bool = False,
        windows_volume: bool = False,
        test_hooks: bool = False,
        api_key: str | None = None,
        test_devices: bool | None = None,
    ):
        self.exe = Path(exe) if exe else engine_path()
        self.port = port or free_port()
        self.keep_dir = keep_dir
        # Off by default: a sandbox must never change a device's Windows volume.
        self.windows_volume = windows_volume
        # POST /api/test/* (fault injection); for tests only.
        self.test_hooks = test_hooks
        # Devices that exist only inside the engine; it sees no real one.
        # ANNI_TEST_DEVICES=1: for every sandbox that does not say.
        if test_devices is None:
            test_devices = os.environ.get("ANNI_TEST_DEVICES") == "1"
        self.test_devices = test_devices
        # The key in `config`, if it has one: start() and stop() need it too.
        self.headers = {"X-API-Key": api_key} if api_key else {}
        self.dir = tempdirs.make("sandbox")
        self.config_path = self.dir / "config" / "mixers" / "sandbox.json"
        self.log_path = self.dir / "logs" / "mixer.log"
        self.stdout_path = self.dir / "stdout.log"
        self._config = config or {"inputs": [], "groups": [], "outputs": []}
        self.proc: subprocess.Popen[bytes] | None = None

    @classmethod
    def from_live(cls, path: Path | None = None, **kwargs: Any) -> tuple[SandboxMixer, list[str]]:
        """A sandbox shaped like the live mixer (read from its main.json, never
        written), made safe by safe_copy_of_live(); its scenes are copied too.
        Returns the sandbox (not started) and what was changed."""
        path = path or live_config_path()
        try:
            live = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SandboxError(f"cannot read the live config {path}: {e}") from e
        if not isinstance(live, dict):
            raise SandboxError(f"{path} is not a mixer config")
        cfg, notes = safe_copy_of_live(live)
        sb = cls(config=cfg, **kwargs)
        scenes = path.parent.parent / "scenes"
        if scenes.is_dir():
            shutil.copytree(scenes, sb.scenes_dir, dirs_exist_ok=True)
            notes.append(f"scenes copied from {scenes}")
        return sb, notes

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def scenes_dir(self) -> Path:
        return self.dir / "config" / "scenes"

    def start(self, timeout: float = 15.0, fresh: bool = True) -> SandboxMixer:
        """Start the engine. fresh=False starts it again on the files a
        previous run left (its config as saved, broken or not): a restart."""
        if not self.exe.exists():
            raise self._failed(f"mixer binary not found: {self.exe} (build anniaudio-engine first)")
        if self.alive():
            raise SandboxError("the sandbox mixer is still running")
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if fresh:
            cfg = dict(self._config)
            cfg["controlPort"] = self.port
            self.config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        self._stdout = self.stdout_path.open("ab")
        self.proc = subprocess.Popen(
            [
                str(self.exe),
                "mixer",
                str(self.config_path),
                "--port",
                str(self.port),
                "--headless",
                "--log-level",
                "debug",
                "--log-file",
                str(self.log_path),
                *([] if self.windows_volume else ["--no-windows-volume"]),
                # A sandbox never changes the Windows default devices (0.13.8).
                "--no-default-changes",
                *(["--test-hooks"] if self.test_hooks else []),
                *(["--test-devices"] if self.test_devices else []),
            ],
            # Point the engine's user-data directories at the sandbox so it can
            # never read or write the real %APPDATA% / %LOCALAPPDATA% data.
            cwd=self.dir,
            env=os.environ
            | {
                "ANNI_ROOT": str(repo_root()),
                "ANNIAUDIO_CONFIG_DIR": str(self.dir / "config"),
                "ANNIAUDIO_DATA_DIR": str(self.dir / "data"),
            },
            stdin=subprocess.DEVNULL,
            stdout=self._stdout,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise self._failed(
                    f"sandbox mixer exited with {self.proc.returncode}:\n{self.output()}"
                )
            try:
                if self._health().status_code == 200:
                    return self
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        raise self._failed(f"sandbox mixer did not answer on port {self.port}:\n{self.output()}")

    def _failed(self, why: str) -> SandboxError:
        self.stop()  # the output is in `why`; the files go
        return SandboxError(why)

    def _health(self) -> httpx.Response:
        return httpx.get(self.base_url + "/api/health", timeout=0.5, headers=self.headers)

    def output(self) -> str:
        try:
            return self.stdout_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def kill(self) -> None:
        """End the engine at once, as a crash or power cut would: nothing is
        flushed or saved. The files stay for start(fresh=False)."""
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)
        with contextlib.suppress(Exception):
            self._stdout.close()

    def stop(self, timeout: float = 10.0) -> int | None:
        """Graceful shutdown via the API, then kill as a fallback; deletes the files
        unless keep_dir. Returns the exit code (None: it never started)."""
        code = self._end(timeout)
        if not self.keep_dir:
            tempdirs.remove(self.dir)
        return code

    def _end(self, timeout: float) -> int | None:
        if self.proc is None:
            return None
        if self.proc.poll() is None:
            with contextlib.suppress(httpx.HTTPError):
                httpx.post(self.base_url + "/api/shutdown", timeout=2.0, headers=self.headers)
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        code = self.proc.returncode
        with contextlib.suppress(Exception):
            self._stdout.close()
        return code

    def __enter__(self) -> SandboxMixer:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
