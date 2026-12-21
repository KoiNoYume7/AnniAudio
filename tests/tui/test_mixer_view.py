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


"""The Mixer view's words and keys (0.13.6): what a row says about routing and
state, the key screen against the real bindings, and the n key."""

from __future__ import annotations

import json

import pytest

from anniaudio import routing
from anniaudio.app import AnniAudioApp
from anniaudio.models import Application, Group, Input, MixerState, Output
from anniaudio.views.mixer_keys import SECTIONS, actions
from anniaudio.views.mixer_text import (
    idle_reason,
    input_note,
    inputs_note,
    output_note,
    routing_note,
    short_name,
    short_names,
)

SIZE = (160, 45)


async def until(pilot, cond, timeout=5.0):
    for _ in range(int(timeout / 0.05)):
        if cond():
            return True
        await pilot.pause(0.05)
    raise AssertionError("condition not met in time")


def words(notes) -> str:
    return "".join(text for text, _ in notes)


# -- words -------------------------------------------------------------------------


def test_short_names():
    assert short_name("Headphones (Galaxy Buds3 Pro)") == "Galaxy Buds3 Pro"
    assert short_name("Line 2 (Virtual Audio Cable)") == "Line 2"
    assert short_name("SAMSUNG (2- HD Audio Driver for Display Audio)") == "SAMSUNG"
    assert short_name("Automatic output") == "Automatic output"
    # Two that would look the same keep their full names.
    names = short_names(["Speakers (Realtek(R) Audio)", "Headphones (Realtek(R) Audio)"])
    assert names["Speakers (Realtek(R) Audio)"] == "Speakers (Realtek(R) Audio)"


def state_with(*outputs: Output, inputs=()) -> MixerState:
    g = Group(
        id=1,
        name="Music",
        input_ids=tuple(i.id for i in inputs),
        output_ids=tuple(o.name for o in outputs),
    )
    return MixerState(groups=(g,), outputs=outputs, inputs=tuple(inputs))


def test_routing_note_says_why_a_group_is_not_heard():
    buds = Output(name="Headphones (Buds)", status="offline")
    jbl = Output(name="Speakers (JBL)", status="error")
    st = state_with(buds, jbl)
    text = words(routing_note(st, st.groups[0]))
    assert text.startswith("plays nowhere")
    assert "Buds (offline)" in text and "JBL (failing)" in text

    muted = Output(name="Speakers (Realtek)", status="active", muted=True)
    st = state_with(muted)
    assert words(routing_note(st, st.groups[0])).startswith("silent")

    playing = Output(name="Speakers (Realtek)", status="active")
    st = state_with(playing, buds)
    text = words(routing_note(st, st.groups[0]))
    assert text.startswith("→ ") and "Realtek" in text and "Buds (offline)" in text

    st = state_with()
    assert "not connected" in words(routing_note(st, st.groups[0]))


def test_input_states_in_words():
    out = Output(name="Speakers (JBL)", status="offline")
    spotify = Input(id=5, name="Spotify.exe", type="application", source="Spotify.exe")
    st = state_with(out, inputs=[spotify])
    # The 0.13.2 report: Spotify showed "idle" without saying why.
    assert idle_reason(st, spotify)[0] == "outputs offline"
    assert input_note(st, spotify)[0] == "not captured: outputs offline"

    closed = Input(id=6, name="Game.exe", type="application", source="Game.exe", status="offline")
    mic = Input(id=7, name="Mic", type="device", source="Mic", status="offline")
    bad = Input(id=8, name="Cam", type="device", source="Cam", status="error", error="busy")
    st = state_with(Output(name="X", status="active"), inputs=[closed, mic, bad])
    assert input_note(st, closed)[0] == "not running"
    assert input_note(st, mic)[0] == "unplugged"
    assert input_note(st, bad) == ("failing: busy", "error")
    text = words(inputs_note(st, st.groups[0]))
    assert "3 in" in text and "1 failing" in text and "1 not running" in text
    assert "1 unplugged" in text


def test_output_note_flags_missing_groups():
    # Read from the state the engine sends (0.13.4: a device that came back
    # played silence; mixingGroups is how a repeat would show).
    o = Output.from_json({"name": "X", "status": "active", "groupIds": [1, 2], "mixingGroups": 1})
    assert o.mixing_groups == 1
    o = Output(name="X", status="active", group_ids=(1, 2), mixing_groups=1)
    assert "mixes 1 of 2 groups" in words(output_note(o))
    o = Output(name="X", status="active", group_ids=(1, 2), mixing_groups=2)
    assert words(output_note(o)) == "playing"
    assert "no group" in words(output_note(Output(name="X", status="idle")))
    assert "MUTED" in words(
        output_note(Output(name="X", status="active", muted=True, group_ids=(1,), mixing_groups=1))
    )


def test_still_new_drops_gone_and_followed_apps(tmp_path):
    rules = routing.AppRules(tmp_path / "rules.json")
    rules.add_ignore("ignored.exe")
    a = Application(pid=1, name="a.exe")
    gone = Application(pid=2, name="gone.exe")
    followed = Application(pid=3, name="Spotify.exe")
    ignored = Application(pid=4, name="ignored.exe")
    st = MixerState(inputs=(Input(id=1, name="S", type="application", source="spotify.exe"),))
    running = [a, followed, ignored]
    assert routing.still_new([a, gone, followed, ignored], running, st, rules) == [a]


# -- keys --------------------------------------------------------------------------


