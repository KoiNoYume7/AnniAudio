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


"""The developer zone (0.13.7): processes, stopping a mixer with its
watchdog, builds, folders, the sandbox from the live config and the command
line. Mixers here are sandboxes or watchdogs on free ports with temporary
folders; port 8850 and the user's files are never used."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import httpx
import pytest
from helpers import outputs_to_test, test_cable, until

from anniaudio import checks, devtools, tempdirs
from anniaudio.__main__ import main
from anniaudio.app import AnniAudioApp
from anniaudio.devtools import BuildProgress, Proc
from anniaudio.paths import engine_path, repo_root
from anniaudio.sandbox import SandboxMixer, free_port, safe_copy_of_live

# -- builds ------------------------------------------------------------------------

MSBUILD = """\
  Checking Build System
  GroupBus.cpp
  OutputMixer.cpp
  audio_core.vcxproj -> C:\\b\\core\\Release\\audio_core.lib
C:\\VS\\Microsoft.CppBuild.targets(548,5): warning MSB8029: The Intermediate directory [x]
C:\\src\\engine\\core\\a.cpp(3,1): warning C4100: 'x': unreferenced parameter [y]
C:\\src\\engine\\third_party\\h.h(9,1): warning C4244: conversion [z]
  MixerCommand.cpp
C:\\src\\engine\\app\\MixerCommand.cpp(12,5): error C2065: 'y': undeclared identifier [w]
  anniaudio-engine.vcxproj -> C:\\b\\bin\\Release\\anniaudio-engine.exe
"""


def test_build_progress_from_msbuild_output():
    p = BuildProgress()
    for line in MSBUILD.splitlines():
        p.feed(line)
    assert p.compiled == 3
    assert p.projects_done == 2
    assert p.current == "anniaudio-engine.exe"
    assert p.errors == 1
    # MSBuild's notes and third-party warnings are not ours to count.
    assert p.warnings == 1
    assert p.describe().startswith("3 file(s) compiled · 2 project(s) done")


def test_a_build_blocked_by_a_running_program_says_so():
    hint = devtools.locked_hint("engine", "LINK : fatal error LNK1104: cannot open file")
    assert "mixer is running" in hint
    assert "quit it" in devtools.locked_hint("gui", "error MSB3027: Could not copy")
    assert devtools.locked_hint("engine", "error C2065: undeclared") == ""


def test_check_says_blocked_when_a_running_program_holds_the_build():
    """0.13.9: the running mixer or GUI holding its build output is "blocked",
    not "failed" (LNK1168 counted as a real error until then); a real error
    still fails."""

    def outcome(suite, text):
        step = checks.Step("build", [], repo_root())
        return suite.evaluate([checks.StepOutcome(step, 1, text)])

    link = r"LINK : fatal error LNK1168: cannot open C:\b\anniaudio-engine.exe for writing"
    r = outcome(checks.BuildMixer(), link)
    assert r.status == checks.BLOCKED and "mixer is running" in r.summary
    r = outcome(checks.BuildMixer(), link + "\nx.cpp(3): error C2065: 'y': undeclared identifier")
    assert r.status == checks.FAILED
    copy = r"C:\x\Microsoft.Common.targets(5,5): error MSB3027: Could not copy AnniAudio.dll"
    r = outcome(checks.BuildGui(), copy)
    assert r.status == checks.BLOCKED and "GUI is running" in r.summary
    r = outcome(checks.BuildGui(), r"C:\x\A.cs(1,1): error CS1002: ; expected")
    assert r.status == checks.FAILED


def test_a_check_never_passes_on_an_old_test_program(monkeypatch, tmp_path, capsys):
    """0.13.11: the DSP check ran the programs lying in the build folder, months
    older than the code. Now it builds them first; if that fails it fails, and
    the old program does not run."""
    ran = tmp_path / "it-ran"
    code = f"open({str(ran)!r}, 'w').close(); print('9 test(s), 0 failed')"
    old = checks.Step("old program", [sys.executable, "-c", code], tmp_path)
    broken = checks.Step(
        "build", [sys.executable, "-c", "print('eq.cpp(3): error C2065: x'); exit(1)"], tmp_path
    )
    for suite in (checks.UnitTests(), checks.DspTests()):
        monkeypatch.setattr(checks, "cmake_build", lambda targets: broken)
        first, second = suite.steps()
        assert first.required and suite.program in second.argv[0]

        monkeypatch.setattr(suite, "steps", lambda: [broken, old])
        monkeypatch.setattr(checks, "SUITES", [suite])
        assert checks.run_cli() == 1
        out = capsys.readouterr().out
        assert "does not build" in out and not ran.exists()


@pytest.mark.slow
async def test_the_checks_view_does_not_run_an_old_test_program(monkeypatch, tmp_path):
    """The same in the Checks view, which has its own loop over the steps."""
    from anniaudio.views.tests import ChecksView, SuiteRun

    ran = tmp_path / "it-ran"
    code = f"open({str(ran)!r}, 'w').close()"
    suite = checks.DspTests()
    steps = [
        checks.Step("build", [sys.executable, "-c", "exit(1)"], tmp_path, required=True),
        checks.Step("old program", [sys.executable, "-c", code], tmp_path),
    ]
    monkeypatch.setattr(suite, "steps", lambda: steps)
    app = AnniAudioApp(port=1)
    async with app.run_test():
        view = app.query_one(ChecksView)
        run = SuiteRun(suite)
        await view.run_one(run)
    assert run.status == checks.FAILED and not ran.exists()


def test_api_tests_on_an_old_engine_are_not_a_plain_pass(monkeypatch, tmp_path):
    """A mixer running from the build folder blocks the build; the tests then
    ran the engine from before, and passed as if it were today's."""
    xml = tmp_path / "junit.xml"
    xml.write_text('<testsuite><testcase classname="a" name="b"/></testsuite>', encoding="utf-8")
    step = checks.Step("pytest", [], repo_root(), artifact=xml)
    exe = tmp_path / "anniaudio-engine.exe"
    exe.touch()
    monkeypatch.setenv("ANNI_ENGINE", str(exe))
    ran = [checks.StepOutcome(step, 0, "")]
    assert checks.ApiTests().evaluate(ran).status == checks.PASSED
    os.utime(exe, (0, 0))
    r = checks.ApiTests().evaluate(ran)
    assert r.status == checks.WARNING and "older than the code" in r.summary


