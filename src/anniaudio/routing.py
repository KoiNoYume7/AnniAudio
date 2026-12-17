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

"""Per-app routing and semi-automatic app assignment (no UI code).

Ported from the original curses TUI, keeping its lessons:

* A group with a `cable` (a VAC) owns apps by routing each app's Windows
  per-app output to that cable; the group captures the cable once. Without a
  cable, the app is captured by process loopback (it is then also still heard
  on its normal device).
* Per-app routing only takes effect when the app recreates its audio stream,
  so a route can be configured while audio still plays elsewhere.
* Elevated processes cannot be routed. Failures are counted per pid and the
  pid is parked after a few tries; dead pids are dropped. Never blind-retry.
* One process is tracked in one place only (forget_pid before re-routing),
  otherwise the repair loop fights itself.

All COM work (winappaudiorouter) is synchronous and meant to run in a thread
(`asyncio.to_thread`); every winappaudiorouter call initialises COM itself.
"""

from __future__ import annotations

import ctypes
import fnmatch
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import Application, Endpoint, Group, MixerState
from .paths import ENGINE_EXE, LEGACY_ENGINE_EXE, app_rules_path, app_rules_template, state_dir

try:  # optional: only needed for VAC (cable) routing
    import winappaudiorouter as _war
    from pycaw.constants import EDataFlow, ERole
    from winappaudiorouter.device_ids import unpack_device_id as _unpack_device_id
    from winappaudiorouter.policy_config import PolicyConfigFactory as _PolicyConfigFactory

    _RENDER_FLOW = EDataFlow.eRender.value
    _MULTIMEDIA_ROLE = ERole.eMultimedia.value
except Exception:  # pragma: no cover - depends on the machine
    _war = None

ROUTE_FAIL_LIMIT = 3


def router_available() -> bool:
    return _war is not None


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        k32.CloseHandle(h)
        return True
    except Exception:
        return True  # can't tell: assume alive so routes aren't dropped wrongly


# -- Windows per-app output routing ------------------------------------------


class RoutingError(Exception):
    pass


def route_app(pid: int, device: str) -> None:
    if _war is None:
        raise RoutingError("winappaudiorouter is not installed (pip install winappaudiorouter)")
    try:
        with _war.com.com_initialized():
            _war.set_app_output_device(process_id=pid, device=device)
    except Exception as e:
        raise RoutingError(str(e)) from e


def clear_app_route(pid: int) -> None:
    if _war is None:
        return
    try:
        with _war.com.com_initialized():
            _war.clear_app_output_device(process_id=pid)
    except Exception as e:
        raise RoutingError(str(e)) from e


def configured_routes(pids: list[int], device_names: dict[str, str]) -> dict[int, str]:
    """pid -> name of the output device Windows has configured for that app.

    This is the persistent per-app setting, which can differ from the endpoint
    the app's live session is on until the app restarts its stream.

    `device_names` maps endpoint ids to names (the mixer's /api/endpoints).
    The setting is read straight from Windows' policy config, about a
    millisecond per pid. winappaudiorouter's own lookup enumerates every
    session and reads every device property first, half a second or more per
    pid, and that work held up the TUI.
    """
    if _war is None or not pids or not device_names:
        return {}
    names = {k.lower(): v for k, v in device_names.items()}
    routes: dict[int, str] = {}
    try:
        with _war.com.com_initialized(), _PolicyConfigFactory() as factory:
            for pid in pids:
                try:
                    packed = factory.get_persisted_default_endpoint(
                        process_id=pid, flow=_RENDER_FLOW, role=_MULTIMEDIA_ROLE
                    )
                except Exception:
                    continue  # no setting, or a process Windows won't answer for
                name = names.get((_unpack_device_id(packed) or "").lower())
                if name:
                    routes[pid] = name
    except Exception:
        pass
    return routes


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


# -- tracked routes (which mixer input belongs to which routed pid) -------------


@dataclass(frozen=True)
class TrackedRoute:
    pid: int
    cable: str
    group_id: int


