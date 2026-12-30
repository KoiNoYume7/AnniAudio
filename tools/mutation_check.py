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

"""Break the engine or the TUI on purpose, one way at a time, and check the tests notice.

    python tools/mutation_check.py                 # every mutation in tools/mutations.py
    python tools/mutation_check.py no-autosave     # just these
    python tools/mutation_check.py --list

The engine sources are copied to a work folder (default
%TEMP%\\anniaudio-mutations, or --work) and built there, so the working tree
and build/ are never touched and the running mixer is not affected. First the
unbroken copy is built and its tests must pass; then each mutation is applied,
built, tested and undone. The tests use sandbox mixers like the API suite.

The Python package (src/anniaudio, the TUI and its client) is copied too, and
the tests import that copy (PYTHONPATH and pytest's pythonpath; checked before
the first mutation): a mutation of a file under src/ needs no build and never
touches the package the user's TUI runs from.

A mutation is *caught* when its tests fail, and the report names the tests
that did. One that survives is a hole: exit code 1, unless the mutation is
marked as a known hole. One whose tests did not run (no sound device) proves
nothing: it is reported as "not checked", exit code 1 too. The report is written to
<work>/mutation-report.md. `--part 1/4` takes a quarter (the night run's machines).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from mutations import MUTATIONS, Mutation  # noqa: E402

# config, assets: data the code reads from the repo (hardware-check.json, app
# rules, the 3D audio data).
SOURCES = ("engine", "CMakeLists.txt", "VERSION", "src", "config", "assets")


# `tests` naming a C++ test program instead of pytest arguments.
PROGRAMS = {("unit",): "anniaudio-unit-tests", ("dsp",): "anniaudio-dsp-tests"}


def sync_sources(src: Path) -> None:
    """Copy the engine sources that differ from the work copy.

    Compared by content and copied with a fresh time stamp (not copy2, which
    keeps the repo's older time and can leave the build thinking it is up to
    date); a changed header also marks the files that include it."""
    for name in SOURCES:
        here = ROOT / name
        files = [here] if here.is_file() else [p for p in here.rglob("*") if p.is_file()]
        for f in files:
            if "__pycache__" in f.parts or ".egg-info" in str(f):
                continue
            rel = f.relative_to(ROOT)
            dest = src / rel
            data = f.read_bytes()
            if dest.exists() and dest.stat().st_size == len(data) and dest.read_bytes() == data:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            touch_includers(src, rel.as_posix())


def run(cmd: list[str], env: dict[str, str] | None = None, timeout: int = 1800) -> tuple[int, str]:
    p = subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return p.returncode, p.stdout + p.stderr


def build(src: Path, out: Path, programs: list[str]) -> tuple[bool, str]:
    if not (out / "CMakeCache.txt").exists():
        rc, log = run(
            ["cmake", "-S", str(src), "-B", str(out), "-G", "Visual Studio 17 2022", "-A", "x64"]
        )
        if rc:
            return False, log
    targets = ["anniaudio-engine", "anniaudio-silent-player", *programs]
    rc, log = run(["cmake", "--build", str(out), "--config", "Release", "--target", *targets])
    return rc == 0, log


def did_not_run(log: str) -> bool:
    """Whether pytest skipped every test: the mutation has not survived them."""
    last = log.strip().splitlines()[-1] if log.strip() else ""
    return bool(re.search(r"\b\d+ skipped\b", last)) and not re.search(r"\b\d+ passed\b", last)


def part_of(items: list[Mutation], part: str) -> list[Mutation]:
    """Part "2/4" of the mutations: every fourth, so each part gets a mix."""
    n, count = (int(x) for x in part.split("/"))
    if not 1 <= n <= count:
        raise ValueError(part)
    return items[n - 1 :: count]


def run_tests(m_tests: tuple[str, ...], out: Path, src: Path) -> tuple[bool, list[str], str]:
    """(passed, failed test names, output)."""
    bin_dir = out / "bin" / "Release"
    if m_tests in PROGRAMS:
        rc, log = run([str(bin_dir / f"{PROGRAMS[m_tests]}.exe")])
        failed = re.findall(r"FAIL[^\n]*", log)
        return rc == 0, failed, log
    env = os.environ | {
        "ANNI_ENGINE": str(bin_dir / "anniaudio-engine.exe"),
        # The copied package first: it is the one a mutation changes.
        "PYTHONPATH": os.pathsep.join(
            p for p in (str(src / "src"), os.environ.get("PYTHONPATH", "")) if p
        ),
    }
    # pyproject.toml puts the repo's src first (pythonpath), ahead of PYTHONPATH:
    # point that setting at the copy too.
    copy = (src / "src").as_posix()
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-rfE",
        "-p",
        "no:cacheprovider",
        "-o",
        f"pythonpath={copy} tests/api",
        *m_tests,
    ]
    rc, log = run(cmd, env=env)
    failed = re.findall(r"^(?:FAILED|ERROR) (\S+)", log, re.M)
    if rc not in (0, 1):  # 5: nothing collected, 2-4: usage/internal errors
        failed = failed or [f"pytest exit {rc}"]
    return rc == 0, failed, log


def imports_copy(src: Path) -> bool:
    """The tests import the copied package (where mutations go), not the repo's."""
    probe = src / "probe_import_test.py"
    probe.write_text(
        "def test_probe():\n    import anniaudio\n    print('PROBE', anniaudio.__file__)\n",
        encoding="utf-8",
    )
    try:
        env = os.environ | {"PYTHONPATH": str(src / "src")}
        copy = (src / "src").as_posix()
        _, log = run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-s",
                "-p",
                "no:cacheprovider",
                "-o",
                f"pythonpath={copy} tests/api",
                str(probe),
            ],
            env=env,
        )
    finally:
        probe.unlink(missing_ok=True)
    found = re.search(r"PROBE (.+)", log)
    return bool(found) and Path(found.group(1).strip()).is_relative_to(src)


