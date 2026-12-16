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

"""Check or add the copyright and licence header of every AnniAudio file.

    python tools/license_headers.py --check   # list files without a header (exit 1)
    python tools/license_headers.py --fix     # add the header where it is missing

Every file of ours carries "Copyright (C) 2026 KoiNoYume7" and an SPDX
identifier at the top: GPL-3.0-or-later, except the kernel driver, which is
derived from Microsoft's MS-PL sysvad sample and stays MS-PL. Vendored code
(engine/third_party) keeps its own notices. Formats without comments (JSON,
Visual Studio .sln, binaries) are listed in SKIP_SUFFIXES.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

OWNER = "Copyright (C) 2026 KoiNoYume7"
PROJECT = "AnniAudio - system-wide audio mixer for Windows 11"

GPL_LINES = [
    PROJECT,
    OWNER,
    "",
    "This program is free software: you can redistribute it and/or modify",
    "it under the terms of the GNU General Public License as published by",
    "the Free Software Foundation, either version 3 of the License, or",
    "(at your option) any later version.",
    "",
    "This program is distributed in the hope that it will be useful,",
    "but WITHOUT ANY WARRANTY; without even the implied warranty of",
    "MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the",
    "GNU General Public License for more details.",
    "",
    "You should have received a copy of the GNU General Public License",
    "along with this program.  If not, see <https://www.gnu.org/licenses/>.",
    "",
    "SPDX-License-Identifier: GPL-3.0-or-later",
]

# The Loupedeck plugin links against Logitech's proprietary PluginApi.dll, so
# its GPL notice grants the usual section 7 linking permission.
LOUPEDECK_EXCEPTION = [
    "",
    "Additional permission under GNU GPL version 3 section 7: if you modify",
    "this program, or any covered work, by linking or combining it with the",
    "Logi Plugin Service API (PluginApi.dll), the licensor grants you",
    "additional permission to convey the resulting work.",
]

DRIVER_LINES = [
    "AnniAudio Cable - virtual audio cable driver for AnniAudio",
    OWNER,
    "Portions Copyright (c) 2015 Microsoft (Windows-driver-samples, audio/sysvad)",
    "",
    "Licensed under the Microsoft Public License (MS-PL); see driver/LICENSE.",
    "",
    "SPDX-License-Identifier: MS-PL",
]

# Documentation gets the short form: a full GPL notice above every page of
# prose would bury the content.
SHORT_LINES = [PROJECT, OWNER, "SPDX-License-Identifier: GPL-3.0-or-later"]

SKIP_PREFIXES = ("engine/third_party/",)
SKIP_NAMES = {"LICENSE", "VERSION"}
SKIP_SUFFIXES = {".json", ".example", ".sln", ".png", ".sofa", ".code-workspace", ".ico", ".wav"}


@dataclass(frozen=True)
class Style:
    line: str = ""  # prefix for every header line, e.g. "# "
    open: str = ""  # block comment start, e.g. "<!--"
    close: str = ""  # block comment end


HASH = Style(line="#")
SLASH = Style(line="//")
SEMI = Style(line=";")
BAT = Style(line="::")
BLOCK_C = Style(open="/*", close=" */", line=" *")
XML = Style(open="<!--", close="-->")

STYLES = {
    ".py": HASH,
    ".ps1": HASH,
    ".psm1": HASH,
    ".psd1": HASH,
    ".toml": HASH,
    ".yml": HASH,
    ".yaml": HASH,
    ".txt": HASH,
    ".cmake": HASH,
    ".gitignore": HASH,
    ".gitattributes": HASH,
    ".gitmodules": HASH,
    ".editorconfig": HASH,
    ".ini": HASH,
    ".clang-format": HASH,
    ".cpp": SLASH,
    ".hpp": SLASH,
    ".h": SLASH,
    ".c": SLASH,
    ".cs": SLASH,
    ".in": SEMI,  # AnniAudioCable.inf.in
    ".bat": BAT,
    ".cmd": BAT,
    ".tcss": BLOCK_C,
    ".css": BLOCK_C,
    ".md": XML,
    ".xml": XML,
    ".csproj": XML,
    ".xaml": XML,
    ".resw": XML,
    ".slnx": XML,
    ".manifest": XML,
    ".vcxproj": XML,
    ".props": XML,
    ".targets": XML,
}


def suffix(path: Path) -> str:
    return path.suffix.lower() if path.suffix else path.name.lower()


def tracked_files() -> list[Path]:
    """Files git knows about plus new files that are not ignored."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    files = []
    for rel in sorted(set(out.splitlines())):
        path = ROOT / rel
        if not path.is_file() or rel.startswith(SKIP_PREFIXES):
            continue
        if path.name in SKIP_NAMES or suffix(path) in SKIP_SUFFIXES:
            continue
        files.append(path)
    return files


