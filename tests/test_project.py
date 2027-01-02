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

"""Project-wide invariants: licence headers, a single version number, readable configs."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import anniaudio

ROOT = Path(__file__).resolve().parents[1]


def _license_tool():
    spec = importlib.util.spec_from_file_location(
        "license_headers", ROOT / "tools" / "license_headers.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up
    spec.loader.exec_module(module)
    return module


def test_every_file_has_the_copyright_header():
    missing = [p.relative_to(ROOT).as_posix() for p in _license_tool().missing()]
    assert not missing, (
        "files without the copyright/licence header "
        "(run `python tools/license_headers.py --fix`):\n  " + "\n  ".join(missing)
    )


def test_licence_files_are_present():
    assert "GNU GENERAL PUBLIC LICENSE" in (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Microsoft Public License" in (ROOT / "driver" / "LICENSE").read_text(encoding="utf-8")


def test_version_is_semver():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d+(\.\d+){2,3}(-[0-9A-Za-z.-]+)?", version), version


def test_package_reports_the_version_file():
    assert anniaudio.__version__ == (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def test_changelog_has_the_current_version():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    releases = re.findall(r"^## \[(\d[^\]]*)\]", changelog, flags=re.MULTILINE)
    assert releases, "CHANGELOG.md has no release headings"
    assert releases[0] == version, f"newest changelog entry {releases[0]} != VERSION {version}"


def test_every_config_file_we_ship_can_be_read():
    """config/mixers/default.json was empty for a while and nothing noticed."""
    files = subprocess.run(
        ["git", "ls-files", "config"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    configs = [ROOT / f for f in files if (ROOT / f).exists()]
    assert len(configs) >= 5
    for path in configs:
        assert json.loads(path.read_text(encoding="utf-8")), path
