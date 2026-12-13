<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Changelog

All notable changes to AnniAudio are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/) as described in
[docs/VERSIONING.md](docs/VERSIONING.md).

Everything before 0.3.0 is **alpha**: it was built without a versioning policy,
so those entries are reconstructed from the git history.

## [Unreleased]

## [0.4.0] - unreleased

The engine release: your settings move out of the repository, the executables
get their final names, and the engine recovers on its own from sleep and
unplugged devices.

### Changed
- **Your configuration now lives in your user profile**, not in the repository:
  `%APPDATA%\AnniAudio` (mixer, scenes, hotkeys, app rules) and
  `%LOCALAPPDATA%\AnniAudio` (logs, machine-local state). On first start the
  engine copies the old `config\mixers\main.json`, `config\scenes\` and
  `config\hotkeys.json` there once; the originals are left untouched.
  `ANNIAUDIO_CONFIG_DIR` / `ANNIAUDIO_DATA_DIR` override both locations.
- **Executables renamed:** `route_cli.exe` is now `anniaudio-engine.exe`, and
  `anniaudio-cli.exe` is now `anniaudioctl.exe`. The launchers, autostart, TUI,
  and checks use the new names; `stop-mixer.bat` still stops an old `route_cli`.
  `ANNI_ROUTE_CLI` is now `ANNI_ENGINE`.
- `anniaudio-engine mixer` no longer needs a config argument: without one it uses
  your `main.json` (creating an empty mixer if there is none). Starting it with
  one of the example configs in `config\mixers\` autosaves to your `main.json`,
  so the examples stay unchanged.
- The app rules are read from `%APPDATA%\AnniAudio\app-rules.json`; until the
  TUI first saves a rule, `config\app-rules.json` is used as the starting point.
- Engine source split for maintainability: the control API moved to
  `engine/server/` (one file per resource) and the executable's entry point to
  `engine/app/`. No API change.

### Fixed
- **Audio plays seconds late after sleep/resume.** A stalled output could fall
  up to 4 s behind its inputs and stay that far behind. Each output now skips
  ahead when it lags more than 100 ms, so the delay is gone within one render
  period.
- **Devices that disappear come back by themselves.** Unplugged or reset inputs
  and outputs (including after sleep) are re-opened automatically when they
  return, with a back-off from 5 s up to once a minute so a missing device does
  not flood the log. Previously they stayed "lost" until the mixer restarted.
- **An output that is unplugged at startup is no longer deleted** from the
  config. It stays, with its level and mute, shows status `error`, and is used
  again once the device returns.
- The lint check ignored a failing licence-header check.

### Added
- C++ unit tests (`anniaudio-unit-tests.exe`, `.\anniaudio.bat check unit`).
- clang-format style (`.clang-format`, `tools/clang_format.py`), applied to the
  engine and enforced by the lint check.
- The engine builds with `/W4 /WX`: compiler warnings are build failures.
- `anniaudio-engine --help`; the engine reports its version at startup.

## [0.3.0] - unreleased

The foundation release: licence, versioning and repository layout, so every
later version builds on a clean base. No change to how the mixer sounds or
behaves.

### Changed
- **Licence: AnniAudio is now GPL-3.0-or-later** (was MIT), matching the shared
  `Anni` foundation and the other Anni tools. Every source file carries the
  copyright notice of KoiNoYume7 and an SPDX identifier; a test enforces it.
- The driver (`driver/`) stays under the **MS-PL**, because it is derived from
  Microsoft's `sysvad` sample; its files now carry both copyright notices and
  the licence text ships in `driver/LICENSE`.
- New layout: the C++ engine lives in `engine/` (core, dsp, cli, tests,
  third_party), the Python package in `src/anniaudio/` (was `tui/anniaudio_tui/`),
  the Loupedeck plugin in `integrations/loupedeck/`, and every driver tool
  (build, sign, install, the PowerShell control panel) in `driver/`.
- One version source: `VERSION` feeds CMake, the Python package and the TUI.
- `pyproject.toml` replaces `pytest.ini` and `tui/requirements.txt`; install the
  tools with `pip install -e .[dev]`.
- `anniaudio-tui.bat` is now `anniaudio.bat`.
- The per-app route record moved from `scripts/.routed_apps_<port>.json` to
  `%LOCALAPPDATA%\AnniAudio\state\routed-apps-<port>.json`.

### Added
- `CHANGELOG.md`, `docs/VERSIONING.md`, `THIRD-PARTY-NOTICES.md`.

### Removed
- The Electron GUI stub (`gui/`, `mixer-gui.bat`). A real GUI will be built
  from scratch when its phase starts.
- The legacy curses TUI (`scripts/mixer_tui.py`, `tui_ui.py`, `tui_utils.py`,
  `mixer-tui.bat`), replaced by the Textual app.
- `uninstall-autostart.bat` (use `install-autostart.bat uninstall`), stray
  rendered WAV files, and an orphaned helper DLL.

## Alpha development after 0.2.0 (May – December 2026)

Shipped under version 0.2.0 without a version bump.

### Added
- Mixer engine: inputs → groups → outputs matrix with per-input DSP
  (`InputProcessor`), per-(group, output) buses (`GroupBus`) and WASAPI outputs
  (`OutputMixer`); per-output send gains; output mute; brickwall limiter.
- RNNoise suppression and voice EQ per input; HRTF spatialization per input with
  selectable SOFA datasets.
- REST + SSE control API on `127.0.0.1:8850`, WebSocket stream, API key and LAN
  bind opt-in, scenes and presets, autosave.
- Global hotkeys, MIDI input, `anniaudio-cli`, Loupedeck plugin with volume,
  mute, scene and azimuth actions.
- Per-app routing through virtual cables with app rules and a new-app queue.
- Structured logging (`logs/mixer.log`, `/api/logs`, `/api/logs/stream`),
  `/api/health`, graceful `/api/shutdown`, headless mode.
- Textual TUI with Mixer, Logs, Tests, Process, Events and API tabs; pytest
  suites for the API (against a sandbox mixer) and the TUI.
- Autostart at logon through Task Scheduler; `dev_setup` bootstrap.

### Fixed
- A crash when toggling denoise/EQ/3D on a running input (use-after-free in the
  mixing path); a crash in `POST /api/outputs/master`.
- Missing devices are no longer re-opened and logged on every change.
- Autosave is debounced and atomic; presets no longer switch the autosave target.
- Request validation on every mutating route; input and output status/error
  reporting; device-loss detection.

### Removed
- The original `AudioEngine`/strip pipeline and the `route`/`process` CLI.

## [0.2.0-alpha] - 2026-04-30

Tagged `v0.2.0`.

### Added
- WaveRT WDM virtual audio cable driver (Phase 1), multi-cable support with
  config-driven INF generation, test-signing workflow (dev/gaming mode).
- `AudioEngine` with WASAPI loopback capture and render: first working audio path.
- `route_cli` endpoint enumeration and routing; PowerShell control panel CLI.

## [0.1.0-alpha] - 2026-04-22

Tagged `phase0-planning`.

### Added
- Research, architecture decisions and project skeleton.
- Proof-of-concept programs: biquad EQ (all seven filter types) and RNNoise.

[Unreleased]: https://github.com/KoiNoYume7/AnniAudio/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/KoiNoYume7/AnniAudio/compare/v0.2.0...v0.3.0
[0.2.0-alpha]: https://github.com/KoiNoYume7/AnniAudio/compare/phase0-planning...v0.2.0
[0.1.0-alpha]: https://github.com/KoiNoYume7/AnniAudio/releases/tag/phase0-planning
