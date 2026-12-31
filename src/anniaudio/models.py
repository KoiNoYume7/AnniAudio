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

"""Typed views of the mixer API's JSON.

Parsers are tolerant: missing fields fall back to defaults so the TUI still
works against an older mixer build that lacks e.g. input status.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


def device_status(j: dict[str, Any]) -> str:
    """The status of an input or output, where "offline" means "not connected".

    Engines since 0.5.1 report "offline" themselves. Older ones said "lost", or
    "error" with a "... not found" message, for a device that is simply
    unplugged; both are read as offline so the TUI works with either.
    """
    status = str(j.get("status", "idle"))
    if status == "lost" or (status == "error" and "not found" in str(j.get("error", ""))):
        return "offline"
    return status


#: The most the automatic latency (an output's latencyMs of 0) grows to after
#: glitches (OutputMixer::kAutoMaxLatencyMs). It starts at two device periods.
AUTO_MAX_LATENCY_MS = 50
# The output that follows plugging and Bluetooth (the newest connected device).
AUTO_OUTPUT = "Automatic output"


@dataclass(frozen=True)
class Input:
    id: int
    name: str
    type: str = "device"
    source: str = ""
    denoise: bool = False
    eq_preset: str = ""
    spatial: bool = False
    azimuth: float = 0.0
    elevation: float = 0.0
    hrtf_path: str = ""
    volume: float = 100.0  # its own level into every group (0-200 %)
    muted: bool = False
    peak: float = 0.0
    rms: float = 0.0
    status: str = "idle"  # active | idle | offline | error
    error: str = ""
    pid: int = 0  # process an application input is capturing right now; 0 = none
    capture_ms: float = 0.0  # measured: age of captured audio on arrival; 0 = unknown
    period_ms: float = 0.0  # how often packets arrive

    @property
    def follows_app(self) -> bool:
        """An application input that follows an exe name across restarts."""
        return self.type == "application" and not self.source.isdigit()

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Input:
        return cls(
            id=int(j["id"]),
            name=j.get("name", ""),
            type=j.get("type", "device"),
            source=j.get("source", ""),
            denoise=bool(j.get("denoise", False)),
            eq_preset=j.get("eqPreset", ""),
            spatial=bool(j.get("spatial", False)),
            azimuth=float(j.get("azimuth", 0.0)),
            elevation=float(j.get("elevation", 0.0)),
            hrtf_path=j.get("hrtfPath", ""),
            volume=float(j.get("volume", 100.0)),
            muted=bool(j.get("muted", False)),
            peak=float(j.get("peak", 0.0)),
            rms=float(j.get("rms", 0.0)),
            status=device_status(j),
            error=j.get("error", ""),
            pid=int(j.get("pid", 0)),
            capture_ms=float(j.get("captureMs", 0.0)),
            period_ms=float(j.get("periodMs", 0.0)),
        )


@dataclass(frozen=True)
class Group:
    id: int
    name: str
    color: str = "#3b82f6"
    input_ids: tuple[int, ...] = ()
    output_ids: tuple[str, ...] = ()
    output_gains: dict[str, float] = field(default_factory=dict)
    volume: float = 100.0
    muted: bool = False
    knob_index: int | None = None
    peak: float = 0.0
    rms: float = 0.0

    def send_gain(self, output: str) -> float:
        return self.output_gains.get(output, 100.0)

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Group:
        return cls(
            id=int(j["id"]),
            name=j.get("name", ""),
            color=j.get("color", "#3b82f6"),
            input_ids=tuple(int(i) for i in j.get("inputIds", [])),
            output_ids=tuple(j.get("outputIds", [])),
            output_gains={k: float(v) for k, v in (j.get("outputGains") or {}).items()},
            volume=float(j.get("volume", 100.0)),
            muted=bool(j.get("muted", False)),
            knob_index=j.get("knobIndex"),
            peak=float(j.get("peak", 0.0)),
            rms=float(j.get("rms", 0.0)),
        )


@dataclass(frozen=True)
class Output:
    name: str
    master: float = 100.0
    muted: bool = False
    group_ids: tuple[int, ...] = ()
    peak: float = 0.0
    rms: float = 0.0
    status: str = "idle"  # active | idle | offline | error
    error: str = """"""
    # Follows the device's Windows volume (the setting / in effect right now).
    windows_volume: bool = True
    windows_volume_active: bool = False
    latency_ms: int = 0  # target; 0 = automatic (two device periods, more after glitches)
    buffer_ms: float = 0.0  # measured: audio queued at the device
    source_ms: float = 0.0  # measured: audio waiting at the sources feeding it
    drift_ppm: float = 0.0  # measured: largest clock correction among them
    # measured: a source's recording to Windows' playback (slowest source); 0 = unknown
    path_ms: float = 0.0
    sound_test: SoundTest | None = None  # the last good sound test
    period_ms: float = 0.0  # the device period in use
    short_period: bool = False  # a short one (automatic latency on a device that keeps time)
    glitches: int = 0  # since it started: the device ran dry (audible gaps)
    underruns: int = 0  # since it started: sources feeding it ran dry
    device: str = ""  # the device it plays on (the automatic output's, "" = none)
    # Groups the engine really mixes into it; while it plays, equal to
    # len(group_ids). Fewer means groups routed here are not heard (-1: unknown).
    mixing_groups: int = -1

    @property
    def is_auto(self) -> bool:
        return self.name == AUTO_OUTPUT

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Output:
        return cls(
            name=j["name"],
            master=float(j.get("master", 100.0)),
            muted=bool(j.get("muted", False)),
            group_ids=tuple(int(g) for g in j.get("groupIds", [])),
            mixing_groups=int(j.get("mixingGroups", -1)),
            peak=float(j.get("masterPeak", 0.0)),
            rms=float(j.get("masterRms", 0.0)),
            status=device_status(j),
            error=j.get("error", ""),
            windows_volume=bool(j.get("windowsVolume", True)),
            windows_volume_active=bool(j.get("windowsVolumeActive", False)),
            latency_ms=int(j.get("latencyMs", 0)),
            buffer_ms=float(j.get("bufferMs", 0.0)),
            source_ms=float(j.get("sourceMs", 0.0)),
            drift_ppm=float(j.get("driftPpm", 0.0)),
            path_ms=float(j.get("pathMs", 0.0)),
            period_ms=float(j.get("periodMs", 0.0)),
            short_period=bool(j.get("shortPeriod", False)),
            glitches=int(j.get("glitches", 0)),
            underruns=int(j.get("underruns", 0)),
            device=j.get("device", j["name"]),
            sound_test=SoundTest.from_json(j["soundTest"]) if j.get("soundTest") else None,
        )


@dataclass(frozen=True)
class SoundTest:
    """A sound test: a sweep played on an output and heard by a mic."""

    ok: bool
    error: str = ""
    output: str = ""
    input: str = ""
    after_windows_ms: float = 0.0  # Windows' playback to the mic's recording
    queue_ms: float = 0.0  # the mixer's part: queued at the device
    path_ms: float = 0.0  # a source's recording to Windows' playback; 0 = none playing
    spread_ms: float = 0.0
    heard: int = 0
    repeats: int = 3
    at: int = 0  # Unix time

    @property
    def total_ms(self) -> float:
        """A source's sound to the mic (the path when something played, else the queue)."""
        return (self.path_ms or self.queue_ms) + self.after_windows_ms

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> SoundTest:
        return cls(
            ok=bool(j.get("ok")),
            error=j.get("error", ""),
            output=j.get("output", ""),
            input=j.get("input", ""),
            after_windows_ms=float(j.get("afterWindowsMs", 0.0)),
            queue_ms=float(j.get("queueMs", 0.0)),
            path_ms=float(j.get("pathMs", 0.0)),
            spread_ms=float(j.get("spreadMs", 0.0)),
            heard=int(j.get("heard", 0)),
            repeats=int(j.get("repeats", 3)),
            at=int(j.get("at", 0)),
        )


