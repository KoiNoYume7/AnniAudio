<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Contributing to AnniAudio

## Workflow

- **Branches.** `dev` is where work lands; `main` stays close to releasable. Use
  short-lived branches for risky experiments or reviewable chunks, then merge
  them into `dev`. Pull requests are welcome against `dev`.
- **Versions.** Work is grouped into versions (`VERSION`, `CHANGELOG.md`). A
  version is finished, checked, reviewed, then committed and tagged by the
  maintainer. Fixes found while testing a version become a patch version
  (0.5.1, 0.5.2, ...). The policy is in [VERSIONING.md](VERSIONING.md).
- **While working**, run `.\anniaudio.bat check quick` (about a minute). **Before
  committing**, run `.\anniaudio.bat check`. CI runs the same checks on every push.
  [BUILDING.md](BUILDING.md) explains every check.
- **Never test against your live mixer.** The test suites use sandbox mixers with
  muted outputs. Per-app routing changes system-wide Windows settings, so it is
  never exercised by tests.

## Commit messages

```
<type>(<scope>): <short description>

[optional body]
```

Keep the subject under 72 characters. Version commits may simply be named after
the version (`v0.5.2`).

| Type | When |
|---|---|
| `feat` | new behaviour |
| `fix` | bug fix |
| `refactor` | neither a fix nor a feature |
| `test` | tests only |
| `docs` | documentation only |
| `chore` | build system, CI, dependencies, tooling |
| `poc` | proof-of-concept harnesses in `engine/tests/` |

| Scope | Covers |
|---|---|
| `core` | `engine/core/`: inputs, buses, outputs, device handling |
| `matrix` | `AudioMixerMatrix`, config, scenes |
| `dsp` | `engine/dsp/`: EQ, RNNoise, spatializer |
| `api` | `engine/server/` and `docs/MIXER-CONTROL-API.md` |
| `cli` | `anniaudio-engine` commands, `anniaudioctl` |
| `hotkeys` | global hotkeys |
| `tui` | `src/anniaudio/` |
| `plugin` | `integrations/loupedeck/` |
| `driver` | `driver/` |
| `config` | `config/` and config loading |
| `ci` | `.github/workflows/` |
| `deps` | third-party dependencies |

```
feat(tui): nudge faders with the arrow keys
fix(core): treat an unplugged device as offline, not as an error
chore(ci): build and test on a Windows runner
```

## Code style

- **Python:** ruff (lint and format, line length 100) and mypy `--strict` on
  `src/`. In the TUI, never block the event loop: `await` the API client, run
  COM calls through `asyncio.to_thread`, and long work in workers.
- **C++:** clang-format (`.clang-format`; `python tools/clang_format.py --fix`).
  Targets build with `/W4 /WX`. Log through `ANNI_LOGI/W/E/D`, never `fprintf`.
  DSP classes are real-time safe after `prepare()`; keep them that way (no
  allocation in `process()`).
- **Control API:** when you change a route, update
  [MIXER-CONTROL-API.md](MIXER-CONTROL-API.md) in the same change.

## Licence headers

AnniAudio is GPL-3.0-or-later. Every file starts with the copyright notice of
KoiNoYume7 and an SPDX identifier, in the comment style of its language:

```powershell
python tools/license_headers.py --fix
```

The lint check and `tests/test_project.py` fail when a file is missing it.
Exceptions: `driver/` is MS-PL (derived from Microsoft's sysvad sample) and keeps
both notices; vendored code in `engine/third_party/` keeps its own notices; JSON
and binary files cannot carry comments.
