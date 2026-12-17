<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Ideas

Features, visions and bugs noticed along the way. Nothing here is planned yet:
an entry moves to `docs/ROADMAP.md` when it is given a version, and is then
removed here. Bugs that need fixing soon go straight to the roadmap.

Each entry: what, why, rough size (S/M/L), where it might fit.

## TUI (personal developer tool)

### Engine tab: progress while building

- **What:** show the build's progress in the Engine tab. Switch the engine build
  to the Ninja generator, whose `[37/112]` lines give real progress; show that
  count (a bar is optional). No time estimate needed.
- **Why:** building the engine takes a while; today there is no sign of how far
  it is.
- **Notes:** Ninja is usually faster than MSBuild for incremental builds too.
  `docs/BUILDING.md`, CI and `check` must follow the generator change.
- **Size:** S. **Fits:** 0.13.7 (TUI developer zone).

### Engine tab: build in the background, then swap in seconds

- **What:** build into a staging folder while the mixer keeps running (only the
  link step is blocked today, by the running exe). When done, the TUI offers
  "apply": keep the old exe as `anniaudio-engine.prev.exe`, put the new one in
  place, and have the watchdog restart its child; the engine reloads `main.json`.
  If the new engine fails its health check, roll back to the previous exe.
- **Why:** an update costs a 1–3 s audio gap instead of stop, full build, start.
- **Needs:** a "restart child" command in the watchdog; staging and rollback in
  the TUI. A real zero-gap hot reload is not worth the risk.
- **Size:** M. **Fits:** 0.13.7, after the progress entry.

### Faster engine builds

- **What:** a compiler cache (sccache) and/or precompiled headers, if builds are
  still slow after Ninja.
- **Size:** S–M. **Fits:** when needed.