def test_key_screen_matches_the_bindings():
    """Every key of the Mixer view is on the ? screen and every key there exists."""
    from anniaudio.views.mixer import MixerView

    bound = {b.action for b in MixerView.BINDINGS}
    assert bound - actions() == set(), "keys missing from the ? screen"
    assert actions() - bound == set(), "the ? screen lists keys that do not exist"
    # Each bound key appears, as it is written on the screen, in the line
    # for its action (case matters: r renames, R refreshes).
    shown_as = {
        "right": "→",
        "left": "←",
        "plus": "+",
        "minus": "−",
        "delete": "Del",
        "question_mark": "?",
        "shift+right": "shift",
        "shift+left": "shift",
    }
    line = {a: k.keys.split() for _, keys in SECTIONS for k in keys for a in k.actions}
    for b in MixerView.BINDINGS:
        for key in b.key.split(","):
            if key == "equals_sign":  # + without shift, not worth a mention
                continue
            token = shown_as.get(key, key)
            assert token in line[b.action], f"{b.action}: {key!r} not in {line[b.action]}"


async def test_help_screen_opens_and_closes(sandbox, clean, tmp_path):
    from anniaudio.views.mixer_keys import MixerHelp

    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state is not None)
        await pilot.press("question_mark")
        await until(pilot, lambda: isinstance(app.screen, MixerHelp))
        text = " ".join(str(s.render()) for s in app.screen.query("Static"))
        assert "ROUTING" in text and "plays nowhere" in text
        await pilot.press("escape")
        await until(pilot, lambda: not isinstance(app.screen, MixerHelp))


# -- the n key ---------------------------------------------------------------------


@pytest.fixture
def no_app_scan(monkeypatch):
    """The view's own scan looks at the apps really playing on this PC: off, so
    the test alone decides which apps wait for n."""
    from anniaudio.views.mixer_tables import MixerTables

    async def nothing(self) -> None:
        return None

    monkeypatch.setattr(MixerTables, "refresh_apps", nothing)


async def test_a_default_taken_back_is_announced(sandbox, clean, tmp_path):
    """When the engine took the Windows default back to the cable (its count
    grows), the Mixer view says so once; the first state seen only sets the count."""
    from anniaudio.views.mixer import MixerView

    def with_count(n: int) -> MixerState:
        return MixerState.from_json(
            {
                "singleCable": {
                    "device": "Line 1",
                    "enabled": True,
                    "keeper": "keeping",
                    "tookBack": n,
                }
            }
        )

    app = AnniAudioApp(port=sandbox.port, label="sandbox", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.connected and app.mixer_state is not None)
        view = app.query_one(MixerView)
        view.took_back = None

        def said() -> list[str]:
            return [n.message for n in app._notifications if "default again" in n.message]

        view.announce_take_back(with_count(3))
        view.announce_take_back(with_count(3))
        await pilot.pause()  # notices arrive as messages: let them through
        assert said() == []
        view.announce_take_back(with_count(4))
        await until(pilot, lambda: len(said()) == 1)
        assert "Line 1" in said()[0]


async def test_n_puts_a_waiting_app_in_a_group(sandbox, clean, tmp_path, no_app_scan):
    """The 0.13.2 report said n did nothing. n lists the waiting apps; picking
    one and a group adds an application input there and saves the app rule
    (in a temporary rules file); "ignore" saves an ignore entry."""
    from textual.widgets import OptionList

    from anniaudio.views.mixer import MixerView
    from anniaudio.widgets.confirm import PickScreen

    gid = (await clean.add_group("Chat"))["id"]
    rules_file = tmp_path / "app-rules.json"
    # "live" lets the view assign apps; the port is the sandbox's.
    app = AnniAudioApp(port=sandbox.port, label="live", settings_dir=tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: app.mixer_state and app.mixer_state.group(gid))
        view = app.query_one(MixerView)
        view.rules = routing.AppRules(rules_file)
        player = Application(pid=4242, name="anni-test-player.exe")
        other = Application(pid=4243, name="anni-other.exe")
        view.pending_new = [player, other]
        view.render_tables()
        assert "2 new app(s)" in str(app.query_one("#mx-groups-panel").border_subtitle)

        await pilot.press("n")
        await until(pilot, lambda: isinstance(app.screen, PickScreen))
        await pilot.press("enter")  # the first app
        await until(
            pilot,
            lambda: (
                isinstance(app.screen, PickScreen)
                and "Assign anni-test-player.exe" in str(getattr(app.screen, "title_text", ""))
            ),
        )
        await pilot.press("enter")  # the first group: Chat

        def joined() -> bool:
            st = app.mixer_state
            g = st.group(gid) if st else None
            return bool(g) and any(
                (i := st.input(iid)) and i.source == "anni-test-player.exe" for iid in g.input_ids
            )

        await until(pilot, joined, 5)
        saved = json.loads(rules_file.read_text(encoding="utf-8"))
        assert {"match": "anni-test-player.exe", "group": "Chat"} in saved["rules"]
        assert [a.name for a in view.pending_new] == ["anni-other.exe"]

        await pilot.press("n")
        await until(pilot, lambda: isinstance(app.screen, PickScreen))
        await pilot.press("enter")
        await until(
            pilot, lambda: "Assign anni-other.exe" in str(getattr(app.screen, "title_text", ""))
        )
        options = app.screen.query_one(OptionList)
        ignore = next(
            n
            for n in range(options.option_count)
            if "ignore" in str(options.get_option_at_index(n).prompt)
        )
        options.highlighted = ignore
        await pilot.press("enter")
        await until(pilot, lambda: not view.pending_new)
        saved = json.loads(rules_file.read_text(encoding="utf-8"))
        assert "anni-other.exe" in saved["ignore"]
