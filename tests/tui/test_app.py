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

"""Textual app driven with Pilot against the sandbox mixer.

Outputs added here are muted at 0 % master: nothing is audible, and the live
mixer on 8850 is never contacted.
"""

import asyncio
import contextlib
import time

import pytest
from helpers import focus, until

from anniaudio import routing
from anniaudio.app import AnniAudioApp
from anniaudio.client import MixerClient
from anniaudio.models import (
    Application,
    Endpoint,
    Group,
    Input,
    MixerState,
    Output,
    SingleCableStatus,
    SoundTest,
)
from anniaudio.sandbox import free_port
from anniaudio.views.events import diff_states
from anniaudio.views.logs import LogFilter, parse_log_line
from anniaudio.views.mixer import Overlay, build_rows, level_to_pct

SIZE = (160, 45)


# -- pure helpers ----------------------------------------------------------------


def test_level_to_pct():
    assert level_to_pct(0) == 0
    assert level_to_pct(1.0) == 100
    assert level_to_pct(0.001) == pytest.approx(0)  # -60 dB
    assert 40 < level_to_pct(0.03) < 60  # about -30 dB


def test_overlay_expires():
    st = MixerState(groups=(Group(id=1, name="G", volume=50),))
    ov = Overlay(seconds=0.05)
    ov.put("group", 1, "volume", 80)
    assert ov.apply(st).group(1).volume == 80
    import time

    time.sleep(0.08)
    assert ov.apply(st).group(1).volume == 50


def test_build_rows_expanded():
    st = MixerState(
        inputs=(Input(id=5, name="Mic"),),
        groups=(Group(id=1, name="A", input_ids=(5,)), Group(id=2, name="B")),
    )
    assert [r.key for r in build_rows(st, set())] == ["g:1", "g:2"]
    assert [r.key for r in build_rows(st, {1})] == ["g:1", "i:1:5", "g:2"]


def test_log_filter_and_parse():
    e = parse_log_line("2026-12-09 10:11:12.345 warn  [input] 'Mic': device lost", 7)
    assert e and e.level == "warn" and e.component == "input" and e.seq == 7
    assert LogFilter("info").matches(e)
    assert not LogFilter("error").matches(e)
    assert LogFilter("debug", "input").matches(e)
    assert not LogFilter("debug", "-input").matches(e)
    assert LogFilter("debug", "", "LOST").matches(e)
    assert not LogFilter("debug", "", "nope").matches(e)
    assert parse_log_line("garbage", 1) is None


def test_diff_states():
    a = MixerState(groups=(Group(id=1, name="G", volume=50, peak=0.1),))
    b = MixerState(groups=(Group(id=1, name="G", volume=50, peak=0.9),))
    assert diff_states(a, b) == []  # meters only
    c = MixerState(groups=(Group(id=1, name="G", volume=70),), inputs=(Input(id=3, name="X"),))
    lines = [line for _, line in diff_states(a, c)]
    assert any("volume: 50 → 70" in line for line in lines)
    assert any(line.startswith("+ input 'X'") for line in lines)


# -- app ---------------------------------------------------------------------------


async def test_offline_target_shows_hint():
    app = AnniAudioApp(port=free_port())
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.3)
        assert not app.connected
        from anniaudio.views.mixer import MixerView

        assert app.query_one(MixerView).has_class("offline")


async def test_mixer_tab_live_state(sandbox, clean, muted_output):
    gid = (await clean.add_group("Chat", volume=40, outputIds=[muted_output]))["id"]
    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.connected and app.mixer_state and app.mixer_state.group(gid))
        from textual.widgets import DataTable

        table = app.query_one("#mx-groups", DataTable)
        await until(pilot, lambda: table.row_count == 1)
        await focus(pilot, table)
        # +5 twice, coalesced writes, server follows
        await pilot.press("plus", "plus")
        await until(pilot, lambda: app.mixer_state.group(gid).volume == pytest.approx(50), 5)
        await pilot.press("m")
        await until(pilot, lambda: app.mixer_state.group(gid).muted, 5)
        # exact volume via dialog
        await pilot.press("v")
        await pilot.pause(0.2)
        inp = app.screen.query_one("#prompt-input")
        inp.value = "123"
        await pilot.press("enter")
        await until(pilot, lambda: app.mixer_state.group(gid).volume == pytest.approx(123), 5)
        # rename
        await pilot.press("r")
        await pilot.pause(0.2)
        app.screen.query_one("#prompt-input").value = "Voice"
        await pilot.press("enter")
        await until(pilot, lambda: app.mixer_state.group(gid).name == "Voice", 5)
        # disconnect from the output: c, then pick the (connected) output
        await pilot.press("c")
        await pilot.pause(0.3)
        await pilot.press("enter")
        await until(pilot, lambda: app.mixer_state.group(gid).output_ids == (), 5)
        # create a new group through the dialog
        await pilot.press("g")
        await pilot.pause(0.2)
        app.screen.query_one("#prompt-input").value = "Music"
        await pilot.press("enter")
        await until(pilot, lambda: app.mixer_state.group_named("Music") is not None, 5)
        # delete it (confirm)
        await until(pilot, lambda: table.row_count == 2)
        table.move_cursor(row=1)
        await pilot.press("d")
        await pilot.pause(0.2)
        await pilot.press("y")
        await until(pilot, lambda: app.mixer_state.group_named("Music") is None, 5)


