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


"""The guided hardware check: judging a step, watching the mixer, the report.

A person does one step of config/hardware-check.json at a time; the runner
watches the live mixer read-only (state, health, logs) and judges each
expectation itself. It never plays a sound and never changes the mixer: the
watcher only sends GET requests.

Clocks: a step starts when the person starts it; `output-lost` must happen
within its time from then. The person says when they are done (the device is
back, the PC is awake); every other timed check must hold within its time
from then. Checks without a time are judged at the end of the step.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .client import MixerClient, MixerError
from .hardware_check import Expect, Step
from .models import MixerState
from .paths import data_dir

PASSED, FAILED, WAITING, SKIPPED = "passed", "failed", "waiting", "skipped"


@dataclass(frozen=True)
class Snapshot:
    """What the watcher saw at one moment."""

    t: float  # time.monotonic()
    state: MixerState | None  # None: the state could not be read
    pid: int = 0  # the engine answering /api/health (0: none)
    errors: tuple[str, ...] = ()  # error log lines since the step started
    cable_default: bool | None = None  # the one cable is the Windows default (None: mode off)


@dataclass
class Result:
    expect: Expect
    status: str = WAITING
    detail: str = ""


def output_playing(st: MixerState, name: str) -> bool:
    """Plays, and mixes every group routed to it (0.13.4: a device that came
    back played silence while it looked active)."""
    o = st.output(name)
    if o is None or o.status != "active":
        return False
    return o.mixing_groups < 0 or o.mixing_groups >= len(o.group_ids)


@dataclass
class StepRun:
    step: Step
    picked: str  # the output the person picked ("" when the step picks none)
    baseline: Snapshot
    done_at: float | None = None
    lost_at: float | None = None
    back_at: float | None = None
    pids: set[int] = field(default_factory=set)
    last: Snapshot | None = None
    results: list[Result] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.results = [Result(e) for e in self.step.expect]
        self.pids = {self.baseline.pid} if self.baseline.pid else set()
        st = self.baseline.state
        self.was_playing = {o.name for o in st.outputs if o.status == "active"} if st else set()
        self.was_active = {i.id for i in st.inputs if i.status == "active"} if st else set()

    @property
    def started(self) -> float:
        return self.baseline.t

    def done(self, t: float) -> None:
        """The person finished the step's instructions."""
        if self.done_at is None:
            self.done_at = t

    def observe(self, snap: Snapshot) -> None:
        self.last = snap
        if snap.pid:
            self.pids.add(snap.pid)
        st = snap.state
        if st is not None and self.picked:
            o = st.output(self.picked)
            if self.lost_at is None and o is not None and o.status == "offline":
                self.lost_at = snap.t
            came_back = self.lost_at is not None or not self.expects("output-lost")
            if self.back_at is None and came_back and output_playing(st, self.picked):
                self.back_at = snap.t
        for r in self.results:
            if r.status == WAITING and r.expect.within_sec is not None:
                self._judge_timed(r, snap)

    def expects(self, check: str) -> bool:
        return any(e.check == check for e in self.step.expect)

    def _deadline(self, r: Result) -> float | None:
        within = r.expect.within_sec or 0.0
        if r.expect.check == "output-lost":
            return self.started + within
        return None if self.done_at is None else self.done_at + within

    def _judge_timed(self, r: Result, snap: Snapshot) -> None:
        st, check = snap.state, r.expect.check
        ok, detail = False, ""
        lost, back = self.lost_at, self.back_at
        if check == "output-lost":
            ok = lost is not None
            detail = f"offline {lost - self.started:.1f} s after the start" if lost else ""
        elif check == "output-back":
            ok = back is not None
            if back is not None and lost is not None:
                detail = f"playing again {back - lost:.1f} s after it went offline"
        elif st is not None and check == "outputs-back":
            missing = [n for n in sorted(self.was_playing) if not output_playing(st, n)]
            ok, detail = not missing, ", ".join(missing)
        elif st is not None and check == "inputs-back":
            missing = [
                i.name for i in st.inputs if i.id in self.was_active and i.status != "active"
            ]
            gone = [i for i in self.was_active if st.input(i) is None]
            ok, detail = not missing and not gone, ", ".join(missing)
        elif st is not None and check == "auto-output-follows":
            auto = next((o for o in st.outputs if o.is_auto), None)
            if auto is None:
                r.status, r.detail = SKIPPED, "the mixer has no Automatic output"
                return
            ok = auto.status == "active" and bool(auto.device)
            detail = f"on {auto.device}" if ok else f"{auto.status}, device '{auto.device}'"
        elif check == "engine-answers":
            ok = snap.pid != 0
        elif st is not None and check == "cable-default":
            sc = st.single_cable
            if not sc.enabled or not sc.keep_default or snap.cable_default is None:
                r.status, r.detail = SKIPPED, "one-cable mode or keeping the default is off"
                return
            ok = snap.cable_default
            detail = (
                f"{sc.device} is the default"
                + (f" (taken back {sc.took_back}×)" if sc.took_back else "")
                if ok
                else f"keeper: {sc.keeper}"
            )
        if ok:
            r.status, r.detail = PASSED, detail
            return
        deadline = self._deadline(r)
        if deadline is not None and snap.t > deadline:
            r.status = FAILED
            r.detail = f"not within {r.expect.within_sec:g} s" + (f": {detail}" if detail else "")

    def finished(self) -> bool:
        """Every timed check decided and the person is done."""
        return self.done_at is not None and all(
            r.status != WAITING for r in self.results if r.expect.within_sec is not None
        )

    def finish(self) -> list[Result]:
        """Judge the checks without a time (on the last snapshot) and anything
        still waiting (failed: the person ended the step before it happened)."""
        snap = self.last or self.baseline
        st = snap.state
        for r in self.results:
            if r.status != WAITING:
                continue
            check = r.expect.check
            if check == "engine-not-restarted":
                ok = len(self.pids) <= 1 and snap.pid in self.pids
                r.status = PASSED if ok else FAILED
                r.detail = "" if ok else f"engine pids seen: {sorted(self.pids)}"
            elif check == "nothing-in-error":
                if st is None:
                    r.status, r.detail = FAILED, "the mixer state could not be read"
                    continue
                bad = [o.name for o in st.outputs if o.status == "error"]
                bad += [i.name for i in st.inputs if i.status == "error"]
                r.status = FAILED if bad else PASSED
                r.detail = ", ".join(bad)
            elif check == "no-error-logs":
                r.status = FAILED if snap.errors else PASSED
                r.detail = "; ".join(snap.errors[:3])
            else:
                r.status, r.detail = FAILED, r.detail or "ended before it happened"
        return self.results


