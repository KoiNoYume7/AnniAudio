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

"""How much processor time the engine uses, with a load that is always the same.

    python tools/engine_load.py [engine.exe ...] [--seconds 15] [--budget 12]

Runs a sandbox mixer (muted outputs at 0 %, silent players on a virtual cable the
live mixer does not use) and measures it from outside, with Windows' own counters:

    alone     playing, no program connected
    gui       one program follows the state stream, like the GUI
    tui       the same, and another asks for the apps every 2.5 s, like the TUI

Percent are of one core. Compare only numbers from the same PC: give two engines
to compare them (they run one after the other). With --budget the exit code is 1
when "tui" of the last engine is above it.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import winreg
from collections import defaultdict
from ctypes import wintypes as w
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from anniaudio.paths import engine_path  # noqa: E402
from anniaudio.sandbox import SandboxMixer, live_cable_use  # noqa: E402

APPS = 4
CABLES = ("virtual audio cable", "vb-audio", "cable input")

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class ThreadEntry(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("usage", w.DWORD),
        ("tid", w.DWORD),
        ("pid", w.DWORD),
        ("base", w.LONG),
        ("delta", w.LONG),
        ("flags", w.DWORD),
    ]


for _f in ("CreateToolhelp32Snapshot", "OpenThread"):
    getattr(k32, _f).restype = w.HANDLE
for _f in ("Thread32First", "Thread32Next"):
    getattr(k32, _f).argtypes = [w.HANDLE, ctypes.POINTER(ThreadEntry)]
k32.CloseHandle.argtypes = [w.HANDLE]
k32.GetThreadDescription.argtypes = [w.HANDLE, ctypes.POINTER(w.LPWSTR)]
k32.QueryThreadCycleTime.argtypes = [w.HANDLE, ctypes.POINTER(ctypes.c_ulonglong)]


def threads(pid: int) -> dict[int, tuple[int, str]]:
    """Every thread of the process: its cycles so far, and its name."""
    out: dict[int, tuple[int, str]] = {}
    snap = k32.CreateToolhelp32Snapshot(4, 0)
    e = ThreadEntry()
    e.size = ctypes.sizeof(e)
    ok = k32.Thread32First(snap, ctypes.byref(e))
    while ok:
        handle = k32.OpenThread(0x0800, False, e.tid) if e.pid == pid else None
        if handle:
            cycles = ctypes.c_ulonglong()
            k32.QueryThreadCycleTime(handle, ctypes.byref(cycles))
            name = w.LPWSTR()
            k32.GetThreadDescription(handle, ctypes.byref(name))
            out[e.tid] = (cycles.value, name.value or "(other)")
            k32.CloseHandle(handle)
        ok = k32.Thread32Next(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return out


def cycles_per_second() -> float:
    """The rate of the cycle counter: the processor's rated speed, always."""
    path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
        return float(winreg.QueryValueEx(key, "~MHz")[0]) * 1e6


def measure(pid: int, seconds: float) -> tuple[float, dict[str, float]]:
    """Percent of one core: all of it, and by thread name. From cycles, as the
    usual process times only count whole ticks of 15.6 ms, and these threads run
    for less than one. A thread that ended meanwhile is not counted."""
    before, t0 = threads(pid), time.perf_counter()
    time.sleep(seconds)
    after, elapsed = threads(pid), time.perf_counter() - t0
    share: dict[str, float] = defaultdict(float)
    for tid, (n, name) in after.items():
        spent = n - before.get(tid, (0, ""))[0]
        share[name] += 100.0 * spent / (elapsed * cycles_per_second())
    return sum(share.values()), dict(share)