async def test_output_master_and_cancelled_delete(sandbox, clean, muted_output):
    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state and app.mixer_state.output(muted_output))
        from textual.widgets import DataTable

        out = app.query_one("#mx-outputs", DataTable)
        await until(pilot, lambda: out.row_count == 1)
        await focus(pilot, out)
        await pilot.press("plus")
        await until(
            pilot, lambda: app.mixer_state.output(muted_output).master == pytest.approx(5), 5
        )
        assert app.mixer_state.output(muted_output).muted  # stays muted
        await pilot.press("d")
        await pilot.pause(0.2)
        await pilot.press("escape")  # cancel
        await pilot.pause(0.5)
        assert app.mixer_state.output(muted_output) is not None


async def test_only_the_app_sets_the_first_focus(monkeypatch):
    """Until 0.13.13 Textual focused some widget first and the app moved the focus
    a moment later: a Tab pressed in between was undone."""
    before = []
    real = AnniAudioApp._focus_view

    def focus_view(self, view):
        before.append(self.focused)
        real(self, view)

    monkeypatch.setattr(AnniAudioApp, "_focus_view", focus_view)
    app = AnniAudioApp(port=1, start_view="tests")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.focused is not None)
        assert before == [None]
        assert app.focused is app.query_one("#tests-table")


async def test_sound_test_refuses_a_muted_output(sandbox, clean, muted_output, monkeypatch):

    calls: list[str] = []

    async def never(self, name, input="", level=30.0):  # the test must not play anything
        calls.append(name)
        raise AssertionError("sound_test called")

    monkeypatch.setattr(MixerClient, "sound_test", never)
    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state and app.mixer_state.output(muted_output))
        from textual.widgets import DataTable

        out = app.query_one("#mx-outputs", DataTable)
        await until(pilot, lambda: out.row_count == 1)
        await focus(pilot, out)
        await pilot.press("T")
        await until(pilot, lambda: any("muted" in n.message for n in app._notifications))
        assert not calls


async def test_input_dsp_toggles(sandbox, clean, muted_output, capture_device):
    iid = (await clean.add_input("Mic", capture_device))["id"]
    gid = (await clean.add_group("G", inputIds=[iid], outputIds=[muted_output]))["id"]
    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        from textual.widgets import DataTable

        table = app.query_one("#mx-groups", DataTable)
        await until(pilot, lambda: table.row_count == 1)
        await focus(pilot, table)
        await pilot.press("enter")  # expand
        await until(pilot, lambda: table.row_count == 2)
        await pilot.press("down")
        await pilot.press("N")
        await until(pilot, lambda: app.mixer_state.input(iid).denoise, 5)
        await pilot.press("E")
        await until(pilot, lambda: app.mixer_state.input(iid).eq_preset == "voice", 5)
        await pilot.press("N")
        await until(pilot, lambda: not app.mixer_state.input(iid).denoise, 5)
        assert app.mixer_state.group(gid) is not None