def header_lines(path: Path) -> list[str]:
    rel = path.relative_to(ROOT).as_posix()
    # The driver proper (not driver/tools or driver/certs, which are ours).
    is_driver_source = (
        rel.startswith("driver/")
        and rel.count("/") == 1
        and suffix(path) in {".cpp", ".h", ".hpp", ".c", ".in", ".vcxproj", ".md"}
    )
    if is_driver_source:
        return DRIVER_LINES
    if suffix(path) == ".md":
        return SHORT_LINES
    if rel.startswith("integrations/loupedeck/") and suffix(path) == ".cs":
        return GPL_LINES + LOUPEDECK_EXCEPTION
    return GPL_LINES


def render(path: Path) -> str:
    style = STYLES[suffix(path)]
    lines = header_lines(path)
    if style.open and not style.line:  # <!-- ... -->
        return "\n".join([style.open, *lines, style.close]) + "\n"
    body = [f"{style.line} {text}".rstrip() if text else style.line for text in lines]
    if style.open:  # /* ... */
        return "\n".join([style.open, *body, style.close]) + "\n"
    return "\n".join(body) + "\n"


def has_header(text: str, path: Path) -> bool:
    head = text[:2500]
    spdx = (
        "SPDX-License-Identifier: MS-PL"
        if header_lines(path) is DRIVER_LINES
        else "SPDX-License-Identifier: GPL-3.0-or-later"
    )
    return OWNER in head and spdx in head


def add_header(path: Path) -> None:
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw[3 if bom else 0 :].decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    header = render(path).replace("\n", newline)

    lines = text.splitlines(keepends=True)
    keep: list[str] = []
    # Lines that must stay first: shebangs, XML declarations, `@echo off`.
    while lines and (
        lines[0].startswith("#!")
        or lines[0].lstrip().startswith("<?xml")
        or lines[0].strip().lower() == "@echo off"
    ):
        keep.append(lines.pop(0))
    rest = "".join(lines)
    separator = "" if rest.startswith(("\r\n", "\n")) or not rest else newline
    new = "".join(keep) + header + separator + rest
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + new.encode("utf-8"))


def missing() -> list[Path]:
    result = []
    for path in tracked_files():
        if suffix(path) not in STYLES:
            result.append(path)  # unknown type: needs a decision
            continue
        if not has_header(path.read_text(encoding="utf-8-sig", errors="replace"), path):
            result.append(path)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--fix", action="store_true")
    args = parser.parse_args(argv)

    todo = missing()
    if args.fix:
        unknown = [p for p in todo if suffix(p) not in STYLES]
        for path in todo:
            if suffix(path) in STYLES:
                add_header(path)
                print(f"added  {path.relative_to(ROOT).as_posix()}")
        for path in unknown:
            print(f"SKIP   {path.relative_to(ROOT).as_posix()} (no comment style known)")
        return 1 if unknown else 0
    for path in todo:
        print(path.relative_to(ROOT).as_posix())
    return 1 if todo else 0


if __name__ == "__main__":
    sys.exit(main())
