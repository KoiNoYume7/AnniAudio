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