class RouteTracker:
    """input id -> TrackedRoute, persisted in ``%LOCALAPPDATA%/AnniAudio/state``.

    Thread-safe: the repair loop and the UI both use it.
    """

    def __init__(self, port: int, path: Path | None = None):
        self.path = path or state_dir() / f"routed-apps-{port}.json"
        self.port = port
        self._lock = threading.Lock()
        self.routes: dict[int, TrackedRoute] = {}
        self.fail_counts: dict[int, int] = {}
        self.unroutable: set[int] = set()

    def snapshot(self) -> dict[int, TrackedRoute]:
        with self._lock:
            return dict(self.routes)

    def set(self, input_id: int, route: TrackedRoute) -> None:
        with self._lock:
            self.routes[input_id] = route

    def drop_input(self, input_id: int) -> None:
        with self._lock:
            self.routes.pop(input_id, None)

    def forget_pid(self, pid: int) -> None:
        with self._lock:
            for iid in [i for i, r in self.routes.items() if r.pid == pid]:
                del self.routes[iid]
            self.fail_counts.pop(pid, None)
            self.unroutable.discard(pid)

    def load(self, state: MixerState) -> None:
        """Restore routes whose input still exists in the same group and whose pid is alive."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        restored: dict[int, TrackedRoute] = {}
        seen: set[int] = set()
        for e in data.get("routes", []):
            iid, gid, pid = e.get("input_id"), e.get("group_id"), e.get("pid")
            g = state.group(gid) if isinstance(gid, int) else None
            if not (isinstance(iid, int) and isinstance(pid, int) and g and iid in g.input_ids):
                continue
            if pid in seen or not pid_alive(pid):
                continue
            seen.add(pid)
            restored[iid] = TrackedRoute(pid, e.get("cable", ""), gid)
        with self._lock:
            self.routes.update(restored)

    def save(self, state: MixerState) -> None:
        with self._lock:
            routes = [
                {
                    "input_id": iid,
                    "group_id": r.group_id,
                    "pid": r.pid,
                    "cable": r.cable,
                    "name": inp.name if (inp := state.input(iid)) else "",
                }
                for iid, r in self.routes.items()
            ]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps({"port": self.port, "routes": routes}, indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def repair_once(self) -> list[str]:
        """Re-apply tracked cable routes that Windows lost. Returns messages.

        Off by default in the UI: some apps (Spotify) reassert their own
        device, and a repair loop then flaps.
        """
        msgs = []
        for iid, r in self.snapshot().items():
            if not r.cable or r.pid in self.unroutable or _war is None:
                continue
            if not pid_alive(r.pid):
                self.drop_input(iid)
                continue
            try:
                with _war.com.com_initialized():
                    current = _war.get_app_output_device(process_id=r.pid)
                    target = _war.find_output_device(r.cable)
                    if (current.get(r.pid) if current else None) != target.id:
                        _war.set_app_output_device(process_id=r.pid, device=r.cable)
                        msgs.append(f"repaired route for pid {r.pid} → {r.cable}")
                self.fail_counts.pop(r.pid, None)
            except Exception as e:
                n = self.fail_counts.get(r.pid, 0) + 1
                self.fail_counts[r.pid] = n
                if n >= ROUTE_FAIL_LIMIT:
                    self.unroutable.add(r.pid)
                    msgs.append(
                        f"giving up routing pid {r.pid} → {r.cable} (can't control this app): {e}"
                    )
        return msgs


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


def apps_by_destination(
    apps: list[Application], routes: dict[int, str]
) -> dict[str, list[Application]]:
    """Group render apps by configured route, falling back to their live endpoint."""
    out: dict[str, list[Application]] = {}
    for a in apps:
        if a.is_input or a.is_system:
            continue
        ep = routes.get(a.pid) or a.endpoint
        if ep:
            out.setdefault(ep, []).append(a)
    return out


@dataclass
class ScanResult:
    auto: list[tuple[Application, Group]]  # rule matched and it can be done now
    new: list[Application]  # no rule: ask the user
    problems: list[str]


def scan_new_apps(
    apps: list[Application],
    endpoints: list[Endpoint],
    state: MixerState,
    rules: AppRules,
    configured: dict[int, str],
    handled: set[int],
    tracked_pids: set[int],
) -> ScanResult:
    """Classify apps playing on the default device that nobody has routed yet.

    A rule's group takes the app at once when it has its own cable (per-app
    routing), or when the default device is a cable: then the app is captured
    by exe name and nobody hears it twice. With a real default device (the
    app is heard directly) it waits for `n`, which warns first.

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
        if not a.pid or a.is_system or a.is_input or a.pid in handled or a.pid in tracked_pids:
            continue
        if a.name.lower() in followed:
            continue
        if is_engine(a):
            continue
        if a.endpoint != dflt:
            continue
        handled.add(a.pid)
        if configured.get(a.pid):  # already routed elsewhere; stream just hasn't moved
            continue
        if rules.is_ignored(a.name):
            continue
        gname = rules.group_for(a.name)
        if gname is None:
            res.new.append(a)
            continue
        g = state.group_named(gname)
        if g is None:
            res.problems.append(f"app rule for {a.name}: there is no group '{gname}'")
        elif g.cable or default_is_cable:
            res.auto.append((a, g))
        else:
            res.new.append(a)
    return res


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


def short_cable(name: str) -> str:
    return (name or "").replace(" (Virtual Audio Cable)", "").strip() or name