@pytest.mark.parametrize("suite_id", ["api", "tui", "gui-tests"])
def test_a_suite_in_parts_runs_every_test_file_once(suite_id, monkeypatch, tmp_path):
    """0.13.12: independent parts of a suite run at the same time. Each file
    belongs to exactly one part, and one nobody listed to the rest."""
    # steps() removes old reports: not those of a check that is running now.
    monkeypatch.setattr(checks.tempfile, "gettempdir", lambda: str(tmp_path))
    suite = checks.suite(suite_id)
    assert isinstance(suite, checks.PytestSuite)
    folder = suite.paths[0]
    steps = suite.steps()
    if isinstance(steps, str):
        pytest.skip(steps)
    named, ignored = [], []
    for step in steps:
        for a in step.argv:
            if a.startswith("--ignore="):
                ignored.append(a.removeprefix("--ignore="))
            elif a.startswith(folder + "/"):
                named.append(a)
    assert sorted(named) == sorted(ignored) and len(set(named)) == len(named)
    assert sum(folder in s.argv for s in steps) == 1, "one step runs everything not listed"
    for f in named:
        assert (repo_root() / f).exists(), f"{f} is listed but does not exist"
    assert len({s.artifact for s in steps}) == len(steps), "each part has its own report"


def test_steps_that_run_together():
    def step(name, together):
        return checks.Step(name, [], repo_root(), together=together)

    steps = [step("build", False), step("a", True), step("b", True), step("speed", False)]
    names = [[s.name for s in b] for b in checks.batches(steps)]
    assert names == [["build"], ["a", "b"], ["speed"]]