def pick_devices(client: httpx.Client) -> tuple[str, list[str]]:
    """A free cable, and up to two outputs that are not Bluetooth."""
    eps = [e for e in client.get("/api/endpoints").json()["endpoints"] if e["isRender"]]
    used = live_cable_use()
    cables = [e["name"] for e in eps if any(h in e["name"].lower() for h in CABLES)]
    free = [n for n in cables if n.lower() not in used]
    if not free:
        sys.exit("needs a virtual cable that the live mixer does not use")
    real = [e["name"] for e in eps if e["canFollow"] and not e["bus"].startswith("BTH")]
    if not real:
        sys.exit("needs an output that is not Bluetooth")
    return free[0], real[:2]


def run(engine: Path, seconds: float) -> dict[str, tuple[float, dict[str, float]]]:
    os.environ["ANNI_ENGINE"] = str(engine)
    player = engine.parent / "anniaudio-silent-player.exe"
    results: dict[str, tuple[float, dict[str, float]]] = {}
    done = threading.Event()
    procs: list[subprocess.Popen[bytes]] = []
    with (
        tempfile.TemporaryDirectory() as tmp,
        SandboxMixer() as sb,
        httpx.Client(base_url=sb.base_url, timeout=20) as api,
    ):
        cable, outputs = pick_devices(api)
        for name in outputs:
            api.post("/api/outputs", json={"name": name}).raise_for_status()
            body = {"name": name, "volume": 0, "muted": True}
            api.post("/api/outputs/master", json=body).raise_for_status()
        body2 = {"name": "Load", "outputIds": outputs}
        api.post("/api/groups", json=body2).raise_for_status()
        try:
            for i in range(APPS):
                exe = Path(tmp) / f"engine-load-{i}.exe"
                shutil.copyfile(player, exe)
                argv = [str(exe), cable, str(int(3 * seconds + 60))]
                procs.append(
                    subprocess.Popen(
                        argv,
                        stdout=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                )
            api.put(
                "/api/single-cable", json={"device": cable, "defaultGroup": "Load"}
            ).raise_for_status()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                inputs = api.get("/api/state").json()["inputs"]
                if sum(i["status"] == "active" for i in inputs) == APPS:
                    break
                time.sleep(0.3)
            else:
                sys.exit("the test apps did not reach the mixer")
            time.sleep(3)  # the drift control settles
            pid = api.get("/api/health").json()["pid"]
            results["alone"] = measure(pid, seconds)

            def follow() -> None:
                with (
                    contextlib.suppress(httpx.HTTPError),
                    httpx.stream("GET", sb.base_url + "/api/events", timeout=20) as r,
                ):
                    for _ in r.iter_bytes():
                        if done.is_set():
                            return

            def poll() -> None:
                paths = ("applications", "single-cable", "mic-path", "endpoints")
                with contextlib.suppress(httpx.HTTPError), httpx.Client(timeout=20) as c:
                    while not done.wait(2.5):
                        for p in paths:
                            c.get(f"{sb.base_url}/api/{p}")

            threading.Thread(target=follow, daemon=True).start()
            time.sleep(1)
            results["gui"] = measure(pid, seconds)
            threading.Thread(target=poll, daemon=True).start()
            time.sleep(1)
            results["tui"] = measure(pid, seconds)
        finally:
            done.set()
            for p in procs:
                p.kill()
                p.wait()
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("engines", nargs="*", type=Path, default=[engine_path()])
    ap.add_argument("--seconds", type=float, default=15.0)
    ap.add_argument("--budget", type=float, help="most percent of one core for 'tui'")
    args = ap.parse_args()
    last = 0.0
    for engine in args.engines:
        res = run(engine.resolve(), args.seconds)
        last = res["tui"][0]
        print(f"{engine}: " + ", ".join(f"{k} {v[0]:.1f} %" for k, v in res.items()))
        names = sorted(res["tui"][1], key=lambda n: -res["tui"][1][n])
        for name in names:
            row = [res[k][1].get(name, 0.0) for k in res]
            if max(row) >= 0.05:
                print(f"    {name:18}" + "".join(f"{x:8.2f}" for x in row))
    if args.budget is not None and last > args.budget:
        print(f"over the budget of {args.budget:g} %")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
