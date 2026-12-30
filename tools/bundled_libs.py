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

"""Watch the libraries copied into engine/third_party for security notices.

    python tools/bundled_libs.py

Nothing else does: Dependabot only knows packages, not copied files. For each
library this asks osv.dev (by the exact commit) and the library's own GitHub
notices, and says when there is a newer release. Exit code 1: a notice for the
version we ship that nobody has looked at yet. Look at it, then update the
library or, if AnniAudio does not use that part, add it to `assessed` with the
reason. Runs every night in CI (nightly.yml); only public version numbers are
sent.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THIRD_PARTY = ROOT / "engine" / "third_party"


@dataclass
class Library:
    repo: str
    version: str  # the release our copy is from
    commit: str  # that release's commit
    # A file and a text in it that only this version has (update both together).
    proof: tuple[str, str]
    assessed: dict[str, str] = field(default_factory=dict)  # notice id: why it is no danger here


LIBRARIES = [
    Library(
        "yhirose/cpp-httplib",
        "0.48.0",
        "9d159bb412393eb7bc821fb193999cc44ef32636",
        ("httplib/httplib.h", 'CPPHTTPLIB_VERSION "0.48.0"'),
        {
            "GHSA-22mf-w2v3-r2jv": "client only: our clients talk to 127.0.0.1, follow no "
            "redirects and send no cookies",
            "GHSA-vq69-f637-8fhr": "open_stream: not used",
            "GHSA-w7p7-f35j-mw7q": "WebSocketClient over TLS: neither is used",
            "GHSA-2r2h-jc8w-w66c": "HTTP trailers: our responses have none",
        },
    ),
    Library(
        "nlohmann/json",
        "3.11.3",
        "9cca280a4d0ccf0c08f47a99aa71d1b0e52f8d03",
        ("nlohmann/json.hpp", "version 3.11.3"),
    ),
    Library(
        "richgel999/miniz",
        "3.0.2",
        "293d4db1b7d0ffee9756d035b9ac6f7431ef8492",
        ("miniz/miniz.h", 'MZ_VERSION "11.0.2"'),  # what release 3.0.2 calls itself
    ),
    Library(
        "hoene/libmysofa",
        "1.3.5",
        "6cc5b15a73e9bd97810d03767082edda7f315881",
        ("libmysofa/src/hrtf/reader.c", "new_pos = (uint64_t)offset;"),  # new in 1.3.5
    ),
    Library(
        "mborgerding/kissfft",
        "131.2.0",
        "7bce4153c6bc8aba2db0e889e576f9d00505cbe1",
        ("kissfft/kiss_fft.c", "check for overflow condition"),  # newer than 131.2.0
        {
            "CVE-2025-34297": "our copy already has the fix (kiss_fft_alloc's overflow check)",
            "CVE-2026-41445": "kiss_fftndr.c is not bundled",
        },
    ),
]


@dataclass
class Notice:
    ids: set[str]
    summary: str


def numbers(text: str) -> tuple[int, ...]:
    """The first version number in free text: "v.0.50.0 (commit x)" is (0, 50, 0)."""
    found = re.search(r"\d+(?:\.\d+)+", text)
    return tuple(int(n) for n in found.group().split(".")) if found else ()


def affects(version: str, vulnerable: str, patched: str) -> bool:
    """Whether a GitHub notice is about `version`. The ranges are written by
    hand ("<=0.29.0", "v0.49.0", "0.29.0 <= 0.50.1"), so the fixed version
    decides, and what cannot be read counts as affected: a person looks."""
    ours, fixed = numbers(version), numbers(patched)
    if fixed and ours >= fixed:
        return False
    since = re.search(r">=?\s*v?\.?(\d+(?:\.\d+)+)", vulnerable)
    return not (since and ours < numbers(since.group(1)))


def fetch(url: str, body: object = None) -> object:
    headers = {"User-Agent": "bundled-libs-check", "Accept": "application/json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(
        urllib.request.Request(url, data=data, headers=headers), timeout=30
    ) as r:
        return json.load(r)


def notices(lib: Library) -> list[Notice]:
    out: list[Notice] = []
    osv = fetch("https://api.osv.dev/v1/query", {"commit": lib.commit})
    assert isinstance(osv, dict)
    for v in osv.get("vulns", []):
        text = v.get("summary") or v.get("details", "").strip().split("\n")[0]
        out.append(Notice({v["id"], *v.get("aliases", [])}, text))
    known = {i for n in out for i in n.ids}
    listed = fetch(f"https://api.github.com/repos/{lib.repo}/security-advisories?per_page=100")
    assert isinstance(listed, list)
    for a in listed:
        ranges = a.get("vulnerabilities") or [{}]
        if a["ghsa_id"] not in known and any(
            affects(
                lib.version,
                r.get("vulnerable_version_range") or "",
                r.get("patched_versions") or "",
            )
            for r in ranges
        ):
            out.append(Notice({a["ghsa_id"], a.get("cve_id") or a["ghsa_id"]}, a["summary"]))
    return out


def latest(lib: Library) -> str:
    release = fetch(f"https://api.github.com/repos/{lib.repo}/releases/latest")
    assert isinstance(release, dict)
    return str(release["tag_name"])


def unproven(lib: Library, third_party: Path = THIRD_PARTY) -> bool:
    """The copy is not the version written here: somebody updated only one of them."""
    name, text = lib.proof
    return text not in (third_party / name).read_text(encoding="utf-8", errors="replace")


def main() -> int:
    bad = 0
    lines = ["### Bundled libraries", ""]
    for lib in LIBRARIES:
        if unproven(lib):
            bad += 1
            lines.append(f"- **{lib.repo}**: the copy is not {lib.version}; update LIBRARIES")
            continue
        try:
            found, newest = notices(lib), latest(lib)
        except (urllib.error.URLError, TimeoutError) as e:
            bad += 1  # not checked is not fine
            lines.append(f"- **{lib.repo}** {lib.version}: could not be checked ({e})")
            continue
        newer = numbers(newest) > numbers(lib.version)
        lines.append(f"- {lib.repo} {lib.version}" + (f" (newest: {newest})" if newer else ""))
        for n in found:
            reason = next((r for i, r in lib.assessed.items() if i in n.ids), None)
            bad += reason is None
            what = f"no danger here: {reason}" if reason else "**NEW, look at it**"
            lines.append(f"  - {', '.join(sorted(n.ids))}: {n.summary} ({what})")
    text = "\n".join(lines) + "\n"
    print(text)
    if page := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(page).open("a", encoding="utf-8") as f:
            f.write(text + "\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
