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

"""Project checks: what the Tests tab and `python -m anniaudio check` run.

Each Suite expands to one or more Steps (a command line). After the steps run,
the suite turns their exit codes and output into a SuiteResult with
per-test failures where the tool provides them (pytest via JUnit XML).
Nothing here touches the live mixer: API tests run against a sandbox.

Two selections: the quick check (`QUICK`, about a minute, while working) and the
full one (`SUITES`, before a commit, and in CI). Quick leaves out the GUI, the
tests marked `slow` and those that need the test cable.
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from anni.console import ensure_utf8_output

from .paths import build_dir, repo_root

PASSED, FAILED, WARNING, SKIPPED, RUNNING, PENDING, CANCELLED = (
    "passed",
    "failed",
    "warning",
    "skipped",
    "running",
    "pending",
    "cancelled",
)
# Could not be checked because something in the way, not because the code is
# wrong: a build whose output a running program holds (0.13.9; until then a
# running mixer or GUI made the build checks look failed).
BLOCKED = "blocked"

# A build output in use: the linker (LNK1104 cannot open, LNK1168 cannot open
# for writing) or MSBuild's copy (MSB3021/3026/3027).
LOCKED = re.compile(r"\b(LNK1104|LNK1168|MSB3021|MSB3026|MSB3027)\b")


def locked_only(errors: list[str]) -> bool:
    """Every error is an output in use (and there is at least one)."""
    return bool(errors) and all(LOCKED.search(e) for e in errors)


@dataclass
class Step:
    name: str
    argv: list[str]
    cwd: Path
    env: dict[str, str] = field(default_factory=dict)
    artifact: Path | None = None  # e.g. a JUnit XML file the step writes
    required: bool = False  # when it fails, the suite's later steps do not run
    together: bool = False  # runs at the same time as its neighbours that say so too


@dataclass
class StepOutcome:
    step: Step
    returncode: int
    output: str


def batches(steps: list[Step]) -> list[list[Step]]:
    """The steps in order, those that run at the same time in one list."""
    out: list[list[Step]] = []
    for s in steps:
        if s.together and out and out[-1][-1].together:
            out[-1].append(s)
        else:
            out.append([s])
    return out


@dataclass
class Failure:
    name: str
    detail: str


@dataclass
class SuiteResult:
    status: str
    summary: str
    failures: list[Failure] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    skips: dict[str, int] = field(default_factory=dict)  # why tests did not run: how many
    not_run: list[str] = field(default_factory=list)  # steps that could not run at all


class Suite:
    id = ""
    name = ""
    description = ""
    quick = False  # the quick check's smaller variant

    def steps(self) -> list[Step] | str:
        """The commands to run, or a string explaining why the suite is skipped."""
        raise NotImplementedError

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        failed = [o for o in outcomes if o.returncode != 0]
        if not failed:
            return SuiteResult(PASSED, f"{len(outcomes)} step(s) ok")
        return SuiteResult(
            FAILED,
            f"{len(failed)} of {len(outcomes)} step(s) failed",
            [Failure(o.step.name, _tail(o.output)) for o in failed],
        )


def _tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.rstrip().splitlines()[-lines:])


def _release_exe(name: str) -> Path:
    return build_dir() / "bin" / "Release" / f"{name}.exe"


class PythonLint(Suite):
    id = "lint"
    name = "Lint"
    description = "ruff, mypy --strict, licence headers, clang-format, project files and tools"

    #: Each step and the module it needs; a missing module is a warning, not a failure.
    TOOLS: ClassVar[dict[str, str]] = {
        "ruff check": "ruff",
        "ruff format": "ruff",
        "mypy": "mypy",
        "project tests": "pytest",
    }

    def steps(self) -> list[Step]:
        root = repo_root()
        tools = root / "tools"
        py = sys.executable
        return [
            Step(
                "ruff check", [py, "-m", "ruff", "check", "--output-format", "concise", "."], root
            ),
            Step("ruff format", [py, "-m", "ruff", "format", "--check", "."], root),
            Step("mypy", [py, "-m", "mypy"], root),
            Step("licence headers", [py, str(tools / "license_headers.py"), "--check"], root),
            Step("clang-format", [py, str(tools / "clang_format.py"), "--check"], root),
            Step(
                "project tests",
                [
                    *(py, "-m", "pytest", "-q", "--color=no", "-p", "no:cacheprovider"),
                    *("tests/test_project.py", "tests/test_tools.py"),
                ],
                root,
            ),
        ]

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        failures: list[Failure] = []
        notes: list[str] = []
        for o in outcomes:
            name = o.step.name
            module = self.TOOLS.get(name)
            if module and f"No module named {module}" in o.output:
                notes.append(f"{module} not installed")
                continue
            if name == "clang-format" and o.returncode == 2:
                notes.append("clang-format not found")
                continue
            if o.returncode == 0:
                continue
            if name == "project tests":  # pytest names the failed tests at the end
                bad = re.findall(r"^(?:FAILED|ERROR) (\S+)", o.output, re.M)
                failures += [Failure(f"{name}: {b}", _tail(o.output)) for b in bad or ["pytest"]]
                continue
            lines = [ln for ln in o.output.splitlines() if ln.strip()]
            # "path:line:col: message" (ruff, mypy) or "path: message" (headers, format)
            issues = [
                ln
                for ln in lines
                if re.match(r"^[^\s:]+(:\d+)*:? ", ln)
                and not ln.startswith(("Found ", "Success", "would reformat", "All checks"))
            ]
            if name == "ruff format":
                issues = [ln for ln in lines if ln.startswith("Would reformat")]
            failures += [Failure(f"{name}: {ln.split(': ', 1)[0]}", ln) for ln in issues] or [
                Failure(name, _tail(o.output))
            ]
        if failures:
            return SuiteResult(FAILED, f"{len(failures)} issue(s)", failures)
        summary = "no issues" + (f" ({', '.join(notes)})" if notes else "")
        return SuiteResult(WARNING if notes else PASSED, summary, not_run=notes)


def cmake_build(targets: list[str]) -> Step | str:
    """The step that builds these targets, or why there is none."""
    b = build_dir()
    if not (b / "CMakeCache.txt").exists():
        return f'no CMake build in {b} (run: cmake -B build -G "Visual Studio 17 2022" -A x64)'
    argv = ["cmake", "--build", str(b), "--config", "Release"]
    for t in targets:
        argv += ["--target", t]
    return Step("cmake --build", [*argv, "--parallel"], repo_root())


def evaluate_build(o: StepOutcome) -> SuiteResult:
    errors = sorted(
        {
            re.sub(r"\s*\[[^\]]*\]$", "", ln.strip())
            for ln in o.output.splitlines()
            if re.search(r": (fatal )?error [A-Z]+\d+", ln)
        }
    )
    compile_errors = [e for e in errors if not LOCKED.search(e)]
    warnings = {
        ln.strip()
        for ln in o.output.splitlines()
        if re.search(r": warning C\d+", ln) and "third_party" not in ln
    }
    if o.returncode == 0:
        return SuiteResult(
            WARNING if warnings else PASSED,
            f"built ({len(warnings)} warning(s))" if warnings else "built cleanly",
            [Failure("warning", w) for w in sorted(warnings)],
        )
    if locked_only(errors):
        return SuiteResult(
            BLOCKED,
            "compiled, but anniaudio-engine.exe is in use (the mixer is running from this "
            "build): stop it to link, or build elsewhere",
        )
    return SuiteResult(
        FAILED,
        f"{len(compile_errors)} error(s)",
        [Failure(e.split("(")[0].split("\\")[-1] or "error", e) for e in compile_errors]
        or [Failure("cmake", _tail(o.output))],
    )


class BuildMixer(Suite):
    id = "build"
    name = "Build mixer"
    description = "cmake --build (engine, anniaudioctl, unit and DSP tests, test helper; Release)"
    # One target for all of them (engine/CMakeLists.txt): each one named here
    # starts MSBuild again.
    TARGETS: ClassVar[list[str]] = ["anniaudio-checked"]

    def steps(self) -> list[Step] | str:
        step = cmake_build(self.TARGETS)
        return step if isinstance(step, str) else [step]

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        return evaluate_build(outcomes[0])


class BuildGui(Suite):
    id = "gui"
    name = "Build GUI"
    description = "dotnet build gui/AnniAudio.slnx (WinUI 3 GUI, shared C# client and its tests)"

    def steps(self) -> list[Step] | str:
        import shutil

        if not shutil.which("dotnet"):
            return "dotnet not found (install the .NET 10 SDK)"
        root = repo_root()
        return [
            Step(
                "dotnet build",
                [
                    "dotnet",
                    "build",
                    str(root / "gui" / "AnniAudio.slnx"),
                    "-c",
                    "Release",
                    "-nologo",
                ],
                root,
                {"DOTNET_CLI_TELEMETRY_OPTOUT": "1"},
            )
        ]

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        o = outcomes[0]
        lines = {re.sub(r"\s*\[[^\]]*\]$", "", ln.strip()) for ln in o.output.splitlines()}
        errors = sorted(ln for ln in lines if re.search(r": (\w+ )?error \w+\d+", ln))
        warnings = sorted(ln for ln in lines if re.search(r": (\w+ )?warning \w+\d+", ln))
        if o.returncode == 0:
            return SuiteResult(
                WARNING if warnings else PASSED,
                f"built ({len(warnings)} warning(s))" if warnings else "built cleanly",
                [Failure("warning", w) for w in warnings],
            )
        if locked_only(errors):
            return SuiteResult(
                BLOCKED,
                "its files are in use (the GUI is running from this build): quit it to build",
            )
        return SuiteResult(
            FAILED,
            f"{len(errors)} error(s)",
            [Failure(e.split("(")[0].split("\\")[-1] or "error", e) for e in errors]
            or [Failure("dotnet build", _tail(o.output))],
        )


class CppTests(Suite):
    """A C++ test program, always built first: a green result is about today's
    code or there is none. Until 0.13.11 the DSP check ran whatever program was
    lying in the build folder, and was green on code that was months old."""

    program = ""

    def steps(self) -> list[Step] | str:
        build = cmake_build([self.program])
        if isinstance(build, str):
            return build
        build.required = True
        return [build, Step(self.program, [str(_release_exe(self.program))], repo_root())]

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        if outcomes[0].step.required:  # not when "Build mixer" just built it
            built = evaluate_build(outcomes[0])
            if built.status in (FAILED, BLOCKED):
                return SuiteResult(FAILED, f"does not build: {built.summary}", built.failures)
        ran = outcomes[-1]
        lines = ran.output.splitlines()
        summary = next((ln.strip() for ln in reversed(lines) if "test(s)" in ln), "no result")
        if ran.returncode == 0:
            return SuiteResult(PASSED, summary)
        fails = [ln for ln in lines if "FAIL" in ln or "failed" in ln]
        detail = "\n".join(fails) or _tail(ran.output)
        return SuiteResult(FAILED, summary, [Failure(self.program, detail)])


class UnitTests(CppTests):
    id = "unit"
    name = "Unit tests"
    description = "engine unit tests: ring buffer latency, data paths, API validation and access"
    program = "anniaudio-unit-tests"


class DspTests(CppTests):
    id = "dsp"
    name = "DSP tests"
    description = "the engine's EQ, denoise and 3D code on known signals (offline, no audio)"
    program = "anniaudio-dsp-tests"


class PytestSuite(Suite):
    """Tests in `paths`. The files in `parts` run at the same time as the rest,
    each part in its own process with its own sandbox mixer. Whatever is in no
    part belongs to the rest, so a new test file is never left out. Files that
    need the same device (the test cable) stay in one part; those in `alone`
    use short fixed waits that a busy PC could upset, and run last, on their own.
    The quick check leaves out `alone`, the `slow_parts` and tests marked slow."""

    paths: tuple[str, ...] = ()
    parts: ClassVar[dict[str, tuple[str, ...]]] = {}
    slow_parts: tuple[str, ...] = ()
    alone: tuple[str, ...] = ()
    left_out = ""  # what the quick check does not run, in words

    def __init__(self, quick: bool = False) -> None:
        self.quick = quick

    def _pytest(self, name: str, args: list[str], together: bool) -> Step:
        xml = Path(tempfile.gettempdir()) / f"anniaudio-{self.id}-{name}-junit.xml"
        xml.unlink(missing_ok=True)
        # -v names each test before it runs: the last one named is the one that hangs.
        argv = [sys.executable, "-m", "pytest", *args, "-v", "--color=no"]
        argv += ["-p", "no:cacheprovider", f"--junitxml={xml}"]
        if self.quick:
            argv += ["-m", "not slow"]
        env = {"PYTHONIOENCODING": "utf-8"}
        return Step(f"pytest ({name})", argv, repo_root(), env, xml, together=together)

    def steps(self) -> list[Step] | str:
        def files(names: tuple[str, ...]) -> list[str]:
            return [f"{self.paths[0]}/{n}" for n in names]

        listed = [f for names in self.parts.values() for f in files(names)] + files(self.alone)
        rest = [*self.paths, *(f"--ignore={f}" for f in listed)]
        # CI's virtual sound device plays one output at a time: no parts at once.
        together = not os.environ.get("ANNI_TESTS_IN_TURN")
        steps = [
            self._pytest(n, files(names), together)
            for n, names in self.parts.items()
            if not (self.quick and n in self.slow_parts)
        ]
        steps.append(self._pytest("rest" if listed else "all", rest, together))
        if self.alone and not self.quick:
            steps.append(self._pytest("alone", files(self.alone), False))
        return steps

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        failures: list[Failure] = []
        skips: Counter[str] = Counter()
        for o in outcomes:
            if "No module named pytest" in o.output:
                return SuiteResult(SKIPPED, "pytest not installed (pip install -e .[dev])")
            xml = o.step.artifact
            if xml and xml.exists():
                part = parse_junit(xml, o)
            else:
                # The run ended early. A test that hangs is ended by faulthandler
                # (pyproject.toml), which adds where it was, innermost first.
                before, hung, where = o.output.partition("Timeout (")
                named = re.findall(r"^\S+\.py::.+", before, re.M)
                if hung and named:
                    problem = Failure(f"{named[-1].strip()} hangs", (hung + where)[:1500])
                else:
                    problem = Failure(o.step.name, _tail(o.output))
                part = SuiteResult(FAILED, "pytest produced no report", [problem])
            if part.status == FAILED and not part.counts.get("failed"):
                counts["failed"] += 1  # it broke without a failed test: never green
            for k, n in part.counts.items():
                counts[k] += n
            failures += part.failures
            skips.update(part.skips)
        summary = ", ".join(f"{n} {k}" for k, n in counts.items() if n or k == "passed")
        if self.quick:
            summary += f" (quick: without {self.left_out})"
        status = FAILED if counts["failed"] else PASSED if counts["passed"] else SKIPPED
        return SuiteResult(status, summary, failures, counts, dict(skips.most_common()))


def parse_junit(xml: Path, outcome: StepOutcome) -> SuiteResult:
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    failures: list[Failure] = []
    skips: Counter[str] = Counter()
    root = ET.parse(xml).getroot()
    for case in root.iter("testcase"):
        name = f"{case.get('classname', '').split('.')[-1]}::{case.get('name')}"
        bad = case.find("failure") if case.find("failure") is not None else case.find("error")
        if bad is not None:
            counts["failed"] += 1
            failures.append(Failure(name, (bad.get("message") or "") + "\n\n" + (bad.text or "")))
        elif (skipped := case.find("skipped")) is not None:
            counts["skipped"] += 1
            skips[skipped.get("message") or "no reason given"] += 1
        else:
            counts["passed"] += 1
    summary = f"{counts['passed']} passed"
    if counts["failed"]:
        summary += f", {counts['failed']} failed"
    if counts["skipped"]:
        summary += f", {counts['skipped']} skipped"
    if counts["failed"] or (outcome.returncode not in (0, 5) and not failures):
        if not failures:
            failures.append(Failure("pytest", _tail(outcome.output)))
        return SuiteResult(FAILED, summary, failures, counts, dict(skips))
    status = PASSED if counts["passed"] else SKIPPED
    return SuiteResult(status, summary, failures, counts, dict(skips))


def _older(program: Path, sources: Iterable[Path]) -> bool:
    newest = max((f.stat().st_mtime for f in sources), default=0.0)
    return program.exists() and program.stat().st_mtime < newest


def engine_is_older_than_its_code() -> bool:
    """The engine the tests start was built before the newest engine source:
    a blocked build (the mixer runs from it) leaves the old one in place."""
    from .paths import engine_path

    engine = repo_root() / "engine"
    sources: list[Path] = []
    for part in ("app", "core", "dsp", "server", "third_party"):
        sources += [
            f for f in (engine / part).rglob("*") if f.suffix in (".c", ".h", ".cpp", ".hpp")
        ]
    return _older(engine_path(), sources)


def gui_is_older_than_its_code() -> bool:
    """The same for the GUI and the C# client (their C# code; a change to only
    a layout or text file does not show here). Each project's own dll counts:
    the others stay as they are when it changes."""
    from .paths import client_tests_path, gui_path

    gui = repo_root() / "gui"
    programs = (
        (gui_path().with_suffix(".dll"), "AnniAudio.Gui"),
        (gui_path().with_name("AnniAudio.Client.dll"), "AnniAudio.Client"),
        (client_tests_path().with_suffix(".dll"), "AnniAudio.Client.Tests"),
    )
    for dll, project in programs:
        code = (
            f
            for f in (gui / project).rglob("*.cs")
            if not {"bin", "obj"} & set(f.relative_to(gui / project).parts)
        )
        if _older(dll, code):
            return True
    return False


class ApiTests(PytestSuite):
    id = "api"
    name = "API tests"
    description = "control API against a sandbox mixer (muted, separate port; live mixer untouched)"
    paths = ("tests/api",)
    parts: ClassVar[dict[str, tuple[str, ...]]] = {
        "cable": (
            "test_auto_output.py",
            "test_everyday.py",
            "test_levels.py",
            "test_mic_path.py",
            "test_single_cable.py",
            "test_windows_volume.py",
        ),
        "over time": ("test_over_time.py", "test_watchdog.py"),
        "requests": (
            "test_access.py",
            "test_app_inputs.py",
            "test_robustness.py",
            "test_streams.py",
        ),
        # These bring their own devices, which exist only in the engine.
        "sound": ("test_signals.py", "test_broken_input.py"),
        "crashes and daily use": ("test_crash_reports.py", "test_soak.py"),
    }
    slow_parts: tuple[str, ...] = ("cable", "over time", "crashes and daily use")
    left_out = "the files with cable tests, tests over time and of crashes, slow tests"

    def steps(self) -> list[Step] | str:
        from .paths import engine_path

        exe = engine_path()
        if not exe.exists():
            return f"mixer not built ({exe})"
        steps = super().steps()
        for step in steps if isinstance(steps, list) else []:
            step.env["ANNI_ENGINE"] = str(exe)
        return steps

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        result = super().evaluate(outcomes)
        if result.status == PASSED and engine_is_older_than_its_code():
            result.status = WARNING
            result.summary += ", but on an engine older than the code: build the mixer, then again"
        return result


class TuiTests(PytestSuite):
    id = "tui"
    name = "TUI tests"
    description = "Python client and Textual app tests"
    paths = ("tests/tui",)
    parts: ClassVar[dict[str, tuple[str, ...]]] = {"app": ("test_app.py",)}
    slow_parts = ("app",)
    left_out = "the app's screens, slow tests"
    alone = ("test_speed.py",)


class GuiTests(ApiTests):
    id = "gui-tests"
    name = "GUI tests"
    description = "GUI window (rendered off-screen) and the C# client against a sandbox mixer"
    paths = ("tests/gui",)
    parts: ClassVar[dict[str, tuple[str, ...]]] = {}
    slow_parts = ()

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        result = super().evaluate(outcomes)
        if result.status == PASSED and gui_is_older_than_its_code():
            result.status = WARNING
            result.summary += ", but on a GUI older than the code: build the GUI, then again"
        return result


SUITES: list[Suite] = [
    PythonLint(),
    BuildMixer(),
    BuildGui(),
    UnitTests(),
    DspTests(),
    ApiTests(),
    TuiTests(),
    GuiTests(),
]


QUICK: list[Suite] = [
    PythonLint(),
    BuildMixer(),
    UnitTests(),
    DspTests(),
    ApiTests(quick=True),
    TuiTests(quick=True),
]

# Neighbours that may run at the same time. The full check keeps the API and
# TUI tests apart: their parts already keep the PC busy.
TOGETHER = (("lint", "build"), ("unit", "dsp"))
TOGETHER_QUICK = (("lint", "build"), ("unit", "dsp", "api", "tui"))


def suite(suite_id: str) -> Suite:
    return next(s for s in SUITES if s.id == suite_id)


def built(done: Mapping[str, str]) -> bool:
    """The check "Build mixer" went through earlier in this run (`done`: suite id to status)."""
    return done.get("build") in (PASSED, WARNING)


def next_suites(todo: list[Suite], done: Mapping[str, str]) -> list[Suite]:
    """The suites at the front of `todo` that run now, at the same time."""
    first = todo[0]
    groups = TOGETHER_QUICK if any(s.quick for s in todo) else TOGETHER
    group = next((g for g in groups if first.id in g), (first.id,))
    if "unit" in group and not built(done):
        return [first]  # each builds its own program: never two builds in one folder
    out: list[Suite] = []
    for s in todo:
        if s.id not in group:
            break
        out.append(s)
    return out


def steps_for(s: Suite, done: Mapping[str, str]) -> list[Step] | str:
    """The suite's steps, without building again what this run has just built."""
    steps = s.steps()
    if isinstance(s, CppTests) and isinstance(steps, list) and built(done):
        return [st for st in steps if not st.required]
    return steps


