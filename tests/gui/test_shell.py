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

"""The GUI as a Windows app: one per port, --quit, background start, the
diagnostics report and the icon.

Background starts put a tray icon up for a moment; they always end through
--quit, so the icon is removed cleanly.
"""

import os
import struct
import subprocess
import time
from pathlib import Path

import pytest

from anniaudio.paths import repo_root
from anniaudio.sandbox import free_port


def gui(exe: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([str(exe), *args], capture_output=True, timeout=60, env=env)


@pytest.fixture
def background(gui_exe):
    """start(port): a GUI hidden in the tray; quit (via --quit) afterwards."""
    started: list[tuple[subprocess.Popen, str]] = []

    def start(port: str) -> subprocess.Popen:
        p = subprocess.Popen([str(gui_exe), "--port", port, "--background"])
        started.append((p, port))
        time.sleep(2.5)
        assert p.poll() is None, "the GUI did not stay running"
        return p

    yield start
    for p, port in started:
        if p.poll() is None:
            gui(gui_exe, "--port", port, "--quit")
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


def test_one_gui_per_port(gui_exe, background):
    port = str(free_port())
    first = background(port)
    second = gui(gui_exe, "--port", port, "--background")
    assert second.returncode == 0
    assert first.poll() is None, "the second start must not end the first"
    other = background(str(int(port) + 1))  # another port: its own GUI
    assert other.poll() is None


def test_quit(gui_exe, background):
    port = str(free_port())
    first = background(port)
    assert gui(gui_exe, "--port", port, "--quit").returncode == 0
    assert first.wait(10) == 0
    # Nothing running: --quit just exits.
    assert gui(gui_exe, "--port", port, "--quit").returncode == 0


def test_diagnostics(gui_exe, sandbox, mixer, tmp_path):
    data = tmp_path / "data"
    (data / "logs").mkdir(parents=True)
    (data / "logs" / "watchdog.log").write_text(
        "\n".join(f"watchdog line {i}" for i in range(300)), encoding="utf-8"
    )
    out = tmp_path / "diag.md"
    env = os.environ | {"ANNIAUDIO_DATA_DIR": str(data)}
    assert (
        gui(gui_exe, "--port", str(sandbox.port), "--diagnostics", str(out), env=env).returncode
        == 0
    )
    report = out.read_text(encoding="utf-8")
    version = mixer.get("/api/health").json()["version"]
    assert report.startswith("# AnniAudio diagnostics")
    for heading in (
        "Mixer health",
        "Mixer state",
        "Audio devices",
        "Apps playing audio",
        "Scenes",
        "Mixer log",
        "Watchdog log",
    ):
        assert f"## {heading}" in report
    assert f'"version": "{version}"' in report
    assert '"Music"' in report  # the state
    # Only the end of the watchdog log; the mixer log file only when the API is down.
    assert "watchdog line 299" in report and "watchdog line 99\n" not in report
    assert "Mixer log (file)" not in report


def test_diagnostics_without_a_mixer(gui_exe, tmp_path):
    out = tmp_path / "diag.md"
    env = os.environ | {"ANNIAUDIO_DATA_DIR": str(tmp_path / "none")}
    assert (
        gui(gui_exe, "--port", str(free_port()), "--diagnostics", str(out), env=env).returncode == 0
    )
    report = out.read_text(encoding="utf-8")
    assert "the mixer is not answering" in report
    assert "## Mixer log (file)" in report  # the file instead of the API
    assert "## Mixer state" not in report


def test_icon_sizes():
    ico = (repo_root() / "assets" / "anniaudio.ico").read_bytes()
    _, kind, count = struct.unpack_from("<HHH", ico)
    sizes = {struct.unpack_from("<B", ico, 6 + 16 * i)[0] or 256 for i in range(count)}
    assert kind == 1 and {16, 24, 32, 48, 256} <= sizes
