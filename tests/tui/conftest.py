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


"""Fixtures for the TUI tests: the session's sandbox mixer, emptied."""

from __future__ import annotations

import pytest

from anniaudio.client import MixerClient


@pytest.fixture
async def clean(sandbox):
    async with MixerClient(port=sandbox.port) as m:
        await m.set_single_cable(device="", defaultGroup="", restoreDefault="")
        await m.set_mic_path(group="", restoreDefault="")
        s = await m.state()
        for g in s.groups:
            await m.delete_group(g.id)
        for i in s.inputs:
            await m.delete_input(i.id)
        for o in s.outputs:
            await m.delete_output(o.name)
        yield m


@pytest.fixture
async def muted_output(clean, render_device):
    await clean.add_output(render_device)
    await clean.set_master(render_device, volume=0, muted=True)
    return render_device
