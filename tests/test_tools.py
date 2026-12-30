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

"""The scripts in tools/ and the GitHub workflows (part of `check lint`)."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from anniaudio import checks

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    return importlib.import_module


@pytest.mark.parametrize(
    ("vulnerable", "patched", "hit"),
    [
        # As cpp-httplib's authors write them.
        ("v.0.50.0", "v0.51.0", True),
        ("0.29.0 <= 0.50.1", "0.51.0", True),
        ("v0.49.0 (commit 0fa4912)", "v0.50.0", True),
        (">= 0.31.0, < 0.47.0", "0.47.0", False),
        ("<=0.29.0", "0.30.1", False),
        (">= 0.49.0, < 0.50.0", "0.50.0", False),
        ("0.48.0", "0.48.0", False),
        ("all of them", "", True),  # not readable: a person looks
        ("", "", True),
    ],
)
def test_a_security_notice_is_matched_to_our_version(tool, vulnerable, patched, hit):
    assert tool("bundled_libs").affects("0.48.0", vulnerable, patched) is hit


def test_the_bundled_libraries_are_the_versions_we_watch(tool):
    libs = tool("bundled_libs")
    for lib in libs.LIBRARIES:
        assert not libs.unproven(lib), f"{lib.repo} is not {lib.version}: update LIBRARIES"
    folders = {p.name for p in (ROOT / "engine" / "third_party").iterdir() if p.is_dir()}
    watched = folders - {"rnnoise"}
    assert len(watched) == len(libs.LIBRARIES), "a library nobody watches (rnnoise: Dependabot)"


def test_a_new_notice_fails_and_an_assessed_one_does_not(tool, monkeypatch, capsys):
    libs = tool("bundled_libs")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    lib = libs.Library("a/b", "1.2.0", "c0", ("x", ""), assessed={"GHSA-1": "not used"})
    monkeypatch.setattr(libs, "LIBRARIES", [lib])
    monkeypatch.setattr(libs, "latest", lambda _: "v1.10.0")
    monkeypatch.setattr(libs, "unproven", lambda _: False)
    found = [libs.Notice({"GHSA-1", "CVE-1"}, "old news")]
    monkeypatch.setattr(libs, "notices", lambda _: found)
    assert libs.main() == 0
    out = capsys.readouterr().out
    assert "not used" in out and "newest: v1.10.0" in out
    found.append(libs.Notice({"CVE-2"}, "a hole"))
    assert libs.main() == 1
    assert "NEW" in capsys.readouterr().out

    def offline(_):
        raise TimeoutError("no network")

    monkeypatch.setattr(libs, "notices", offline)
    assert libs.main() == 1, "a check that could not run is not a pass"


def test_the_parts_of_the_mutation_check_cover_all_of_them(tool):
    mc = tool("mutation_check")
    parts = [mc.part_of(mc.MUTATIONS, f"{n}/4") for n in (1, 2, 3, 4)]
    assert sorted(m.id for p in parts for m in p) == sorted(m.id for m in mc.MUTATIONS)
    with pytest.raises(ValueError):
        mc.part_of(mc.MUTATIONS, "5/4")


def test_a_mutation_whose_tests_were_skipped_has_not_survived(tool):
    mc = tool("mutation_check")
    assert mc.did_not_run("...\n4 skipped in 0.3s")
    # Some ran and saw nothing: that is a survivor, for a person to look at.
    assert not mc.did_not_run("...\n1 passed, 4 skipped, 3 deselected in 0.3s\n")
    assert not mc.did_not_run("...\n5 passed, 3 deselected in 0.3s")


def test_every_mutation_still_fits_the_code(tool):
    """Two no longer did in 0.13.12, which only the slow run would have shown."""
    for m in tool("mutations").MUTATIONS:
        text = (ROOT / m.file).read_text(encoding="utf-8")
        assert text.count(m.find) == 1, f"{m.id}: update tools/mutations.py"


def test_the_workflows_run_checks_that_exist():
    known = {s.id for s in checks.SUITES} | {"quick"}
    used: set[str] = set()
    for f in WORKFLOWS:
        text = f.read_text(encoding="utf-8")
        for args in re.findall(r"anniaudio check ([a-z -]+)$|checks: ([a-z -]+) \}", text, re.M):
            used |= set(" ".join(args).split())
    assert used <= known, used - known
    # Every suite runs in CI: these as programs of their own (engine job).
    assert known - used == {"quick", "build", "unit", "dsp"}
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "anniaudio-unit-tests.exe" in ci and "anniaudio-dsp-tests.exe" in ci


def test_foreign_actions_are_pinned():
    """GitHub's own by version; anybody else's by commit, which cannot be changed later."""
    for f in WORKFLOWS:
        for name, ref in re.findall(r"uses: ([\w./-]+)@(\S+)", f.read_text(encoding="utf-8")):
            if not name.startswith(("actions/", "github/")):
                assert re.fullmatch(r"[0-9a-f]{40}", ref), f"{f.name}: {name}@{ref}"