# -- watching the mixer ----------------------------------------------------------


class Watcher:
    """Read-only snapshots of a mixer: GET /api/state, /api/health, /api/logs."""

    def __init__(self, client: MixerClient) -> None:
        self.client = client
        self.since = 0
        self.errors: list[str] = []

    async def start(self) -> Snapshot:
        """The baseline; error logs are counted from here."""
        self.errors = []
        try:
            entries = await self.client.logs(since=0, limit=1)
            self.since = max((e.seq for e in entries), default=0)
            h = await self.client.health()
            self.since = max(self.since, h.log_seq)
        except MixerError:
            pass
        return await self.snapshot()

    async def snapshot(self) -> Snapshot:
        pid = 0
        state: MixerState | None = None
        cable_default: bool | None = None
        try:
            pid = (await self.client.health()).pid
            state = await self.client.state()
            if state.single_cable.enabled:
                cable_default = (await self.client.single_cable()).is_default
            for e in await self.client.logs(since=self.since, level="error"):
                self.errors.append(f"[{e.component}] {e.message}")
                self.since = max(self.since, e.seq)
        except MixerError:
            pass
        except Exception:  # a half-open connection while the PC sleeps
            pass
        return Snapshot(time.monotonic(), state, pid, tuple(self.errors), cable_default)


# -- the report ------------------------------------------------------------------

ICON = {PASSED: "✔", FAILED: "✘", SKIPPED: "–", WAITING: "…"}


@dataclass
class StepReport:
    step: Step
    picked: str
    results: list[Result]
    skipped: bool = False


def summary(reports: list[StepReport]) -> str:
    """One line for the report's head. A check stopped before its first step
    or in the middle of one says so (until 0.13.9 it said "all expectations
    met" with nothing judged)."""
    ran = [r for r in reports if not r.skipped]
    results = [x for r in ran for x in r.results]
    failed = sum(1 for x in results if x.status == FAILED)
    open_ = sum(1 for x in results if x.status == WAITING)
    if not ran:
        return "no step was run"
    if failed:
        return f"{failed} expectation(s) not met"
    if open_:
        return f"stopped during a step: {open_} expectation(s) not judged"
    return f"all expectations met in {len(ran)} step(s)"


def report_markdown(reports: list[StepReport], version: str, when: datetime) -> str:
    lines = [
        "# AnniAudio hardware check",
        "",
        f"{when:%Y-%m-%d %H:%M} · engine "
        + (f"v{version}" if version else "version unknown (the mixer did not answer)")
        + f" · {summary(reports)}",
        "",
    ]
    for rep in reports:
        lines.append(f"## {rep.step.title}")
        lines.append("")
        if rep.skipped:
            lines += ["Skipped.", ""]
            continue
        if rep.picked:
            lines += [f"Output: {rep.picked}", ""]
        for r in rep.results:
            text = f"- {ICON[r.status]} {r.expect.describe()}"
            lines.append(text + (f" ({r.detail})" if r.detail else ""))
        lines.append("")
    return "\n".join(lines)


def write_report(text: str, when: datetime, folder: Path | None = None) -> Path:
    folder = folder or data_dir() / "hardware-check"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"hardware-check-{when:%Y%m%d-%H%M%S}.md"
    path.write_text(text, encoding="utf-8")
    return path
