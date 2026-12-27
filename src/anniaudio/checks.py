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
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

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


class Suite:
    id = ""
    name = ""
    description = ""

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
    description = "ruff (lint + format), mypy --strict, licence headers, clang-format"

    #: Each step and the module it needs; a missing module is a warning, not a failure.
    TOOLS: ClassVar[dict[str, str]] = {"ruff check": "ruff", "ruff format": "ruff", "mypy": "mypy"}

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
        return SuiteResult(WARNING if notes else PASSED, summary)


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
    TARGETS: ClassVar[list[str]] = [
        "anniaudio-engine",
        "anniaudioctl",
        "anniaudio-unit-tests",
        "anniaudio-dsp-tests",
        "anniaudio-silent-player",
    ]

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
        built = evaluate_build(outcomes[0])
        if built.status in (FAILED, BLOCKED):
            return SuiteResult(FAILED, f"does not build: {built.summary}", built.failures)
        lines = outcomes[1].output.splitlines()
        summary = next((ln.strip() for ln in reversed(lines) if "test(s)" in ln), "no result")
        if outcomes[1].returncode == 0:
            return SuiteResult(PASSED, summary)
        fails = [ln for ln in lines if "FAIL" in ln or "failed" in ln]
        detail = "\n".join(fails) or _tail(outcomes[1].output)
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
    use short fixed waits that a busy PC could upset, and run last, on their own."""

    paths: tuple[str, ...] = ()
    parts: ClassVar[dict[str, tuple[str, ...]]] = {}
    alone: tuple[str, ...] = ()

    def _pytest(self, name: str, args: list[str], together: bool) -> Step:
        xml = Path(tempfile.gettempdir()) / f"anniaudio-{self.id}-{name}-junit.xml"
        xml.unlink(missing_ok=True)
        argv = [sys.executable, "-m", "pytest", *args, "-q", "--color=no"]
        argv += ["-p", "no:cacheprovider", f"--junitxml={xml}"]
        env = {"PYTHONIOENCODING": "utf-8"}
        return Step(f"pytest ({name})", argv, repo_root(), env, xml, together=together)

    def steps(self) -> list[Step] | str:
        def files(names: tuple[str, ...]) -> list[str]:
            return [f"{self.paths[0]}/{n}" for n in names]

        listed = [f for names in self.parts.values() for f in files(names)] + files(self.alone)
        rest = [*self.paths, *(f"--ignore={f}" for f in listed)]
        steps = [self._pytest(n, files(names), True) for n, names in self.parts.items()]
        steps.append(self._pytest("rest" if listed else "all", rest, True))
        if self.alone:
            steps.append(self._pytest("alone", files(self.alone), False))
        return steps

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        failures: list[Failure] = []
        for o in outcomes:
            if "No module named pytest" in o.output:
                return SuiteResult(SKIPPED, "pytest not installed (pip install -e .[dev])")
            xml = o.step.artifact
            if xml and xml.exists():
                part = parse_junit(xml, o)
            else:
                problem = Failure(o.step.name, _tail(o.output))
                part = SuiteResult(FAILED, "pytest produced no report", [problem])
            if part.status == FAILED and not part.counts.get("failed"):
                counts["failed"] += 1  # it broke without a failed test: never green
            for k, n in part.counts.items():
                counts[k] += n
            failures += part.failures
        summary = ", ".join(f"{n} {k}" for k, n in counts.items() if n or k == "passed")
        if counts["failed"]:
            return SuiteResult(FAILED, summary, failures, counts)
        return SuiteResult(PASSED if counts["passed"] else SKIPPED, summary, failures, counts)


def parse_junit(xml: Path, outcome: StepOutcome) -> SuiteResult:
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    failures: list[Failure] = []
    root = ET.parse(xml).getroot()
    for case in root.iter("testcase"):
        name = f"{case.get('classname', '').split('.')[-1]}::{case.get('name')}"
        bad = case.find("failure") if case.find("failure") is not None else case.find("error")
        if bad is not None:
            counts["failed"] += 1
            failures.append(Failure(name, (bad.get("message") or "") + "\n\n" + (bad.text or "")))
        elif case.find("skipped") is not None:
            counts["skipped"] += 1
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
        return SuiteResult(FAILED, summary, failures, counts)
    return SuiteResult(PASSED if counts["passed"] else SKIPPED, summary, failures, counts)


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
    }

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
    alone = ("test_speed.py",)


class GuiTests(ApiTests):
    id = "gui-tests"
    name = "GUI tests"
    description = "GUI window (rendered off-screen) and the C# client against a sandbox mixer"
    paths = ("tests/gui",)
    parts: ClassVar[dict[str, tuple[str, ...]]] = {}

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


def suite(suite_id: str) -> Suite:
    return next(s for s in SUITES if s.id == suite_id)


def step_env(step: Step) -> dict[str, str]:
    return os.environ | step.env


# -- command-line runner (`python -m anniaudio check`) --------------------


def run_cli(ids: list[str] | None = None, verbose: bool = False) -> int:
    import subprocess
    import time
    from concurrent.futures import ThreadPoolExecutor

    def run(st: Step) -> StepOutcome:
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

    selected = [s for s in SUITES if not ids or s.id in ids]
    worst = 0
    icons = {PASSED: "ok  ", FAILED: "FAIL", WARNING: "warn", SKIPPED: "skip", BLOCKED: "BLKD"}
    for s in selected:
        t0 = time.monotonic()
        steps = s.steps()
        if isinstance(steps, str):
            result = SuiteResult(SKIPPED, steps)
        else:
            outcomes = []
            for batch in batches(steps):
                with ThreadPoolExecutor(len(batch)) as pool:
                    done = list(pool.map(run, batch))
                outcomes += done
                if verbose:
                    print("".join(o.output for o in done))
                if any(o.step.required and o.returncode != 0 for o in done):
                    break
            result = s.evaluate(outcomes)
        print(
            f"[{icons.get(result.status, result.status)}] {s.name:<12} {result.summary}  "
            f"({time.monotonic() - t0:.1f}s)"
        )
        for f in result.failures[:20]:
            if result.status == FAILED:
                print(f"       - {f.name}")
                for line in f.detail.strip().splitlines()[:8]:
                    print(f"           {line}")
        if result.status in (FAILED, BLOCKED):
            worst = 1  # blocked was not checked either
    return worst
