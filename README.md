<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio

One install. One config. Full control over your audio.

AnniAudio is a system-wide audio mixer for Windows 11. It routes every sound on
your PC through one live matrix, **inputs → groups → outputs**. Along the way it
cleans up your microphone (RNNoise noise suppression and EQ) and can place any
source in 3D space (HRTF). Everything is controlled through a local REST + SSE
API, so the keyboard TUI, a Loupedeck console, hotkeys and your own scripts all
drive the same mixer.

The aim is to replace the usual stack of Voicemeeter, RTX Voice, VB-CABLE and
Windows Sonic with one tool: simple for gamers, streamers and remote workers,
with the full routing matrix there for those who want it.

[![CI](https://github.com/KoiNoYume7/AnniAudio/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/KoiNoYume7/AnniAudio/actions/workflows/ci.yml)
Version: [`VERSION`](VERSION) · [Changelog](CHANGELOG.md) · Part of the
[Anni ecosystem](https://github.com/KoiNoYume7).

## What it does

- **Routing matrix.** Any number of inputs (microphones, devices, or single
  applications) feed coloured groups. Each group can play into any number of
  outputs, with its own level per output. Every change applies live, without
  glitches, and is saved as you go.
- **Per-app routing.** Send Discord to your headset and the game to your
  speakers. In one-cable mode every app plays into one virtual cable and joins
  its group by name, automatically by rules (`config/app-rules.json`).
- **Microphone processing.** RNNoise noise suppression and EQ presets run on an
  input, so the cleaned signal follows your mic wherever it is routed.
- **Spatial audio.** Any input can be positioned around your head (azimuth and
  elevation), using the MIT KEMAR HRTF.
- **Scenes.** Named snapshots of volumes, mutes and sends, recalled with one
  action.
- **Controls.** A Windows 11 window (simple mode: groups, outputs, meters,
  scenes), a keyboard TUI, a Loupedeck plugin, global hotkeys, the
  `anniaudioctl` command line, and the HTTP API for anything else.
- **Devices come and go.** Unplugged outputs and inputs are shown as *offline*
  and reconnect on their own when they come back.

## Status

AnniAudio is in active development and runs daily on the author's machine. It
has no installer yet, so you build it from source. The GUI has its simple mode
(since 0.12); setting things up (groups, routing) still happens in the TUI. The own virtual-cable driver (`driver/`) builds, but it is not
signed, so it is not part of daily use yet. See the [roadmap](docs/ROADMAP.md).

## Quick start

Requirements: Windows 11, Visual Studio 2022 Build Tools (C++), CMake 3.20+,
Python 3.11+, the .NET 10 SDK (for the GUI), and the shared [Anni](https://github.com/KoiNoYume7/Anni)
repository cloned next to this one. `dev_setup.bat` installs the toolchain;
[docs/BUILDING.md](docs/BUILDING.md) covers it step by step.

```powershell
git clone https://github.com/KoiNoYume7/Anni
git clone -b dev --recurse-submodules https://github.com/KoiNoYume7/AnniAudio
cd AnniAudio
```

Then [download the RNNoise model](docs/BUILDING.md#rnnoise-model-data) once,
and build:

```powershell
cmake -B build -G "Visual Studio 17 2022" -A x64
cmake --build build --config Release
```

Run it:

```powershell
.\start-mixer.bat            # the mixer (restarted if it crashes) and its control API on 127.0.0.1:8850
.\anniaudio-gui.bat          # the GUI (builds it on first run)
.\anniaudio.bat              # the TUI (sets up .venv on first run)
.\install-autostart.bat      # optional: start the mixer at every logon
```

Your mixer lives in `%APPDATA%\AnniAudio\mixers\main.json` and is saved after
every change, so stopping the mixer (`.\stop-mixer.bat`) never loses state.

## Documentation

| Document | What's in it |
|---|---|
| [docs/GUI.md](docs/GUI.md) | The GUI: simple mode and how it is built |
| [docs/TUI.md](docs/TUI.md) | The TUI: views, keys, and how to mix with it |
| [docs/CONFIG.md](docs/CONFIG.md) | Every config file: mixers, scenes, app rules, hotkeys, presets |
| [docs/MIXER-CONTROL-API.md](docs/MIXER-CONTROL-API.md) | The REST + SSE + WebSocket control API |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the engine works inside |
| [docs/BUILDING.md](docs/BUILDING.md) | Building, testing, CI, and the Loupedeck plugin |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | Workflow, commit style, checks, licence headers |
| [docs/ROADMAP.md](docs/ROADMAP.md) | What's done and what comes next |

The full list is in [docs/README.md](docs/README.md).

## Repository layout

```
engine/                  C++ mixer (CMake): app/, core/, server/, dsp/, cli/, tests/, third_party/
src/anniaudio/           Python package: Textual TUI, API client, sandbox mixer, checks
gui/                     WinUI 3 GUI (C#, .NET 10) and the shared C# API client
tests/                   pytest: control API, TUI and GUI (against sandbox mixers), project checks
integrations/loupedeck/  Loupedeck / Logi Actions plugin (C#, .NET 10)
driver/                  Virtual-cable WDM driver (MS-PL) with its tools and certificates
config/                  Starter files and examples (your own config is in %APPDATA%)
assets/, docs/, tools/   HRTF data, documentation, repository scripts
```

## License

Copyright (C) 2026 KoiNoYume7.

AnniAudio is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. See [`LICENSE`](LICENSE).

The virtual-cable driver in `driver/` is derived from Microsoft's sysvad sample
and is distributed separately under the Microsoft Public License
([`driver/LICENSE`](driver/LICENSE)). Bundled third-party components keep their
own licences; see [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md).
