<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Building and testing AnniAudio

## Toolchain

| Tool | Needed for |
|---|---|
| Windows 11 | everything (WASAPI process loopback needs Windows 10 2004+; developed on 11) |
| Visual Studio 2022 Build Tools, **Desktop development with C++** | the engine |
| Windows SDK (tested with 10.0.26100.0) | the engine |
| CMake 3.20+ | the engine |
| Python 3.11+ | the TUI, the checks and the test suites |
| Git with submodules | RNNoise is a submodule |
| .NET 10 SDK | the Loupedeck plugin only |
| Windows Driver Kit (WDK) | the virtual-cable driver only |

`dev_setup.bat` checks for all of these and installs what is missing with
winget (`dev_setup.bat -CheckOnly` only reports). See [DEV-SETUP.md](DEV-SETUP.md).

## Clone

AnniAudio's Python side depends on the shared [Anni](https://github.com/KoiNoYume7/Anni)
package, and the dev scripts use Anni's PowerShell modules. Both are expected in a
checkout **next to** this one (`..\Anni`):

```powershell
git clone https://github.com/KoiNoYume7/Anni
git clone -b dev --recurse-submodules https://github.com/KoiNoYume7/AnniAudio
```

If Anni lives somewhere else, set `ANNI_ROOT` to its folder; `anniaudio.bat`,
`dev_setup` and the driver scripts all honour it.

### RNNoise model data

The RNNoise weights are not in git. This downloads the model named in
`engine/third_party/rnnoise/model_version`, checks it and unpacks it (once):

```powershell
.\tools\rnnoise_model.ps1
```

## Engine

```powershell
cmake -B build -G "Visual Studio 17 2022" -A x64      # once
cmake --build build --config Release
```

