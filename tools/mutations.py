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

"""Deliberate breakages the tests must notice (run by tools/mutation_check.py).

Each entry breaks the engine in one way that has happened, or easily could:
`find` must occur exactly once in `file` and is replaced by `replace`. `tests`
are the pytest arguments to run against the broken engine ("unit" runs the
C++ unit tests); `caught_by` names the tests expected to fail.

The list grows with every fixed bug: a bug fix adds the mutation that brings
the bug back, so the test that guards it is proven to work. A breakage no test
can notice yet is marked `hole` with the reason and the patch that closes it.
"""

from __future__ import annotations

from dataclasses import dataclass

# ruff: noqa: E501  (the C++ lines to break are quoted exactly as they are)


@dataclass(frozen=True)
class Mutation:
    id: str
    bug: str  # what goes wrong for the user
    file: str  # relative to the repo root
    find: str
    replace: str
    tests: tuple[str, ...]
    caught_by: tuple[str, ...] = ()  # test name parts expected to fail
    hole: str = ""  # why no test notices it yet, and which patch closes that


MUTATIONS: list[Mutation] = [
    Mutation(
        id="offline-output-blocks-routing",
        bug="0.13.2: a group feeding an unplugged output cannot get any other output",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""        if (m_impl->outputs.find(n) == m_impl->outputs.end() &&
            m_impl->pendingOutputs.find(n) == m_impl->pendingOutputs.end())
            return false;""",
        replace="""        if (m_impl->outputs.find(n) == m_impl->outputs.end()) return false;""",
        tests=("tests/api/test_everyday.py", "-k", "route_a_group or add_and_remove_an_output"),
        caught_by=("route_a_group_to_another_output_and_back[unplugged]",),
    ),
    Mutation(
        id="no-autosave",
        bug="a change is not saved: it is gone after a restart",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""        m_impl->saveDirty = true;
    }
    m_impl->saveCv.notify_all();""",
        replace="""    }
    m_impl->saveCv.notify_all();""",
        tests=("tests/api/test_everyday.py", "-k", "group_volume_and_mute or restart"),
        caught_by=("group_volume_and_mute", "restart_keeps_everything"),
    ),
    Mutation(
        id="state-stream-stuck",
        bug="the state stream sends the first state only: clients (GUI, TUI, Loupedeck) never see changes",
        file="engine/server/ServerImpl.hpp",
        find="""            if (current != lastBroadcastState) {""",
        replace="""            if (lastBroadcastState.empty()) {""",
        tests=("tests/api/test_streams.py", "-k", "state_events"),
        caught_by=("test_state_events",),
    ),
    Mutation(
        id="app-captured-twice",
        bug="one-cable mode adds an app again on every scan: it is heard several times",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""        if (Impl::followsApp(kv.second.cfg)) followed.insert(lowerAscii(kv.second.cfg.source));""",
        replace="""        (void)kv;""",
        tests=("tests/api/test_single_cable.py", "-k", "put_in_groups"),
        caught_by=("test_apps_on_the_cable_are_put_in_groups",),
    ),
    Mutation(
        id="no-device-recovery",
        bug="an unplugged output never comes back when it is plugged in again",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""        if (!arrived && !Impl::retryDue(p.failedAt, p.failures)) {""",
        replace="""        if (arrived || !arrived) {""",  # never retried; keeps `arrived` used (/WX)
        tests=("tests/api/test_device_recovery.py",),
        hole="a test needs a device that disappears and comes back: fake devices, 0.13.5",
    ),
    Mutation(
        id="unknown-output-accepted",
        bug="a typo in an output name is accepted silently and the group plays nowhere",
        file="engine/server/ApiJson.cpp",
        find="""            if (!known) {""",
        replace="""            if (!known && name.empty()) {""",  # never true; keeps `known` used (/WX)
        tests=("tests/api/test_everyday.py", "-k", "unknown_outputs and clean"),
        caught_by=("routing_to_unknown_outputs_is_refused_and_named[clean]",),
    ),
    Mutation(
        id="refused-request-changes-state",
        bug="a request refused for one bad field still applies its other fields",
        file="engine/server/GroupRoutes.cpp",
        find="""        if (!checkGroupFields(body, snap0, res)) return;""",
        replace="""        if (body.contains("volume") && body["volume"].is_number())
            matrix.setGroupVolume(id, body["volume"].get<float>());
        if (!checkGroupFields(body, snap0, res)) return;""",
        tests=("tests/api/test_everyday.py", "-k", "one_bad_field"),
        caught_by=("one_bad_field_changes_nothing[clean]",),
    ),
    Mutation(
        id="group-cable-accepted",
        bug="0.13.3: a client can set the removed per-group cable and believes it works",
        file="engine/server/ApiJson.cpp",
        find="""    if (body.contains("cable") && !(body["cable"].is_string() && body["cable"].get<std::string>().empty())) {""",
        replace="""    if (false) {""",
        tests=("tests/api/test_everyday.py", "-k", "group_cable"),
        caught_by=("test_setting_a_group_cable_is_refused[clean]",),
    ),
]