async def test_views_navigate(sandbox, clean):
    app = AnniAudioApp(port=sandbox.port, label="sandbox", start_view="logs")
    async with app.run_test(size=SIZE) as pilot:
        from anniaudio.views.logs import LogsView
        from anniaudio.widgets.nav import NavItem

        logs = app.query_one(LogsView)
        await until(pilot, lambda: len(logs.entries) > 0, 8)
        await focus(pilot, app.query_one("#mx-groups"))  # focus in a hidden view must not pin it
        await pilot.pause(0.1)
        for key, view in (
            ("2", "logs"),
            ("3", "tests"),
            ("4", "process"),
            ("5", "events"),
            ("1", "mixer"),
            ("6", "api"),
        ):
            app.set_focus(None)  # digits go to the search inputs otherwise
            await pilot.press(key)
            await pilot.pause(0.3)
            assert app.current_view == view, key
            active = [n.info.id for n in app.query(NavItem) if n.has_class("-active")]
            assert active == [view]
        await pilot.click("#nav-events")
        await pilot.pause(0.2)
        assert app.current_view == "events"


async def test_logs_tab_streams_new_entries(sandbox, clean):
    app = AnniAudioApp(port=sandbox.port, label="sandbox", start_view="logs")
    async with app.run_test(size=SIZE) as pilot:
        from anniaudio.views.logs import LogsView

        logs = app.query_one(LogsView)
        await until(pilot, lambda: len(logs.entries) > 0, 8)
        with contextlib.suppress(Exception):
            await clean.update_group(737373, volume=1)
        await until(pilot, lambda: any("737373" in e.message for e in logs.entries), 5)


async def test_api_console(sandbox, clean):
    app = AnniAudioApp(port=sandbox.port, label="sandbox", start_view="api")
    async with app.run_test(size=SIZE) as pilot:
        from textual.widgets import RichLog

        await pilot.pause(0.2)
        app.query_one("#api-path").value = "/api/health"
        await pilot.click("#api-send")
        resp = app.query_one("#api-resp", RichLog)
        await until(pilot, lambda: len(resp.lines) > 2, 5)


async def test_switch_target_to_sandbox_and_back(sandbox):
    from anniaudio.app import Target

    port = free_port()
    app = AnniAudioApp(port=port)  # nothing listens here
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.2)
        assert not app.connected
        await app.switch_target(Target("sandbox", sandbox.port))
        await until(pilot, lambda: app.connected, 5)
        await app.switch_target(Target("live", port))
        await until(pilot, lambda: not app.connected, 5)
        await asyncio.sleep(0)


async def test_sandbox_target_never_changes_the_system(sandbox, clean):
    """Only the live mixer may assign new apps or change Windows settings."""
    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        from anniaudio.views.mixer import MixerView

        await until(pilot, lambda: app.connected)
        assert not app.query_one(MixerView).system_changes_allowed


async def test_theme_cycles_and_rerenders(sandbox, clean, muted_output, tmp_path):
    """F2 switches the Anni palette; views re-render without errors. The choice is
    saved in a temporary settings folder, never the user's."""
    gid = (await clean.add_group("Music", outputIds=[muted_output]))["id"]
    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state and app.mixer_state.group(gid))
        first = app.theme
        await pilot.press("f2")
        await pilot.pause(0.3)
        assert app.theme != first
        assert app.theme in app.palettes
        assert (tmp_path / "settings.json").exists()
        from textual.widgets import DataTable

        assert app.query_one("#mx-groups", DataTable).row_count == 1


def test_engine_is_never_offered_for_routing(tmp_path):
    """The engine plays on the default device too, but must never be offered:
    routing it into a group would feed the mix back into itself. This holds even
    with an empty app-rules ignore list (0.4.0 renamed the exe and the template
    kept the old name)."""
    dflt = "Speakers"
    endpoints = [Endpoint(id="e1", name=dflt, is_render=True, is_default=True)]
    apps = [
        Application(pid=10, name="anniaudio-engine.exe", endpoint=dflt),
        Application(pid=11, name="ROUTE_CLI.EXE", endpoint=dflt),
        Application(pid=12, name="spotify.exe", endpoint=dflt),
    ]
    rules_file = tmp_path / "app-rules.json"
    rules_file.write_text('{"rules": [], "ignore": []}', encoding="utf-8")
    rules = routing.AppRules(rules_file)
    res = routing.scan_new_apps(apps, endpoints, MixerState(), rules, set())
    assert [a.name for a in res.new] == ["spotify.exe"]
    assert [a.name for a in routing.routable_apps(apps)] == ["spotify.exe"]


