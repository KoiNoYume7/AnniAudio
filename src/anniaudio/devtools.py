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


"""The developer zone's commands, without UI: shared by the TUI's Engine view
and `python -m anniaudio` (PowerShell, CI).

Processes: which engine is the live mixer, which is its watchdog; stopping
the mixer ends the watchdog before anything is killed (a killed engine looks
like a crash, and the watchdog starts it again). The GUI: start, quit, running.
Builds: the plugin's build step, and progress read from MSBuild's output.
Folders: where config, logs and builds live.
"""

from __future__ import annotations

import contextlib
import ctypes
import http.client
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from . import checks
from .checks import Step
from .mixer_process import kill
from .paths import (
    DEFAULT_PORT,
    ENGINE_EXE,
    build_dir,
    config_dir,
    data_dir,
    engine_path,
    gui_path,
    live_log_path,
    repo_root,
)

GUI_EXE = "AnniAudio.exe"

# -- processes -------------------------------------------------------------------


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    exe: str


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def processes() -> list[Proc]:
    """Every process with its parent (a Toolhelp snapshot: fast, no shell)."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    out: list[Proc] = []
    try:
        e = _ProcessEntry()
        e.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.append(Proc(e.th32ProcessID, e.th32ParentProcessID, e.szExeFile))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return out


def watchdog_of(pid: int, procs: list[Proc]) -> Proc | None:
    """The watchdog running engine `pid` (its parent, when that is an engine too)."""
    me = next((p for p in procs if p.pid == pid), None)
    if me is None:
        return None
    parent = next((p for p in procs if p.pid == me.ppid), None)
    if parent and parent.exe.lower() == ENGINE_EXE:
        return parent
    return None


def running(exe: str, procs: list[Proc] | None = None) -> list[Proc]:
    procs = processes() if procs is None else procs
    return [p for p in procs if p.exe.lower() == exe.lower()]


# -- the mixer -------------------------------------------------------------------


def health(port: int, timeout: float = 1.0) -> dict[str, object] | None:
    """The mixer's /api/health on `port`, or None when nothing answers."""
    # http.client, not httpx.get: that loads the HTTPS certificates on every
    # call (95 ms of CPU, and the Engine view asks every 3 s).
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/api/health")
        r = conn.getresponse()
        j = json.loads(r.read()) if r.status == 200 else None
        return j if isinstance(j, dict) else None
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        conn.close()


def wait_up(port: int, seconds: float) -> dict[str, object] | None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        h = health(port)
        if h is not None:
            return h
        time.sleep(0.25)
    return None


@dataclass
class MixerStatus:
    port: int
    pid: int = 0  # the engine answering on the port (0: none)
    watchdog: int = 0  # its watchdog (0: none: started without one)
    version: str = ""
    others: list[int] = field(default_factory=list)  # other engines: sandboxes, tests

    def describe(self) -> str:
        if not self.pid:
            text = f"no mixer answers on :{self.port}"
        else:
            text = f"mixer v{self.version} on :{self.port}, engine pid {self.pid}"
            text += f", watchdog pid {self.watchdog}" if self.watchdog else ", no watchdog"
        if self.others:
            text += f"; {len(self.others)} other engine process(es): {self.others}"
        return text


def mixer_status(port: int = DEFAULT_PORT) -> MixerStatus:
    procs = processes()
    st = MixerStatus(port)
    h = health(port)
    if h is not None:
        st.pid = int(str(h.get("pid", 0)) or 0)
        st.version = str(h.get("version", ""))
        wd = watchdog_of(st.pid, procs)
        st.watchdog = wd.pid if wd else 0
    mine = {st.pid, st.watchdog}
    st.others = [p.pid for p in running(ENGINE_EXE, procs) if p.pid not in mine]
    return st