def test_a_part_without_a_report_is_a_failure(tmp_path):
    xml = tmp_path / "ok.xml"
    xml.write_text(
        '<testsuites><testsuite><testcase classname="t" name="ok"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    good = checks.StepOutcome(checks.Step("a", [], repo_root(), artifact=xml), 0, "")
    gone = checks.Step("b", [], repo_root(), artifact=tmp_path / "missing.xml")
    suite = checks.TuiTests()
    assert suite.evaluate([good, good]).summary == "2 passed"
    r = suite.evaluate([good, checks.StepOutcome(gone, 3, "crashed")])
    assert r.status == checks.FAILED and "crashed" in r.failures[0].detail


def test_gui_tests_on_an_old_gui_are_not_a_plain_pass(monkeypatch, tmp_path):
    """The same for a GUI that runs from its build folder: its build is blocked."""
    xml = tmp_path / "junit.xml"
    xml.write_text('<testsuite><testcase classname="a" name="b"/></testsuite>', encoding="utf-8")
    ran = [checks.StepOutcome(checks.Step("pytest", [], repo_root(), artifact=xml), 0, "")]
    for project in ("AnniAudio.Gui", "AnniAudio.Client", "AnniAudio.Client.Tests"):
        (tmp_path / "gui" / project / "obj").mkdir(parents=True)
        (tmp_path / "gui" / project / "Code.cs").touch()
    monkeypatch.setattr(checks, "repo_root", lambda: tmp_path)
    for name in ("anniaudio-engine.exe", "AnniAudio.dll", "AnniAudio.Client.dll", "Tests.dll"):
        (tmp_path / name).touch()
    generated = tmp_path / "gui" / "AnniAudio.Gui" / "obj" / "Made.g.cs"
    generated.touch()  # by the build itself: does not count
    os.utime(generated, (time.time() + 99, time.time() + 99))
    monkeypatch.setenv("ANNI_ENGINE", str(tmp_path / "anniaudio-engine.exe"))
    monkeypatch.setenv("ANNI_GUI", str(tmp_path / "AnniAudio.exe"))
    monkeypatch.setattr("anniaudio.paths.client_tests_path", lambda: tmp_path / "Tests.exe")
    assert checks.GuiTests().evaluate(ran).status == checks.PASSED
    for name in ("AnniAudio.dll", "AnniAudio.Client.dll", "Tests.dll"):
        os.utime(tmp_path / name, (0, 0))
        r = checks.GuiTests().evaluate(ran)
        assert r.status == checks.WARNING and "GUI older than the code" in r.summary, name
        os.utime(tmp_path / name)


def test_the_plugin_build_links_only_when_asked():
    linked = devtools.BuildPlugin(link=True).steps()
    unlinked = devtools.BuildPlugin(link=False).steps()
    if isinstance(linked, str):
        pytest.skip(linked)
    assert isinstance(unlinked, list)
    assert "-p:LinkPlugin=false" not in linked[0].argv
    assert "-p:LinkPlugin=false" in unlinked[0].argv
    assert linked[0].argv[2].endswith("AnniAudioMixerPlugin.csproj")


# -- the quick and the full check (0.13.13) -------------------------------------------


def test_the_quick_check_is_a_smaller_full_check(monkeypatch, tmp_path):
    """It runs nothing the full check does not, never the cable or the GUI, and
    the full check leaves out nothing."""
    monkeypatch.setattr(checks.tempfile, "gettempdir", lambda: str(tmp_path))
    ids = [s.id for s in checks.QUICK]
    assert ids == [s.id for s in checks.SUITES if s.id in ids]
    assert not {"gui", "gui-tests"} & set(ids)
    for sid in ("api", "tui"):
        quick = next(s for s in checks.QUICK if s.id == sid).steps()
        full = checks.suite(sid).steps()
        if isinstance(quick, str) or isinstance(full, str):
            pytest.skip(str(quick))
        assert {s.name for s in quick} < {s.name for s in full}
        assert all(s.argv[-2:] == ["-m", "not slow"] for s in quick)
        assert not any("not slow" in s.argv for s in full)
        assert not any("test_single_cable.py" in a for s in quick for a in s.argv[3:4])


@pytest.mark.parametrize("ci", [False, True])
def test_a_check_that_could_not_run_is_not_ok(monkeypatch, capsys, ci):
    """0.13.13: without its tools a suite is skipped, and `check api` was green
    without a single test. Only a check of everything on a PC may go on."""
    not_run = checks.SuiteResult(checks.SKIPPED, "mixer not built")
    fine = checks.SuiteResult(checks.PASSED, "fine")
    monkeypatch.setattr(checks, "run_suite", lambda s, *_: not_run if s.id == "api" else fine)
    monkeypatch.delenv("CI", raising=False)
    if ci:
        monkeypatch.setenv("CI", "true")
    assert checks.run_cli(["api"]) == 1
    assert checks.run_cli(["unit", "api"]) == 1
    assert checks.run_cli(["unit"]) == 0
    capsys.readouterr()
    assert checks.run_cli([]) == (1 if ci else 0)
    verdict = capsys.readouterr().out.splitlines()[-1]
    assert ("not ok: API tests" if ci else "ok, but not checked: API tests") in verdict


def test_lint_without_a_tool_is_not_ok(monkeypatch, capsys):
    """Lint only warned: `check lint` was green without mypy, also in CI."""
    monkeypatch.delenv("CI", raising=False)
    lint = next(s for s in checks.SUITES if s.id == "lint")
    step = checks.Step("mypy", [], repo_root())
    result = lint.evaluate([checks.StepOutcome(step, 1, "No module named mypy")])
    assert (result.status, result.not_run) == (checks.WARNING, ["mypy not installed"])
    monkeypatch.setattr(checks, "run_suite", lambda *_: result)
    assert checks.run_cli(["lint"]) == 1
    monkeypatch.setattr(
        checks, "run_suite", lambda *_: checks.SuiteResult(checks.WARNING, "2 warning(s)")
    )
    assert checks.run_cli(["lint"]) == 0  # an ordinary warning is no failure


def only_look_in(folder):
    """pytest looks at everything in the folders above, too: here %TEMP%, where the
    folders of other tests disappear at any moment, which ends its search."""
    return f"--confcutdir={folder}"


@pytest.mark.parametrize(
    "code",
    [
        "import time\n\n\ndef test_waits_forever():\n    time.sleep(60)\n",
        "import asyncio\n\n\nasync def test_waits_forever():\n    await asyncio.Event().wait()\n",
    ],
    ids=["thread", "async"],
)
def test_a_test_that_hangs_ends_and_is_named(tmp_path, code):
    """0.13.13: a hanging test blocked its check for good (in CI until the job was
    ended after 25 minutes, without a word about which test it was)."""
    (tmp_path / "test_stuck.py").write_text(
        "def test_fine():\n    pass\n\n\n" + code, encoding="utf-8"
    )

    class Stuck(checks.PytestSuite):
        id = "stuck"
        paths = (str(tmp_path),)

    suite = Stuck()
    (step,) = suite.steps()
    step.argv += ["-c", str(repo_root() / "pyproject.toml"), "-o", "faulthandler_timeout=5"]
    step.argv.append(only_look_in(tmp_path))
    result = suite.evaluate([checks._run_step(step)])
    assert result.status == checks.FAILED
    name = result.failures[0].name
    assert name.endswith("test_stuck.py::test_waits_forever hangs"), name


def test_a_test_run_takes_its_programs_with_it(tmp_path):
    """0.13.13: a run ended in the middle left its engines behind. They kept the
    engine's file (the next build fails) and the sound device busy."""
    (tmp_path / "conftest.py").write_text(
        (repo_root() / "tests" / "conftest.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    pid = tmp_path / "pid"
    (tmp_path / "test_leaves.py").write_text(
        "import os, subprocess, sys, pathlib\n\n\ndef test_ends_at_once():\n"
        "    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"    pathlib.Path({str(pid)!r}).write_text(str(p.pid))\n"
        "    os._exit(1)\n",
        encoding="utf-8",
    )
    argv = [
        sys.executable,
        "-m",
        "pytest",
        str(tmp_path),
        "-c",
        str(repo_root() / "pyproject.toml"),
        only_look_in(tmp_path),
    ]
    subprocess.run(argv, cwd=repo_root(), capture_output=True, timeout=60)
    child = int(pid.read_text())
    deadline = time.monotonic() + 5
    while not gone([child]) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert gone([child])


def test_a_failure_with_any_character_is_printed(tmp_path):
    """0.13.13: written to a file or a CI log, Python on Windows uses an old code
    page, and one arrow in a failure's text ended the check without its report."""
    code = (
        "from anniaudio import checks\n"
        "arrow = checks.Failure('x', 'a \\u2192 b')\n"
        "bad = checks.SuiteResult(checks.FAILED, '1 failed', [arrow])\n"
        "checks.run_suite = lambda *_: bad\n"
        "raise SystemExit(checks.run_cli(['unit']))\n"
    )
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env["PYTHONPATH"] = str(repo_root() / "src")
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, timeout=60)
    assert r.returncode == 1, r.stderr.decode(errors="replace")
    assert "a \u2192 b" in r.stdout.decode("utf-8")


def test_a_failed_project_test_is_named():
    """0.13.13: each line of pytest's output counted as a finding of its own."""
    lint = next(s for s in checks.SUITES if s.id == "lint")
    out = "..F..  [100%]\n=== FAILURES ===\nE   assert 1 == 2\n"
    out += "FAILED tests/test_project.py::test_x - assert 1 == 2\n1 failed, 4 passed in 0.5s\n"
    step = checks.Step("project tests", [], repo_root())
    result = lint.evaluate([checks.StepOutcome(step, 1, out)])
    assert result.status == checks.FAILED
    assert [f.name for f in result.failures] == ["project tests: tests/test_project.py::test_x"]


def test_suites_that_run_together():
    """Two suites never build in the same folder at the same time."""

    def order(suites, build):
        todo, done, out = list(suites), {}, []
        while todo:
            now = checks.next_suites(todo, done)
            todo = todo[len(now) :]
            out.append([s.id for s in now])
            done |= {s.id: checks.PASSED for s in now} | ({"build": build} if out else {})
        return out

    tests = ["unit", "dsp", "api", "tui"]
    assert order(checks.QUICK, checks.PASSED) == [["lint", "build"], tests]
    alone = [["unit"], ["dsp"], ["api"], ["tui"]]
    assert order(checks.QUICK, checks.BLOCKED) == [["lint", "build"], *alone]
    full = [["lint", "build"], ["gui"], ["unit", "dsp"], ["api"], ["tui"], ["gui-tests"]]
    assert order(checks.SUITES, checks.PASSED) == full


def test_a_test_program_is_built_unless_this_run_just_did(monkeypatch, tmp_path):
    build = checks.Step("build", [], tmp_path, required=True)
    monkeypatch.setattr(checks, "cmake_build", lambda targets: build)
    unit = checks.UnitTests()
    for done in ({}, {"build": checks.FAILED}, {"build": checks.BLOCKED}, {"lint": checks.PASSED}):
        assert len(checks.steps_for(unit, done)) == 2, done
    (only,) = checks.steps_for(unit, {"build": checks.PASSED})
    r = unit.evaluate([checks.StepOutcome(only, 0, "9 test(s), 0 failed")])
    assert r.status == checks.PASSED and r.summary == "9 test(s), 0 failed"
    r = unit.evaluate([checks.StepOutcome(only, 1, "FAIL x\n9 test(s), 1 failed")])
    assert r.status == checks.FAILED


def test_the_check_says_what_did_not_run_and_why(monkeypatch, tmp_path, capsys):
    """Until 0.13.13 a green check only gave a number: 185 tests that never ran
    in CI for want of a sound device looked like nothing."""
    xml = tmp_path / "ok.xml"
    skipped = '<testcase classname="t" name="{}"><skipped message="no {}"/></testcase>'
    cases = "".join(skipped.format(n, m) for n, m in (("a", "mic"), ("b", "cable"), ("c", "cable")))
    xml.write_text(f'<testsuite><testcase name="ok"/>{cases}</testsuite>', encoding="utf-8")
    suite = checks.TuiTests()
    step = checks.Step("a", [sys.executable, "-c", ""], tmp_path, artifact=xml)
    monkeypatch.setattr(suite, "steps", lambda: [step])
    monkeypatch.setattr(checks, "SUITES", [suite])
    page = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(page))
    assert checks.run_cli() == 0
    out = capsys.readouterr().out
    assert "1 passed, 3 skipped" in out and "2 not run: no cable" in out
    text = page.read_text(encoding="utf-8")
    assert "3 tests did not run" in text and "2 × no cable" in text and "1 × no mic" in text


async def test_the_checks_view_runs_the_quick_check(monkeypatch, tmp_path):
    from anniaudio.views.tests import ChecksView

    ran = []

    def fake(self):
        ran.append((self.id, self.quick))
        return [checks.Step("x", [sys.executable, "-c", ""], tmp_path)]

    for s in checks.QUICK:
        monkeypatch.setattr(type(s), "steps", fake)
        monkeypatch.setattr(
            type(s), "evaluate", lambda self, _: checks.SuiteResult(checks.PASSED, "fine")
        )
    app = AnniAudioApp(port=1, start_view="tests")
    async with app.run_test(size=(140, 40)) as pilot:
        view = app.query_one(ChecksView)
        await until(pilot, lambda: app.focused is not None)  # the app focuses the view
        await pilot.press("c")
        await until(
            pilot,
            lambda: all(view.runs[s.id].status == checks.PASSED for s in checks.QUICK),
            timeout=30,
        )
        assert view.runs["gui-tests"].status == checks.PENDING
    assert sorted(i for i, _ in ran) == sorted(s.id for s in checks.QUICK)
    assert dict(ran)["api"] and dict(ran)["tui"]


# -- folders -----------------------------------------------------------------------


def test_folders_follow_the_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("ANNIAUDIO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ANNIAUDIO_DATA_DIR", str(tmp_path / "data"))
    f = devtools.folders()
    assert f["config"] == tmp_path / "cfg"
    assert f["logs"] == tmp_path / "data" / "logs"
    assert f["repo"] == repo_root()
    opened: list[str] = []
    assert "does not exist" in devtools.open_folder(f["logs"], opened.append)
    assert opened == []
    (tmp_path / "cfg").mkdir()
    assert devtools.open_folder(f["config"], opened.append).startswith("opened")
    assert opened == [str(tmp_path / "cfg")]


# -- processes ---------------------------------------------------------------------


def test_processes_know_their_parents():
    me = next(p for p in devtools.processes() if p.pid == os.getpid())
    assert me.ppid == os.getppid()
    assert me.exe.lower().startswith("python")


def test_watchdog_of():
    procs = [
        Proc(10, 1, "anniaudio-engine.exe"),  # a watchdog
        Proc(11, 10, "anniaudio-engine.exe"),  # its engine
        Proc(12, 5, "anniaudio-engine.exe"),  # an engine started alone
        Proc(5, 1, "python.exe"),
    ]
    assert devtools.watchdog_of(11, procs) == procs[0]
    assert devtools.watchdog_of(12, procs) is None
    assert devtools.watchdog_of(99, procs) is None


class Watched:
    """`anniaudio-engine watch` on a free port with an empty temporary config:
    no devices, --no-fallback (the Windows defaults are never touched)."""

    def __init__(self) -> None:
        self.port = free_port()
        self.dir = tempdirs.make("devtools")
        cfg = self.dir / "config" / "mixers" / "watch.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"inputs": [], "groups": [], "outputs": []}))
        self.proc = subprocess.Popen(
            [
                str(engine_path()),
                "watch",
                str(cfg),
                "--port",
                str(self.port),
                "--headless",
                "--no-windows-volume",
                "--no-default-changes",
                "--no-fallback",
                "--log-file",
                str(self.dir / "mixer.log"),
            ],
            cwd=self.dir,
            env=os.environ
            | {
                "ANNI_ROOT": str(repo_root()),
                "ANNIAUDIO_CONFIG_DIR": str(self.dir / "config"),
                "ANNIAUDIO_DATA_DIR": str(self.dir / "data"),
            },
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )

    def close(self) -> None:
        for pid in {p.pid for p in devtools.processes() if p.ppid == self.proc.pid} | {
            self.proc.pid
        }:
            devtools.kill(pid)
        tempdirs.remove(self.dir)


@pytest.fixture
def watched():
    w = Watched()
    try:
        assert devtools.wait_up(w.port, 15), "the watched engine did not start"
        yield w
    finally:
        w.close()


def gone(pids: list[int]) -> bool:
    alive = {p.pid for p in devtools.processes()}
    return not any(p in alive for p in pids)


def test_status_names_the_engine_and_its_watchdog(watched):
    st = devtools.mixer_status(watched.port)
    assert st.watchdog == watched.proc.pid
    assert st.pid and st.pid != st.watchdog
    assert f"watchdog pid {st.watchdog}" in st.describe()


def test_stop_ends_the_watchdog_too(watched):
    st = devtools.mixer_status(watched.port)
    lines: list[str] = []
    assert devtools.stop_mixer(watched.port, 10, lines.append)
    assert gone([st.pid, st.watchdog]), lines
    assert watched.proc.wait(5) == 0, "the watchdog did not end cleanly"


@pytest.mark.slow
def test_a_forced_stop_is_not_undone_by_the_watchdog(watched):
    """Before 0.13.7 a stop that had to kill ended the engine alone; the
    watchdog took that for a crash and started it again."""
    st = devtools.mixer_status(watched.port)
    assert devtools.stop_mixer(watched.port, 0.5, lambda _: None, graceful=False)
    deadline = time.monotonic() + 4  # the watchdog restarts a crash after 1 s
    while time.monotonic() < deadline:
        assert devtools.health(watched.port) is None, "the mixer came back"
        time.sleep(0.25)
    assert gone([st.pid, st.watchdog])


def test_stop_leaves_other_engines_alone(sandbox, watched):
    devtools.stop_mixer(watched.port, 10, lambda _: None)
    assert devtools.health(sandbox.port) is not None


def test_stop_with_nothing_running_is_fine():
    lines: list[str] = []
    assert devtools.stop_mixer(free_port(), 1, lines.append)
    assert "nothing to stop" in lines[0]


# -- sandbox from the live config --------------------------------------------------

LIVE = {
    "controlPort": 8850,
    "bindAddress": "0.0.0.0",
    "apiKey": "secret",
    "allowedOrigins": ["http://localhost:5199"],
    "running": True,
    "inputs": [],
    "groups": [
        {
            "id": 1,
            "name": "Music",
            "volume": 70,
            "inputIds": [],
            "outputIds": ["zz AnniAudio unplugged test speakers"],
        }
    ],
    "outputs": [
        {
            "name": "zz AnniAudio unplugged test speakers",
            "master": 80,
            "muted": False,
            "windowsVolume": True,
            "latencyMs": 0,
        }
    ],
    "singleCable": {
        "device": "Line 1 (Virtual Audio Cable)",
        "defaultGroup": "Music",
        "restoreDefault": "Speakers",
    },
    "micPath": {"group": "Mic", "output": "Line 2", "capture": "Line 2", "restoreDefault": ""},
}


def test_safe_copy_of_live():
    out, notes = safe_copy_of_live(LIVE)
    o = out["outputs"][0]
    assert o["muted"] and o["master"] == 0 and not o["windowsVolume"] and o["latencyMs"] == 200
    assert out["singleCable"]["device"] == "" and out["micPath"]["group"] == ""
    for key in ("controlPort", "bindAddress", "apiKey", "allowedOrigins", "running"):
        assert key not in out
    assert out["groups"] == LIVE["groups"]
    assert LIVE["outputs"][0]["master"] == 80, "the live config itself is not changed"
    assert len(notes) == 3


def test_a_sandbox_from_the_live_config_starts_safe(tmp_path, monkeypatch):
    live = tmp_path / "AnniAudio" / "mixers" / "main.json"
    live.parent.mkdir(parents=True)
    live.write_text(json.dumps(LIVE), encoding="utf-8")
    (tmp_path / "AnniAudio" / "scenes").mkdir()
    (tmp_path / "AnniAudio" / "scenes" / "quiet.json").write_text("{}", encoding="utf-8")
    before = live.read_bytes()
    sb, notes = SandboxMixer.from_live(live)
    with sb:
        st = httpx.get(sb.base_url + "/api/state", timeout=5).json()  # no API key needed
        o = st["outputs"][0]
        assert o["muted"] and round(o["master"]) == 0 and not o["windowsVolume"]
        assert [g["name"] for g in st["groups"]] == ["Music"]
        sc = httpx.get(sb.base_url + "/api/single-cable", timeout=5).json()
        assert not sc["enabled"]
        assert (sb.scenes_dir / "quiet.json").exists()
        assert sb.port != 8850
    assert live.read_bytes() == before, "the live config was written"
    assert any("scenes copied" in n for n in notes)


# -- the command line --------------------------------------------------------------


def cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "anniaudio", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        cwd=repo_root(),
        env=os.environ | {"PYTHONIOENCODING": "utf-8"},
    )