@pytest.mark.parametrize(
    ("status", "error", "expected"),
    [
        ("offline", "'X' is not connected", "offline"),  # engine 0.5.1+
        ("lost", "render device disappeared", "offline"),  # engine 0.4.0
        ("error", "output device 'X' not found", "offline"),  # engine 0.4.0
        ("error", "could not activate 'X' (0x88890004)", "error"),
        ("active", "", "active"),
    ],
)
def test_unplugged_devices_read_as_offline(status, error, expected):
    out = Output.from_json({"name": "X", "status": status, "error": error})
    assert out.status == expected
    from anniaudio.widgets.topbar import problems

    st = MixerState(outputs=(out,))
    assert bool(problems(st)) == (expected == "error"), "offline is not a problem"


async def test_arrow_keys_and_connect_picker(sandbox, clean, muted_output, tmp_path):
    """←/→ move the fader of the selected group; c opens a list of outputs with
    ● on the connected ones, and picking one toggles the connection."""
    gid = (await clean.add_group("Chat", volume=40, outputIds=[muted_output]))["id"]
    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state and app.mixer_state.group(gid))
        from textual.widgets import DataTable, OptionList

        from anniaudio.widgets.confirm import PickScreen

        groups = app.query_one("#mx-groups", DataTable)
        await until(pilot, lambda: groups.row_count == 1)
        await focus(pilot, groups)
        await pilot.press("right", "right", "left", "shift+right")
        await until(pilot, lambda: app.mixer_state.group(gid).volume == pytest.approx(46), 5)

        outputs = app.query_one("#mx-outputs", DataTable)
        link = outputs.get_cell_at((0, 0))
        assert str(link) == "●", "the selected group's output is marked"

        await pilot.press("c")
        await until(pilot, lambda: isinstance(app.screen, PickScreen))
        label = str(app.screen.query_one(OptionList).get_option_at_index(0).prompt)
        assert label.startswith("●") and muted_output in label
        await pilot.press("enter")
        await until(pilot, lambda: app.mixer_state.group(gid).output_ids == (), 5)
        await until(pilot, lambda: str(outputs.get_cell_at((0, 0))) == "○")

        await pilot.press("c")
        await until(pilot, lambda: isinstance(app.screen, PickScreen))
        await pilot.press("enter")
        await until(pilot, lambda: app.mixer_state.group(gid).output_ids == (muted_output,), 5)


async def test_warnings_reach_the_logs_view(sandbox, clean, tmp_path):
    """A refused action leaves a trace in the Logs view (component "tui")."""
    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.connected)
        from anniaudio.views.logs import LogsView

        app.notify("Add an output first (o).", severity="warning")
        logs = app.query_one(LogsView)
        assert any(e.component == "tui" and "output first" in e.message for e in logs.entries)


@pytest.mark.parametrize(
    ("arg", "view"), [("engine", "process"), ("Checks", "tests"), ("process", "process")]
)
def test_view_option_takes_sidebar_names(monkeypatch, arg, view):
    from anniaudio.__main__ import main

    opened: list[str] = []
    monkeypatch.setattr(AnniAudioApp, "run", lambda self: opened.append(self._start_view))
    assert main(["--view", arg]) == 0
    assert opened == [view]


def test_unknown_view_is_rejected():
    from anniaudio.__main__ import main

    with pytest.raises(SystemExit) as exc:
        main(["--view", "nonsense"])
    assert exc.value.code == 2


def test_followed_apps_are_not_offered_again(tmp_path):
    """An app an input follows by exe name gets a new pid when it restarts; it
    must not show up as a new app then."""
    dflt = "Speakers"
    endpoints = [Endpoint(id="e1", name=dflt, is_render=True, is_default=True)]
    apps = [
        Application(pid=40, name="Spotify.exe", endpoint=dflt),
        Application(pid=41, name="discord.exe", endpoint=dflt),
    ]
    state = MixerState(
        inputs=(Input(id=1, name="Spotify", type="application", source="spotify.exe"),)
    )
    rules_file = tmp_path / "app-rules.json"
    rules_file.write_text('{"rules": [], "ignore": []}', encoding="utf-8")
    res = routing.scan_new_apps(apps, endpoints, state, routing.AppRules(rules_file), set())
    assert [a.name for a in res.new] == ["discord.exe"]


