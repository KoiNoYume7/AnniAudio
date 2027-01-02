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

Each entry breaks the engine or the TUI (a file under src/) in one way that
has happened, or easily could:
`find` must occur exactly once in `file` and is replaced by `replace`. `tests`
are the pytest arguments to run against the broken engine ("unit" and "dsp" run
the C++ test programs); `caught_by` names the tests expected to fail.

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
        tests=("tests/api/test_everyday.py", "-k", "on_an_unplugged_output or route_a_group"),
        caught_by=("a_group_on_an_unplugged_output_gets_another[unplugged]",),
    ),
    Mutation(
        id="no-autosave",
        bug="a change is not saved: it is gone after a restart",
        file="engine/core/AudioMixerMatrix_config.cpp",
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
        file="engine/core/AudioMixerMatrix_devices.cpp",
        find="""        if (Impl::followsApp(kv.second.cfg)) followed.insert(lowerAscii(kv.second.cfg.source));""",
        replace="""        (void)kv;""",
        tests=("tests/api/test_single_cable.py", "-k", "put_in_groups"),
        caught_by=("test_apps_on_the_cable_are_put_in_groups",),
    ),
    Mutation(
        id="no-device-recovery",
        bug="an unplugged output never comes back when it is plugged in again",
        file="engine/core/AudioMixerMatrix_devices.cpp",
        find="""            if (!arrived && !Impl::retryDue(p.failedAt, p.failures)) continue;""",
        replace="""            if (arrived || !arrived) continue;""",  # never retried; keeps `arrived` used (/WX)
        tests=("tests/api/test_everyday.py", "-k", "lost_output"),
        caught_by=("a_lost_output_comes_back_with_its_groups[clean]",),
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
    Mutation(
        id="output-back-plays-silence",
        bug="0.13.4: an output whose device comes back (driver reset, sleep/resume) or the automatic output moving to another device plays silence: its groups are no longer mixed into it",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""        if (!desired.count(it->first) || !attached) {""",
        replace="""        if (!desired.count(it->first)) {""",
        tests=("tests/api/test_everyday.py", "-k", "lost_output"),
        caught_by=("a_lost_output_comes_back_with_its_groups[clean]",),
    ),
    Mutation(
        id="volume-link-resets-latency",
        bug="0.13.4: turning the Windows volume link on silently resets the output's latency to automatic",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""            m_impl->ownVolumeOutputs.erase(outputName);
        } else {""",
        replace="""            m_impl->ownVolumeOutputs.erase(outputName);
            m_impl->outputLatency.erase(outputName);
        } else {""",
        tests=("tests/api/test_everyday.py", "-k", "volume_link"),
        caught_by=("the_volume_link_leaves_the_latency_alone[clean]",),
    ),
    Mutation(
        id="output-added-twice",
        bug="0.13.4: adding an output by part of its name when it is already an output replaces it, and the groups feeding it go silent",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""        if (m_impl->outputs.count(key)) {""",
        replace="""        if (m_impl->outputs.count(key) && key.empty()) {""",
        tests=("tests/api/test_everyday.py", "-k", "twice"),
        caught_by=("adding_an_output_twice_by_part_of_its_name_is_refused[clean]",),
    ),
    Mutation(
        id="bad-config-entry-stops-engine",
        bug="0.13.4: one field of the wrong type in the config stops the engine at startup",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="""            ++skipped;""",
        replace="""            if (e.what()) throw;""",
        tests=("tests/api/test_everyday.py", "-k", "unreadable"),
        caught_by=("a_config_with_unreadable_parts_loads_the_rest",),
    ),
    Mutation(
        id="second-engine-on-the-port",
        bug="0.13.5: a second engine starts on the port of the running one (Windows shares it): two mixers play",
        file="engine/server/MixerControlServer.cpp",
        find="""    m_impl->svr.set_socket_options([](socket_t) {});""",
        replace="""""",
        tests=("tests/api/test_over_time.py", "-k", "second_engine"),
        caught_by=("a_second_engine_on_the_same_port_stops_before_opening_devices",),
    ),
    Mutation(
        id="slow-device-holds-api",
        bug="0.13.4: a device that is slow to open holds the mixer lock: the API, GUI and TUI freeze meanwhile",
        file="engine/core/AudioMixerMatrix_devices.cpp",
        find="""    // ---- 2. Without the lock: open ----""",
        replace="""    std::lock_guard<std::recursive_mutex> held(m_impl->mtx);""",
        tests=("tests/api/test_over_time.py", "-k", "slow_device"),
        caught_by=("a_slow_device_does_not_hold_up_the_api",),
    ),
    Mutation(
        id="save-not-atomic",
        bug="a crash in the middle of a save leaves a half-written config",
        file="engine/core/safe_file.cpp",
        find="""    tmp += ".tmp";""",
        replace="""    tmp += "";""",
        tests=("tests/api/test_over_time.py", "-k", "crash_in_the_middle"),
        caught_by=("a_crash_in_the_middle_of_a_save_loses_nothing_saved",),
    ),
    Mutation(
        id="broken-config-stops-engine",
        bug="0.13.5: a config that is not JSON stops the engine at every start (under the watchdog, again and again)",
        file="engine/app/MixerCommand.cpp",
        find="""            if (!recoverConfig(utf8Path(configPath), j, why, configProblem)) return 1;""",
        replace="""            if (!why.empty()) return 1;""",
        tests=("tests/api/test_over_time.py", "-k", "broken"),
        caught_by=(
            "a_config_broken_while_stopped_starts_from_the_last_good_copy",
            "a_broken_config_with_no_good_copy_starts_an_empty_mixer",
        ),
    ),
    Mutation(
        id="no-good-copy",
        bug="0.13.5: no copy of the last saved config is kept: a broken config starts an empty mixer",
        file="engine/core/safe_file.cpp",
        find="""        if (options.keepBackup) {""",
        replace="""        if (options.keepBackup && text.empty()) {""",
        tests=("tests/api/test_over_time.py", "-k", "last_good_copy"),
        caught_by=("a_config_broken_while_stopped_starts_from_the_last_good_copy",),
    ),
    Mutation(
        id="muted-meter-frozen",
        bug="0.13.5: a muted group's meter keeps showing its last level",
        file="engine/core/GroupBus.cpp",
        find="""        peak_.store(0.0f);
        rms_.store(0.0f);
        return;""",
        replace="""        return;""",
        tests=("unit",),
        caught_by=("group bus: muted is silence",),
    ),
    Mutation(
        id="idle-without-reason",
        bug="0.13.2: an idle input does not say why it is not captured (Spotify 'idle')",
        file="src/anniaudio/views/mixer_text.py",
        find="""    short, _ = idle_reason(st, i)
    if short:""",
        replace="""    short, _ = idle_reason(st, i)
    if False:""",
        tests=("tests/tui/test_mixer_view.py", "-k", "input_states"),
        caught_by=("test_input_states_in_words",),
    ),
    Mutation(
        id="plays-nowhere-hidden",
        bug="0.13.6: a group whose outputs are all offline looks routed and fine",
        file="src/anniaudio/views/mixer_text.py",
        find="""    if all(p in ("offline", "failing", "removed") for p in problems):""",
        replace="""    if False:""",
        tests=("tests/tui/test_mixer_view.py", "-k", "routing_note"),
        caught_by=("test_routing_note_says_why_a_group_is_not_heard",),
    ),
    Mutation(
        id="mixing-groups-unread",
        bug="0.13.4: an output that plays fewer groups than routed to it shows nothing wrong",
        file="src/anniaudio/models.py",
        find="""            mixing_groups=int(j.get("mixingGroups", -1)),""",
        replace="""            mixing_groups=-1,""",
        tests=("tests/tui/test_mixer_view.py", "-k", "output_note"),
        caught_by=("test_output_note_flags_missing_groups",),
    ),
    Mutation(
        id="key-missing-from-help",
        bug="0.13.2: the ? screen leaves out keys the view has",
        file="src/anniaudio/views/mixer_keys.py",
        find="""            KeyHelp("Y", "aim the 3D sound", ("aim",), "inputs"),""",
        replace="",
        tests=("tests/tui/test_mixer_view.py", "-k", "key_screen"),
        caught_by=("test_key_screen_matches_the_bindings",),
    ),
    Mutation(
        id="stale-new-apps",
        bug="0.13.6: n offers apps that have closed or were added by hand meanwhile",
        file="src/anniaudio/routing.py",
        find="""        if a.pid in running and a.name.lower() not in followed and not rules.is_ignored(a.name)""",
        replace="""        if not rules.is_ignored(a.name)""",
        tests=("tests/tui/test_mixer_view.py", "-k", "still_new"),
        caught_by=("test_still_new_drops_gone_and_followed_apps",),
    ),
    Mutation(
        id="n-forgets-the-rule",
        bug="0.13.2: n puts an app in a group but does not remember it for next time",
        file="src/anniaudio/views/mixer.py",
        find="""            self.rules.set_rule(a.name, choice.name)""",
        replace="""            pass""",
        tests=("tests/tui/test_mixer_view.py", "-k", "n_puts"),
        caught_by=("test_n_puts_a_waiting_app_in_a_group",),
    ),
    Mutation(
        id="unplug-logged-as-error",
        bug="0.13.7: every unplugged device logs an error (a normal unplug looks like a failure)",
        file="engine/core/audio_utils.hpp",
        find="""    return hr == AUDCLNT_E_DEVICE_INVALIDATED || hr == AUDCLNT_E_SERVICE_NOT_RUNNING;""",
        replace="""    (void)hr;
    return false;""",
        tests=("unit",),
        caught_by=("audio utils: an unplugged device or a restarting audio service went away",),
    ),
    Mutation(
        id="stop-kills-engine-only",
        bug="0.13.7: a forced stop kills the engine alone and the watchdog starts it again",
        file="src/anniaudio/devtools.py",
        find="""    targets = [p for p in (st.watchdog, st.pid) if p]""",
        replace="""    targets = [p for p in (st.pid,) if p]""",
        tests=("tests/tui/test_devtools.py", "-k", "forced_stop"),
        caught_by=("test_a_forced_stop_is_not_undone_by_the_watchdog",),
    ),
    Mutation(
        id="sandbox-from-live-audible",
        bug="0.13.7: a sandbox made from the live config plays on the user's devices",
        file="src/anniaudio/sandbox.py",
        find="""        o["muted"] = True""",
        replace="""        pass""",
        tests=("tests/tui/test_devtools.py", "-k", "safe_copy or starts_safe"),
        caught_by=("test_safe_copy_of_live", "test_a_sandbox_from_the_live_config_starts_safe"),
    ),
    Mutation(
        id="hw-silent-output-is-back",
        bug="0.13.7: the hardware check passes an output that came back but plays no group",
        file="src/anniaudio/hardware_runner.py",
        find="""    return o.mixing_groups < 0 or o.mixing_groups >= len(o.group_ids)""",
        replace="""    return True""",
        tests=("tests/tui/test_hardware_runner.py", "-k", "silent"),
        caught_by=("test_back_but_silent_is_not_back",),
    ),
    Mutation(
        id="hw-clock-before-done",
        bug="0.13.7: the hardware check times a step while the person is still doing it (sleep)",
        file="src/anniaudio/hardware_runner.py",
        find="""        return None if self.done_at is None else self.done_at + within""",
        replace="""        return self.started + within""",
        tests=("tests/tui/test_hardware_runner.py", "-k", "wait_for_done"),
        caught_by=("test_timed_checks_wait_for_done",),
    ),
    Mutation(
        id="build-counts-msbuild-notes",
        bug="0.13.7: build progress counts MSBuild's notes as warnings",
        file="src/anniaudio/devtools.py",
        find="""        if re.search(r": warning CS?\\d+", line) and "third_party" not in line:""",
        replace="""        if re.search(r": warning [A-Z]+\\d+", line):""",
        tests=("tests/tui/test_devtools.py", "-k", "build_progress"),
        caught_by=("test_build_progress_from_msbuild_output",),
    ),
    Mutation(
        id="keeper-fights",
        bug="0.13.8: the keeper takes the default back again and again, fighting the user",
        file="engine/core/default_keeper.cpp",
        find="""    if (tookBackOnce_ && now - lastTakeBack_ < kFightWindow) {""",
        replace="""    if (tookBackOnce_ && now - lastTakeBack_ < std::chrono::seconds(0)) {""",
        tests=("unit",),
        caught_by=("default keeper: moving away again right after a take-back stops it",),
    ),
    Mutation(
        id="keeper-forces-default",
        bug="0.13.8: turning one-cable mode on makes the cable the default without asking",
        file="engine/core/default_keeper.cpp",
        find="""    if (!armed_ || state_ == KeeperState::GaveUp) return {};""",
        replace="""    if (state_ == KeeperState::GaveUp) return {};""",
        tests=("unit",),
        caught_by=("default keeper: a cable that never was the default is left alone",),
    ),
    Mutation(
        id="sandbox-may-change-defaults",
        bug="0.13.8: a test or sandbox mixer may change the Windows default devices",
        file="engine/server/SingleCableRoutes.cpp",
        find="""        if (!matrix.defaultChangesAllowed()) {""",
        replace="""        if (false) {""",
        tests=("tests/api/test_single_cable.py", "-k", "never_changes"),
        caught_by=("test_a_sandbox_never_changes_a_windows_default",),
    ),
    Mutation(
        id="sandbox-without-guard-flag",
        bug="0.13.8: the sandbox starts without --no-default-changes",
        file="src/anniaudio/sandbox.py",
        find="""                "--no-default-changes",""",
        replace="""""",
        tests=("tests/api/test_single_cable.py", "-k", "never_changes"),
        caught_by=("test_a_sandbox_never_changes_a_windows_default",),
    ),
    Mutation(
        id="take-back-announced-every-poll",
        bug="0.13.8: the TUI announces a take-back on every state update",
        file="src/anniaudio/views/mixer_tables.py",
        find="""        if self.took_back is not None and n > self.took_back:""",
        replace="""        if self.took_back is not None and n >= self.took_back:""",
        tests=("tests/tui/test_mixer_view.py", "-k", "announced"),
        caught_by=("test_a_default_taken_back_is_announced",),
    ),
    Mutation(
        id="gone-at-start-is-an-error",
        bug="0.13.9: a device gone before its output starts logs an error on every route change",
        file="engine/core/OutputMixer.cpp",
        find="""        if (deviceWentAway(hr)) {
            // Gone before it could start""",
        replace="""        if (deviceWentAway(hr + 1)) {
            // Gone before it could start""",
        tests=("tests/api/test_over_time.py", "-k", "gone_before"),
        caught_by=("test_an_output_gone_before_it_starts_goes_offline_quietly",),
    ),
    Mutation(
        id="keeper-not-armed-at-startup",
        bug="0.13.9: after a restart one-cable mode never takes a moved default back",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="""            if (c.enabled() && c.keepDefault) m_impl->keeper.arm();""",
        replace="""            // (not armed at startup)""",
        tests=("tests/api/test_single_cable.py", "-k", "startup"),
        caught_by=("test_a_config_loaded_at_startup_keeps_the_cable_the_default",),
    ),
    Mutation(
        id="preset-in-working-folder",
        bug="0.13.9: a preset with a bare name is saved in the engine's working folder",
        file="engine/server/SceneRoutes.cpp",
        find="""        } else {
            path = presetPath(path);
        }""",
        replace="""        }""",
        tests=("tests/api/test_persistence.py", "-k", "next_to_the_live_config"),
        caught_by=("test_a_preset_name_is_saved_next_to_the_live_config",),
    ),
    Mutation(
        id="empty-hardware-check-all-met",
        bug="0.13.9: a hardware check with no step run reports all expectations met",
        file="src/anniaudio/hardware_runner.py",
        find="""    if not ran:
        return "no step was run"
""",
        replace="",
        tests=("tests/tui/test_hardware_runner.py", "-k", "nothing_or_not_everything"),
        caught_by=("test_a_report_says_when_nothing_or_not_everything_was_judged",),
    ),
    Mutation(
        id="locked-link-is-a-failure",
        bug="0.13.9: a running mixer holding the engine exe makes the build check fail",
        file="src/anniaudio/checks.py",
        find="""LNK1104|LNK1168|MSB3021""",
        replace="""LNK1104|MSB3021""",
        tests=("tests/tui/test_devtools.py", "-k", "says_blocked"),
        caught_by=("test_check_says_blocked_when_a_running_program_holds_the_build",),
    ),
    Mutation(
        id="server-pool-of-8",
        bug="0.13.10: a few open streams use up the server's threads and the watchdog restarts the engine",
        file="engine/server/MixerControlServer.cpp",
        find="httplib::ThreadPool(kServerThreads, kMaxServerThreads)",
        replace="httplib::ThreadPool(kServerThreads / 2)",
        tests=("tests/api/test_streams.py", "-k", "many_open"),
        caught_by=("test_many_open_streams_leave_the_api_answering",),
    ),
    Mutation(
        id="state-repaints-the-screen",
        bug="0.13.10: every state message repaints the whole TUI",
        file="src/anniaudio/app.py",
        find="reactive(None, repaint=False)\n    health:",
        replace="reactive(None)\n    health:",
        tests=("tests/tui/test_speed.py", "-k", "never_repaints"),
        caught_by=("test_a_state_message_never_repaints_the_whole_screen",),
    ),
    Mutation(
        id="hidden-mixer-draws",
        bug="0.13.10: the Mixer view draws its tables while another view is shown",
        file="src/anniaudio/views/mixer_tables.py",
        find="if st is None or not self.showing:",
        replace="if st is None:",
        tests=("tests/tui/test_speed.py", "-k", "hidden_views"),
        caught_by=("test_hidden_views_do_no_work_and_catch_up",),
    ),
    Mutation(
        id="measured-values-are-events",
        bug="0.13.10: measured latencies fill the Events view",
        file="src/anniaudio/views/events.py",
        find='    "path_ms",\n',
        replace="",
        tests=("tests/tui/test_speed.py", "-k", "measured_values"),
        caught_by=("test_measured_values_are_not_events",),
    ),
    Mutation(
        id="colour-is-not-a-change",
        bug="0.13.10: a device that comes back keeps its grey name",
        file="src/anniaudio/widgets/steady.py",
        find="a == b and a.style == b.style and",
        replace="a == b and",
        tests=("tests/tui/test_speed.py", "-k", "colour"),
        caught_by=("test_a_row_gets_its_colour_back_when_its_device_does",),
    ),
    Mutation(
        id="open-groups-forgotten",
        bug="0.13.10: the TUI forgets which groups were open",
        file="src/anniaudio/views/mixer_tables.py",
        find="self.expanded = self.load_expanded()",
        replace="self.expanded = set()",
        tests=("tests/tui/test_speed.py", "-k", "remembered"),
        caught_by=("test_open_groups_are_remembered",),
    ),
    Mutation(
        id="old-states-queue",
        bug="0.13.10: a slow TUI works through every old state",
        file="src/anniaudio/client.py",
        find='self._newest("/api/events")',
        replace='self._sse("/api/events")',
        tests=("tests/tui/test_speed.py", "-k", "newest_state"),
        caught_by=("test_a_slow_reader_gets_the_newest_state",),
    ),
    Mutation(
        id="websites-may-use-the-api",
        bug="0.13.11: any website open in a browser can control the mixer",
        file="engine/server/ApiAccess.cpp",
        find="        if (!v.cors)",
        replace="        if (!v.cors && from.host.empty())",
        tests=("tests/api/test_access.py",),
        caught_by=(
            "test_a_web_page_cannot_use_the_api",
            "test_a_web_page_cannot_read_the_websocket",
        ),
    ),
    Mutation(
        id="any-host-name",
        bug="0.13.11: a website whose name points at this PC can control the mixer",
        file="engine/server/ApiAccess.cpp",
        find="!isLoopbackAddress(hostName(from.host))",
        replace="hostName(from.host).empty()",
        tests=("unit",),
        caught_by=("access: a name that points here is not this PC",),
    ),
    Mutation(
        id="open-to-the-network",
        bug="0.13.11: without a key, everyone on the network can control the mixer",
        file="engine/server/ApiAccess.cpp",
        find='if (a == "localhost" || a == "::1") return true;',
        replace='if (a == "localhost" || a == "::1" || a == "0.0.0.0") return true;',
        tests=("tests/api/test_access.py", "-k", "no_network"),
        caught_by=("test_no_network_without_a_key",),
    ),
    Mutation(
        id="stuck-client-delays-others",
        bug="0.13.11: one program that stopped reading freezes the others for 5 s",
        file="engine/server/MixerControlServer.cpp",
        find="""        lk.unlock();
        const bool sent = ws.send(text);
        lk.lock();""",
        replace="""        const bool sent = ws.send(text);""",
        tests=("tests/api/test_streams.py", "-k", "stuck"),
        caught_by=("test_a_stuck_websocket_client_holds_up_nobody_else",),
    ),
    Mutation(
        id="stuck-client-dropped",
        bug="0.13.11: a program that was frozen for a while shows the past for good",
        file="engine/server/MixerControlServer.cpp",
        find="        HttpServer::cut(*client.connection); // valid: /api/ws waits for this thread\n",
        replace="",
        tests=("tests/api/test_streams.py", "-k", "stuck"),
        caught_by=("test_a_stuck_websocket_client_holds_up_nobody_else",),
    ),
    Mutation(
        id="clients-delay-the-stop",
        bug="0.13.11: with a frozen program connected the engine never stops, and gets killed",
        file="engine/server/HttpServer.hpp",
        find="        connection.cut = true;\n",
        replace="",
        tests=("tests/api/test_streams.py", "-k", "stops_quickly"),
        caught_by=("test_the_engine_stops_quickly_with_clients_connected",),
    ),
    Mutation(
        id="eq-mixes-the-sides",
        bug="the EQ lets the left channel leak into the right one",
        file="engine/dsp/eq.cpp",
        find="auto& state = states_[c];",
        replace="auto& state = states_[0];",
        tests=("dsp",),
        caught_by=("eq: left and right do not mix",),
    ),
    Mutation(
        id="denoise-mixes-the-sides",
        bug="denoise lets one channel's noise into the other",
        file="engine/dsp/noise_suppressor.cpp",
        find="DenoiseState* st = states_[c];",
        replace="DenoiseState* st = states_[0];",
        tests=("dsp",),
        caught_by=("denoise: silence stays silent",),
    ),
    Mutation(
        id="3d-mirrored",
        bug="3D audio puts a sound on the wrong side",
        file="engine/dsp/spatializer.cpp",
        find="""        stereoOut[2 * n] = I.yl[n];
        stereoOut[2 * n + 1] = I.yr[n];""",
        replace="""        stereoOut[2 * n] = I.yr[n];
        stereoOut[2 * n + 1] = I.yl[n];""",
        tests=("dsp",),
        caught_by=("3d: the near ear hears it louder and first",),
    ),
    Mutation(
        id="deep-body-ends-the-engine",
        bug="0.13.11: a deeply nested request body ends the engine",
        file="engine/server/ApiJson.cpp",
        find="if (depth > kMaxDepth) throw",
        replace="if (depth > 1000 * 1000 * kMaxDepth) throw",
        tests=("tests/api/test_robustness.py", "-k", "deeply_nested"),
        caught_by=("test_a_deeply_nested_body_is_refused",),
    ),
    Mutation(
        id="huge-angle-loses-the-input",
        bug="0.13.11: a huge angle is saved as null and the input is gone after a restart",
        file="engine/server/ApiJson.cpp",
        find="if (b[k].is_number() && std::abs(b[k].get<double>()) <= 360.0) return true;",
        replace="if (b[k].is_number()) return true;",
        tests=("tests/api/test_robustness.py", "-k", "impossible_angle"),
        caught_by=("test_an_impossible_angle_is_refused",),
    ),
    Mutation(
        id="wrong-hotkey-ends-the-engine",
        bug="0.13.11: a typo in hotkeys.json ends the engine at every start",
        file="engine/core/global_hotkeys.cpp",
        find='ANNI_LOGW("hotkeys", "entry %zu in \'%s\' skipped: %s", number, path.c_str(), e.what());',
        replace='ANNI_LOGW("hotkeys", "entry %zu in \'%s\' skipped: %s", number, path.c_str(), e.what()); if (number > 0) throw;',
        tests=("tests/api/test_robustness.py", "-k", "wrong_hotkey"),
        caught_by=("test_a_wrong_hotkey_entry_is_skipped",),
    ),
    Mutation(
        id="wrong-app-rule-ends-the-engine",
        bug="0.13.11: a typo in app-rules.json ends the engine in one-cable mode",
        file="engine/core/single_cable.cpp",
        find="return rule.contains(key) && rule[key].is_string() ?",
        replace="return rule.contains(key) ?",
        tests=("unit",),
        caught_by=("single cable: app rules parse, malformed input gives none",),
    ),
    Mutation(
        id="keeper-waits-while-off",
        bug="0.13.11: one-cable mode is off, but its keeper says 'waiting' for up to 2 s",
        file="engine/core/AudioMixerMatrix_modes.cpp",
        find="    if (!next.enabled() || !next.keepDefault) m_impl->keeper.off(); // at once, not at the next pass\n",
        replace="",
        tests=("tests/api/test_single_cable.py", "-k", "keep_default_is_saved"),
        caught_by=("test_keep_default_is_saved_and_checked",),
    ),
    Mutation(
        id="check-runs-an-old-program",
        bug="0.13.11: a check whose build failed runs the program from before, and is green",
        file="src/anniaudio/checks.py",
        find="if any(o.step.required and o.returncode != 0 for o in ran):\n            break\n    return s.evaluate",
        replace="if False:\n            break\n    return s.evaluate",
        tests=("tests/tui/test_devtools.py", "-k", "old_test_program"),
        caught_by=("test_a_check_never_passes_on_an_old_test_program",),
    ),
    Mutation(
        id="checks-view-runs-an-old-program",
        bug="0.13.11: the same in the Checks view",
        file="src/anniaudio/views/tests.py",
        find="if self.cancelled or any(o.step.required and o.returncode != 0 for o in ran):",
        replace="if self.cancelled:",
        tests=("tests/tui/test_devtools.py", "-k", "checks_view_does_not_run"),
        caught_by=("test_the_checks_view_does_not_run_an_old_test_program",),
    ),
    Mutation(
        id="odd-address-ends-the-engine",
        bug="0.13.11: a request for /%FF ends the engine while someone watches the log",
        file="engine/server/ApiJson.cpp",
        find="return j.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace);",
        replace="return j.dump();",
        tests=("tests/api/test_streams.py", "-k", "odd_address"),
        caught_by=("test_an_odd_address_does_not_end_the_engine",),
    ),
    Mutation(
        id="wrong-setting-drops-the-key",
        bug="0.13.11: one setting of the wrong type and the API is open without its key",
        file="engine/app/MixerCommand.cpp",
        find="""    read("bindAddress", bindAddress);
    read("apiKey", apiKey);
""",
        replace="""    try {
        bindAddress = j.value("bindAddress", bindAddress);
        apiKey = j.value("apiKey", apiKey);
    } catch (const std::exception&) {
    }
""",
        tests=("tests/api/test_access.py", "-k", "wrong_setting"),
        caught_by=("test_a_wrong_setting_does_not_take_the_key_along",),
    ),
    Mutation(
        id="old-gui-passes",
        bug="0.13.11: the GUI tests pass on a GUI older than the code, and nobody is told",
        file="src/anniaudio/checks.py",
        find="if result.status == PASSED and gui_is_older_than_its_code():",
        replace="if False:",
        tests=("tests/tui/test_devtools.py", "-k", "old_gui"),
        caught_by=("test_gui_tests_on_an_old_gui_are_not_a_plain_pass",),
    ),
    Mutation(
        id="old-engine-passes",
        bug="0.13.11: the API tests pass on an engine older than the code, and nobody is told",
        file="src/anniaudio/checks.py",
        find="if result.status == PASSED and engine_is_older_than_its_code():",
        replace="if False:",
        tests=("tests/tui/test_devtools.py", "-k", "old_engine"),
        caught_by=("test_api_tests_on_an_old_engine_are_not_a_plain_pass",),
    ),
    Mutation(
        id="engine-without-utf8",
        bug="0.13.13: the engine does not start for a user whose name has special letters",
        file="engine/CMakeLists.txt",
        find="""anni_utf8(anniaudio-engine)
""",
        replace="""
""",
        tests=("tests/api/test_data_dirs.py", "-k", "any_letters"),
        caught_by=("a_user_name_with_any_letters",),
    ),
    Mutation(
        id="preset-in-a-new-folder",
        bug="0.13.13: saving a preset as 'tour/friday' fails when there is no folder 'tour'",
        file="engine/server/SceneRoutes.cpp",
        find="""        std::filesystem::create_directories(utf8Path(path).parent_path(), ec);""",
        replace="""        ec.clear();""",
        tests=("tests/api/test_persistence.py", "-k", "preset"),
        caught_by=("a_preset_in_a_new_folder",),
    ),
    Mutation(
        id="preset-brings-its-key",
        bug="0.13.13: loading an old preset brings its old API key back",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="""    m_apiKey = key;""",
        replace="""    (void)key;""",
        tests=("tests/api/test_persistence.py", "-k", "preset"),
        caught_by=("a_preset_leaves_the_api_key_alone",),
    ),
    Mutation(
        id="crash-without-report",
        bug="0.13.13: a crash leaves nothing to find it by",
        file="engine/core/crash_report.cpp",
        find="""    SetUnhandledExceptionFilter(onException);""",
        replace="""    static_cast<void>(&onException);""",
        tests=("tests/api/test_crash_reports.py",),
        caught_by=("a_crash_leaves_a_report[access",),
    ),
    Mutation(
        id="abort-without-report",
        bug="0.13.13: an uncaught exception on an engine thread leaves nothing to find it by",
        file="engine/core/crash_report.cpp",
        find="""    std::signal(SIGABRT, onAbort);
    _set_abort""",
        replace="""    static_cast<void>(&onAbort);
    _set_abort""",
        tests=("tests/api/test_crash_reports.py",),
        caught_by=("a_crash_leaves_a_report[abort",),
    ),
    Mutation(
        id="watchdog-without-key",
        bug="0.13.13: with an apiKey in the config the watchdog cannot see which default to move",
        file="engine/app/WatchCommand.cpp",
        find="""return nlohmann::json::parse(f).value("apiKey", std::string{});""",
        replace="""return {};""",
        tests=("tests/api/test_watchdog.py", "-k", "api_key"),
        caught_by=("reads_the_api_key_from_the_config",),
    ),
    Mutation(
        id="taken-back-reads-as-changed",
        bug="0.13.13: the engine took the cable back first, and the log says somebody changed it",
        file="engine/app/WatchCommand.cpp",
        find="""} else if (now == s.cable.id) {""",
        replace="""} else if (now.empty()) {""",
        tests=("tests/api/test_watchdog.py", "-k", "takes_back"),
        caught_by=("takes_back_the_default_it_moved",),
    ),
    Mutation(
        id="silent-mic-is-too-quiet",
        bug="0.13.13: a muted mic fails the sound test with 'turn the volume up'",
        file="engine/core/AudioMixerMatrix_soundtest.cpp",
        find="""if (loudest < 1e-5f) {""",
        replace="""if (loudest < 0.0f) {""",
        tests=("tests/api/test_signals.py", "-k", "microphone_is_silent"),
        caught_by=("the_sound_test_says_when_the_microphone_is_silent",),
    ),
    Mutation(
        id="adding-holds-the-lock",
        bug="Adding a slow device holds up every request",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""    if (m_impl->openFaultInjected()) out->""",
        replace="""    std::lock_guard<std::recursive_mutex> held(m_impl->mtx);
    if (m_impl->openFaultInjected()) out->""",
        tests=("tests/api/test_signals.py", "-k", "slow_new_output"),
        caught_by=("a_slow_new_output_does_not_disturb_the_others",),
    ),
    Mutation(
        id="change-while-stopping-lost",
        bug="0.13.3: what the maintenance thread changes while the engine stops is not saved",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""    m_impl->maintCv.notify_all();
    if (m_impl->maintThread.joinable()) m_impl->maintThread.join();
""",
        replace="""    m_impl->maintCv.notify_all();
    if (m_impl->maintThread.joinable()) m_impl->maintThread.detach();
""",
        tests=("tests/api/test_signals.py", "-k", "stopping_while"),
        caught_by=("stopping_while_a_device_opens_keeps_every_change",),
    ),
    Mutation(
        id="3d-file-read-every-time",
        bug="0.13.13: each input reads the 3D data twice, and the mixer waits 1.5 s for it",
        file="engine/dsp/spatializer.cpp",
        find="if (!entry) {",
        replace="if (entry = nullptr; !entry) {",
        tests=("dsp",),
        caught_by=("3d: the file is read once for everyone",),
    ),
    Mutation(
        id="3d-users-share-the-result",
        bug="two inputs with 3D write their direction's response into the same place",
        file="engine/dsp/spatializer.cpp",
        find="    I.easy.fir = I.fir.data();\n",
        replace="",
        tests=("dsp",),
        caught_by=("3d: two inputs that turn at the same time do not disturb each other",),
    ),
    Mutation(
        id="microphone-waits-for-the-next-try",
        bug="0.13.13: a microphone plugged in again is ignored for up to a minute",
        file="engine/core/AudioMixerMatrix_devices.cpp",
        find="const bool arrived = listed && !e.listed;",
        replace="const bool arrived = false;",
        tests=("tests/api/test_signals.py", "-k", "plugged_in_again"),
        caught_by=("test_a_microphone_plugged_in_again_is_used_at_once",),
    ),
    Mutation(
        id="late-driver-waits-a-minute",
        bug="0.13.13: a device whose driver is not ready at once waits out the long back-off",
        file="engine/core/AudioMixerMatrix_devices.cpp",
        find="if (arrived) e.failures = 0;",
        replace="",
        tests=("tests/api/test_signals.py", "-k", "plugged_in_again"),
        caught_by=("test_a_microphone_plugged_in_again_is_used_at_once[1",),
    ),
    Mutation(
        id="second-abort-cuts-the-report",
        bug="a second thread that aborts ends the program in the middle of the crash report",
        file="engine/core/crash_report.cpp",
        find="""    std::signal(SIGABRT, onAbort);
    onStop(""",
        replace="    onStop(",
        tests=("tests/api/test_crash_reports.py", "-k", "abort"),
        caught_by=("test_a_crash_leaves_a_report[abort-twice",),
    ),
    Mutation(
        id="same-id-replaces-the-input",
        bug="0.13.13: of two inputs with the same id in the config one is deleted",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="if (iid != 0 && m_impl->inputs.count(iid) != 0) {",
        replace="if (iid == 1u << 31) {",
        tests=("tests/api/test_persistence.py", "-k", "group_forgets"),
        caught_by=("a_group_forgets_inputs_the_config_does_not_have",),
    ),
    Mutation(
        id="volume-jumps",
        bug="a volume change jumps instead of gliding: a click at every step of a fader",
        file="engine/core/InputProcessor.cpp",
        find="""frames ? (target - appliedGain_) / static_cast<float>(frames) : 0.0f;
        float g = appliedGain_;""",
        replace="""0.0f;
        float g = target;""",
        tests=("tests/api/test_signals.py", "-k", "do_not_click"),
        caught_by=("test_volume_changes_do_not_click",),
    ),
    Mutation(
        id="group-keeps-dead-inputs",
        bug="0.13.13: a group names an input that is gone, and the next new input joins it",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="return m_impl->inputs.count(id) == 0; }",
        replace="return id == 0 && m_impl->inputs.count(id) == 0; }",
        tests=("tests/api/test_persistence.py", "-k", "group_forgets"),
        caught_by=("a_group_forgets_inputs_the_config_does_not_have",),
    ),
    Mutation(
        id="click-at-every-packet",
        bug="0.13.13: a device that does not run at 48 kHz clicks at the end of every packet",
        file="engine/core/audio_utils.cpp",
        find="const float s0 = i < 0 ? state.last[c] : src",
        replace="const float s0 = i < 0 ? src[c] : src",
        tests=("unit",),
        caught_by=("a stream sounds the same however it is cut",),
    ),
    Mutation(
        id="any-buffer-size-is-believed",
        bug="0.13.13: Windows returns garbage as a buffer size and the engine asks for gigabytes",
        file="engine/core/audio_utils.cpp",
        find="frames == 0 || frames > 2 * sampleRate) return",
        replace="frames == 0) return",
        tests=("unit",),
        caught_by=("a buffer size that cannot be true",),
    ),
    Mutation(
        id="unknown-check-is-green",
        bug="0.13.13: `check` with a misspelt name runs nothing and reports success",
        file="src/anniaudio/checks.py",
        find="    if unknown:\n",
        replace="    if False:\n",
        tests=("tests/tui/test_devtools.py", "-k", "unknown_things"),
        caught_by=("test_cli_rejects_unknown_things",),
    ),
    Mutation(
        id="focus-moves-twice-at-start",
        bug="0.13.13: at the start the focus moves twice, and a Tab pressed in between is undone",
        file="src/anniaudio/app.py",
        find="""    AUTO_FOCUS = ""\n""",
        replace="""    AUTO_FOCUS = "*"\n""",
        tests=("tests/tui/test_app.py", "-k", "first_focus"),
        caught_by=("test_only_the_app_sets_the_first_focus",),
    ),
    Mutation(
        id="old-code-page-loses-the-report",
        bug="0.13.13: a character the old code page lacks ends `check` before it reports",
        file="src/anniaudio/checks.py",
        find="    ensure_utf8_output()  # a failure's text may hold any character\n",
        replace="",
        tests=("tests/tui/test_devtools.py", "-k", "any_character"),
        caught_by=("test_a_failure_with_any_character_is_printed",),
    ),
    Mutation(
        id="check-that-did-not-run-is-green",
        bug="0.13.13: `check api` without an engine runs no test and reports success",
        file="src/anniaudio/checks.py",
        find="        bad += skipped\n",
        replace="        pass\n",
        tests=("tests/tui/test_devtools.py", "-k", "could_not_run"),
        caught_by=("test_a_check_that_could_not_run_is_not_ok",),
    ),
    Mutation(
        id="two-builds-in-one-folder",
        bug="0.13.13: after a failed build, two checks build in the same folder at the same time",
        file="src/anniaudio/checks.py",
        find='    if "unit" in group and not built(done):\n',
        replace="    if False:\n",
        tests=("tests/tui/test_devtools.py", "-k", "run_together"),
        caught_by=("test_suites_that_run_together",),
    ),
    Mutation(
        id="unused-outputs-play",
        bug="0.13.12: after a start, outputs that no group uses are open and play silence",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="    m_impl->rebuildLocked(); // starts the outputs that a group uses\n",
        replace="    m_impl->rebuildLocked();\n    for (auto& kv : m_impl->outputs) kv.second->start();\n",
        tests=("tests/api/test_persistence.py", "-k", "without_a_group"),
        caught_by=("test_an_output_without_a_group_stays_closed_after_a_start",),
    ),
    Mutation(
        id="quiet-time-hides-a-change",
        bug="0.13.12: a client that connects after nobody listened misses a change",
        file="engine/server/ServerImpl.hpp",
        find="                lastBroadcastState.clear();\n",
        replace="",
        tests=("tests/api/test_streams.py", "-k", "quiet_time"),
        caught_by=("test_a_client_after_a_quiet_time_misses_no_change",),
    ),
    Mutation(
        id="device-names-as-files",
        bug="0.13.14: a preset in a folder NUL (on older Windows also one called CON) gives an internal error",
        file="engine/server/ApiJson.cpp",
        find="""    return n >= std::size(full) || std::wcsncmp(full, L"\\\\\\\\.\\\\", 4) == 0;""",
        replace="""    return n >= std::size(full);""",
        tests=("unit",),
        caught_by=("api: a scene or preset name is refused exactly when Windows cannot store it",),
    ),
    Mutation(
        id="refused-change-half-applied",
        bug="0.13.14: a group change refused for its knobIndex has already set the volume",
        file="engine/server/GroupRoutes.cpp",
        find="""        if (!checkGroupFields(body, snap0, res)) return;""",
        replace="""        auto known = body;
        known.erase("knobIndex");
        if (!checkGroupFields(known, snap0, res)) return;
        if (body.contains("volume")) matrix.setGroupVolume(id, body["volume"].get<float>());
        if (!checkGroupFields(body, snap0, res)) return;""",
        tests=("tests/api/test_everyday.py", "-k", "one_bad_field and clean"),
        caught_by=("test_one_bad_field_changes_nothing",),
    ),
    Mutation(
        id="temp-folders-stay",
        bug="0.13.14: every sandbox can leave its folder in %TEMP%",
        file="src/anniaudio/tempdirs.py",
        find="        if time.monotonic() > deadline:\n",
        replace="        if deadline:\n",
        tests=("tests/tui/test_tempdirs.py",),
        caught_by=("test_a_folder_held_for_a_moment_is_still_deleted",),
    ),
    Mutation(
        id="sweep-empties-a-running-sandbox",
        bug="0.13.15: the clean-up deletes the files of a sandbox that runs for days",
        file="src/anniaudio/tempdirs.py",
        find="""                if folder.suffix != ".old":
                    folder = folder.rename(folder.with_name(folder.name + ".old"))
                shutil.rmtree(folder)
""",
        replace="""                shutil.rmtree(folder, ignore_errors=True)
""",
        tests=("tests/tui/test_tempdirs.py",),
        caught_by=("test_sweep_leaves_a_folder_a_program_runs_in",),
    ),
    Mutation(
        id="example-config-never-saved",
        bug="up to 0.13.14: started with the example config on a new PC, no change is ever saved",
        file="engine/app/MixerCommand.cpp",
        find="""        std::filesystem::create_directories(utf8Path(autosavePath).parent_path(), ec);""",
        replace="""        (void)ec;""",
        tests=("tests/api/test_data_dirs.py", "-k", "example_config"),
        caught_by=("the_example_config_loads",),
    ),
    Mutation(
        id="reopen-failure-forgotten",
        bug="up to 0.13.15: an output that could not be opened again stays silent and looks fine",
        file="engine/core/AudioMixerMatrixImpl.hpp",
        find="            if (out.isOpen()) {\n",
        replace="            if (out.isOpen() || !out.isOpen()) {\n",
        tests=("tests/api/test_signals.py", "-k", "reopened"),
        caught_by=("cannot_be_reopened_comes_back", "unplugged_while_it_is_reopened"),
    ),
    Mutation(
        id="group-keeps-gone-outputs",
        bug="up to 0.13.15: a group that names an output that is gone cannot be routed any more",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="""            if (m_impl->outputs.count(name) || m_impl->pendingOutputs.count(name)) return false;
""",
        replace="""            if (!name.empty()) return false;
""",
        tests=("tests/api/test_persistence.py", "-k", "forgets_outputs"),
        caught_by=("test_a_group_forgets_outputs_the_config_does_not_have",),
    ),
    Mutation(
        id="short-output-name-loses-settings",
        bug="up to 0.13.15: an output saved by part of its name loses its routes and settings",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="                if (key != name) openedAs[name] = key;\n",
        replace="",
        tests=("tests/api/test_persistence.py", "-k", "part_of_its_name"),
        caught_by=("test_an_output_saved_by_part_of_its_name_keeps_its_settings",),
    ),
    Mutation(
        id="section-dropped-silently",
        bug="up to 0.13.15: a config section of the wrong type is dropped without a word",
        file="engine/core/AudioMixerMatrix_config.cpp",
        find="""        if (it->type() == type) return &*it;
        ++skipped;
""",
        replace="""        if (it->type() == type) return &*it;
""",
        tests=("tests/api/test_persistence.py", "-k", "wrong_type"),
        caught_by=("test_a_section_of_the_wrong_type_is_reported_and_kept",),
    ),
    Mutation(
        id="dropped-bus-keeps-inputs",
        bug="up to 0.13.15: the sound thread can mix an input that was just destroyed (a crash)",
        file="engine/core/AudioMixerMatrix.cpp",
        find="            it->second->removeAllInputs();\n",
        replace="",
        tests=("tests/api/test_signals.py", "-k", "lets_go"),
        caught_by=("test_a_bus_taken_off_an_output_lets_go_of_its_inputs",),
    ),
    Mutation(
        id="port-cut-to-fit",
        bug="up to 0.13.15: controlPort 65536 becomes 0, which switches the control API off",
        file="engine/core/config_port.hpp",
        find="    if (!it->is_number_integer() || negative || it->get<uint64_t>() > UINT16_MAX)\n",
        replace="    if (!it->is_number() || (negative && it->is_boolean()))\n",
        tests=("unit",),
        caught_by=("a port outside 0 to 65535",),
    ),
    Mutation(
        id="foreign-address-is-port-in-use",
        bug="up to 0.13.15: a bindAddress of another PC ends the engine with port in use",
        file="engine/app/MixerCommand.cpp",
        find="    } else if (controlPort != 0 && !api::canListenOn(bindAddress)) {\n",
        replace="    } else if (controlPort == 0 && !api::canListenOn(bindAddress)) {\n",
        tests=("tests/api/test_access.py", "-k", "this_pc_does_not_have"),
        caught_by=("test_an_address_this_pc_does_not_have",),
    ),
    Mutation(
        id="reopened-but-not-started",
        bug="up to 0.13.15: an output reopened right after its device was lost stays silent",
        file="engine/core/AudioMixerMatrix.cpp",
        find="""            m_impl->reopenLocked(outputName, *m);
            m_impl->rebuildLocked();
""",
        replace="""            if (!m_impl->reopenLocked(outputName, *m)) m_impl->rebuildLocked();
""",
        tests=("tests/api/test_signals.py", "-k", "right_after_its_device_was_lost"),
        caught_by=("test_an_output_reopened_right_after_its_device_was_lost_plays_again",),
    ),
    Mutation(
        id="part-of-a-name-wins",
        bug="up to 0.13.15: 'Speakers (X)' opens 'Back Speakers (X)' when that is listed first",
        file="engine/core/audio_utils.cpp",
        find="        if (lowerAscii(names[i]) == lowerAscii(hint)) return i;\n",
        replace="",
        tests=("unit",),
        caught_by=("whole name wins over a part",),
    ),
    Mutation(
        id="live-mic-cable-counts-as-free",
        bug="up to 0.13.15: tests use the cable a group feeds as the mic when the mic path is off",
        file="src/anniaudio/sandbox.py",
        find="        if is_test_cable(name):\n            used.add(name.lower())\n",
        replace="",
        tests=("tests/tui/test_devtools.py", "-k", "live_cables_alone"),
        caught_by=("test_tests_leave_the_live_cables_alone",),
    ),
]
