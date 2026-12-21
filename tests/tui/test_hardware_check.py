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

"""The hardware check's steps (config/hardware-check.json) are valid data."""

from __future__ import annotations

import copy
import json

import pytest

from anniaudio.hardware_check import (
    CHECKS,
    HardwareCheckError,
    default_path,
    load_steps,
    parse_steps,
)


def shipped() -> dict:
    return json.loads(default_path().read_text(encoding="utf-8"))


def test_the_shipped_steps_load():
    steps = load_steps()
    assert [s.id for s in steps] == [
        "bluetooth-off-on",
        "bluetooth-call",
        "usb-unplug-replug",
        "sleep-wake",
        "audio-service-restart",
    ]
    for s in steps:
        assert s.instructions and s.expect
        # Every step makes sure nothing is left broken.
        assert any(e.check == "nothing-in-error" for e in s.expect), s.id
        for e in s.expect:
            assert "withinSec" not in e.describe(), e


def test_every_check_is_described():
    assert all(text.strip() for text in CHECKS.values())


def broken(change) -> dict:
    data = copy.deepcopy(shipped())
    change(data)
    return data


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(version=2), "version 1"),
        (lambda d: d.update(steps=[]), "non-empty list"),
        (lambda d: d["steps"][1].update(id=d["steps"][0]["id"]), "used twice"),
        (lambda d: d["steps"][0]["expect"].append({"check": "sounds-ok"}), "unknown check"),
        (lambda d: d["steps"][0]["expect"][0].pop("withinSec"), "needs withinSec"),
        (lambda d: d["steps"][0]["expect"][0].update(withinSec=0), "needs withinSec"),
        (lambda d: d["steps"][0]["expect"][0].update(withinSec=True), "needs withinSec"),
        (lambda d: d["steps"][0]["expect"][-1].update(withinSec=5), "takes no withinSec"),
        (lambda d: d["steps"][0].update(pick=""), 'needs pick "output"'),
        (lambda d: d["steps"][0].update(pick="mic"), "'pick' must be one of"),
        (lambda d: d["steps"][0].update(instructions=[]), "'instructions'"),
        (lambda d: d["steps"][0].update(title=" "), "'title'"),
    ],
)
def test_mistakes_in_the_steps_are_named(change, message):
    with pytest.raises(HardwareCheckError, match=message):
        parse_steps(broken(change))


def test_an_unreadable_file_is_named(tmp_path):
    bad = tmp_path / "hc.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(HardwareCheckError, match=r"hc\.json"):
        load_steps(bad)