@pytest.mark.parametrize(
    ("default", "expected_auto"),
    [("Line 1", ["spotify.exe"]), ("Buds", [])],
)
def test_rules_need_no_cable_when_the_default_is_one(tmp_path, default, expected_auto):
    """0.13.2: a rule's group without its own cable used to be a 'problem' and
    `n` offered no group at all. Now the app joins the group (captured by exe
    name) at once when the default device is a cable nobody hears; with a real
    default device it waits for `n`, which warns that it would be heard twice."""
    endpoints = [
        Endpoint(id="c1", name="Line 1", is_render=True, is_default=default == "Line 1"),
        Endpoint(id="c2", name="Line 1", is_render=False, is_default=False),
        Endpoint(id="b1", name="Buds", is_render=True, is_default=default == "Buds"),
    ]
    apps = [Application(pid=50, name="spotify.exe", endpoint=default)]
    state = MixerState(groups=(Group(id=7, name="Music"),))
    rules_file = tmp_path / "app-rules.json"
    rules_file.write_text(
        '{"rules": [{"match": "spotify.exe", "group": "Music"}], "ignore": []}', encoding="utf-8"
    )
    res = routing.scan_new_apps(apps, endpoints, state, routing.AppRules(rules_file), set())
    assert [a.name for a, _ in res.auto] == expected_auto
    assert [a.name for a in res.new] == ([] if expected_auto else ["spotify.exe"])
    assert res.problems == []
    assert routing.is_cable(endpoints, "Line 1") and not routing.is_cable(endpoints, "Buds")


@pytest.mark.parametrize(
    ("exe", "expected"),
    [("spotify.exe", "spotify.exe"), ("Ready Or Not.EXE", "Ready Or Not.EXE"), ("weird", "7")],
)
def test_apps_are_captured_by_exe_name(exe, expected):
    assert routing.app_source(exe, 7) == expected


def test_input_follows_app():
    assert Input(id=1, name="a", type="application", source="a.exe").follows_app
    assert not Input(id=1, name="a", type="application", source="123").follows_app
    assert not Input(id=1, name="a", type="device", source="Mic").follows_app


def test_engine_path_follows_the_build_dir(monkeypatch, tmp_path):
    """`check` builds into ANNI_BUILD_DIR; its API tests must run that engine,
    not an older one in build/."""
    from anniaudio.paths import engine_path

    monkeypatch.delenv("ANNI_ENGINE", raising=False)
    monkeypatch.setenv("ANNI_BUILD_DIR", str(tmp_path))
    exe = tmp_path / "bin" / "Release" / "anniaudio-engine.exe"
    assert engine_path() == exe
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert engine_path() == exe


def test_single_cable_parses():
    st = MixerState.from_json(
        {"singleCable": {"device": "Line 1", "defaultGroup": "System", "enabled": True}}
    )
    assert st.single_cable.enabled and st.single_cable.default_group == "System"
    assert not MixerState.from_json({}).single_cable.enabled  # engines before 0.8.0
    cs = SingleCableStatus.from_json(
        {
            "device": "Line 1",
            "defaultGroup": "System",
            "enabled": True,
            "restoreDefault": "Speakers",
            "present": True,
            "isDefault": False,
            "problems": ["'Line 1' is not the Windows default output"],
            "unassigned": [{"exe": "x.exe", "group": "", "reason": "ignored by the app rules"}],
        }
    )
    assert cs.restore_default == "Speakers" and cs.present and not cs.is_default
    assert cs.unassigned == (("x.exe", "ignored by the app rules"),)
    assert cs.cable.keep_default and cs.cable.keeper == "off"  # engines before 0.13.8
    # 0.13.8: the keeper, flat in the state, with details in /api/single-cable.
    st = MixerState.from_json(
        {"singleCable": {"enabled": True, "keepDefault": False, "keeper": "gave-up", "tookBack": 2}}
    )
    assert not st.single_cable.keep_default
    assert st.single_cable.keeper == "gave-up" and st.single_cable.took_back == 2
    cs = SingleCableStatus.from_json(
        {"keeper": {"state": "keeping", "tookBack": 1, "lastFrom": "Buds", "error": ""}}
    )
    assert cs.cable.keeper == "keeping" and cs.cable.took_back == 1 and cs.last_from == "Buds"