def step_env(step: Step) -> dict[str, str]:
    return os.environ | step.env


# -- command-line runner (`python -m anniaudio check`) --------------------

ICONS = {PASSED: "ok  ", FAILED: "FAIL", WARNING: "warn", SKIPPED: "skip", BLOCKED: "BLKD"}


def _run_step(st: Step) -> StepOutcome:
    p = subprocess.run(
        st.argv,
        cwd=st.cwd,
        env=step_env(st),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return StepOutcome(st, p.returncode, p.stdout + p.stderr)


def run_suite(s: Suite, done: Mapping[str, str], verbose: bool = False) -> SuiteResult:
    steps = steps_for(s, done)
    if isinstance(steps, str):
        return SuiteResult(SKIPPED, steps)
    outcomes: list[StepOutcome] = []
    for batch in batches(steps):
        with ThreadPoolExecutor(len(batch)) as pool:
            ran = list(pool.map(_run_step, batch))
        outcomes += ran
        if verbose:
            print("".join(o.output for o in ran))
        if any(o.step.required and o.returncode != 0 for o in ran):
            break
    return s.evaluate(outcomes)


def summary_markdown(results: list[tuple[Suite, SuiteResult, float]]) -> str:
    """The results as a page for a CI run: what failed, and what did not run and why."""
    lines = ["| Check | Result | Details | Time |", "|---|---|---|---|"]
    lines += [f"| {s.name} | {r.status} | {r.summary} | {t:.0f} s |" for s, r, t in results]
    for s, r, _ in results:
        if r.status == FAILED:
            lines += ["", f"### {s.name}: failed", ""]
            for f in r.failures[:20]:
                text = f.detail.strip().replace("`" * 3, "'" * 3)[-6000:]
                lines += [f"<details><summary>{html.escape(f.name)}</summary>", ""]
                lines += ["```text", text, "```", "", "</details>", ""]
        if r.skips:
            lines += ["", f"### {s.name}: {sum(r.skips.values())} tests did not run", ""]
            lines += [f"- {n} × {reason}" for reason, n in r.skips.items()]
    return "\n".join(lines) + "\n\n"


def run_cli(ids: list[str] | None = None, verbose: bool = False) -> int:
    """`check`: everything; `check quick`; or the suites named."""
    ensure_utf8_output()  # a failure's text may hold any character
    ids = ids or []
    quick = ids == ["quick"]
    unknown = [] if quick else sorted(set(ids) - {s.id for s in SUITES})
    if unknown:
        names = ", ".join(s.id for s in SUITES)
        print(f"unknown check(s): {', '.join(unknown)} (quick, or any of: {names})")
        return 2
    todo = list(QUICK) if quick else [s for s in SUITES if not ids or s.id in ids]
    done: dict[str, str] = {}
    results: list[tuple[Suite, SuiteResult, float]] = []
    start = time.monotonic()
    # Without its tools a suite cannot run. In a check of everything on a PC that
    # is a note; asked for by name, or in CI, it is a check that did not happen.
    must_run = bool(ids and not quick) or bool(os.environ.get("CI"))

    def timed(s: Suite) -> tuple[Suite, SuiteResult, float]:
        t0 = time.monotonic()
        return s, run_suite(s, done, verbose), time.monotonic() - t0

    while todo:
        now = next_suites(todo, done)
        todo = todo[len(now) :]
        with ThreadPoolExecutor(len(now)) as pool:
            for s, result, took in pool.map(timed, now):
                results.append((s, result, took))
                icon = ICONS.get(result.status, result.status)
                print(f"[{icon}] {s.name:<12} {result.summary}  ({took:.1f}s)", flush=True)
                for f in result.failures[:20] if result.status == FAILED else []:
                    print(f"       - {f.name}")
                    # Whoever reads a CI log cannot run the test again to see the rest.
                    for line in f.detail.strip().splitlines()[: 80 if os.environ.get("CI") else 8]:
                        print(f"           {line}")
                for reason, n in result.skips.items():
                    print(f"       {n} not run: {reason}")
        done |= {s.id: r.status for s, r, _ in results}
    skipped = [s.name for s, r, _ in results if r.status == SKIPPED or r.not_run]
    bad = [s.name for s, r, _ in results if r.status in (FAILED, BLOCKED)]
    if must_run:
        bad += skipped
    if len(results) > 1:
        verdict = f"not ok: {', '.join(bad)}" if bad else "ok"
        if skipped and not must_run:
            verdict += f", but not checked: {', '.join(skipped)}"
        print(f"{'quick check' if quick else 'check'}: {verdict} ({time.monotonic() - start:.0f}s)")
    if page := os.environ.get("GITHUB_STEP_SUMMARY"):  # shown on the run's page
        with Path(page).open("a", encoding="utf-8") as out:
            out.write(summary_markdown(results))
    return 1 if bad else 0  # blocked was not checked either