def stop_mixer(
    port: int = DEFAULT_PORT,
    timeout: float = 10.0,
    say: Callable[[str], None] = print,
    graceful: bool = True,
) -> bool:
    """Stop the mixer on `port` and its watchdog; True when both are gone.

    Asks the engine to shut down (it saves; the watchdog sees the clean exit,
    puts the Windows defaults back and ends). Only if that does not finish in
    `timeout` it kills: the watchdog first, so it cannot start the engine
    again (before 0.13.7 the TUI killed the engine alone and the watchdog
    restarted it). Engines on other ports (sandboxes) are never touched.
    `graceful=False` skips the request (tests of the kill path).
    """
    st = mixer_status(port)
    if not st.pid:
        say(st.describe() + ": nothing to stop")
        return True
    targets = [p for p in (st.watchdog, st.pid) if p]
    if graceful:
        try:
            httpx.post(f"http://127.0.0.1:{port}/api/shutdown", timeout=3)
            say(f"asked the engine (pid {st.pid}) to shut down")
        except httpx.HTTPError as e:
            say(f"the shutdown request failed ({e})")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        alive = {p.pid for p in processes()}
        if not any(t in alive for t in targets):
            say("stopped")
            return True
        time.sleep(0.25)
    for pid in targets:  # watchdog first
        say(f"still running after {timeout:g} s: ending pid {pid}")
        kill(pid)
    time.sleep(0.5)
    alive = {p.pid for p in processes()}
    left = [t for t in targets if t in alive]
    if left:
        say(f"could not end {left}")
    return not left


# -- the GUI ---------------------------------------------------------------------


def gui_argv(port: int = DEFAULT_PORT, *extra: str) -> list[str]:
    return [str(gui_path()), *(["--port", str(port)] if port != DEFAULT_PORT else []), *extra]


def start_gui(port: int = DEFAULT_PORT) -> subprocess.Popen[bytes]:
    """Start the GUI for the mixer on `port` (it keeps one window per port)."""
    exe = gui_path()
    if not exe.exists():
        raise FileNotFoundError(f"GUI not built: {exe}")
    return subprocess.Popen(
        gui_argv(port),
        cwd=exe.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )


def quit_gui(port: int = DEFAULT_PORT, timeout: float = 10.0) -> int:
    """Ask the GUI for `port` to quit (its own --quit); the exit code."""
    exe = gui_path()
    if not exe.exists():
        raise FileNotFoundError(f"GUI not built: {exe}")
    return subprocess.run(
        gui_argv(port, "--quit"),
        cwd=exe.parent,
        capture_output=True,
        timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).returncode


def gui_processes() -> list[Proc]:
    return running(GUI_EXE)


# -- builds ----------------------------------------------------------------------


def plugin_project() -> Path:
    return repo_root() / "integrations" / "loupedeck" / "src" / "AnniAudioMixerPlugin.csproj"


class BuildPlugin(checks.BuildGui):
    """The Loupedeck plugin. Linked into the Logi Plugin Service and reloaded
    unless `link` is False (tests and CI never link it)."""

    id = "plugin"
    name = "Build plugin"
    description = "dotnet build of the Loupedeck plugin (links and reloads it in Logi Options+)"

    def __init__(self, link: bool = True) -> None:
        self.link = link

    def steps(self) -> list[Step] | str:
        steps = super().steps()
        if isinstance(steps, str):
            return steps
        argv = ["dotnet", "build", str(plugin_project()), "-c", "Release", "-nologo"]
        if not self.link:
            argv.append("-p:LinkPlugin=false")
        return [Step("dotnet build", argv, repo_root(), {"DOTNET_CLI_TELEMETRY_OPTOUT": "1"})]


BUILDS: dict[str, Callable[[], checks.Suite]] = {
    "engine": checks.BuildMixer,
    "gui": checks.BuildGui,
    "plugin": BuildPlugin,
}

LOCKED = checks.LOCKED