async def test_one_cable_mode_from_the_mixer(sandbox, clean, render_device):
    """O turns the mode on and off. A sandbox never offers to change the
    Windows default output: that is a system-wide setting."""
    from textual.widgets import DataTable

    from anniaudio.views.mixer import MixerView
    from anniaudio.widgets.confirm import ConfirmScreen, PickScreen

    await clean.add_group("System")
    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.connected and app.mixer_state and app.mixer_state.groups)
        view = app.query_one(MixerView)
        await until(pilot, lambda: any(e.is_render for e in view.endpoints))
        await focus(pilot, app.query_one("#mx-groups", DataTable))

        await pilot.press("O")
        await until(pilot, lambda: isinstance(app.screen, PickScreen))
        app.screen.dismiss(render_device)
        await until(pilot, lambda: "Group" in getattr(app.screen, "title_text", ""))
        app.screen.dismiss("System")
        await until(pilot, lambda: app.mixer_state.single_cable.enabled)
        assert app.mixer_state.single_cable.device == render_device
        await pilot.pause(0.3)
        assert not isinstance(app.screen, ConfirmScreen)
        # Kept as the default only if it already is one (no one agreed to make it one).
        cs = await app.client.single_cable()
        assert cs.cable.keep_default == cs.is_default

        await pilot.press("O")
        await until(pilot, lambda: isinstance(app.screen, PickScreen))
        app.screen.dismiss("\0off")
        await until(pilot, lambda: not app.mixer_state.single_cable.enabled)


async def test_w_toggles_the_windows_volume_link(sandbox, clean, muted_output):
    """W switches an output between its Windows volume and its own. The
    sandbox runs with --no-windows-volume, so only the setting changes."""
    from textual.widgets import DataTable, Static

    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state and app.mixer_state.output(muted_output))
        o = app.mixer_state.output(muted_output)
        assert o.windows_volume and not o.windows_volume_active
        out = app.query_one("#mx-outputs", DataTable)
        await until(pilot, lambda: out.row_count == 1)
        await focus(pilot, out)
        await pilot.press("W")
        await until(pilot, lambda: not app.mixer_state.output(muted_output).windows_volume)
        await until(
            pilot, lambda: "own volume" in str(app.query_one("#mx-detail", Static).render())
        )
        await pilot.press("W")
        await until(pilot, lambda: app.mixer_state.output(muted_output).windows_volume)


def test_output_windows_volume_parses():
    o = Output.from_json({"name": "X", "windowsVolume": False, "windowsVolumeActive": False})
    assert not o.windows_volume
    assert Output.from_json({"name": "X"}).windows_volume  # the default
    assert Output.from_json({"name": "X", "windowsVolumeActive": True}).windows_volume_active


async def test_mic_path_from_the_mixer(sandbox, clean, muted_output, capture_device):
    """P sets up the mic path: cable, its recording side, a new Mic group. A
    sandbox never offers to change the Windows default recording device."""
    from anniaudio.views.mixer import MixerView
    from anniaudio.widgets.confirm import ConfirmScreen, PickScreen

    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.connected and app.mixer_state is not None)
        view = app.query_one(MixerView)
        await until(pilot, lambda: any(not e.is_render for e in view.endpoints))

        def picking(word):
            return isinstance(app.screen, PickScreen) and word in app.screen.title_text

        await pilot.press("P")
        await until(pilot, lambda: picking("cable"))
        app.screen.dismiss(muted_output)  # the muted output stands in for a cable
        if muted_output not in {e.name for e in view.endpoints if not e.is_render}:
            await until(pilot, lambda: picking("other end"))
            app.screen.dismiss(capture_device)
        await until(pilot, lambda: picking("carries your mic"))
        app.screen.dismiss("\0new")
        await until(pilot, lambda: picking("Microphone"))
        app.screen.dismiss("\0skip")
        await until(pilot, lambda: app.mixer_state.mic_path.enabled)
        mp = app.mixer_state.mic_path
        assert mp.group == "Mic" and mp.output == muted_output
        assert app.mixer_state.output(muted_output).latency_ms == 0  # automatic
        await pilot.pause(0.3)
        assert not isinstance(app.screen, ConfirmScreen)

        await pilot.press("P")
        await until(pilot, lambda: picking("cable"))
        app.screen.dismiss("\0off")
        await until(pilot, lambda: not app.mixer_state.mic_path.enabled)


