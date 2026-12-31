<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# CLAUDE.md

Operating manual for AnniAudio. Read this before changing anything.

## What this is

A system-wide audio suite for Windows 11. The part under active development is the
**mixer**: a live routing matrix (inputs → groups → outputs; apps reach it
through one virtual cable in one-cable mode), DSP (RNNoise + EQ + HRTF
spatialization), per-output send gains, scenes, and a REST+SSE control API. Clients drive that API: the WinUI 3 GUI (`gui/`, simple
mode), the Textual TUI (`src/anniaudio/`, mixer + dev tools), a Loupedeck C# plugin,
and any HTTP client. Default branch of work: `dev`.

## Versions, licence, ownership

- **Versioning:** SemVer, single source `VERSION`; history in `CHANGELOG.md`; policy in
  `docs/VERSIONING.md`. Work happens in versions: finish one, then stop and hand it to
  the user for review. **The user commits and tags; never commit yourself.**
- **Licence:** GPL-3.0-or-later, owned by KoiNoYume7. **Every file we create gets the
  copyright header** (`python tools/license_headers.py --fix`; the lint check and
  `tests/test_project.py` enforce it). `driver/` is MS-PL (derived from Microsoft's
  sysvad sample) and keeps both notices. Never put our header on `engine/third_party/`.

## Layout

