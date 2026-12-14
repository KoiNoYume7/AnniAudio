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

"""MixerClient against the sandbox mixer."""

import asyncio

import pytest

from anniaudio.client import ApiError, LatestWins, MixerClient, MixerUnavailable
from anniaudio.sandbox import free_port


@pytest.fixture
async def mixer(sandbox):
    async with MixerClient(port=sandbox.port) as m:
        s = await m.state()
        for g in s.groups:
            await m.delete_group(g.id)
        for i in s.inputs:
            await m.delete_input(i.id)
        for o in s.outputs:
            await m.delete_output(o.name)
        yield m


async def test_reads(mixer, sandbox):
    h = await mixer.health()
    assert h.pid == sandbox.proc.pid and h.version
    assert (await mixer.state()).groups == ()
    assert isinstance(await mixer.endpoints(), list)
    assert isinstance(await mixer.applications(), list)
    assert isinstance(await mixer.scenes(), list)


async def test_endpoints_parse(mixer, render_device):
    eps = await mixer.endpoints()
    assert any(e.is_render and e.name == render_device for e in eps)


async def test_group_crud_and_models(mixer):
    g = await mixer.add_group("Chat", volume=70, color="#22c55e")
    gid = g["id"]
    await mixer.update_group(gid, volume=55, muted=True)
    st = await mixer.state()
    grp = st.group(gid)
    assert grp.name == "Chat" and grp.volume == pytest.approx(55) and grp.muted
    assert st.group_named("Chat") is grp
    await mixer.delete_group(gid)
    assert (await mixer.state()).group(gid) is None


async def test_api_error_carries_message(mixer):
    with pytest.raises(ApiError) as ei:
        await mixer.update_group(424242, volume=1)
    assert ei.value.status == 404
    assert "group not found" in ei.value.message
    gid = (await mixer.add_group("G"))["id"]
    with pytest.raises(ApiError) as ei:
        await mixer.update_group(gid, volume=900)
    assert ei.value.status == 400 and "volume" in ei.value.message


async def test_unavailable_when_nothing_listens():
    async with MixerClient(port=free_port(), timeout=1) as m:
        with pytest.raises(MixerUnavailable):
            await m.state()


async def test_state_events(mixer):
    seen = []

    async def watch():
        async for st in mixer.state_events():
            seen.append(st)
            if any(g.name == "Live" for g in st.groups):
                return

    task = asyncio.create_task(watch())
    await asyncio.sleep(0.3)
    await mixer.add_group("Live")
    await asyncio.wait_for(task, 5)
    assert seen[-1].group_named("Live")


async def test_state_events_report_disconnect():
    statuses = []

    async def on_status(ok):
        statuses.append(ok)

    async with MixerClient(port=free_port(), timeout=1) as m:
        gen = m.state_events(retry_delay=0.05, on_status=on_status).__aiter__()
        task = asyncio.create_task(gen.__anext__())
        # Windows takes ~2 s to report a refused localhost connection.
        for _ in range(60):
            if statuses:
                break
            await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert statuses and not any(statuses)


async def test_log_events(mixer):
    start = (await mixer.health()).log_seq
    got = []

    async def watch():
        async for e in mixer.log_events(since=start):
            got.append(e)
            if "818181" in e.message:
                return

    task = asyncio.create_task(watch())
    await asyncio.sleep(0.3)
    with pytest.raises(ApiError):
        await mixer.update_group(818181, volume=1)
    await asyncio.wait_for(task, 5)
    assert got[-1].component == "http" and got[-1].level == "warn"
    assert all(e.seq > start for e in got)


async def test_logs_endpoint(mixer):
    entries = await mixer.logs(limit=5)
    assert 0 < len(entries) <= 5
    assert entries == sorted(entries, key=lambda e: e.seq)


async def test_latest_wins_coalesces(mixer):
    gid = (await mixer.add_group("Knob"))["id"]
    sent = []

    def make(v):
        async def send():
            sent.append(v)
            await mixer.update_group(gid, volume=v)

        return send

    lw = LatestWins()
    for v in range(50):
        lw.submit(("vol", gid), make(v))
    await lw.flush()
    # Values queued while nothing was in flight collapse to the newest one.
    assert sent[-1] == 49
    assert len(sent) < 10, sent
    assert (await mixer.state()).group(gid).volume == pytest.approx(49)


async def test_latest_wins_reports_errors(mixer):
    errors = []
    lw = LatestWins(on_error=errors.append)
    lw.submit("x", lambda: mixer.update_group(999999, volume=1))
    await lw.flush()
    assert len(errors) == 1 and isinstance(errors[0], ApiError)
