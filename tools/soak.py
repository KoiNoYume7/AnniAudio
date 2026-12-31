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

"""Hours of daily use in minutes: does the engine stay as it was at the start?

    python tools/soak.py [--minutes 5] [--seed 1] [--engine anniaudio-engine.exe]

Runs a sandbox on test devices (nothing to hear, no real device, never the live
mixer) in rounds of about ten seconds. Each round does what people do in a day, by
chance: turn volumes, mute, plug and unplug, change groups, effects and scenes,
open and close programs that follow the state. Then everything goes back to how it
was, and the engine must be as it was too:

    sound      the microphone's tone arrives at the right level, without a gap
    memory, handles, threads      not more than after the first rounds
    answers    no request takes long
    config     what is saved is what was set

The exit code is 1 when something is off. Repeat a run with its seed.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import ctypes
import json
import random
import sys
import time
from collections.abc import Callable
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests" / "api")]

from signals import HEADPHONES, LEVEL, MIC, SPEAKERS, VOICE, fit, record  # noqa: E402

from anniaudio import tempdirs  # noqa: E402
from anniaudio.sandbox import SandboxMixer  # noqa: E402

WARM_UP = 2  # rounds that may still grow: caches, the first use of everything
MOST_MEMORY_MB = 8.0
MOST_HANDLES = 40  # they level off after about ten minutes; a leak goes on
MOST_THREADS = 2
SLOWEST_S = 2.0  # a request; CI machines are slow, and a device opens under the lock

CONFIG: dict[str, Any] = {
    "inputs": [
        {"id": 1, "name": "Mic", "type": "device", "source": MIC},
        {"id": 2, "name": "Voice", "type": "device", "source": VOICE, "volume": 50},
    ],
    "groups": [
        {"id": 1, "name": "Main", "inputIds": [1], "outputIds": [SPEAKERS]},
        {"id": 2, "name": "Side", "inputIds": [2], "outputIds": [HEADPHONES]},
    ],
    "outputs": [{"name": SPEAKERS}, {"name": HEADPHONES}],
}


class MemoryCounters(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("page_faults", w.DWORD),
        *((f"n{i}", ctypes.c_size_t) for i in range(8)),
        ("private", ctypes.c_size_t),
    ]


class ThreadEntry(ctypes.Structure):
    _fields_ = [(n, w.DWORD) for n in ("size", "usage", "tid", "pid")] + [
        (n, w.LONG) for n in ("base", "delta")
    ]
    _fields_ += [("flags", w.DWORD)]


k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateToolhelp32Snapshot.restype = w.HANDLE
k32.Thread32First.argtypes = k32.Thread32Next.argtypes = [w.HANDLE, ctypes.POINTER(ThreadEntry)]
k32.CloseHandle.argtypes = [w.HANDLE]
k32.GetProcessHandleCount.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
k32.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.POINTER(MemoryCounters), w.DWORD]


@dataclass(frozen=True)
class Use:
    memory_mb: float
    handles: int
    threads: int


def use_of(process: int, pid: int) -> Use:
    m = MemoryCounters()
    m.size = ctypes.sizeof(m)
    k32.K32GetProcessMemoryInfo(process, ctypes.byref(m), m.size)
    handles = w.DWORD()
    k32.GetProcessHandleCount(process, ctypes.byref(handles))
    snap = k32.CreateToolhelp32Snapshot(4, 0)
    e = ThreadEntry()
    e.size = ctypes.sizeof(e)
    threads = 0
    ok = k32.Thread32First(snap, ctypes.byref(e))
    while ok:
        threads += e.pid == pid
        ok = k32.Thread32Next(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return Use(m.private / 1e6, handles.value, threads)


class Soak:
    def __init__(self, engine: Path | None, seed: int):
        self.rnd = random.Random(seed)
        self.sandbox = SandboxMixer(
            engine, config=copy.deepcopy(CONFIG), test_devices=True, keep_dir=True
        )
        self.slowest = (0.0, "")
        self.requests = 0
        self.rests: list[Use] = []
        self.problems: list[str] = []

    def ask(self, method: str, path: str, *expected: int, **kw: Any) -> httpx.Response:
        t = time.perf_counter()
        r = self.api.request(method, path, **kw)
        took = time.perf_counter() - t
        self.requests += 1
        self.slowest = max(self.slowest, (took, f"{method} {path}"))
        if r.status_code not in (expected or (200, 201, 204)):
            self.problems.append(f"{method} {path} {kw}: {r.status_code} {r.text[:200]}")
        return r

    # -- what people do -----------------------------------------------------------

    def turn_a_volume(self) -> None:
        path = self.rnd.choice(["/api/inputs/1", "/api/groups/1", "/api/groups/2"])
        level = self.rnd.randrange(100)
        for step in range(8):
            self.ask("PATCH", path, json={"volume": (level + 3 * step) % 100})

    def mute(self) -> None:
        for muted in (True, False):
            self.ask("PATCH", f"/api/groups/{self.rnd.choice([1, 2])}", json={"muted": muted})

    def unplug(self) -> None:
        name = self.rnd.choice([MIC, SPEAKERS, HEADPHONES])
        self.ask("POST", "/api/test/device", json={"name": name, "connected": False})
        time.sleep(self.rnd.random())
        self.ask("POST", "/api/test/device", json={"name": name, "connected": True})

    def lose_an_output(self) -> None:
        name = self.rnd.choice([SPEAKERS, HEADPHONES])
        self.ask("POST", "/api/test/device-lost", 200, 409, json={"output": name})

    def change_an_effect(self) -> None:
        change = self.rnd.choice(
            [{"denoise": True}, {"eqPreset": "voice"}, {"spatial": True, "azimuth": 60}]
        )
        self.ask("PATCH", f"/api/inputs/{self.rnd.choice([1, 2])}", json=change)

    def use_a_new_group(self) -> None:
        r = self.ask("POST", "/api/groups", json={"name": f"New {self.rnd.random():.3f}"})
        group = f"/api/groups/{r.json()['id']}"
        self.ask("PATCH", group, json={"inputIds": [1, 2], "outputIds": [SPEAKERS, HEADPHONES]})
        self.ask("DELETE", group)

    def use_a_scene(self) -> None:
        self.ask("POST", "/api/scenes/save", json={"name": "Soak"})
        self.ask("POST", "/api/scenes/apply", json={"name": "Soak"})

    def change_the_latency(self) -> None:
        ms = self.rnd.choice([0, 40, 100])
        # 404: it is unplugged at the moment.
        body = {"name": HEADPHONES, "latencyMs": ms}
        self.ask("POST", "/api/outputs/master", 200, 404, json=body)

    def follow_the_state(self) -> None:
        """A program that looks at the state stream and is closed again."""
        with self.api.stream("GET", "/api/events") as r:
            for _ in zip(range(2), r.iter_lines(), strict=False):
                pass

    def look_around(self) -> None:
        for path in ("/api/state", "/api/applications", "/api/endpoints", "/api/logs"):
            self.ask("GET", path)

    # -- a round -------------------------------------------------------------------

    def round(self, seconds: float) -> None:
        things: list[Callable[[], None]] = [
            *(self.turn_a_volume, self.mute, self.unplug, self.lose_an_output),
            *(self.change_an_effect, self.use_a_new_group, self.use_a_scene),
            *(self.change_the_latency, self.follow_the_state, self.look_around),
        ]
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.rnd.choice(things)()
            time.sleep(0.02)
        self.back_to_the_start()

    def back_to_the_start(self) -> None:
        self.ask("POST", "/api/presets/load", json={"path": "start"})
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            s = self.api.get("/api/state").json()
            if all(d["status"] == "active" for d in s["inputs"] + s["outputs"]):
                break
            time.sleep(0.1)
        else:
            self.problems.append(f"not everything came back: {s['inputs']} {s['outputs']}")
            return
        record(self.api, SPEAKERS, 0.5)
        (level,), rest = fit(record(self.api, SPEAKERS, 0.5)[0], 440)
        if abs(level / LEVEL - 1) > 0.01 or rest > 0.001:
            self.problems.append(f"the sound is not right: level {level:.4f}, rest {rest:.4f}")
        saved = json.loads(self.sandbox.config_path.read_text(encoding="utf-8"))
        names = [g["name"] for g in saved["groups"]]
        if names != ["Main", "Side"]:
            self.problems.append(f"saved groups: {names}")
        proc = self.sandbox.proc
        assert proc is not None
        self.rests.append(use_of(int(proc._handle), proc.pid))  # type: ignore[attr-defined]
        u = self.rests[-1]
        print(
            f"round {len(self.rests):3}: {u.memory_mb:6.1f} MB, {u.handles} handles, "
            f"{u.threads} threads, {self.requests} requests, slowest {self.slowest[0]:.2f} s",
            flush=True,
        )

    def grown(self) -> list[str]:
        """What is higher at the end than after the first rounds. The lowest of a few
        rounds: Windows now and then keeps some MB of freed memory for a while."""
        rests = self.rests[WARM_UP:]
        if len(rests) < 2:
            return ["too few rounds to tell: run longer"]
        n = max(1, len(rests) // 3)
        out = []
        for what, most in (
            ("memory_mb", MOST_MEMORY_MB),
            ("handles", MOST_HANDLES),
            ("threads", MOST_THREADS),
        ):
            first = min(getattr(u, what) for u in rests[:n])
            last = min(getattr(u, what) for u in rests[-n:])
            if last - first > most:
                out.append(f"{what} grew from {first:.1f} to {last:.1f}")
        return out

    def run(self, minutes: float) -> list[str]:
        end = time.monotonic() + minutes * 60
        with self.sandbox as sb, httpx.Client(base_url=sb.base_url, timeout=30) as self.api:
            self.ask("POST", "/api/presets/save", json={"path": "start"})
            # The first use of 3D reads a big file: once, so not what "slowest" is about.
            self.ask("PATCH", "/api/inputs/1", json={"spatial": True})
            self.slowest = (0.0, "")
            try:
                while time.monotonic() < end or len(self.rests) < WARM_UP + 2:
                    self.round(min(8.0, minutes * 6))
            except (httpx.HTTPError, AssertionError) as e:
                self.problems.append(f"{type(e).__name__}: {e}")
            if not sb.alive():
                assert sb.proc is not None
                self.problems.append(f"the engine ended with {sb.proc.returncode:#x}")
            elif (code := sb.stop(timeout=20)) != 0:
                self.problems.append(f"it did not stop cleanly: {code}")
        for f in (sb.dir / "data" / "crashes").glob("*.txt"):
            self.problems.append(f.read_text(encoding="utf-8", errors="replace"))
        if self.slowest[0] > SLOWEST_S:
            self.problems.append(f"{self.slowest[1]} took {self.slowest[0]:.1f} s")
        return self.problems + self.grown()


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("--minutes", type=float, default=5)
    p.add_argument("--seed", type=int, default=int(time.time()))
    p.add_argument("--engine", type=Path)
    a = p.parse_args()
    print(f"seed {a.seed}, {a.minutes:g} min", flush=True)
    soak = Soak(a.engine, a.seed)
    problems = soak.run(a.minutes)
    for line in problems:
        print(f"PROBLEM: {line}")
    if problems:
        # Under a name of its own: the tests clear old sandbox folders away.
        kept = soak.sandbox.dir
        with contextlib.suppress(OSError):
            kept = kept.rename(kept.with_name(f"anniaudio-soak-{a.seed}"))
        print(f"the engine's files: {kept} (its log: logs/mixer.log)")
        return 1
    tempdirs.remove(soak.sandbox.dir)
    print(f"fine after {len(soak.rests)} rounds")
    return 0


if __name__ == "__main__":
    sys.exit(main())