@dataclass(frozen=True)
class SingleCable:
    """Single-cable mode: every app plays into one cable; the mixer groups them."""

    device: str = ""
    default_group: str = ""
    enabled: bool = False
    keep_default: bool = True  # take the Windows default back to the cable (0.13.8)
    keeper: str = "off"  # off waiting keeping failed gave-up not-allowed
    took_back: int = 0  # how often it took the default back this run

    @classmethod
    def from_json(cls, j: dict[str, Any] | None) -> SingleCable:
        j = j or {}
        keeper = j.get("keeper", "off")
        if isinstance(keeper, dict):  # GET /api/single-cable gives the details
            took_back = int(keeper.get("tookBack", 0))
            keeper = keeper.get("state", "off")
        else:
            took_back = int(j.get("tookBack", 0))
        return cls(
            device=j.get("device", ""),
            default_group=j.get("defaultGroup", ""),
            enabled=bool(j.get("enabled", False)),
            keep_default=bool(j.get("keepDefault", True)),
            keeper=str(keeper),
            took_back=took_back,
        )


@dataclass(frozen=True)
class SingleCableStatus:
    """GET /api/single-cable: the setting plus how it is working right now."""

    cable: SingleCable = SingleCable()
    restore_default: str = ""
    present: bool = False
    is_default: bool = False
    current_default: str = ""
    problems: tuple[str, ...] = ()
    unassigned: tuple[tuple[str, str], ...] = ()  # (exe, reason)
    last_from: str = ""  # the default the keeper last replaced

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> SingleCableStatus:
        return cls(
            cable=SingleCable.from_json(j),
            restore_default=j.get("restoreDefault", ""),
            present=bool(j.get("present", False)),
            is_default=bool(j.get("isDefault", False)),
            current_default=j.get("currentDefault", ""),
            problems=tuple(j.get("problems", [])),
            unassigned=tuple(
                (u.get("exe", ""), u.get("reason", "")) for u in j.get("unassigned", [])
            ),
            last_from=(j.get("keeper") or {}).get("lastFrom", "")
            if isinstance(j.get("keeper"), dict)
            else "",
        )