def touch_includers(src: Path, rel: str) -> None:
    """Mark the files that include a changed header, directly or through other
    headers, as changed too.

    MSBuild did not always recompile them after a header-only change, so a
    header mutation was tested on a stale build and looked like it survived
    (it also left a mutated build behind after being undone). Until 0.13.8
    only direct includers were marked: the server's files reach
    AudioMixerMatrix.hpp through MixerControlServer.hpp, kept the old struct
    layout after it grew, and the unbroken engine crashed in the baseline."""
    if not rel.endswith((".hpp", ".h")):
        return
    texts = {
        f: f.read_text(encoding="utf-8", errors="replace")
        for f in (src / "engine").rglob("*")
        if f.is_file()
        and "third_party" not in f.parts
        and f.suffix in (".cpp", ".cc", ".c", ".hpp", ".h")
    }
    changed = {Path(rel).name}
    grew = True
    while grew:  # every header that includes a changed one has changed too
        grew = False
        for f, text in texts.items():
            header = f.suffix in (".hpp", ".h") and f.name not in changed
            if header and any(f'"{n}"' in text for n in changed):
                changed.add(f.name)
                grew = True
    now = time.time()
    for f, text in texts.items():
        if f.suffix in (".cpp", ".cc", ".c") and any(f'"{n}"' in text for n in changed):
            os.utime(f, (now, now))


