<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Ideas

Features, visions and bugs noticed along the way. Nothing here is planned yet:
an entry moves to `docs/ROADMAP.md` when it is given a version, and is then
removed here. Bugs that need fixing soon go straight to the roadmap.

Each entry: what, why, rough size (S/M/L) and a `Target:` version. The target
is a guess, not a promise: a version from `docs/ROADMAP.md`, `after 1.0`, or
`when needed` (only if a problem shows up). The roadmap stays the only binding
plan.

| Idea | Size | Target |
|---|---|---|
| [Take the Windows default output back to the cable](#take-the-windows-default-output-back-to-the-cable) | S–M | 0.13.5 |
| [Engine builds with Ninja](#engine-builds-with-ninja) | S | when needed |
| [Engine tab: build in the background, then swap in seconds](#engine-tab-build-in-the-background-then-swap-in-seconds) | M | after 0.13 (open) |
| [Mic cable as part of single-cable mode](#mic-cable-as-part-of-single-cable-mode) | M | 0.14 (at the latest 0.15) |
| [Faster engine builds](#faster-engine-builds) | S–M | when needed |

## TUI (personal developer tool)

### Engine builds with Ninja

- **What:** switch the engine build to the Ninja generator: real progress
  (`[37/112]`) instead of 0.13.7's count of compiled files, and usually faster
  incremental builds.
- **Why not yet (0.13.7):** it needs the Visual Studio developer environment
  and a new build folder, and `docs/BUILDING.md`, CI and `check` must follow.
- **Size:** S. **Target:** when needed (with the faster-builds entry below).

### Engine tab: build in the background, then swap in seconds

- **What:** build into a staging folder while the mixer keeps running (only the
  link step is blocked today, by the running exe). When done, the TUI offers
  "apply": keep the old exe as `anniaudio-engine.prev.exe`, put the new one in
  place, and have the watchdog restart its child; the engine reloads `main.json`.
  If the new engine fails its health check, roll back to the previous exe.
- **Why:** an update costs a 1–3 s audio gap instead of stop, full build, start.
- **Needs:** a "restart child" command in the watchdog; staging and rollback in
  the TUI. A real zero-gap hot reload is not worth the risk.
- **Size:** M. **Target:** after 0.13 (left out of 0.13.7 by choice; the version is open).

### Faster engine builds

- **What:** a compiler cache (sccache) and/or precompiled headers, if builds are
  still slow after Ninja.
- **Size:** S–M. **Target:** when needed.

## Engine and single-cable mode

### Mic cable as part of single-cable mode

- **What:** single-cable mode owns both cables: the playback cable (apps → mixer)
  and the mic cable (mixer → apps). Choosing the mic group is enough; the engine
  adds and manages the mic cable's output itself, as an internal output hidden
  from the normal outputs list (no adding Line 2 by hand, nothing to remove or
  misroute by accident).
- **Why:** today the mic path needs a manual output step, like the old per-group
  cables did; "one switch, it works" fits the setup wizard and simple mode.
- **Size:** M. **Target:** 0.14 (setup and parity work), at the latest 0.15.

### Take the Windows default output back to the cable

- **What:** in single-cable mode, when the Windows default output moves away
  from the cable (a new device plugged in, a driver, another program), the
  engine sets the cable as default again, logs it and notifies. A setting, on by
  default. If the default moves away again shortly after, stop and only report,
  so it never fights the user or another program.
- **Why:** today nothing takes it back except the watchdog after its own
  fallback (`WatchCommand.cpp` `takeBack()`); the status only reports the
  problem, and meanwhile apps bypass the mixer. The Automatic output already
  follows the newest device, so nothing is lost by taking the default back.
- **Also:** the setup could say plainly "apps without a rule go to: [group]"
  and show the apps currently there (the API's `unassigned` list).
- **Size:** S–M. **Target:** 0.13.5 (safety and fault work).
