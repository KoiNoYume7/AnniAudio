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

"""The hardware check's steps, as data (config/hardware-check.json).

Situations no test can create (Bluetooth, sleep, USB, the Windows audio
service) are checked by a person doing one step at a time while a runner
watches the live mixer read-only and judges each expectation itself. This
module only defines and validates the steps; the runner is hardware_runner.py
(TUI Checks view h, or `python -m anniaudio hardware-check`). Nothing here
plays a sound or changes the mixer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .paths import repo_root

# What a step can expect, judged from the API (state, logs, health). "The
# output" is the one the person picks at the step's start (pick: "output").
CHECKS: dict[str, str] = {
    "output-lost": "the output goes offline within withinSec",
    "output-back": "the output plays again, mixing every group routed to it, within withinSec",
    "outputs-back": "every output that played before plays again within withinSec",
    "auto-output-follows": "the Automatic output plays on the newest connected headphones or "
    "speakers within withinSec",
    "inputs-back": "every input that was active before is active again within withinSec",
    "engine-answers": "the engine answers /api/health within withinSec",
    "engine-not-restarted": "the engine's pid is the same as before the step (no crash, no hang)",
    "nothing-in-error": "no input or output is left in status error",
    "no-error-logs": "the engine logged no error during the step",
    "cable-default": "in one-cable mode, the cable is the Windows default output (again) within "
    "withinSec; skipped when the mode or keeping the default is off",
}
TIMED = {
    "cable-default",
    "output-lost",
    "output-back",
    "outputs-back",
    "auto-output-follows",
    "inputs-back",
    "engine-answers",
}
NEEDS_PICKED_OUTPUT = {"output-lost", "output-back"}
PICKS = {"", "output"}


class HardwareCheckError(ValueError):
    pass


@dataclass(frozen=True)
class Expect:
    check: str
    within_sec: float | None = None  # TIMED checks only

    def describe(self) -> str:
        text = CHECKS[self.check]
        if self.within_sec is not None:
            text = text.replace("withinSec", f"{self.within_sec:g} s")
        return text


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    needs: str
    pick: str
    instructions: tuple[str, ...]
    expect: tuple[Expect, ...]


def default_path() -> Path:
    return repo_root() / "config" / "hardware-check.json"


def load_steps(path: Path | None = None) -> list[Step]:
    """The steps of the hardware check; HardwareCheckError names what is wrong."""
    path = path or default_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise HardwareCheckError(f"{path}: {e}") from e
    return parse_steps(data)


def parse_steps(data: Any) -> list[Step]:
    if not isinstance(data, dict) or data.get("version") != 1:
        raise HardwareCheckError("expected an object with version 1")
    raw = data.get("steps")
    if not isinstance(raw, list) or not raw:
        raise HardwareCheckError("'steps' must be a non-empty list")
    steps = [_step(i, s) for i, s in enumerate(raw)]
    seen: set[str] = set()
    for s in steps:
        if s.id in seen:
            raise HardwareCheckError(f"step id '{s.id}' is used twice")
        seen.add(s.id)
    return steps


def _text(where: str, d: dict[str, Any], key: str, allow_empty: bool = False) -> str:
    v = d.get(key)
    if not isinstance(v, str) or (not v.strip() and not allow_empty):
        raise HardwareCheckError(f"{where}: '{key}' must be a non-empty string")
    return v


def _step(index: int, d: Any) -> Step:
    where = f"step {index + 1}"
    if not isinstance(d, dict):
        raise HardwareCheckError(f"{where}: must be an object")
    sid = _text(where, d, "id")
    where = f"step '{sid}'"
    pick = _text(where, d, "pick", allow_empty=True)
    if pick not in PICKS:
        raise HardwareCheckError(f"{where}: 'pick' must be one of {sorted(PICKS)}")
    instructions = d.get("instructions")
    if (
        not isinstance(instructions, list)
        or not instructions
        or not all(isinstance(t, str) and t.strip() for t in instructions)
    ):
        raise HardwareCheckError(f"{where}: 'instructions' must be a list of non-empty strings")
    raw = d.get("expect")
    if not isinstance(raw, list) or not raw:
        raise HardwareCheckError(f"{where}: 'expect' must be a non-empty list")
    expect = tuple(_expect(where, e, pick) for e in raw)
    return Step(
        id=sid,
        title=_text(where, d, "title"),
        needs=_text(where, d, "needs"),
        pick=pick,
        instructions=tuple(instructions),
        expect=expect,
    )


def _expect(where: str, d: Any, pick: str) -> Expect:
    if not isinstance(d, dict) or d.get("check") not in CHECKS:
        raise HardwareCheckError(f"{where}: unknown check {d!r} (known: {', '.join(CHECKS)})")
    check = str(d["check"])
    within = d.get("withinSec")
    if check in TIMED:
        if isinstance(within, bool) or not isinstance(within, (int, float)) or within <= 0:
            raise HardwareCheckError(f"{where}: '{check}' needs withinSec, a number of seconds > 0")
    elif within is not None:
        raise HardwareCheckError(f"{where}: '{check}' takes no withinSec")
    if check in NEEDS_PICKED_OUTPUT and pick != "output":
        raise HardwareCheckError(f"{where}: '{check}' needs pick \"output\"")
    return Expect(check, float(within) if within is not None else None)
