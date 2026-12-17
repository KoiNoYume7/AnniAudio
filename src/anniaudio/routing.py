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

"""App assignment, the normal way (no UI code).

Apps join a group as an application input captured by exe name, so the input
follows the app across restarts. In one-cable mode every app plays into one
virtual cable that nobody hears and the engine assigns them itself; without
it, the TUI's `n` and the app rules do it. An app captured this way keeps
playing on its own device too, so on a real device it is heard twice.

The older model, a cable per group with apps moved onto it by Windows'
per-app routing (winappaudiorouter), was removed in 0.13.3. A group can still
play into a cable as an output (the mic path, or OBS recording a group).
"""

from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import Application, Endpoint, Group, MixerState
from .paths import ENGINE_EXE, LEGACY_ENGINE_EXE, app_rules_path, app_rules_template

# -- app rules (%APPDATA%/AnniAudio/app-rules.json) ----------------------------


class AppRules:
    """Semi-automatic assignment rules.

    Read from the user's copy; until the first save, the tracked starter file
    in the repository (config/app-rules.json) stands in for it.
    """

    def __init__(self, path: Path | None = None, template: Path | None = None):
        self.path = path or app_rules_path()
        self.template = (
            template if template is not None else (None if path else app_rules_template())
        )
        self.rules: list[dict[str, Any]] = []
        self.ignore: list[str] = []
        self.load()

    def load(self) -> None:
        source = self.path if self.path.exists() or self.template is None else self.template
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.rules = list(data.get("rules", []))
        self.ignore = [str(x).lower() for x in data.get("ignore", [])]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"rules": self.rules, "ignore": self.ignore}, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def group_for(self, exe: str) -> str | None:
        exe = exe.lower()
        for rule in self.rules:
            pat = str(rule.get("match", "")).lower()
            if pat and (fnmatch.fnmatch(exe, pat) if any(c in pat for c in "*?[") else exe == pat):
                return rule.get("group")
        return None

    def is_ignored(self, exe: str) -> bool:
        return exe.lower() in self.ignore

    def set_rule(self, exe: str, group: str) -> None:
        exe = exe.lower()
        self.rules = [r for r in self.rules if str(r.get("match", "")).lower() != exe]
        self.rules.append({"match": exe, "group": group})
        self.save()

    def add_ignore(self, exe: str) -> None:
        if exe.lower() not in self.ignore:
            self.ignore.append(exe.lower())
            self.save()


# -- pure helpers used by the Mixer tab ---------------------------------------

#: The mixer engine itself. It renders to the output devices, so Windows lists it
#: with an audio session, but routing it into a group would feed the mix back
#: into itself. Never offered, whatever app-rules.json says.
ENGINE_NAMES = frozenset({ENGINE_EXE.lower(), LEGACY_ENGINE_EXE.lower()})


def is_engine(app: Application) -> bool:
    return app.name.lower() in ENGINE_NAMES


def routable_apps(apps: list[Application]) -> list[Application]:
    """The applications the user may see and route: everything but the engine."""
    return [a for a in apps if not is_engine(a)]


def default_render(endpoints: list[Endpoint]) -> str | None:
    return next((e.name for e in endpoints if e.is_render and e.is_default), None)


def is_cable(endpoints: list[Endpoint], name: str | None) -> bool:
    """A virtual cable: the same name is a playback and a recording device."""
    if not name:
        return False
    sides = {e.is_render for e in endpoints if e.name == name}
    return sides == {True, False}


@dataclass
class ScanResult:
    auto: list[tuple[Application, Group]]  # rule matched and it can be done now
    new: list[Application]  # no rule, or it would be heard twice: ask the user
    problems: list[str]


def scan_new_apps(
    apps: list[Application],
    endpoints: list[Endpoint],
    state: MixerState,
    rules: AppRules,
    handled: set[int],
) -> ScanResult:
    """Classify apps playing on the default device that nobody has routed yet.

    A rule's group takes the app at once when the default device is a cable:
    the app is captured by exe name and nobody hears it twice. With a real
    default device (the app is heard directly) it waits for `n`, which warns
    first. (In one-cable mode the engine assigns apps itself.)

    Mutates `handled` (pids looked at this run), so each app is considered once.
    """
    res = ScanResult([], [], [])
    dflt = default_render(endpoints)
    if not dflt:
        return res
    # Apps an input already follows by exe name (they keep it across restarts).
    followed = {i.source.lower() for i in state.inputs if i.follows_app}
    default_is_cable = is_cable(endpoints, dflt)
    for a in apps:
        if not a.pid or a.is_system or a.is_input or a.pid in handled:
            continue
        if a.name.lower() in followed:
            continue
        if is_engine(a):
            continue
        if a.endpoint != dflt:
            continue
        handled.add(a.pid)
        if rules.is_ignored(a.name):
            continue
        gname = rules.group_for(a.name)
        if gname is None:
            res.new.append(a)
            continue
        g = state.group_named(gname)
        if g is None:
            res.problems.append(f"app rule for {a.name}: there is no group '{gname}'")
        elif default_is_cable:
            res.auto.append((a, g))
        else:
            res.new.append(a)
    return res


def still_new(
    pending: list[Application], apps: list[Application], state: MixerState, rules: AppRules
) -> list[Application]:
    """The apps waiting for `n` that still wait: running, not followed by an
    input yet (added with `a` meanwhile) and not ignored. Before 0.13.6 the
    list kept closed apps, so `n` offered apps that were gone."""
    running = {a.pid for a in apps}
    followed = {i.source.lower() for i in state.inputs if i.follows_app}
    return [
        a
        for a in pending
        if a.pid in running and a.name.lower() not in followed and not rules.is_ignored(a.name)
    ]


def app_source(exe: str, pid: int) -> str:
    """An application input's source: the exe name, so the input follows the app
    across restarts; the pid only if the name is not a usable exe name."""
    name = exe.strip()
    ok = (
        name.lower().endswith(".exe") and len(name) > 4 and not any(c in name for c in '\\/:*?"<>|')
    )
    return name if ok else str(pid)


def device_sources(endpoints: list[Endpoint]) -> list[tuple[str, str]]:
    """(name, kind) for each capturable device name: cable / microphone / loopback."""
    by_name: dict[str, tuple[bool, bool]] = {}
    for e in endpoints:
        r, c = by_name.get(e.name, (False, False))
        by_name[e.name] = (r or e.is_render, c or not e.is_render)
    out = []
    for n, (r, c) in by_name.items():
        kind = "cable" if r and c else "microphone" if c else "system audio (loopback)"
        out.append((n, kind))
    return out
