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

"""The shared C# client (gui/AnniAudio.Client) against the sandbox."""

import subprocess


def test_client(client_tests_exe, sandbox, mixer, render_device):
    group = next(g for g in mixer.get("/api/state").json()["groups"] if g["name"] == "Music")
    r = subprocess.run(
        [
            str(client_tests_exe),
            "--port",
            str(sandbox.port),
            "--group",
            str(group["id"]),
            "--output",
            render_device,
            "--scene",
            "gui-test",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    failed = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
    assert r.returncode == 0 and not failed, r.stdout + r.stderr
    passed = [ln for ln in r.stdout.splitlines() if ln.startswith("PASS live:")]
    assert len(passed) >= 6, r.stdout
    # The client only ever left the output muted at 0 %.
    out = next(o for o in mixer.get("/api/state").json()["outputs"] if o["name"] == render_device)
    assert out["master"] == 0 and out["muted"]


def test_client_offline(client_tests_exe):
    """The client tests that need no mixer (parsing, meters, coalescing, errors)."""
    r = subprocess.run(
        [str(client_tests_exe)], capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "all passed" in r.stdout
