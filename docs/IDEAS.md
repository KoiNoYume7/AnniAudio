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
| [Engine builds with Ninja](#engine-builds-with-ninja) | S | when needed |
| [Engine tab: build in the background, then swap in seconds](#engine-tab-build-in-the-background-then-swap-in-seconds) | M | after 0.13 (open) |
| [Mic cable as part of single-cable mode](#mic-cable-as-part-of-single-cable-mode) | M | 0.14 (at the latest 0.15) |
| [Volume keys in the engine (follow the app in front)](#volume-keys-in-the-engine-follow-the-app-in-front) | M | 0.14 |
| [Faster engine builds](#faster-engine-builds) | S–M | when needed |
| [Adaptive audio](#adaptive-audio) | L | open (not 0.13) |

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

- **What:** a compiler cache (sccache), if builds are still too slow. Precompiled
  headers and compiling several files at once came in 0.13.12 (11 → 4 minutes).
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

### Volume keys in the engine (follow the app in front)

- **What:** move the volume keys from the GUI into the engine, so they work
  whichever client runs (TUI, GUI, none) and while no client is focused. The
  engine catches the keys with a low-level keyboard hook on its own thread
  (next to `global_hotkeys.cpp`), finds the window in front, its process and
  exe, the group that app is in, and moves that group's volume (2 % steps, mute
  toggles). An app in no group, or the keys set to Windows/off: the key goes
  through to Windows. The choice of mode (follow the app in front, a fixed
  group, off) moves into the engine's config and API; clients only show it:
  the GUI keeps its overlay (driven by state), the TUI could show a small
  notification.
- **Why:** today only the GUI catches the keys; the user lives in the TUI. One
  hook in the engine avoids two clients both changing the volume for one press,
  and C++ answers within the hook's time limit (~300 ms, after which Windows
  drops the hook silently), which a Python hook in the TUI would struggle with.
- **Limits:** Windows passes no keys to the hook while an app running as
  administrator is in front (as in the GUI today).
- **Needs:** the GUI's `VolumeKeyLogic` rules ported, settings moved from
  `gui.json` to the engine (with a one-time copy), API and docs, tests with
  simulated keys only.
- **Size:** M. **Target:** 0.14.

## Adaptive audio

- **What:** AnniAudio adapts to the situation: preferred outputs per group, scenes
  that also save where groups play, and routines that apply or suggest a change
  when conditions are met (devices, apps, a running game). Fixed rules only, no AI.
- **Why:** the automatic output only knows "the newest device". It cannot keep a
  movie on the TV while music and chat move to headphones that just connected.
- **The full vision:** [`ADAPTIVE-AUDIO.md`](ADAPTIVE-AUDIO.md), with use cases,
  principles and open questions. A concept in progress: nothing in it is decided.
- **Size:** L (several versions). **Target:** open. Not in 0.13; which parts must be
  settled before the config format freezes at 1.0 is one of the open questions.