@dataclass(frozen=True)
class MicPath:
    """Mic path: a group (the processed mic) sends into a cable whose recording
    side apps use as their microphone."""

    group: str = ""
    output: str = ""  # the cable's playback side (a mixer output)
    capture: str = ""  # its recording side: what apps select
    enabled: bool = False

    @classmethod
    def from_json(cls, j: dict[str, Any] | None) -> MicPath:
        j = j or {}
        return cls(
            group=j.get("group", ""),
            output=j.get("output", ""),
            capture=j.get("capture", ""),
            enabled=bool(j.get("enabled", False)),
        )


@dataclass(frozen=True)
class MicPathStatus:
    """GET /api/mic-path: the setting plus how it is working right now."""

    path: MicPath = MicPath()
    restore_default: str = ""
    capture_present: bool = False
    is_default: bool = False  # the Windows default recording device
    current_default: str = ""
    inputs: tuple[str, ...] = ()
    also_to: tuple[str, ...] = ()  # other outputs the mic group feeds
    latency_ms: int = 0
    buffer_ms: float = 0.0
    problems: tuple[str, ...] = ()
    # End to end, from the last second: "" (off), unknown, quiet, ok, missing.
    signal: str = ""
    sent_peak: float = 0.0
    received_peak: float = 0.0

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> MicPathStatus:
        return cls(
            path=MicPath.from_json(j),
            restore_default=j.get("restoreDefault", ""),
            capture_present=bool(j.get("capturePresent", False)),
            is_default=bool(j.get("isDefault", False)),
            current_default=j.get("currentDefault", ""),
            inputs=tuple(j.get("inputs", [])),
            also_to=tuple(j.get("alsoTo", [])),
            latency_ms=int(j.get("latencyMs", 0)),
            buffer_ms=float(j.get("bufferMs", 0.0)),
            problems=tuple(j.get("problems", [])),
            signal=j.get("signal", ""),
            sent_peak=float(j.get("sentPeak", 0.0)),
            received_peak=float(j.get("receivedPeak", 0.0)),
        )