@pytest.mark.slow
def test_cli_engine_status_on_a_free_port():
    r = cli("engine", "status", "--port", str(free_port()))
    assert r.returncode == 0 and "no mixer answers" in r.stdout


@pytest.mark.slow
def test_cli_engine_status_names_the_watchdog(watched):
    r = cli("engine", "status", "--port", str(watched.port))
    assert f"watchdog pid {watched.proc.pid}" in r.stdout


@pytest.mark.slow
def test_cli_stop(watched):
    """`engine stop` ends the mixer and its watchdog. (`engine start` is never
    run by a test: it starts the user's own mixer from their main.json.)"""
    r = cli("engine", "stop", "--port", str(watched.port))
    assert r.returncode == 0, r.stdout + r.stderr
    assert devtools.health(watched.port) is None


def test_cli_rejects_unknown_things(capsys):
    """In this process: starting Python five times took 15 s."""
    with pytest.raises(SystemExit) as stopped:
        main(["engine", "bogus"])
    assert stopped.value.code == 2
    assert main(["build", "bogus"]) == 2
    assert main(["folder", "bogus"]) == 2
    assert main(["check", "bogus"]) == 2  # until 0.13.13: nothing ran, exit code 0
    capsys.readouterr()
    assert main(["folder"]) == 0
    out = capsys.readouterr().out
    assert "config" in out and "logs" in out


