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

"""A DataTable that repaints only the rows whose cells changed.

Textual's DataTable keys every render cache on one table-wide update counter,
so a single update_cell (a meter moving) throws away the rendering of every
cell in the table and the whole table is drawn again. The mixer updates its
meters several times a second, and that redraw was most of the time between a
key press and the screen showing it.

`set_cells` stores a batch of changes, evicts the cached rendering of only the
rows it touched, and repaints only those rows. It uses DataTable internals; if
they ever change shape it falls back to the normal update_cell (correct, just
slower), and tests/tui checks that changed cells are shown.
"""

from __future__ import annotations

from typing import Any

from textual.widgets import DataTable
from textual.widgets.data_table import ColumnKey, RowKey


class RowCachedTable(DataTable[Any]):
    """DataTable with `set_cells`, a batch update that repaints only changed rows."""

    _fast = True

    def set_cells(self, changes: list[tuple[str, str, object]]) -> None:
        """Apply (row key, column key, value) changes."""
        if not changes:
            return
        if self._fast:
            try:
                self._set_cells_fast(changes)
                return
            except AttributeError:  # Textual's internals changed; use the public path
                type(self)._fast = False
        for row, col, value in changes:
            self.update_cell(row, col, value)

    def _set_cells_fast(self, changes: list[tuple[str, str, object]]) -> None:
        rows: set[RowKey] = set()
        for row, col, value in changes:
            rk, ck = RowKey(row), ColumnKey(col)
            if rk not in self._row_locations or ck not in self._column_locations:
                self.update_cell(row, col, value)  # raises CellDoesNotExist
            self._data[rk][ck] = value
            rows.add(rk)
        indexes = [i for rk in rows if (i := self._row_locations.get(rk)) is not None]
        for index in indexes:
            self._row_renderable_cache.discard((self._update_count, index))
        # Cell and row caches are keyed by the row key first.
        caches: tuple[Any, ...] = (self._cell_render_cache, self._row_render_cache)
        for cache in caches:
            for key in [k for k in list(cache.keys()) if k[0] in rows]:
                cache.discard(key)
        self._line_cache.clear()  # keyed by screen line; cheap to rebuild from the row cache
        for index in indexes:
            self.refresh_row(index)