This builds `anniaudio-engine.exe` (the mixer), `anniaudioctl.exe` (command-line
API client) and `anniaudio-unit-tests.exe` into `build\bin\Release\`. The version
comes from the `VERSION` file; CMake reconfigures on its own when it changes.

Our targets compile with `/W4 /WX`, so a warning fails the build.

Since 0.13.12 the compiler works on several files at once (`/MP`), and httplib and
nlohmann/json are a precompiled header of `audio_server`. A full build takes about
4 minutes on the user's laptop (i7-1355U, low priority), 11 before.

**A running mixer locks `anniaudio-engine.exe`.** The build then compiles but
fails to link with `LNK1104`. Stop the mixer first (`.\stop-mixer.bat`; it
autosaves, so nothing is lost), build, and start it again. While it is stopped,
a cable that is the Windows default and only works with the mixer (the mic path's
cable) is replaced by a real device; it comes back when the mixer starts.

### Engine commands

```powershell
.\build\bin\Release\anniaudio-engine.exe list                 # audio endpoints
.\build\bin\Release\anniaudio-engine.exe mixer <config.json>  # run a mixer
.\build\bin\Release\anniaudio-engine.exe watch [config.json]  # run it under the watchdog
.\build\bin\Release\anniaudio-engine.exe midi list            # MIDI diagnostics
.\build\bin\Release\anniaudio-engine.exe --version            # also: anniaudioctl --version
```

`mixer` options: `--port` (default 8850), `--headless` (no console; stop it with
`POST /api/shutdown`), `--log-file`, `--log-level`, `--no-windows-volume` (outputs
keep their own volume instead of following the Windows volume; sandboxes use it),
`--test-devices` (only devices that exist inside the engine; see `docs/TESTING.md`).

`watch` runs `mixer` (always `--headless`, the other options passed on) and keeps it
running: a crash, or no answer on `/api/health` for 15 s, restarts it after 1 s
(doubling up to 60 s while it keeps failing within a minute of starting). An engine
already answering on the port is followed instead of started; one watchdog per
port. A clean stop (`POST /api/shutdown`, Ctrl+C, the console closing) ends the
watchdog too. While the engine is down (5 s, or at once on a clean stop) the
watchdog makes a real device the Windows default where the default is a cable that
only works with the mixer: an output cable the mixer records, or a recording cable
it plays into (the mic path). The engine works the plan out (`defaultFallback` in
`/api/health`). When the engine answers again, the cable is made the default
again, but only if the default is still the device the watchdog chose. What was
changed is kept in `%LOCALAPPDATA%\AnniAudio\state\default-takeover-<port>.json`,
so a reboot in between is fine. `--no-fallback` leaves the defaults alone (the
tests use it); the watchdog logs to `%LOCALAPPDATA%\AnniAudio\logs\watchdog.log`
(`--watch-log`). `start-mixer.bat`, `install-autostart.bat` and the TUI's Engine
view run the mixer this way on `%APPDATA%\AnniAudio\mixers\main.json`.

### Crash reports

The engine and the watchdog write a report when they crash
(`%LOCALAPPDATA%\AnniAudio\crashes`, the newest 10 of each). The text names our functions
and lines only while the `.pdb` that was built with the `.exe` is beside it. For the
whole picture, open the `.dmp` in Visual Studio with that `.exe` and `.pdb`.

### POCs and manual harnesses

`engine/tests/` holds the Phase-0 proofs of concept and manual harnesses. They are
not built by default and no check runs them (the DSP tests replaced them in 0.13.11):

```powershell
cmake -B build -G "Visual Studio 17 2022" -A x64 -DBUILD_TESTS=ON
cmake --build build --config Release
```

| Binary | What it checks |
|---|---|
| `poc_eq.exe` | The first EQ experiment. Tests its own copy of the formulas, not the engine's EQ |
| `poc_rnnoise.exe` | The first RNNoise experiment. Tests the library, not the engine's use of it |
| `poc_hrtf.exe` | The engine's 3D audio; renders `hrtf_orbit_48k.wav` for a listening check |
| `poc_wasapi.exe` | Plays a 1 kHz sine and finds it again in loopback capture. **Plays audio.** |
| `test_input_processor.exe`, `test_new_pipeline.exe`, `test_mixer_matrix.exe` | Manual harnesses for one input, the input → bus → output path, and a whole mixer config. **Need real devices**; stop with Ctrl+C |

## Python package and TUI

`anniaudio.bat` creates `.venv` on first run and installs `..\Anni` and this
package into it, both editable. By hand:

```powershell
py -m venv .venv --system-site-packages
.venv\Scripts\python -m pip install -e ..\Anni -e .[dev]
```

## Checks

What the tests are for, their rules and the gaps: [TESTING.md](TESTING.md).
There are two sizes, on the command line and in the TUI's Checks view:

| | When | What |
|---|---|---|
| **Quick:** `.\anniaudio.bat check quick` (`c`) | while working, one to one and a half minutes | lint, engine build, unit and DSP tests, the fast API and TUI tests |
| **Full:** `.\anniaudio.bat check` (`a`) | before a commit, 5 to 8 minutes | everything |

After a change to the engine, both take as much longer as building it takes. The quick check
leaves out the GUI, the TUI's screens (`test_app.py`), the files with tests that need
the virtual cable, tests that wait on purpose, and those marked `@pytest.mark.slow`;
its result says so. The suites:

| Suite | What runs |
|---|---|
| `lint` | ruff (lint + format), mypy `--strict` on `src/`, licence headers, clang-format, `tests/test_project.py` and `tests/test_tools.py` |
| `build` | `cmake --build` of the engine, `anniaudioctl`, the unit and the DSP tests |
| `gui` | `dotnet build gui/AnniAudio.slnx`: the GUI, the shared C# client and its tests |
| `unit` | builds and runs `anniaudio-unit-tests.exe` |
| `dsp` | builds and runs `anniaudio-dsp-tests.exe`: the engine's own EQ, denoise and 3D code on known signals |
| `api` | `tests/api`: the control API against a sandbox mixer |
| `tui` | `tests/tui`: the API client and the TUI, driven by Textual's Pilot |
| `gui-tests` | `tests/gui`: the C# client and the GUI window (rendered off-screen) against a sandbox mixer |

The API and TUI tests run in parts at the same time (0.13.12), each with its own
sandbox mixer. Tests that need the virtual cable stay in one part, because they
share it. Which files go where: `parts` and `alone` in `src/anniaudio/checks.py`; a
new test file runs without being listed. A part that ends without a report fails.

A check says which tests did not run, and why ("19 not run: ..."; since 0.13.13).

A result is `ok`, `warn`, `FAIL`, `skip` or `BLKD` (blocked, 0.13.9): the
build could not finish because a running program holds its output (the mixer
running from `build\`, the GUI from its `bin\` folder): stop it and run the
check again, or build elsewhere. Blocked is not a pass: `check` still exits 1.

No plain pass on old programs (0.13.11): `unit` and `dsp` build what they run and
fail if that fails. `api` and `gui-tests` end in `warn` when the engine they ran is
older than its source (after a blocked build), `gui-tests` also when the GUI or the
C# client is older than its C# code. A change to only a layout (`.xaml`) or text
(`.resw`) file of the GUI is not noticed.

Builds alone: `.\anniaudio.bat build` (engine, GUI and plugin; or name
some), with progress; `build plugin --no-link` does not reload the plugin.
The TUI's Engine view does the same (`docs/TUI.md`, Developer zone).

Run one suite with `.\anniaudio.bat check unit` (or `lint`, `build`, `gui`, `dsp`,
`api`, `tui`, `gui-tests`). `python -m pytest` runs the Python suites directly; `ANNI_ENGINE` points
them at a different `anniaudio-engine.exe`.

**The tests never touch your live mixer or play sound.** Each one starts a
sandbox mixer on a free port with a temporary config, adds outputs muted at 0 %,
and shuts it down afterwards. Tests that need a render or capture device skip
themselves when there is none.

### C++ unit tests

`engine/tests/unit/` holds fast, device-free tests (ring buffer lag handling,
data paths and migration, API access and JSON helpers). `engine/tests/dsp/` holds the
same kind of tests for the sound code (EQ, denoise, 3D), as `anniaudio-dsp-tests.exe`:

```powershell
.\build\bin\Release\anniaudio-unit-tests.exe          # all tests
.\build\bin\Release\anniaudio-unit-tests.exe ring     # names containing "ring"
```

Add a test with `TEST_CASE("name") { CHECK(...); }` from `UnitTest.hpp` in a new
`test_*.cpp`, and list the file in `engine/tests/unit/CMakeLists.txt`.

### Formatting

- Python: `python -m ruff format .` (line length 100).
- C++: `python tools/clang_format.py --fix` (style in `.clang-format`; uses the
  clang-format that ships with the VS Build Tools, currently 19.1.5).
- Licence headers: `python tools/license_headers.py --fix`.

## Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request, on GitHub's
Windows machines, as jobs that run at the same time:

| Job | What |
|---|---|
| Lint | `check lint` (clang-format pinned to 19.1.5) |
| Engine | builds everything, runs the unit and DSP tests, hands the programs to the test jobs |
| Code analyzer | builds with Microsoft's `/analyze`; a finding in our own code fails |
| Loupedeck plugin | builds it against a stand-in for Logi's `PluginApi.dll` (`integrations/loupedeck/stub`) |
| API tests on test devices | `check api` again with `ANNI_TEST_DEVICES=1`: no sound device, two outputs at once |
| API tests, TUI tests, GUI and its tests | `check api`, `check tui`, `check gui gui-tests` on the engine from the Engine job |

The other test jobs install a virtual sound device first (VB-CABLE; GitHub's machines have
none), and every job lists on the run's page (Actions, the run, Summary) what did not run and why.
The cable can play only one output at a time, so the tests run one after another there
(`ANNI_TESTS_IN_TURN`), and those that need two outputs at once run only on the test
devices.

| Other workflow | When | What |
|---|---|---|
| `nightly.yml` | at night, or by hand | the mutation check, the tests on an engine that reports memory errors, half an hour of daily use, more random broken input, security notices for the bundled libraries |
| `codeql.yml` | every push, and Mondays | GitHub's security scan; findings in the Security tab |
| `dependabot.yml` | monthly | proposes updates of packages and actions as pull requests against `dev` |

GitHub starts timed runs, their "Run workflow" button and Dependabot only from the files
on the repository's **default branch**. That is `dev` since 2026-12-30. The night run
checks `dev` even if that changes. The driver is not built in CI (it needs the WDK).

## GUI

```powershell
dotnet build gui\AnniAudio.slnx -c Release
```

Needs the .NET 10 SDK; the Windows App SDK comes from NuGet on the first build.
The app lands in `gui\AnniAudio.Gui\bin\Release\net10.0-windows10.0.22621.0\win-x64\AnniAudio.exe`
(`.\anniaudio-gui.bat` starts it). See [GUI.md](GUI.md).

## Loupedeck plugin

```powershell
dotnet build integrations\loupedeck\src\AnniAudioMixerPlugin.csproj -c Release
```

Needs the .NET 10 SDK and an installed Logi Plugin Service (for `PluginApi.dll`).
It builds the shared client (`gui/AnniAudio.Client`) too and ships its dll
next to the plugin.
The post-build step registers the build with the service and hot-reloads it; add
`-p:LinkPlugin=false` to build without touching the service. See
[integrations/loupedeck/README.md](../integrations/loupedeck/README.md).

## Driver

The virtual-cable driver is a separate MSBuild project that needs the WDK. Its
build, signing and installation are described in
[driver/README.md](../driver/README.md).
