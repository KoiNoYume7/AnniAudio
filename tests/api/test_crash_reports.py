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

"""A crash leaves a report that says what happened and where (0.13.14)."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest
from helpers import memory_checker, wait_for

from anniaudio.models import Health
from anniaudio.sandbox import SandboxMixer

# It handles crashes itself and keeps freed memory.
needs_our_handler = pytest.mark.skipif(
    memory_checker(), reason="the memory checker writes its own crash reports"
)


def crash(sb: SandboxMixer, how: str) -> tuple[int, str, Path]:
    """(the engine's exit code, the report, its file)"""
    assert sb.proc is not None
    r = httpx.post(sb.base_url + "/api/test/crash", json={"how": how}, timeout=5)
    assert r.status_code == 200, r.text
    code = sb.proc.wait(timeout=40)
    files = sorted((sb.dir / "data" / "crashes").glob(f"mixer-*-{sb.proc.pid}.txt"))
    assert len(files) == 1, f"no report; exit code {code:#x}:\n{sb.output()}"
    return code, files[0].read_text(encoding="utf-8", errors="replace"), files[0]


@needs_our_handler
@pytest.mark.parametrize(
    ("how", "code", "what", "where"),
    [
        ("access", 0xC0000005, "access violation: wrote to address 0x10", "writeToNowhere"),
        ("throw", None, "C++ exception nobody caught: thrown by a test hook", "crashNow"),
        ("abort", 0x40000015, "the program stopped itself (abort)", "crashNow"),
        ("abort-twice", 0x40000015, "the program stopped itself (abort)", "crashNow"),
        ("overflow", 0xC00000FD, "stack overflow", "overflowTheStack"),
    ],
)
def test_a_crash_leaves_a_report(how, code, what, where):
    sb = SandboxMixer(test_devices=True)
    try:
        sb.start()
        exit_code, report, file = crash(sb, how)
        assert exit_code == code or (code is None and exit_code != 0)
        assert report.splitlines()[0] == what
        assert f"pid {sb.proc.pid}" in report and "test crash" in report  # the thread's name
        assert where in report and "crash_report.cpp:" in report, report
        dump = file.with_suffix(".dmp")
        assert dump.read_bytes()[:4] == b"MDMP" and dump.stat().st_size > 10_000

        # The next start knows about it, and works as always.
        sb.start(fresh=False)
        health = Health.from_json(httpx.get(sb.base_url + "/api/health", timeout=5).json())
        assert health.last_crash is not None
        assert health.last_crash.what == what
        assert Path(health.last_crash.report).samefile(file)
        assert abs(health.last_crash.at - time.time()) < 120
        assert health.problems == ()
    finally:
        sb.stop()


def test_only_the_newest_reports_are_kept():
    sb = SandboxMixer(test_devices=True)
    folder = sb.dir / "data" / "crashes"
    folder.mkdir(parents=True)
    for day in range(1, 16):
        for ext in ("txt", "dmp"):
            (folder / f"mixer-202601{day:02}-120000-77.{ext}").write_text("old")
    (folder / "watchdog-20250101-120000-77.txt").write_text("not the engine's")
    try:
        sb.start()
        left = sorted(p.name for p in folder.glob("mixer-*"))
        assert len(left) == 20 and left[0] == "mixer-20260106-120000-77.dmp"
        assert (folder / "watchdog-20250101-120000-77.txt").exists()
    finally:
        sb.stop()


def test_no_crash_no_report():
    with SandboxMixer(test_devices=True) as sb:
        health = httpx.get(sb.base_url + "/api/health", timeout=5).json()
        assert health["lastCrash"] is None and Health.from_json(health).last_crash is None
        r = httpx.post(sb.base_url + "/api/test/crash", json={"how": "gently"}, timeout=5)
        assert r.status_code == 400 and sb.alive()
        httpx.post(sb.base_url + "/api/shutdown", timeout=5)
        assert wait_for(lambda: not sb.alive(), 10)
        assert list((sb.dir / "data" / "crashes").iterdir()) == []
