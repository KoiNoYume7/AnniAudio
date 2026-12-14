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
    peak: float = 0.0
    rms: float = 0.0
    status: str = "idle"  # active | idle | offline | error
    error: str = ""
    pid: int = 0  # process an application input is capturing right now; 0 = none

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
            peak=float(j.get("peak", 0.0)),
            rms=float(j.get("rms", 0.0)),
            status=device_status(j),
            error=j.get("error", ""),
            pid=int(j.get("pid", 0)),
        )


@dataclass(frozen=True)
class Group:
    id: int
    name: str
    color: str = "#3b82f6"
    cable: str = ""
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
            cable=j.get("cable", ""),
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

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Output:
        return cls(
            name=j["name"],
            master=float(j.get("master", 100.0)),
            muted=bool(j.get("muted", False)),
            group_ids=tuple(int(g) for g in j.get("groupIds", [])),
            peak=float(j.get("masterPeak", 0.0)),
            rms=float(j.get("masterRms", 0.0)),
            status=device_status(j),
            error=j.get("error", ""),
        )


@dataclass(frozen=True)
class MixerState:
    running: bool = False
    control_port: int = 0
    inputs: tuple[Input, ...] = ()
    groups: tuple[Group, ...] = ()
    outputs: tuple[Output, ...] = ()

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> MixerState:
        return cls(
            running=bool(j.get("running", False)),
            control_port=int(j.get("controlPort", 0)),
            inputs=tuple(Input.from_json(x) for x in j.get("inputs", [])),
            groups=tuple(Group.from_json(x) for x in j.get("groups", [])),
            outputs=tuple(Output.from_json(x) for x in j.get("outputs", [])),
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

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Endpoint:
        return cls(
            id=j.get("id", ""),
            name=j["name"],
            is_render=bool(j.get("isRender")),
            is_default=bool(j.get("isDefault")),
            is_anniaudio=bool(j.get("isAnniAudio")),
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
class Health:
    version: str = ""
    pid: int = 0
    uptime_sec: int = 0
    autosave_path: str = ""
    log_file: str = ""
    log_seq: int = 0

    @classmethod
    def from_json(cls, j: dict[str, Any]) -> Health:
        return cls(
            version=j.get("version", ""),
            pid=int(j.get("pid", 0)),
            uptime_sec=int(j.get("uptimeSec", 0)),
            autosave_path=j.get("autosavePath", ""),
            log_file=j.get("logFile", ""),
            log_seq=int(j.get("logSeq", 0)),
        )