| Path | What |
|---|---|
| `engine/` | C++ mixer: `app/` (exe entry), `core/`, `server/` (control API), `dsp/`, `cli/`, `tests/` (`unit/` + POCs), `third_party/` (vendored) |
| `src/anniaudio/` | Python package: Textual TUI, API client, sandbox, checks |
| `gui/` | WinUI 3 GUI (`AnniAudio.Gui`), shared C# API client (`AnniAudio.Client`) and its tests; `AnniAudio.slnx` |
| `tests/` | pytest: `api/` (sandbox mixer), `tui/` (client + Pilot), `gui/` (C# client + GUI window), `test_project.py` |
| `integrations/loupedeck/` | Loupedeck / Logi Actions C# plugin (.NET 10) |
| `.github/workflows/` | `ci.yml` (every push), `nightly.yml` (mutations, memory errors, bundled libraries), `codeql.yml` |
| `driver/` | Virtual cable WDM driver (MS-PL; signed single cable needed for the tester alpha, full driver after 1.0) and its `tools/`, `certs/` |
| `config/`, `assets/`, `docs/`, `tools/` | Configs, HRTF data, documentation, repo maintenance scripts |

## Architecture (mixer)

Audio flows one way: **inputs → groups → outputs**.

- `engine/core/InputProcessor.cpp` (`audio_core` lib) — one instance **per input**.
  Captures a device or application loopback, runs the capture-side DSP chain
  (`NoiseSuppressor`, `EqChain`, optional HRTF spatialization), and writes the
  processed 48 kHz stereo interleaved result to a `MultiReaderRingBuffer`.
- `engine/core/GroupBus.cpp` — one instance per **(group, output)** pair. Mixes the
  processed inputs of a group, applies the group volume/mute, and performs channel
  conversion (stereo to mono or vice versa, if needed). It does not resample; the
  mixer runs at a fixed 48 kHz. It is driven from the `OutputMixer` render callback,
  so each output has its own read cursor and send gain.
- `engine/core/OutputMixer.cpp` — one instance **per output**. WASAPI render endpoint;
  sums the `GroupBus` signals feeding it, applies master volume/mute, and writes to
  the device. It renders at a fixed 48 kHz float format and relies on
  `AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM` for device format conversion. Latency is
  measured from Windows' timestamps: each input's `SampleClock` (in `audio_utils.hpp`)
  maps ring positions to recording times, and the output's play position gives
  `pathMs`. The sound test (`runSoundTest`, `dsp/sweep_finder.cpp`) plays a chirp and
  times it with a mic: it **makes a sound**, so tests never run it (only its refusals).
- `engine/core/AudioMixerMatrix*.cpp` — orchestrates the above (split in 0.13.4:
  routes and state in `AudioMixerMatrix.cpp`, `_config` load/save/autosave,
  `_devices` the maintenance pass, `_modes` single-cable and mic path, `_soundtest`;
  shared inside in `AudioMixerMatrixImpl.hpp`). Holds `inputs`,
  `groups`, `outputs`, and the `groupBuses` map. A group's effective volume into an
  output = `group.volume × outputGains[output]`. Structural changes are guarded by
  one `mtx`; `maybeAutosave()` writes after every mutation. A maintenance thread
  (`maintainDevices()`, every 2 s) re-opens lost or missing devices with back-off
  (5 s doubling to 60 s), opening them **without** holding `mtx`; a missing output stays in the config as status `offline`
  (unplugged is normal: logged once at info, retries at debug; `error` is for real failures).
  Thread and lock rules: `docs/ARCHITECTURE.md` ("Who owns what"); keep them when
  you touch the engine. Each output reports `mixingGroups`; tests check it equals
  the groups routed there.
- `GroupBus` reads each source through a `DriftReader` (`engine/core/DriftReader.cpp`):
  a PI controller plus a 32-tap sinc resampler keep the audio waiting per source on
  target (`kKeepLagMs`, 10 ms on low-latency outputs) across clock drift; a source
  that runs dry is waited for (re-primed); only past `kMaxLagMs` (sleep/resume) it
  skips ahead.
- `engine/server/` (`audio_server` lib) — httplib HTTP + SSE (+ WebSocket `/api/ws`) server on `127.0.0.1:8850`,
  one `*Routes.cpp` per resource; JSON helpers in `ApiJson.*`. Who may use it is in
  `ApiAccess.*`: programs on this PC yes, web pages only from `allowedOrigins`,
  the network only with an `apiKey`.
  SSE broadcasts full state on any `markDirty()`. Full endpoint list in
  `docs/MIXER-CONTROL-API.md` — **keep that doc in sync when you touch routes**.
- `engine/dsp/` (`audio_dsp` lib) — `EqChain` (biquads), `NoiseSuppressor` (RNNoise),
  and `Spatializer` (HRTF FFT overlap-add convolution). Real-time-safe after
  `prepare()`.
- `engine/core/output_follow.cpp` — the automatic output (`Automatic output`,
  `kAutoOutputName`): plays on the newest connected headphones/speakers. Pure
  ranking (`FollowOrder`); the matrix feeds it the endpoints in `maintainDevices()`
  and reopens the output on a change (`switchAutoOutputLocked`); `deviceFor(name)`
  maps output names to devices. Tests never add it (it opens a real device).
- `engine/core/single_cable.cpp` — single-cable mode: which apps playing on the
  one cable go to which group (app rules, else the default group). The matrix runs
  it from `maintainDevices()` and adds application inputs by exe name.
  `engine/core/default_keeper.cpp` keeps the cable the Windows default: a default
  that moved away is taken back (setting `keepDefault`), and if it moves away
  again within 30 s the keeper only reports. Pure logic; the matrix makes the
  change (`keepCableDefault`, without holding `mtx`).
- Mic path (`micPath`, `/api/mic-path`, TUI `P`): a group plays into a second cable
  whose recording side apps use as their mic. Outputs have a `latencyMs` target
  (`OutputMixer`: 0 = automatic, two device periods growing after glitches, or
  short IAudioClient3 periods on a device that keeps time with them; 200 = the whole device
  buffer). API tests
  only use a cable the live mixer does not rely on (`cable_device` in
  `tests/api/conftest.py`).
- `engine/core/global_hotkeys.cpp` — Windows `RegisterHotKey` integration loaded by
  `anniaudio-engine mixer` from `%APPDATA%\AnniAudio\hotkeys.json`.
- `driver/tools/anniaudio.ps1` — PowerShell driver/signing control panel (`install`, `uninstall`,
  `dev-mode`, `gaming-mode`, `config`, `status`, `build`, `version`, `restore-default`,
  `tui`). The `tui` subcommand launches `anniaudio.bat`.
- `engine/app/` — the `anniaudio-engine.exe` entry point (`list`, `default`, `midi`,
  `mixer`, `watch`). `WatchCommand.cpp` is the watchdog: runs `mixer` as its child,
  restarts it on a crash or hang, and while it is down moves a cable that is the
  Windows default to a real device (plan from `engine/core/default_fallback.*`,
  served as `defaultFallback` in `/api/health`), taking it back afterwards. Tests
  run it only with `--no-fallback`. So `anniaudio-engine.exe` usually runs twice
  (watchdog + engine); the engine's pid is the one in `/api/health`. `AppPaths.cpp` owns the data locations: config in `%APPDATA%\AnniAudio`,
  logs/state in `%LOCALAPPDATA%\AnniAudio` (overridable with `ANNIAUDIO_CONFIG_DIR` /
  `ANNIAUDIO_DATA_DIR`), plus the one-time copy of the pre-0.4.0 repo config.
- `engine/cli/anniaudioctl.cpp` — Phase 4 standalone CLI client for the mixer API
  (built as `anniaudioctl.exe`).
- `engine/tests/unit/` — C++ unit tests (`anniaudio-unit-tests.exe`, small in-tree
  harness in `UnitTest.hpp`; built by default, run by `check unit`).
- `engine/tests/dsp/` — tests of the engine's own EQ, denoise and 3D code
  (`anniaudio-dsp-tests.exe`, run by `check dsp`).
- `engine/tests/` — Phase-0 POCs and verification tools. Not built by default; use
  `-DBUILD_TESTS=ON`. `test_mixer_matrix` loads and runs the new `AudioMixerMatrix`
  pipeline end-to-end; `test_new_pipeline` tests `InputProcessor → GroupBus →
  OutputMixer` in isolation. The legacy `AudioMixer`/`Strip` path and
  `test_mixer_live_edit` have been removed.
- `src/anniaudio/` — the Textual app (`anniaudio.bat`), an `anni.tui.AnniApp`:
  Mixer view plus dev views (Logs, Checks, Engine, Events, API console) in
  `views/` (the Mixer view in `mixer*.py`: the words for state in
  `mixer_text.py`, the keys and `?` screen in `mixer_keys.py`), shared
  widgets and palette helpers in `widgets/`. `client.py` is the async API
  client every Python tool should use; `routing.py` holds app rules and assignment (no UI);
  `sandbox.py` runs a throwaway mixer (or a safe copy of the live one);
  `devtools.py` + `cli.py` are the developer zone (builds, start/stop with the
  watchdog, folders) shared by the Engine view and `python -m anniaudio`;
  `hardware_runner.py` judges the guided hardware check. **Tests never run
  `engine start`/`restart` or `sandbox --from-live` on the user's config: they
  start the user's own mixer.** See `docs/TUI.md`.
- `gui/` — the GUI, WinUI 3 / C# on .NET 10 (decision in `docs/decisions/0003`),
  unpackaged with the Windows App SDK self-contained. `AnniAudio.Client` is the
  shared C# API client (`MixerApi`, `StateStream` over `/api/ws`, `LatestWins`);
  the Loupedeck plugin references it. `AnniAudio.Gui` is simple mode (groups,
  outputs, meters, mute, scenes; MVVM in `ViewModels/`, strings in `.resw`),
  living in the tray (`Shell/TrayIcon`, close hides, one GUI per port via
  `Shell/SingleInstance`, `--background`/`--quit`) with a *Copy diagnostics*
  report (`Diagnostics.cs`, also `--diagnostics out.md`). The volume keys
  control a group (`VolumeKeysController`, `Shell/KeyboardHook`, rules in the
  client's `VolumeKeyLogic`; overlay `OverlayWindow`; settings in
  `%APPDATA%\AnniAudio\gui.json`). Tests start it only in the background or
  off-screen and always end it with `--quit`; they drive the keys with
  `--simulate-keys` and a temporary `ANNIAUDIO_CONFIG_DIR`, never real key presses.
  `--state-file` shows a fixed state, `--screenshot out.png` renders off-screen
  without focus and writes `out.json` (the rows shown): use it to review UI work
  and in tests. See `docs/GUI.md`.
- `engine/core/safe_file.cpp` — `writeFileSafely()`: every file the engine saves goes through it.
  `engine/core/crash_report.cpp`: reports in `%LOCALAPPDATA%\AnniAudio\crashes` (`lastCrash` in
  `/api/health`).
- `engine/core/log.cpp` — structured logger: ring buffer served at `/api/logs` and
  `/api/logs/stream`, rotating file `%LOCALAPPDATA%\AnniAudio\logs\mixer.log`. Use `ANNI_LOGI/W/E/D(component, ...)`,
  never `fprintf`.
- `tests/api/`, `tests/tui/` — pytest suites (control API against a sandbox mixer;
  client + Textual Pilot tests). Config in `pyproject.toml`.

Data model note: DSP is a property of an **input** (`denoise`, `eqPreset`, `spatial`,
`azimuth`, `elevation`), so the processed signal follows a mic through every route.
Send gain is a property of a **group→output** pair. Volume and mute exist on
inputs (`volume`, `muted`: per-app volume for application inputs), groups and
outputs; apps that play through a group's cable use Windows' own per-app volume
(`POST /api/applications/volume`), which tests only set on their own silent player. See `docs/CONFIG.md` for the config file reference.

## Build

```powershell
cmake -B build -G "Visual Studio 17 2022" -A x64      # once
cmake --build build --target anniaudio-engine --config Release
```

- **The running mixer locks `build/bin/Release/anniaudio-engine.exe`.** Builds compile fine
  but fail at link with `LNK1104: cannot open file ... anniaudio-engine.exe`. This is
  expected, not a code error — it means compilation succeeded. To actually relink,
  stop the mixer first: `.\stop-mixer.bat` (autosave makes the force-kill lossless),
  or check `Get-Process anniaudio-engine`. Don't kill it blindly if the user is mid-session;
  a clean compile is enough to verify C++ changes.
- GUI: `dotnet build gui/AnniAudio.slnx -c Release` (GUI, shared client, client
  tests; .NET 10 SDK, Windows App SDK from NuGet). `.\anniaudio-gui.bat` starts it.
- Loupedeck plugin: `dotnet build integrations/loupedeck/src/AnniAudioMixerPlugin.csproj
  -c Release`. Post-build links it into the Logi Plugin Service and hot-reloads it.
  Needs `PluginApi.dll` from `C:\Program Files\Logi\LogiPluginService\` and the .NET 10 SDK
  (the service runs on .NET 10). `-p:LinkPlugin=false` builds without registering/reloading it.
  Verify load via `%LOCALAPPDATA%\Logi\LogiPluginService\Logs\plugin_logs\AnniAudioMixer.log`.

## Run / verify

```powershell
.\dev_setup.bat              # one-time dev env bootstrap (pwsh, toolchain, python pkgs)
.\start-mixer.bat            # watchdog + mixer + control API on 8850 (loads %APPDATA%\AnniAudio\mixers\main.json)
.\anniaudio.bat              # Textual TUI (mixer + dev views); `dev` opens on Logs, `check` runs all checks
.\anniaudioctl.exe state    # standalone CLI: state, groups, outputs, set-volume, mute, etc.
.\stop-mixer.bat             # stop it (before rebuilding): graceful, then force after 10 s; defaults fall back
.\anniaudio.bat build        # engine, GUI, plugin with progress; also: engine|gui status|start|stop|restart, folder, sandbox --from-live, hardware-check
.\install-autostart.bat      # hidden-at-logon launcher via Task Scheduler task (user session, not a service; no admin). `uninstall` arg removes it
```

The mixer is usually already running on 8850 with the user's real audio. You can
inspect live state read-only with `curl -s http://127.0.0.1:8850/api/state` and
`/api/applications`, `/api/endpoints`, `/api/scenes`, `/api/health`, `/api/logs`.
Prefer this over guessing. **Never mutate the live mixer or play audio to test
something**: use a sandbox (`anniaudio.sandbox.SandboxMixer`, or `anniaudio-engine mixer
<cfg> --port <free> --headless --no-windows-volume --no-default-changes`), add outputs
muted at 0 %, and stop it with `POST /api/shutdown`. Windows default devices are
system-wide settings: a sandbox runs with `--no-default-changes` (`SandboxMixer`
always passes it; every test that starts an engine itself must too), which refuses
`POST /api/endpoints/default` with 403 and keeps one-cable mode from taking the
default back. Single-cable tests only write
*silence* (`anniaudio-silent-player`) to a virtual cable.

Outputs follow their device's **Windows volume** by default (`OutputMixer`,
`IAudioEndpointVolume`), so a mixer without `--no-windows-volume` changes system
volumes when its output levels change; `SandboxMixer` passes the flag unless
`windows_volume=True`.

