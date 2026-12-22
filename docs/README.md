<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio documentation

## Using AnniAudio

| Document | What's in it |
|---|---|
| [GUI.md](GUI.md) | The GUI (WinUI 3): simple mode, command line, how it is built |
| [TUI.md](TUI.md) | The Textual TUI: Mixer view, developer views, every key |
| [CONFIG.md](CONFIG.md) | Config files and where they live: mixers, scenes, app rules, hotkeys, EQ presets, cables |
| [MIXER-CONTROL-API.md](MIXER-CONTROL-API.md) | The control API (REST, SSE, WebSocket) with every endpoint |
| [SCRIPTS.md](SCRIPTS.md) | The batch files at the repository root and the driver scripts |
| [../integrations/loupedeck/README.md](../integrations/loupedeck/README.md) | The Loupedeck plugin: actions, build, troubleshooting |

## Developing AnniAudio

| Document | What's in it |
|---|---|
| [BUILDING.md](BUILDING.md) | Toolchain, building the engine, checks and tests, CI, plugin |
| [DEV-SETUP.md](DEV-SETUP.md) | `dev_setup.bat`: the toolchain bootstrap |
| [ARCHITECTURE.md](ARCHITECTURE.md) | How the engine is built: inputs, group buses, outputs, threads, API server |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Workflow, commit style, licence headers |
| [VERSIONING.md](VERSIONING.md) | Version numbers, the changelog, tags |
| [ROADMAP.md](ROADMAP.md) | Phases, what's done, what comes next |
| [POLISH-PLAN.md](POLISH-PLAN.md) | The rest of 0.13: findings, rules, versions and open decisions (temporary) |
| [../driver/README.md](../driver/README.md) | The virtual-cable driver: build, signing, installation |
| [MULTI_CABLE.md](MULTI_CABLE.md) | How the driver creates several independent cables |

## Design records

These describe plans or past decisions. They are kept for the reasoning, not
as a description of the current code.

| Document | What's in it |
|---|---|
| [DESIGN-FUTURE.md](DESIGN-FUTURE.md) | Long-term design ideas, **not implemented** |
| [history/DESIGN-DSP-REFACTOR.md](history/DESIGN-DSP-REFACTOR.md) | The move to per-input DSP (done) |
| [history/RESEARCH.md](history/RESEARCH.md) | Phase-0 research notes |