async def test_l_sets_an_output_latency(sandbox, clean, muted_output):
    from textual.widgets import DataTable

    from anniaudio.widgets.confirm import PromptScreen

    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state and app.mixer_state.output(muted_output))
        out = app.query_one("#mx-outputs", DataTable)
        await until(pilot, lambda: out.row_count == 1)
        await focus(pilot, out)
        await pilot.press("L")
        await until(pilot, lambda: isinstance(app.screen, PromptScreen))
        app.screen.dismiss("30")
        await until(pilot, lambda: app.mixer_state.output(muted_output).latency_ms == 30)
        await pilot.press("L")
        await until(pilot, lambda: isinstance(app.screen, PromptScreen))
        app.screen.dismiss("0")
        await until(pilot, lambda: app.mixer_state.output(muted_output).latency_ms == 0)


def test_cable_names():
    from anniaudio.views.mixer import cable_capture_side, looks_like_cable

    caps = ["Line 1 (Virtual Audio Cable)", "CABLE Output (VB-Audio Virtual Cable)", "Mic"]
    assert cable_capture_side("line 1 (virtual audio cable)", caps) == caps[0]
    assert cable_capture_side("CABLE Input (VB-Audio Virtual Cable)", caps) == caps[1]
    assert cable_capture_side("Speakers", caps) is None
    assert looks_like_cable("Line 2 (Virtual Audio Cable)") and not looks_like_cable("Mic")


def test_mic_caption():
    from anniaudio.models import MicPath, MicPathStatus
    from anniaudio.views.mixer import mic_caption

    line2 = "Line 2 (Virtual Audio Cable)"
    path = MicPath(group="Mic", output=line2, capture=line2, enabled=True)
    assert mic_caption(MicPathStatus(path=path, signal="ok")) == "mic → Line 2 · signal ok"
    assert mic_caption(MicPathStatus(path=path, signal="quiet")) == "mic → Line 2 · quiet"
    st = MicPathStatus.from_json({"signal": "missing", "sentPeak": 0.3, "receivedPeak": 0})
    assert st.signal == "missing" and st.sent_peak == 0.3


def test_mic_path_parses():
    st = MixerState.from_json(
        {"micPath": {"group": "Mic", "output": "L2", "capture": "L2", "enabled": True}}
    )
    assert st.mic_path.enabled and st.mic_path.capture == "L2"
    assert not MixerState.from_json({}).mic_path.enabled
    o = Output.from_json({"name": "X", "latencyMs": 30, "bufferMs": 29.5})
    assert o.latency_ms == 30 and o.buffer_ms == 29.5


async def test_adding_a_followed_app_moves_it(sandbox, clean):
    """In one-cable mode the engine puts an app in the default group; adding it
    to another group moves it there instead of capturing it twice."""
    from anniaudio.views.mixer import MixerView

    a = (await clean.add_group("System"))["id"]
    b = (await clean.add_group("Music"))["id"]
    iid = (await clean.add_input("annitest.exe", "annitest.exe", "application"))["id"]
    await clean.update_group(a, inputIds=[iid])
    app = AnniAudioApp(port=sandbox.port, label="sandbox")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.connected and app.mixer_state and app.mixer_state.group(a))
        await until(pilot, lambda: iid in app.mixer_state.group(a).input_ids)
        view = app.query_one(MixerView)
        music = app.mixer_state.group(b)
        assert await view.assign_app(music, Application(pid=0, name="AnniTest.exe"), quiet=True)
        await until(pilot, lambda: iid in app.mixer_state.group(b).input_ids)
        assert iid not in app.mixer_state.group(a).input_ids
        assert len(app.mixer_state.inputs) == 1


def test_latency_line():
    from anniaudio.views.mixer import latency_line

    assert latency_line(Output(name="A")) == "latency auto"
    assert latency_line(Output(name="A", latency_ms=200)) == "latency 200 ms"
    playing = Output(name="A", buffer_ms=31.4, source_ms=10.2, drift_ppm=-120.6, period_ms=10.0)
    assert latency_line(playing) == (
        "latency auto (10 ms periods) · 31 ms queued + 10 ms at the sources · clock -121 ppm"
    )
    measured = Output(name="A", buffer_ms=20.0, source_ms=9.6, path_ms=61.2)
    assert latency_line(measured) == (
        "latency auto · measured 61 ms source → device (20 queued, 10 at the sources)"
    )
    short = Output(
        name="A",
        buffer_ms=6.6,
        path_ms=24.0,
        period_ms=3.0,
        short_period=True,
        glitches=2,
        underruns=1,
    )
    assert latency_line(short).startswith("latency auto (3 ms periods, short)")
    assert latency_line(short).endswith("· 2 glitches, 1 source gaps")
    st = SoundTest(ok=True, after_windows_ms=212.4, queue_ms=30.0, path_ms=0.0)
    assert latency_line(Output(name="A", sound_test=st)).endswith(
        "\nsound test (T): +212 ms after Windows, ~242 ms in all"
    )
    tested = Output(name="A", buffer_ms=30.0, source_ms=9.6, path_ms=67.2, sound_test=st)
    assert latency_line(tested).endswith("+212 ms after Windows, ~280 ms in all")