# -- which devices the tests may use ------------------------------------------------

LINES = [f"Line {n} (Virtual Audio Cable)" for n in (1, 2, 3)]
REAL = "Speakers (Logitech G560)"
# One cable for all apps, and a group routed by hand into the cable that is the mic.
BY_HAND = {
    "singleCable": {"device": LINES[0]},
    "micPath": {"group": "", "output": ""},
    "outputs": [
        {"name": "Automatic output", "device": REAL},
        {"name": REAL, "device": REAL},
        {"name": LINES[1], "device": LINES[1]},
    ],
}


@pytest.mark.parametrize("mixer", ["running", "stopped", "wants a key"])
def test_tests_leave_the_live_cables_alone(mixer, monkeypatch, tmp_path):
    """Without the mic path set, the live mic cable counted as free: tests played
    (silence) into it and changed its Windows volume."""
    monkeypatch.delenv("ANNI_TEST_CABLE", raising=False)
    monkeypatch.setenv("ANNIAUDIO_CONFIG_DIR", str(tmp_path))
    config = BY_HAND | {"outputs": [REAL, LINES[1]]}  # the oldest form: just names
    (tmp_path / "mixers").mkdir()
    (tmp_path / "mixers" / "main.json").write_text(json.dumps(config), encoding="utf-8")

    def get(url, **_):
        if mixer == "stopped":
            raise httpx.ConnectError("no mixer runs")
        if mixer == "wants a key":
            return httpx.Response(401, json={"error": "missing or wrong API key"})
        return httpx.Response(200, json=BY_HAND)

    monkeypatch.setattr("anniaudio.sandbox.httpx.get", get)
    endpoints = [
        {"name": name, "isRender": True, "isDefault": name == LINES[0]}
        for name in (LINES[1], LINES[0], LINES[2], REAL)
    ]
    assert test_cable(endpoints) == (LINES[2], "")
    assert outputs_to_test(endpoints) == [REAL, LINES[2]]
    taken, why = test_cable([e for e in endpoints if e["name"] != LINES[2]])
    assert taken == "" and "in use by the live mixer" in why


def test_the_other_side_of_a_live_cable_is_not_free(monkeypatch):
    """VB-CABLE has two playback sides that are one device."""
    sides = ["CABLE Input (VB-Audio Virtual Cable)", "CABLE In 16 Ch (VB-Audio Virtual Cable)"]
    live = {"singleCable": {"device": sides[0]}}
    monkeypatch.delenv("ANNI_TEST_CABLE", raising=False)
    monkeypatch.setattr(
        "anniaudio.sandbox.httpx.get", lambda url, **_: httpx.Response(200, json=live)
    )
    endpoints = [{"name": n, "isRender": True, "isDefault": False} for n in sides]
    assert test_cable(endpoints)[0] == ""
    assert outputs_to_test(endpoints) == []
