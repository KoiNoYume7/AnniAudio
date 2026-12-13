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

"""Check or apply the engine's C++ formatting (.clang-format at the repo root).

    python tools/clang_format.py --check   # list files that need formatting (exit 1)
    python tools/clang_format.py --fix     # format them in place

Covers our own engine code; vendored code in engine/third_party is never
formatted. Uses clang-format from PATH, or the copy that ships with Visual
Studio's C++ tools.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRS = [
    "engine/app",
    "engine/cli",
    "engine/core",
    "engine/dsp",
    "engine/server",
    "engine/tests/unit",
]
SUFFIXES = {".cpp", ".hpp", ".h"}


def find_clang_format() -> str | None:
    found = shutil.which("clang-format")
    if found:
        return found
    # Windows environment names are case-insensitive.
    for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES")):
        if not base:
            continue
        pattern = "Microsoft Visual Studio/*/*/VC/Tools/Llvm/bin/clang-format.exe"
        hits = sorted(Path(base).glob(pattern), reverse=True)
        if hits:
            return str(hits[0])
    return None


def files() -> list[Path]:
    out = []
    for d in DIRS:
        out += sorted(p for p in (ROOT / d).iterdir() if p.suffix in SUFFIXES)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--fix", action="store_true")
    args = parser.parse_args(argv)

    exe = find_clang_format()
    if not exe:
        print("clang-format not found (install the VS C++ clang tools or LLVM)")
        return 2
    targets = [str(p) for p in files()]
    if args.fix:
        return subprocess.run([exe, "-i", "--style=file", *targets], cwd=ROOT).returncode
    bad = []
    for t in targets:
        r = subprocess.run(
            [exe, "--dry-run", "--Werror", "--style=file", t],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            bad.append(Path(t).relative_to(ROOT).as_posix())
    for b in bad:
        print(f"{b}: needs formatting (python tools/clang_format.py --fix)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
