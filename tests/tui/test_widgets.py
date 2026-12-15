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

"""Widgets and helpers that keep the TUI responsive (0.10.0). No mixer needed."""

import sys
from typing import ClassVar

import pytest
from rich.console import Console
from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Vertical

from anniaudio import routing
from anniaudio.widgets.steady import SteadyStatic
from anniaudio.widgets.style import Tones, fader, meter
from anniaudio.widgets.table import RowCachedTable


class TableApp(App[None]):
    def compose(self) -> ComposeResult:
        yield RowCachedTable(id="t")

    def on_mount(self) -> None:
        t = self.query_one(RowCachedTable)
        t.add_column("name", key="name")
        t.add_column("level", key="level")
        for n in range(4):
            t.add_row(f"row{n}", "0", key=f"r{n}")


def line(table: RowCachedTable, row: int) -> str:
    return table.render_line(row + 1).text  # line 0 is the header


async def test_row_cached_table_shows_changes_and_keeps_other_rows():
    app = TableApp()
    async with app.run_test(size=(40, 10)) as pilot:
        t = app.query_one(RowCachedTable)
        await pilot.pause()
        for n in range(4):
            line(t, n)  # fill the caches
        before = t._update_count
        cached_other_rows = [k for k in list(t._row_render_cache.keys()) if k[0].value != "r1"]
        assert cached_other_rows

        t.set_cells([("r1", "level", "42"), ("r1", "name", "rowX")])
        await pilot.pause()

        assert RowCachedTable._fast, "Textual internals changed: set_cells fell back"
        assert t._update_count == before, "the whole table was invalidated"
        assert "rowX" in line(t, 1) and "42" in line(t, 1)
        assert "row2" in line(t, 2)
        assert all(k in t._row_render_cache for k in cached_other_rows)
        assert t.get_cell("r1", "level") == "42"


async def test_row_cached_table_rejects_unknown_cells():
    from textual.widgets.data_table import CellDoesNotExist

    app = TableApp()
    async with app.run_test(size=(40, 10)) as pilot:
        await pilot.pause()
        with pytest.raises(CellDoesNotExist):
            app.query_one(RowCachedTable).set_cells([("nope", "level", "1")])


class SpyStatic(SteadyStatic):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.layouts: list[bool] = []

    def refresh(self, *regions, repaint=True, layout=False, recompose=False):
        self.layouts.append(layout)
        return super().refresh(*regions, repaint=repaint, layout=layout, recompose=recompose)


class StaticApp(App[None]):
    CSS = "#hidden { display: none; } #pill { width: auto; }"

    def compose(self) -> ComposeResult:
        yield SpyStatic(id="s")
        yield SpyStatic(id="pill")
        with Vertical(id="hidden"):
            yield SpyStatic(id="h")


async def test_steady_static_repaints_only_what_it_has_to():
    app = StaticApp()
    async with app.run_test(size=(40, 10)) as pilot:
        s = app.query_one("#s", SpyStatic)
        s.update("one line")
        await pilot.pause()
        s.layouts.clear()

        s.update("one line")
        assert s.layouts == []  # unchanged: nothing at all
        s.update("another line")
        assert s.layouts == [False]  # same height: repaint itself only
        s.update("two\nlines")
        assert s.layouts[-1] is True  # taller: layout
        s.update(Text("x" * 100))
        assert s.layouts[-1] is True  # wraps to more lines: layout
        await pilot.pause()
        assert "xxx" in s.render_line(0).text

        pill = app.query_one("#pill", SpyStatic)
        pill.layouts.clear()
        pill.update("short")
        pill.update("a")
        assert pill.layouts == [True, True]  # auto width follows the content

        hidden = app.query_one("#h", SpyStatic)
        hidden.layouts.clear()
        hidden.update("not shown")
        assert hidden.layouts == [False]  # not laid out; showing it lays it out


TONES = Tones(*[f"#{i:02x}{i:02x}{i:02x}" for i in range(1, 15)])


def char_styles(text: Text) -> list[tuple[str, str]]:
    c = Console(color_system="truecolor", force_terminal=True, width=40)
    return [(ch, str(seg.style)) for seg in c.render(text) for ch in seg.text if ch != "\n"]


def reference_meter(t: Tones, level: float, width: int = 12) -> Text:
    from anniaudio.widgets.style import level_to_pct

    filled = round(level_to_pct(level) / 100 * width)
    out = Text()
    for i in range(width):
        pos = (i + 1) / width
        if i < filled:
            out.append("▮", style=t.error if pos > 0.95 else t.warning if pos > 0.8 else t.success)
        else:
            out.append("▮", style=t.border)
    return out


@pytest.mark.parametrize("level", [0, 0.001, 0.05, 0.3, 0.7, 0.9, 1.0, 1.5])
def test_meter_has_one_span_per_colour_and_looks_the_same(level):
    m = meter(TONES, level)
    assert char_styles(m) == char_styles(reference_meter(TONES, level))
    assert len(m.spans) <= 4


@pytest.mark.parametrize("top", [100.0, 200.0])
@pytest.mark.parametrize("volume", [0, 50, 100, 150, 200])
@pytest.mark.parametrize("muted", [False, True])
def test_fader_spans_are_merged(volume, top, muted):
    f = fader(TONES, volume, 16, muted, top)
    assert len(f.plain) == 16
    assert len(f.spans) <= 6
    styles = [s for _, s in char_styles(f)]
    assert len(styles) == 16


class FakeFactory:
    routes: ClassVar[dict[int, str]] = {
        11: "packed:{0.0.0.00000000}.{AAAA}",
        12: "packed:{0.0.0.00000000}.{bbbb}",
    }

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_persisted_default_endpoint(self, *, process_id, flow, role):
        if process_id == 13:
            raise OSError("E_INVALIDARG")  # a process Windows won't answer for
        return self.routes.get(process_id, "")


@pytest.mark.skipif(routing._war is None, reason="winappaudiorouter not installed")
def test_configured_routes_reads_policy_config_directly(monkeypatch):
    monkeypatch.setattr(routing, "_PolicyConfigFactory", FakeFactory)
    monkeypatch.setattr(routing, "_unpack_device_id", lambda p: p.removeprefix("packed:") or None)
    names = {"{0.0.0.00000000}.{aaaa}": "Line 1", "{0.0.0.00000000}.{BBBB}": "Speakers"}
    assert routing.configured_routes([11, 12, 13, 14], names) == {11: "Line 1", 12: "Speakers"}
    assert routing.configured_routes([11], {}) == {}
    assert routing.configured_routes([], names) == {}


def test_failed_sniffio_import_is_remembered():
    """httpcore imports sniffio per request; a miss must not search the disk each time."""
    import anniaudio.client  # noqa: F401

    assert "sniffio" in sys.modules
