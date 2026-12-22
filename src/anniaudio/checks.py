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


@dataclass
class StepOutcome:
    step: Step
    returncode: int
    output: str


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


class BuildMixer(Suite):
    id = "build"
    name = "Build mixer"
    description = "cmake --build (engine, anniaudioctl, unit tests, test helper; Release)"

    def steps(self) -> list[Step] | str:
        b = build_dir()
        if not (b / "CMakeCache.txt").exists():
            return f'no CMake build in {b} (run: cmake -B build -G "Visual Studio 17 2022" -A x64)'
        return [
            Step(
                "cmake --build",
                [
                    "cmake",
                    "--build",
                    str(b),
                    "--config",
                    "Release",
                    "--target",
                    "anniaudio-engine",
                    "--target",
                    "anniaudioctl",
                    "--target",
                    "anniaudio-unit-tests",
                    "--target",
                    "anniaudio-silent-player",
                    "--parallel",
                ],
                repo_root(),
            )
        ]

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        o = outcomes[0]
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


class UnitTests(Suite):
    id = "unit"
    name = "Unit tests"
    description = "engine unit tests: ring buffer latency, data paths, API validation, EQ"

    def steps(self) -> list[Step] | str:
        exe = _release_exe("anniaudio-unit-tests")
        if not exe.exists():
            return "not built: anniaudio-unit-tests (run the build suite first)"
        return [Step("anniaudio-unit-tests", [str(exe)], repo_root())]

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        result = super().evaluate(outcomes)
        if result.status == FAILED:
            for f, o in zip(
                result.failures, [o for o in outcomes if o.returncode != 0], strict=False
            ):
                fails = [ln for ln in o.output.splitlines() if "FAIL" in ln or "failed" in ln]
                if fails:
                    f.detail = "\n".join(fails)
        elif result.status != SKIPPED and outcomes:
            last = [ln for ln in outcomes[-1].output.splitlines() if "test(s)" in ln]
            if last:
                result.summary = last[-1].strip()
        return result


class DspChecks(Suite):
    id = "dsp"
    name = "DSP checks"
    description = "EQ, RNNoise and HRTF verification programs (offline, no audio devices)"

    def steps(self) -> list[Step] | str:
        exes = {n: _release_exe(n) for n in ("poc_eq", "poc_rnnoise", "poc_hrtf")}
        missing = [n for n, p in exes.items() if not p.exists()]
        if missing:
            return (
                f"not built: {', '.join(missing)} "
                "(configure with -DBUILD_TESTS=ON, then build those targets)"
            )
        root = repo_root()
        tmp = Path(tempfile.gettempdir()) / "anniaudio-hrtf-check.wav"
        return [
            Step("poc_eq", [str(exes["poc_eq"])], root),
            Step("poc_rnnoise", [str(exes["poc_rnnoise"])], root),
            Step(
                "poc_hrtf",
                [str(exes["poc_hrtf"]), str(root / "assets" / "hrtf" / "mit_kemar.sofa"), str(tmp)],
                root,
            ),
        ]

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        result = super().evaluate(outcomes)
        if result.status == FAILED:
            for f, o in zip(
                result.failures, [o for o in outcomes if o.returncode != 0], strict=False
            ):
                fails = [ln for ln in o.output.splitlines() if "FAIL" in ln]
                if fails:
                    f.detail = "\n".join(fails)
        return result


class PytestSuite(Suite):
    paths: tuple[str, ...] = ()

    def steps(self) -> list[Step]:
        root = repo_root()
        xml = Path(tempfile.gettempdir()) / f"anniaudio-{self.id}-junit.xml"
        xml.unlink(missing_ok=True)
        env = {"PYTHONIOENCODING": "utf-8"}
        return [
            Step(
                "pytest",
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    *self.paths,
                    "-q",
                    "--color=no",
                    "-p",
                    "no:cacheprovider",
                    f"--junitxml={xml}",
                ],
                root,
                env,
                xml,
            )
        ]

    def evaluate(self, outcomes: list[StepOutcome]) -> SuiteResult:
        o = outcomes[0]
        if "No module named pytest" in o.output:
            return SuiteResult(SKIPPED, "pytest not installed (pip install -e .[dev])")
        xml = o.step.artifact
        if not xml or not xml.exists():
            return SuiteResult(
                FAILED, "pytest produced no report", [Failure("pytest", _tail(o.output))]
            )
        return parse_junit(xml, o)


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


class ApiTests(PytestSuite):
    id = "api"
    name = "API tests"
    description = "control API against a sandbox mixer (muted, separate port; live mixer untouched)"
    paths = ("tests/api",)

    def steps(self) -> list[Step] | str:  # type: ignore[override]
        from .paths import engine_path

        exe = engine_path()
        if not exe.exists():
            return f"mixer not built ({exe})"
        steps = super().steps()
        steps[0].env["ANNI_ENGINE"] = str(exe)
        return steps


class TuiTests(PytestSuite):
    id = "tui"
    name = "TUI tests"
    description = "Python client and Textual app tests"
    paths = ("tests/tui",)


class GuiTests(ApiTests):
    id = "gui-tests"
    name = "GUI tests"
    description = "GUI window (rendered off-screen) and the C# client against a sandbox mixer"
    paths = ("tests/gui",)


SUITES: list[Suite] = [
    PythonLint(),
    BuildMixer(),
    BuildGui(),
    UnitTests(),
    DspChecks(),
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
            for st in steps:
                p = subprocess.run(
                    st.argv,
                    cwd=st.cwd,
                    env=step_env(st),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                outcomes.append(StepOutcome(st, p.returncode, p.stdout + p.stderr))
                if verbose:
                    print(p.stdout + p.stderr)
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
