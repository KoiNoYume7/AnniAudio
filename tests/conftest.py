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

"""Shared fixtures: one sandbox mixer per test session.

The sandbox is a separate engine process on a free port with a temporary
config; it never touches the live mixer or config/mixers/main.json.
"""

import ctypes
from ctypes import wintypes

import httpx
import pytest
from helpers import no_device, test_cable

from anniaudio import tempdirs
from anniaudio.sandbox import SandboxMixer, live_cable_use


def end_children_with_this_process() -> None:
    """Put the test run into a Windows job that ends with it: a run that is ended
    (a test hangs, someone cancels it) must not leave engines behind, which would
    keep the engine's file and the sound device busy. Engines not started by
    this run, like the user's mixer, are not in the job."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION (class 9, 144 bytes on x64); its
    # LimitFlags are at byte 16: JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.
    limits = (ctypes.c_byte * 144)()
    ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000
    ok = kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), len(limits))
    if not (ok and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        raise ctypes.WinError(ctypes.get_last_error())
    # The handle stays open on purpose: Windows closes it when this process ends.


def pytest_configure(config):
    end_children_with_this_process()
    tempdirs.sweep()  # what runs that were cut off left behind


@pytest.fixture(scope="session")
def sandbox():
    sb = SandboxMixer(keep_dir=True)
    sb.start()
    yield sb
    code = sb.stop()
    output = sb.output()
    tempdirs.remove(sb.dir)
    # Graceful shutdown is part of the contract: POST /api/shutdown -> exit 0.
    assert code == 0, f"sandbox exited with {code}:\n{output}"


@pytest.fixture(scope="session")
def endpoints(sandbox):
    r = httpx.get(sandbox.base_url + "/api/endpoints", timeout=10)
    r.raise_for_status()
    return r.json()["endpoints"]


@pytest.fixture(autouse=True)
def no_job_summary(monkeypatch):
    """A test that runs a check must not write its made-up results on the page of
    the real CI run."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


@pytest.fixture(scope="session")
def renders(endpoints):
    """The playback devices, those fit to be a (muted) test output first."""
    found = [e for e in endpoints if e["isRender"]]
    live = live_cable_use()
    cable, _ = test_cable(endpoints)
    # Display (HDMI/DP) audio disappears whenever the monitor sleeps.
    flaky = ("display audio", "hdmi", "displayport", "nvidia high definition")

    def rank(e):
        name = e["name"].lower()
        # Never the live mixer's cables if there is anything else (also while it
        # is stopped); the test cable is for `cable_device`.
        bad = (name in live, name == cable.lower())
        return (*bad, e["isDefault"], any(f in name for f in flaky))

    return [e["name"] for e in sorted(found, key=rank)]


@pytest.fixture(scope="session")
def render_device(renders):
    """A render endpoint to use as a (muted) output."""
    if not renders:
        no_device("no render endpoint available")
    return renders[0]


@pytest.fixture(scope="session")
def capture_device(endpoints):
    caps = [e for e in endpoints if not e["isRender"]]
    if not caps:
        no_device("no capture endpoint available")
    caps.sort(key=lambda e: not e["isDefault"])
    return caps[0]["name"]