def apply(src: Path, m: Mutation) -> str:
    path = src / m.file
    original = path.read_bytes().decode("utf-8")
    text = original.replace("\r\n", "\n")
    count = text.count(m.find)
    if count != 1:
        raise SystemExit(
            f"{m.id}: the text to break occurs {count} times in {m.file}; update tools/mutations.py"
        )
    path.write_text(text.replace(m.find, m.replace), encoding="utf-8", newline="\n")
    touch_includers(src, m.file)
    return original


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("ids", nargs="*", help="mutations to run (default: all)")
    ap.add_argument(
        "--work", type=Path, default=Path(tempfile.gettempdir()) / "anniaudio-mutations"
    )
    ap.add_argument("--list", action="store_true", help="list the mutations and exit")
    ap.add_argument(
        "--no-baseline", action="store_true", help="skip testing the unbroken engine first"
    )
    ap.add_argument("--part", default="1/1", help="only this part of them, for example 2/4")
    args = ap.parse_args()

    if args.list:
        for m in MUTATIONS:
            print(f"{m.id:32} {m.bug}" + (f"  [hole: {m.hole}]" if m.hole else ""))
        return 0
    unknown = set(args.ids) - {m.id for m in MUTATIONS}
    if unknown:
        print(f"unknown mutation(s): {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    chosen = part_of([m for m in MUTATIONS if not args.ids or m.id in args.ids], args.part)

    if not chosen:
        print(f"none of them is in part {args.part}", file=sys.stderr)
        return 2

    src, out = args.work / "src", args.work / "build"
    print(f"work folder: {args.work}")
    sync_sources(src)
    if any(m.file.startswith("src/") for m in chosen) and not imports_copy(src):
        print("the tests do not import the copied package; Python mutations would all survive")
        return 2
    programs = sorted({PROGRAMS[m.tests] for m in chosen if m.tests in PROGRAMS})

    if not args.no_baseline:
        ok, log = build(src, out, programs)
        if not ok:
            print(log[-3000:])
            print("the unbroken engine does not build")
            return 2
        for tests in dict.fromkeys(m.tests for m in chosen):
            passed, failed, log = run_tests(tests, out, src)
            if not passed:
                print(log[-3000:])
                print(f"the unbroken engine fails {' '.join(tests)}: {failed}; fix that first")
                return 2
        print("baseline: the unbroken engine passes every test used below")

    rows: list[tuple[Mutation, str, list[str]]] = []
    for m in chosen:
        t0 = time.monotonic()
        original = apply(src, m)
        try:
            # A mutation of the Python package needs no build.
            ok, log = (True, "") if m.file.startswith("src/") else build(src, out, programs)
            if not ok:
                result, failed = (
                    "does not build",
                    [log.strip().splitlines()[-1] if log.strip() else "?"],
                )
            else:
                passed, failed, log = run_tests(m.tests, out, src)
                result = "caught" if not passed else "SURVIVED"
                if passed and did_not_run(log):
                    result = "not checked"
        finally:
            (src / m.file).write_bytes(original.encode("utf-8"))
            touch_includers(src, m.file)
        if result == "caught":
            missing = [c for c in m.caught_by if not any(c in f for f in failed)]
            if missing:
                result = "caught (by other tests than expected)"
        rows.append((m, result, failed))
        print(f"{m.id:32} {result:10} {time.monotonic() - t0:5.0f} s  {', '.join(failed[:4])}")

    # Rebuild the unbroken engine, so the work folder ends in a clean state.
    build(src, out, programs)

    report = [
        "# Mutation check",
        "",
        "| Mutation | What breaks | Result | Caught by |",
        "|---|---|---|---|",
    ]
    for m, result, failed in rows:
        caught = ", ".join(f"`{f}`" for f in failed) if result.startswith("caught") else ""
        if result == "SURVIVED" and m.hole:
            caught = f"known hole: {m.hole}"
        report.append(f"| `{m.id}` | {m.bug} | {result} | {caught} |")
    (args.work / "mutation-report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"report: {args.work / 'mutation-report.md'}")
    if page := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(page).open("a", encoding="utf-8") as f:
            f.write("\n".join(report) + "\n")
    unchecked = [m.id for m, r, _ in rows if r == "not checked"]
    if unchecked:
        print(f"{len(unchecked)} not checked, their tests need a sound device: {unchecked}")

    holes = [m for m, r, _ in rows if r == "SURVIVED" and not m.hole]
    broken = [m for m, r, _ in rows if r == "does not build"]
    for m in holes:
        print(f"HOLE: {m.id} survived: no test notices '{m.bug}'")
    for m in broken:
        print(f"BROKEN: {m.id} does not build; update tools/mutations.py")
    return 1 if holes or broken or unchecked else 0


if __name__ == "__main__":
    sys.exit(main())