def locked_hint(target: str, output: str) -> str:
    """What to do when a build failed (or could not link) because its output is
    in use; "" when that is not the problem."""
    if not LOCKED.search(output):
        return ""
    return {
        "engine": "anniaudio-engine.exe is in use (the mixer is running): stop it, build, start it",
        "gui": "the GUI is running and its files are in use: quit it, build, start it",
        "plugin": "the plugin's files are in use (Logi Plugin Service): it reloads after a build",
    }.get(target, "an output file is in use")


@dataclass
class BuildProgress:
    """Progress read line by line from MSBuild's output (no Ninja: user's
    choice in 0.13.7). MSBuild names each source file as it compiles it and
    each project as it finishes; how many it will compile is not known."""

    compiled: int = 0
    projects_done: int = 0
    current: str = ""  # the last file or project
    errors: int = 0
    warnings: int = 0

    SOURCE = re.compile(r"^\s+([\w\-.+]+\.(?:cpp|cc|cxx|c))\s*$", re.IGNORECASE)
    DONE = re.compile(r"^\s+(\S+?) -> (.+)$")

    def feed(self, line: str) -> bool:
        """Read one line; True if the progress changed."""
        if m := self.SOURCE.match(line):
            self.compiled += 1
            self.current = m.group(1)
            return True
        if m := self.DONE.match(line):
            self.projects_done += 1
            self.current = Path(m.group(2).strip()).name
            return True
        if re.search(r": (fatal )?error [A-Z]+\d+", line):
            self.errors += 1
            return True
        # Compiler warnings only (C1234, CS1234), as the build's own verdict
        # counts them: MSBuild's notes (MSB8029 for a build under %TEMP%) are not.
        if re.search(r": warning CS?\d+", line) and "third_party" not in line:
            self.warnings += 1
            return True
        return False

    def describe(self) -> str:
        text = f"{self.compiled} file(s) compiled · {self.projects_done} project(s) done"
        if self.current:
            text += f" · {self.current}"
        if self.errors:
            text += f" · {self.errors} error(s)"
        if self.warnings:
            text += f" · {self.warnings} warning(s)"
        return text


# -- folders ---------------------------------------------------------------------


def folders() -> dict[str, Path]:
    """The folders a developer opens, by name (paths honour ANNIAUDIO_CONFIG_DIR
    and ANNIAUDIO_DATA_DIR like the engine)."""
    return {
        "config": config_dir(),
        "logs": live_log_path().parent,
        "data": data_dir(),
        "build": engine_path().parent,
        "repo": repo_root(),
        "gui-build": gui_path().parent,
        "cmake": build_dir(),
    }


def open_folder(path: Path, opener: Callable[[str], None] | None = None) -> str:
    """Open a folder in Explorer; returns what happened, in words."""
    if not path.is_dir():
        return f"{path} does not exist (yet)"
    with contextlib.suppress(OSError):
        (opener or os.startfile)(str(path))
        return f"opened {path}"
    return f"could not open {path}"


def run_build(
    target: str,
    on_line: Callable[[str], None],
    on_progress: Callable[[BuildProgress], None] | None = None,
    link_plugin: bool = True,
) -> checks.SuiteResult:
    """Build `target` (engine, gui, plugin), passing each output line on;
    blocking (the TUI runs it in a thread)."""
    suite = BuildPlugin(link_plugin) if target == "plugin" else BUILDS[target]()
    steps = suite.steps()
    if isinstance(steps, str):
        return checks.SuiteResult(checks.SKIPPED, steps)
    outcomes = []
    progress = BuildProgress()
    for step in steps:
        on_line(f"$ {' '.join(step.argv)}")
        proc = subprocess.Popen(
            step.argv,
            cwd=step.cwd,
            env=checks.step_env(step),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        lines: list[str] = []
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip()
            lines.append(line)
            on_line(line)
            if progress.feed(line) and on_progress:
                on_progress(progress)
        outcomes.append(checks.StepOutcome(step, proc.wait(), "\n".join(lines)))
    res = suite.evaluate(outcomes)
    hint = locked_hint(target, "\n".join(o.output for o in outcomes))
    if hint:
        res.summary += f" ({hint})"
    return res