@dataclass(frozen=True)
class MixerState:
    running: bool = False
    control_port: int = 0
    inputs: tuple[Input, ...] = ()
    groups: tuple[Group, ...] = ()
    outputs: tuple[Output, ...] = ()
    single_cable: SingleCable = SingleCable()
    mic_path: MicPath = MicPath()
    # The automatic output: the device it plays on now and its order (newest first).
    auto_device: str = ""
    auto_order: tuple[str, ...] = ()

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> MixerState:
        return cls(
            running=bool(j.get("running", False)),
            control_port=int(j.get("controlPort", 0)),
            inputs=tuple(Input.from_json(x) for x in j.get("inputs", [])),
            groups=tuple(Group.from_json(x) for x in j.get("groups", [])),
            outputs=tuple(Output.from_json(x) for x in j.get("outputs", [])),
            single_cable=SingleCable.from_json(j.get("singleCable")),
            mic_path=MicPath.from_json(j.get("micPath")),
            auto_device=(j.get("autoOutput") or {}).get("device", ""),
            auto_order=tuple((j.get("autoOutput") or {}).get("order", [])),
        )

    def input(self, input_id: int) -> Input | None:
        return next((i for i in self.inputs if i.id == input_id), None)

    def group(self, group_id: int) -> Group | None:
        return next((g for g in self.groups if g.id == group_id), None)

    def group_named(self, name: str) -> Group | None:
        return next((g for g in self.groups if g.name == name), None)

    def output(self, name: str) -> Output | None:
        return next((o for o in self.outputs if o.name == name), None)


@dataclass(frozen=True)
class Endpoint:
    id: str
    name: str
    is_render: bool
    is_default: bool
    is_anniaudio: bool = False
    can_follow: bool = False  # the automatic output may play on it

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Endpoint:
        return cls(
            id=j.get("id", ""),
            name=j["name"],
            is_render=bool(j.get("isRender")),
            is_default=bool(j.get("isDefault")),
            is_anniaudio=bool(j.get("isAnniAudio")),
            can_follow=bool(j.get("canFollow")),
        )


@dataclass(frozen=True)
class Application:
    pid: int
    name: str
    display_name: str = ""
    window_title: str = ""
    endpoint: str = ""
    is_input: bool = False
    is_active: bool = False
    is_muted: bool = False
    volume: float = 1.0
    is_system: bool = False

    @property
    def label(self) -> str:
        return self.window_title or self.display_name or self.name

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Application:
        return cls(
            pid=int(j.get("processId", 0)),
            name=j.get("name", ""),
            display_name=j.get("displayName", ""),
            window_title=j.get("windowTitle", ""),
            endpoint=j.get("endpoint", ""),
            is_input=bool(j.get("isInput")),
            is_active=bool(j.get("isActive")),
            is_muted=bool(j.get("isMuted")),
            volume=float(j.get("volume", 1.0)),
            is_system=bool(j.get("isSystem")),
        )


LEVELS = ("debug", "info", "warn", "error")


@dataclass(frozen=True)
class LogEntry:
    seq: int
    time_ms: int
    level: str
    component: str
    message: str

    @property
    def time(self) -> datetime:
        return datetime.fromtimestamp(self.time_ms / 1000)

    @property
    def level_no(self) -> int:
        return LEVELS.index(self.level) if self.level in LEVELS else 1

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> LogEntry:
        return cls(
            seq=int(j["seq"]),
            time_ms=int(j.get("time", 0)),
            level=j.get("level", "info"),
            component=j.get("component", ""),
            message=j.get("message", ""),
        )


@dataclass(frozen=True)
class Crash:
    """The newest crash report of an earlier run (0.13.14)."""

    at: int = 0  # Unix time
    what: str = ""
    report: str = ""  # the .txt; the .dmp for a debugger is beside it


@dataclass(frozen=True)
class Health:
    version: str = ""
    pid: int = 0
    uptime_sec: int = 0
    autosave_path: str = ""
    log_file: str = ""
    log_seq: int = 0
    # What went wrong at startup and was worked around (a config replaced).
    problems: tuple[str, ...] = ()
    last_crash: Crash | None = None

    @property
    def started_at(self) -> float:
        """Unix time of the engine's start."""
        return time.time() - self.uptime_sec

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Health:
        crash = j.get("lastCrash")
        return cls(
            version=j.get("version", ""),
            pid=int(j.get("pid", 0)),
            uptime_sec=int(j.get("uptimeSec", 0)),
            autosave_path=j.get("autosavePath", ""),
            log_file=j.get("logFile", ""),
            log_seq=int(j.get("logSeq", 0)),
            problems=tuple(str(p) for p in j.get("problems") or ()),
            last_crash=Crash(
                int(crash.get("at", 0)), str(crash.get("what", "")), str(crash.get("report", ""))
            )
            if crash
            else None,
        )