def test_automatic_output_from_json():
    from anniaudio.models import AUTO_OUTPUT, MixerState

    s = MixerState.from_json(
        {
            "outputs": [
                {"name": AUTO_OUTPUT, "device": "Headphones (Crusher)"},
                {"name": "Speakers"},
            ],
            "autoOutput": {
                "device": "Headphones (Crusher)",
                "order": ["Headphones (Crusher)", "Speakers"],
            },
        }
    )
    auto, spk = s.outputs
    assert auto.is_auto and auto.device == "Headphones (Crusher)"
    assert not spk.is_auto and spk.device == "Speakers"
    assert s.auto_device == "Headphones (Crusher)" and s.auto_order[1] == "Speakers"


async def test_add_output_offers_the_automatic_output(sandbox, clean, tmp_path):
    """Offered first; not chosen here (it would open a real device)."""
    from textual.widgets import OptionList

    from anniaudio.models import AUTO_OUTPUT
    from anniaudio.widgets.confirm import PickScreen

    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state is not None)
        await pilot.press("o")
        await until(pilot, lambda: isinstance(app.screen, PickScreen))
        first = str(app.screen.query_one(OptionList).get_option_at_index(0).prompt)
        assert first.startswith(AUTO_OUTPUT)
        await pilot.press("escape")
        await pilot.press("D")  # nothing selected: only a warning
        await pilot.pause(0.2)
        assert not isinstance(app.screen, PickScreen)


async def test_source_rows_have_their_own_fader(sandbox, clean, tmp_path):
    """An expanded group's source row: ←/→ and m change that source's level."""
    iid = (await clean.add_input("Src", "no such device"))["id"]
    gid = (await clean.add_group("G", inputIds=[iid]))["id"]
    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state and app.mixer_state.group(gid))
        from textual.widgets import DataTable

        table = app.query_one("#mx-groups", DataTable)
        await until(pilot, lambda: table.row_count == 1)
        await focus(pilot, table)
        await pilot.press("enter")  # expand
        await until(pilot, lambda: table.row_count == 2)
        table.move_cursor(row=1)
        await pilot.press("left", "left")
        await until(pilot, lambda: app.mixer_state.input(iid).volume == pytest.approx(90), 5)
        assert app.mixer_state.group(gid).volume == pytest.approx(100), "the group is untouched"
        await pilot.press("m")
        await until(pilot, lambda: app.mixer_state.input(iid).muted, 5)


def test_input_level_from_json():
    i = Input.from_json({"id": 1, "volume": 35, "muted": True})
    assert i.volume == 35 and i.muted
    assert Input.from_json({"id": 2}).volume == 100


@pytest.mark.parametrize(("up", "news"), [(5, True), (100_000, False)])
async def test_a_crash_is_said_when_it_was_just_now(monkeypatch, up, news):
    """The engine is running again: only the report tells that it crashed (0.13.14)."""
    from anniaudio.models import Health

    crash = {"at": int(time.time()) - 60, "what": "access violation", "report": "C:/x/1.txt"}
    h = Health.from_json({"pid": 7, "uptimeSec": up, "lastCrash": crash})
    assert h.last_crash and h.last_crash.report == "C:/x/1.txt"
    assert Health.from_json({"pid": 7}).last_crash is None  # engines before 0.13.14
    assert Health.from_json({"pid": 7, "lastCrash": None}).last_crash is None
    if not news:  # it crashed long before this engine started
        old = {**crash, "at": int(time.time()) - up - 3600}
        h = Health.from_json({"pid": 7, "uptimeSec": up, "lastCrash": old})
    said: list[str] = []
    app = AnniAudioApp(port=1, label="nobody")
    monkeypatch.setattr(app, "notify", lambda message, **_: said.append(message))
    app.announce_problems(h)
    app.announce_problems(h)  # every poll brings it again
    assert len(said) == news
    assert all("access violation" in s for s in said)