`anniaudio-engine mixer` options: `--port`, `--headless` (no stdin console; stop via
`/api/shutdown` or Ctrl+C), `--log-file` (default `%LOCALAPPDATA%\AnniAudio\logs\mixer.log`), `--log-level`,
`--no-default-changes` (test and sandbox mixers: never change a Windows default device),
`--test-hooks` (tests only: `POST /api/test/*` fault injection: a lost device, failing or
slow opens, a crash in a save), `--test-devices` (only fake devices inside the engine,
`engine/core/test_devices.cpp`: tones in, recordings out, nothing to hear;
`SandboxMixer(test_devices=True)` or `ANNI_TEST_DEVICES=1`; prefer them for new tests). A second engine on a port in use stops with exit code 3
before opening any device.

## Checks before committing

- While working: `.\anniaudio.bat check quick` (about a minute). Before a commit,
  everything: `.\anniaudio.bat check` (lint, build, GUI build, C++ unit
  tests, DSP tests, API tests, TUI tests, GUI tests; the API tests use a sandbox, never the live mixer). Or `python -m pytest`
  from the repo root (set `ANNI_ENGINE` to test a different `anniaudio-engine.exe`).
- Tests follow `docs/TESTING.md`: deterministic (wait for conditions, compare
  meaning, never bytes or fixed delays), a new test passes 20 runs in a row, and
  **every bug fix adds its mutation** to `tools/mutations.py` (the change that
  brings the bug back; `python tools/mutation_check.py` proves a test catches it).
