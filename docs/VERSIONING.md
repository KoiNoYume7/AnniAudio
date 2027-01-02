<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Versioning

AnniAudio uses [Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`.

## One source of truth

The version lives in the `VERSION` file at the repository root and nowhere else.

| Consumer | How it reads `VERSION` |
|---|---|
| C++ engine | `CMakeLists.txt` reads it into `PROJECT_VERSION`; the mixer reports it in its log and at `GET /api/health` |
| Python package | `pyproject.toml` (`[tool.setuptools.dynamic]`) and `anniaudio.__version__` |
| TUI | shows `anniaudio.__version__` and the running mixer's version |

A test (`tests/test_project.py`) fails if the changelog's newest version does
not match `VERSION`.

## What the numbers mean

Before 1.0 the public surface (control API, config format, CLI) may still
change between minor versions; every such change is listed in the changelog.

| Bump | When |
|---|---|
| **minor** (0.3.0 → 0.4.0) | a milestone: a finished, reviewed block of work |
| **patch** (0.3.0 → 0.3.1) | fixes only, no new behaviour |
| **major** (→ 1.0.0) | the first release meant for other people: installer, stable API and config format |

A fix version put in between planned ones takes a fourth number, so the plan keeps its
numbers: 0.13.15.1 comes after 0.13.15 and before 0.13.16. Only before 1.0, since SemVer
itself knows three.

After 1.0, breaking changes to the control API or config format need a major
version.

## History

Everything before 0.3.0 is **alpha**. It was built without this policy; the
existing tags `phase0-planning` (0.1.0-alpha) and `v0.2.0` (0.2.0-alpha) keep
their names, and the work done between May and December 2026 shipped as 0.2.0
without a bump. `CHANGELOG.md` reconstructs that history.

## Releasing a version

1. Every change for the version is in `CHANGELOG.md` under its heading.
2. `VERSION` holds the new number.
3. All checks pass: `.\anniaudio.bat check`.
4. The maintainer reviews, commits, and tags it: `git tag -a vX.Y.Z -m "AnniAudio X.Y.Z"`.
5. The changelog heading gets the release date.

The next version's work starts under `## [Unreleased]`.