- Python lint alone: `python -m ruff check .`, `python -m ruff format --check .`,
  `python -m mypy` (strict, `src/`); licence headers:
  `python tools/license_headers.py --check`; C++ formatting:
  `python tools/clang_format.py --check` (`--fix` to apply; style in `.clang-format`).
- `python tools/soak.py --minutes 5`: daily use by chance on test devices; memory, handles and
  sound must stay as they were. Random broken input: `tests/api/test_broken_input.py`, whose
  hotkeys must never name a real key.
- `python tools/engine_load.py old.exe new.exe` compares the processor time of two
  engines under a fixed silent load (sandbox, never the live mixer). Name a new
  engine thread with `log::nameThisThread(L"...")` so it shows up there.
- C++ builds with `/W4 /WX` (`anni_strict_warnings` in `engine/CMakeLists.txt`):
  a warning is a build failure.
- Python setup: a venv in `.venv` with `pip install -e ..\Anni -e .[dev]` (the
  launcher does this on first run). `anni` (the shared `..\Anni` repo) provides
  `AnniApp`, the palettes and the theme keys, plus the PowerShell modules the dev
  scripts import (`..\Anni\powershell\AnniLog`, `AnniArt`; `ANNI_ROOT` overrides).
- C++: a clean *compile* (link may fail on the exe lock — that's fine).
- Plugin: `dotnet build ... -c Release -p:LinkPlugin=false` (0 warnings/errors; without
  the flag it hot-reloads the user's live plugin).
- A test over about 3 s gets `@pytest.mark.slow` (not in the quick check). Skip for a
  missing device with `no_device()` (`tests/api/helpers.py`), never plain `pytest.skip`.
- `-DANNI_ANALYZE=ON` / `-DANNI_ASAN=ON` build the engine with the code analyzer or the
  memory checker (own build folder). Updating a library in `engine/third_party`:
  also `LIBRARIES` in `tools/bundled_libs.py`.
- CI (`.github/workflows/`) runs the same checks, split into jobs; details are in
  `docs/BUILDING.md`.

## Conventions

- **Commit messages** end with the Co-Authored-By trailer. Work on `dev`, not `main`.
- Line endings are CRLF on Windows; git warns on LF→CRLF — harmless, ignore.
- Textual TUI: never block the event loop. Network calls are `await`ed on
  `MixerClient`; blocking calls go through `asyncio.to_thread`; long work
  runs in `@work` workers. Rapid writes (faders) go through `LatestWins`; optimistic
  values live in the Mixer tab's `Overlay` for 1.5 s.
- Plugin: actions never touch audio; they call the control API through `MixerClient`,
  which polls state, coalesces writes, and holds locally-written values against stale
  polls. Action parameters are re-synced from live state so the device follows
  renames/adds/removes.

## Windows audio platform truths (these caused real bugs)

- **The Windows default output is the catch-all.** In one-cable mode it is the
  cable, so every app playing on "Default" reaches the mixer and lands in its
  rule's group, else the default group (only ignored apps stay silent). An app set
  to a fixed device bypasses the mixer, and so does every app while the default
  is something else: the engine takes the default back to the cable
  (`default_keeper.*`, 0.13.8) unless it keeps moving away.
- **Windows per-app routing is not used.** It only took effect when an app
  recreated its stream and failed for elevated processes; the per-group cable
  model built on it was removed in 0.13.3. Apps join groups through single-cable
  mode (application inputs captured by exe name). Don't reintroduce it.
- **RNNoise requires 48 kHz** capture (its training rate). Other rates are skipped
  with a log line, not resampled (yet).
- Process/session enumeration: one entry per pid, preferring the *actively playing*
  session; exe name recovered from the session identifier for elevated processes;
  window title resolved through same-exe parent processes for windowless audio
  children (browsers).

## Config files

- `%APPDATA%\AnniAudio\mixers\main.json` — the live autosaved matrix (gitignored; personal).
- `%APPDATA%\AnniAudio\scenes\*.json` — named level overlays (gitignored).
- `config/app-rules.json` — semi-auto assignment: `rules` (`match` → group,
  wildcards ok) and `ignore`. Tracked; seeded as a base template.
- `config/hardware-check.json` — the hardware check's steps (real Bluetooth,
  sleep, USB, …) and what each expects; loaded by `anniaudio.hardware_check`.
- `main.json.bak` (the last save) and `main.json.unreadable.json` (a file the
  engine could not read, kept): a broken `main.json` starts from the `.bak`;
  `problems` in `/api/health` says so (`docs/CONFIG.md`).

## Roadmap / next candidates

Phase 2 (DSP + matrix + control surfaces) is working end-to-end, including per-input
HRTF spatialization. Phase 4 (global hotkeys, standalone API CLI) is also
functional. The long-term product goal is a consumer-grade Windows 11 audio mixer:
simple enough for any gamer, streamer, or remote worker, with an optional Advanced
mode for enthusiasts who want the full routing matrix, per-app sends, DSP chain,
and API. That drives the GUI (WinUI 3 since 0.12, simple mode first, full mixer
parity with the TUI before 1.0; the TUI then stays the developer tool), installer,
background service, and auto-updater work in later phases.

**Now: 0.13.11 to 0.13.20, no new features**, only making it clean (order in
`docs/ROADMAP.md`, details, rules and open decisions in `docs/POLISH-PLAN.md`).

The plan to 1.0 is in `docs/ROADMAP.md` ("Road to 1.0"). 1.0 means the SemVer
promise (control API, config format and behaviour frozen) and that someone else can
install it, set it up without the TUI or docs, and use it daily without surprises.
The path: 0.10 speed (low latency by default, drift correction, TUI responsiveness);
0.11 safety and device following (watchdog, default-device fallback, follow
plugging/Bluetooth, per-app volume); 0.12 GUI technology + simple mode; 0.13 tray,
volume keys, setup wizard, app classification, diagnostics button; 0.14 GUI parity
with the TUI's mixer (Advanced view); 0.15 installer, code signing, user docs; 0.16
hardening and the API freeze; then a 1.0-rc beta,
starting as a closed tester alpha once install is customer-grade (installer plus
the own signed driver for single-cable mode; see `docs/decisions/`). CI
work runs alongside (self-hosted audio runner, soak tests, performance budgets,
zero-flake rule). Third-party cables are detected and recommended, never bundled;
the full own driver (several cables), per-output HRTF, the drag-and-drop matrix
view and translations come after 1.0.
