<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Polish plan: the rest of 0.13

Agreed on 2026-12-22 (written on 0.13.10, revised after an independent review). The
versions are also in [ROADMAP.md](ROADMAP.md), where they get ticked off; the details
and the open decisions are here. When 0.13 is finished, this file is deleted.

**Goal:** AnniAudio is a clean product for its developer. No known bug that matters,
no dead code, no surprises, and checks that keep it that way. Being ready for other
people is a later goal.

How sure each finding is: **tried** (reproduced), **measured**, or **read** (seen in
the code, not reproduced).

## When 0.13 is done

- Every finding below is fixed, or decided against with a reason.
- `anniaudio.bat check` is green and includes the new guards (see "Staying clean").
- The full hardware check passes on the daily PC.
- The user has gone through every function once (a checklist comes with the last
  version) and found nothing that stops 0.14.
- CI runs the tests that need an audio device, and says what it skipped.
- The roadmap to 1.0 is agreed.

**When to stop.** The plan is agreed, so the list of findings is closed. Something
found later joins 0.13 only if it is a bug, a security hole or could lose data or
sound. A nicer structure, a faster this or a better that goes to `IDEAS.md`.

## Rules for the clean-up

1. **Moving and changing are separate.** A clean-up step never changes behaviour. A
   bug found on the way is written down and fixed as its own step.
2. **Tests first.** Before a piece is split, breaking it on purpose must fail a
   test. If none fails, that test is written first.
3. **Small steps.** Split one function, build, test, go on. A step that fails for an
   unclear reason is undone, not patched.
4. **Nothing visible changes** in the config, the API, the keys or the behaviour,
   unless the version says so.
5. **Deleting needs proof** that nothing uses it. Old configs and features are
   deleted only after the user agrees.
6. **One risky thing per version.** One version is one commit, so going back one commit
   is always enough.

## Findings

### Security

| # | Finding | How sure | Version |
|---|---|---|---|
| S1 | **Any website can control the mixer.** The API answers requests from every origin and needs no key by default. In a sandbox, requests sent the way a web page sends them created a group, read the log and stopped the engine. Some browsers block or ask first | tried | 0.13.11, done |
| S2 | The API also answers when the request names a foreign host, which gets around origin checks (DNS rebinding). Fixed together with S1 | tried | 0.13.11, done |
| S3 | The state stream over WebSocket has no origin check either | read | 0.13.11, done |
| S4 | With `bindAddress` set to the network and no key, the engine only logs a warning. It should refuse to start the API that way | read | 0.13.11, done |
| S5 | Nobody watches the bundled libraries for security updates (httplib, nlohmann/json 3.11.3, miniz, libmysofa) | read | 0.13.13, done: `tools/bundled_libs.py`, every night; six known holes, none in a part we use. Updating httplib (0.48 to 0.73) and miniz is a step of its own |

**Who may use the API** (the rule behind S1 to S4):

- Programs on this PC (TUI, GUI, plugin, CLI): yes, without a key, as today. They run as
  the user and could do anything anyway.
- Web pages: no, also not from `localhost`, unless their address is on a list in the
  config, empty by default.
- Other devices on the network: only with a key.

### Reliability

| # | Finding | How sure | Version |
|---|---|---|---|
| R1 | One stuck WebSocket client can delay the state for all others: the broadcast sends while holding the client list's lock | read | 0.13.11, done |
| R2 | A crash leaves no trace of its cause: no crash dump, only an exit code in `watchdog.log`. (That log shows no real crash so far, only the two restarts caused by profiling on 2026-12-22) | read | 0.13.14, done |
| R3 | The config is not forced onto the disk before it replaces the old one, so a power cut can lose the last save. The `.bak` limits the damage | read | 0.13.14, done |
| R4 | No long-running test. Slow memory growth or a rare lock-up would only show in daily use | read | 0.13.14, done |
| R5 | No test plays a real signal through a whole engine; they play silence. The mixing path alone is tested with signals | read | 0.13.14, done |
| R6 | Two holes listed in `TESTING.md`: slow device opens outside the maintenance pass, and a change made while the engine stops | read | 0.13.14, done |
| R7 | One recursive lock guards the whole mixer. It works and has written rules, so it stays; the split in 0.13.16 must not change who holds it when | read | keep |
| R8 | Test and sandbox runs that are cut off leave folders in `%TEMP%` (about 20 there now). It was 1,731: two helpers never removed theirs | tried | 0.13.15, done |
| R9 | **The DSP check is not testing the current code.** It runs `poc_eq`, `poc_rnnoise` and `poc_hrtf` as built on 2026-07-27; no check rebuilds them, and the sound code changed since (last in 0.10.1). Its green result means nothing at the moment. Found while fixing it: `poc_eq` tested its own copy of the EQ and `poc_rnnoise` only the library, so rebuilding was not enough; real tests of the engine's code replace them | tried | 0.13.11, done |
| R10 | The watchdog does not know an `apiKey` that is only in the config (it takes one only from `--api-key`). The engine counts as alive, but if it crashes the watchdog has no plan for the default device, and it cannot stop the engine cleanly | read | 0.13.14, done |
| R11 | Found by the review of 0.13.11: single bad inputs ended the whole engine (`/%FF` with a log stream open, a deeply nested request, a wrong type in `hotkeys.json` or `app-rules.json`). Lesson for 0.13.14 and 0.13.15: feed the routes and config files random broken input as a regular test | tried | 0.13.11, done; random input test: 0.13.14, done |
| R12 | Two texts that point the wrong way (seen on the live mixer with 0.13.11): the watchdog logs "the default output was changed while the engine was down; leaving it" when the engine itself had already taken the cable back; and the sound test says "turn the volume up" when the mic gives only silence (switched off by a key or a privacy setting) | tried | 0.13.14, done |
| R13 | Reading the engine's big functions for 0.13.16 turned up about 25 older bugs. The five worst (an output silent for good, a stuck group, config sections dropped without a word, an input used after it was closed, wrong port or address) | read, then shown by tests | 0.13.15.1, done; the rest: "Older bugs still open" below |
| R14 | An app that Windows sends straight into the mic cable (a pin in the Windows volume mixer, perhaps left from before 0.13.3) is heard by everyone in the call. It sounds normal in the mixer, since apps are captured by process, and nothing warns: only the single cable is looked at. Seen with Spotify on the user's PC, 2027-01-02 | tried | open: a warning in `/api/health`. **The user decides** when |

**Older bugs still open** (found by reading for 0.13.16, not shown by a test yet). None is
fixed while code is being moved: each gets its own step, with a test first, after the move.

- Devices:
  - Inputs are opened while the big lock is held when routes are rebuilt, so a slow driver
    holds up the API.
  - When Windows returns an empty device list for a moment, the automatic output is closed or
    its order changes.
  - The automatic output can be opened twice, or without its latency setting. Adding an output
    does not check again which device it plays on.
  - An unplugged output can get two reopening jobs at once.
  - "Available again" is missing in the log when a device arrives instead of being retried.
  - `offline` stays set on an input after it was changed or its route rebuilt.
  - When the automatic output moves to a new device that cannot be opened, the one that worked
    stops. Should it go back? **The user decides.**
- Config and presets:
  - Loading a preset is not all or nothing: an error half-way leaves a mix of both. A save that
    fails right after it is forgotten, as is one at the end.
  - A preset can switch on "keep the cable the default". Should it? **The user decides.**
  - A second broken config overwrites the kept copy of the first, and a failed copy is still
    reported as kept.
  - The autosave path is set before the config is read.
  - Input ids above 32 bits are cut.
- Found by the review of 0.13.15.1:
  - The watchdog asks only `127.0.0.1`: with a `bindAddress` of one LAN address it gets no
    answer and restarts the engine every minute.
  - A LAN address whose network connects after the engine started is not taken up until the next
    start.
  - An output whose start fails for another reason than a lost device is not retried.
  - A group that has the short name of an output saved under its full one loses that route.
- Stopping and hotkeys:
  - The console thread can use the mixer after it is gone, and on some error paths COM ends
    before the mixer does.
  - A hotkey with an unknown direction is taken as if it were fine.

Microsoft's code analyzer ran over the audio core and the DSP code and found nothing
serious (a few ignored return values, fixed). Since 0.13.13 it covers all of our C++ code
and runs in CI on every push. The unit, DSP and API tests also ran on an engine that
reports memory errors: none on Windows 11; one real bug on GitHub's Windows Server 2022
(garbage as the size of an app's recording buffer), fixed.

R9 is fixed so that the check always builds its programs first, and fails if it cannot.
It never falls back to an old program.

### Speed

| # | Finding | How sure | Version |
|---|---|---|---|
| P1 | The engine compiles one file at a time. Six at once took the server part from 398 to 150 s in the same low-priority test | measured | 0.13.12, done: a full build 682 → 246 s |
| P2 | The two big libraries (httplib, JSON) are compiled again for every server file; a precompiled header avoids that | read | 0.13.12, done, see P1 |
| P3 | The engine uses 21–46 % of one core while playing. The busiest thread takes about 5 %, the rest is spread over 40 threads | measured | 0.13.12, done: with a fixed test load 11.1 → 7.8 %. What is left: mixing, and one Windows thread per captured app |
| P4 | The full state is built and compared 5 times a second, also when nobody listens | read | 0.13.12, done; it was only 0.1 % |
| P5 | `/api/applications` takes 97–123 ms and the TUI asks every 2.5 s | measured | 0.13.12, done: 39 → 18 ms |
| P6 | The TUI's Mixer view still uses about 20 % of a core | measured | 0.13.17 |
| P7 | The GUI used 70–95 % of a core, but that was the `gui-design` experiment. The `dev` build still has to be measured | measured | 0.13.12, done: 0.7 % in the tray after the start; about 2.6 % with the window open |
| P8 | The checks take about 9 minutes one after another: API 5:19, TUI 2:42, GUI 0:59. The suites are independent, but the GUI's timed out once when all three ran together | measured | 0.13.12, done: the same three take 5 to 6 minutes, in parts that run together (5:06 and 6:12 measured) |

Each gets a budget (see "Staying clean"). The engine's: `python tools/engine_load.py
--budget 10` on the user's laptop. A measurement always notes the version, the
machine, and how many inputs, groups and outputs were running, or it cannot be compared.

### Sound

| # | Finding | How sure | Version |
|---|---|---|---|
| Q1 | The limiter turns down a whole block at once when the mix is too loud. That can crackle or pump | read | 0.13.19 |
| Q2 | There is one EQ preset (`voice`), fixed in the code. The files in `config/presets/` are never loaded, though the README promises presets | read | 0.13.19 |
| Q3 | The EQ cuts off anything above full level instead of leaving that to the limiter | read | 0.13.19 |
| Q4 | Denoise only works at 48 kHz, and passes audio through untouched when a packet is smaller than 10 ms or not a multiple of it | read | 0.13.19 |
| Q5 | Devices that do not run at 48 kHz are converted with the simplest method (straight lines between samples), which dulls high tones. `DriftReader` has better filter code that can be shared; its clock correction is a different job and stays separate | read | 0.13.19 |

Each of these is its own step with its own test on a real signal: edges of packets,
silence, speech, start and stop. The order is Q3, Q1, Q4, Q5, Q2.

### CI (GitHub's automatic checks)

| # | Finding | How sure | Version |
|---|---|---|---|
| K1 | **CI skips the tests that matter most.** 182 of 437 tests need an audio device (164 of the 258 API tests). GitHub's machines have none, so those are skipped and CI is still green. The v0.13.10 run: 248 passed, 184 skipped | measured | 0.13.13, mostly done: CI installs a virtual cable (VB-CABLE), and most device tests run on it. It plays one output at a time; the tests that need two are listed as not run |
| K2 | Nothing shows how much was skipped | read | 0.13.13, done |
| K3 | Not in CI: the mutation check, the Loupedeck plugin (the DSP tests are since 0.13.11) | read | 0.13.13, done: mutations in the night run, the plugin against a stand-in for Logi's library |
| K4 | Everything runs in one long job. Nothing is kept between runs except Python packages, so every run builds from zero: 8:29 on v0.13.10, of which the engine build is 3:34, the tests 2:26 and the GUI build 0:57 | measured | 0.13.13, done: seven jobs |
| K5 | No code analyzer, no memory checker (ASan), no security scan (CodeQL), no updates for the actions and packages (Dependabot) | read | 0.13.13, done |
| K6 | Nothing runs at night: no long-running test, no full mutation check | read | the night run: 0.13.13, done (`dev` is the default branch since 2026-12-30, from which GitHub starts it). Long-running tests: 0.13.14, done |
| K7 | `main` is not protected: it can be changed without a green CI. All work is on `dev`, 126 commits ahead of `main` | measured | open: needs the user (GitHub settings) |

How K1 can be solved, in the order to try:

1. **A virtual sound device on GitHub's machines.** Others do this; whether it works for
   this engine, and whether the licence allows it, has to be tried first.
2. **Test devices inside the engine**, for tests only: an input that plays a known signal
   and an output that records what arrives. This also makes real-signal tests possible
   (R5) without making a sound, on any machine. More work, and it touches the edge of
   the sound code, so it comes with the safety net in 0.13.14.
3. **An own test machine** (a virtual machine with a cable). The project is public, so
   it may only ever run the user's own commits, never a stranger's pull request.

### Code

| # | Finding | How sure | Version |
|---|---|---|---|
| C1 | 33 of 533 C++/C# functions are longer than 60 lines. The worst: `maintainDevices` 297, `anniaudioctl` `main` 275, output routes 262 (162 since 0.13.15, a plain list of short handlers), config `load` 245 | measured | 0.13.16; `anniaudioctl` in 0.13.17 |
| C2 | The same request-parsing block appears 21 times in the server | measured | 0.13.15, done |
| C3 | 8 of 959 Python functions are longer than 60 lines; the one-cable and mic-path dialogs are the most tangled | measured | 0.13.17 |
| C4 | The steps for setting up one-cable mode and the mic path live in the TUI. The GUI would have to copy them; they belong in the engine | read | 0.13.17 |
| C5 | The C++ request code of the CLI, the C# client and the Python client each know the API separately. Fine, but a test should compare them with the API docs | read | 0.13.17 |
| C6 | About 70 comments tell version history ("until 0.13.9 ..."). The reason stays, the history belongs in the changelog | measured | with each file |

### Dead or leftover

Every entry is checked on its own before it goes. What is still useful for the driver
or for debugging stays. Git keeps the rest. D1 to D4, D6 and D7 went in 0.13.15, with
about 40 more finds of the same kind; `poc_hrtf` stays until the user decides.

| # | What | Suggestion |
|---|---|---|
| D1 | Engine functions nothing calls: `outputMasterPeak`, `outputMasterRms`, `removeGroupInput`, `addGroupOutput`, `removeGroupOutput`, `autosaveEnabled`, `rebuildGroupRoutesLocked`, `resyncCount`, `bandCount`, `clearBands`, `frameSize`, `setConsoleLevel`, `isPcm16Wfx`, `parseOptionalInt`; `readBounded` only by a test | delete |
| D2 | Python: `set_app_level`, `load_preset`, `find_mixer_processes` | delete |
| D3 | Everything for `route_cli.exe`, the engine's name before 0.4.0, and the one-time copy of the pre-0.4.0 config | delete |
| D4 | `config/mixers/loupedeck.json`, `test_matrix.json` | delete, keep `default.json` |
| D5 | `config/presets/*.json` | keep until 0.13.19 makes them work |
| D6 | The `midi` command and `midi_input.*`, a diagnostic from before the control API | delete |
| D7 | Phase-0 programs in `engine/tests/` that no check runs | delete them (since 0.13.11 no check uses any); keep `poc_hrtf` only if its listening file is still wanted |
| D8 | Old `.exe` files in `build/bin/Release` (`route_cli`, `anniaudio-cli`, `test_routing`, ...) | a clean build removes them |
| D9 | Remote branches `devin/1787940464-cleanup` and `sync` | the user checks and deletes |

### Names and folders

| # | Finding | Suggestion |
|---|---|---|
| N1 | Three file-name styles side by side in `engine/core/`: `OutputMixer.cpp`, `single_cable.cpp`, `AudioMixerMatrix_devices.cpp` | one style: `OutputMixer.cpp`, `SingleCable.cpp`, `AudioMixerMatrixDevices.cpp` |
| N2 | 35 files flat in `engine/core/` | `mixer/` (the matrix), `audio/` (inputs, buses, outputs), `devices/` (following, defaults, one cable), `platform/` (Windows helpers, log, hotkeys) |
| N3 | TUI files not named after their view: Checks is `tests.py`, Engine is `process.py` | `checks_view.py`, `engine_view.py` |
| N4 | One feature, two names: "single-cable" (314 times) and "one-cable" (60 times) | "one-cable mode" in everything a person reads; `singleCable` stays in the API and config until the API review |
| N5 | "Preset" means a whole mixer config in the API and an EQ curve in the config folder | "preset" only for sound; the other becomes "mixer file" |

### Documentation

| # | Finding | Suggestion |
|---|---|---|
| T1 | `DESIGN-FUTURE.md` (291 lines) describes a curses TUI, an Electron GUI and an API that was never built | move the few live ideas to `IDEAS.md`, delete the rest |
| T2 | `ROADMAP.md` has two plans: old "Phases" and the versions to 1.0 | keep the versions; finished phases become a short history |
| T3 | `MULTI_CABLE.md` is about the driver only | move to `driver/` |
| T4 | `CLAUDE.md` is 324 lines and repeats `ARCHITECTURE.md` | shorten to rules and pointers |
| T5 | `ARCHITECTURE.md` says the bundled 3D data has "no restrictions"; `THIRD-PARTY-NOTICES.md` says its licence is unclear | the notice is right: settle or replace it before anyone else gets a build |
| T6 | `VERSIONING.md` says versions are tagged; the last tag is `v0.2.0` | tag from now on, or change the rule |

## The versions

| Version | Content | Risk |
|---|---|---|
| **0.13.11** (done) | Security: who may use the API; the stuck client; the DSP check tests the real code | low |
| **0.13.12** (done) | Speed: builds, engine, how long the checks take | low |
| **0.13.13** (done) | CI: device tests run or are listed as skipped, faster and split up, analyzers, night runs; quick and full check | low |
| **0.13.14** (done) | Safety net: crash reports, safe saving, tests with real signals, long-running tests | medium |
| **0.13.15** (done) | Dead code and leftovers; the server's repeated blocks | low |
| **0.13.15.1** (done) | Fixes for the bugs found while preparing 0.13.16 (R13) | low |
| **0.13.16** | The engine's big functions: device check, load and save, state | **high** |
| **0.13.17** | TUI, CLI and tools; one-cable and mic setup move into the engine | medium |
| **0.13.18** | Names and folders, nothing else | low, touches many files |
| **0.13.19** | Sound: limiter, EQ presets, denoise, conversion | **high**, changes the sound on purpose |
| **0.13.20** | Documentation, final review, the test checklist, a tag to come back to | low |

CI and the safety net come before anything is taken apart. Fixes for bugs found on the
way become versions in between.

What some of these mean:

- **Crash reports** stay on the PC. They can hold private data, so nothing sends them.
- **Long-running tests** come in three lengths, on a silent sandbox: 5 minutes, 30 to 60
  minutes (at night in CI), and overnight when wanted.
- **Setup in the engine** (0.13.17) means: check, do, and undo if it fails halfway. What
  is asked and shown stays with the TUI and the GUI.
- **The test checklist** stays in the repository for later releases.

## Staying clean

Three kinds of guards, in `anniaudio.bat check`, the TUI's Checks view and CI:

| Kind | What | Result |
|---|---|---|
| **Must pass** | builds, tests, the right sound at the right output, security rules, docs links, every API address in the API doc, a check that could not build what it tests | red |
| **Budget** | processor use, memory growth, API answer times | red on the user's PC with a fixed test load; on GitHub's machines only a warning, since their speed varies |
| **Look at it** | functions over 80 lines, code nothing uses, build time | a note. A long function stays if there is a reason written next to it; the list of those without one may only get shorter |

- **Quick check:** about a minute, for daily work. **Full check:** before a commit.
- **Mutations and long tests:** at night in CI.

## Who does what

- **Claude:** finds, writes and tests the code; explains each version in plain words.
- **The user:** decides, plans and commits; uses every version daily; notes anything
  odd with the rough time, so it can be found in the log.
- **An independent review** (another model or person) looks at the plan and at the two
  high-risk versions before they are committed.
- **The evidence decides**, not Claude and not the reviewer: tests, CI, the hardware
  check and daily use.
- **The user keeps the overview:** 0.13.16 comes with a short tour in plain words of how
  sound travels through the engine, who owns what, and what happens when a device
  disappears.
- **At the end, together:** the hardware check, then every function once.

## Open decisions

Settled: the `gui-design` branch was a design experiment. It is not part of 0.13 and
nobody touches its folder; the full GUI comes later.

Round 1, before the version it is needed for:

1. 0.13.13: a quick check plus a full check. **Decided: yes** (2026-12-28).
2. 0.13.15: may everything in the "Dead or leftover" table go as suggested? **Decided: yes**,
   each after its own check (2026-12-31).
3. After 0.13.20: merge `dev` into `main` once the big test has passed, before 0.14
   starts, so `main` is always the last fully tested version? Suggestion: yes.

Round 2, before 0.13.18 and 0.13.19:

4. Names: the styles and folders in N1–N5.
5. Sound: which EQ presets, and for what? The review suggests Flat, Voice, Bass Boost
   and Treble Reduction.
6. The volume keys in the engine: still in 0.13, or in 0.14? Suggestion: 0.14, since it
   is new behaviour.

Round 3, the roadmap to 1.0:

7. **What is 1.0?** Suggestion: install it, pick your headphones, and every app is in
   the right group and your mic sounds clean, without reading anything.
8. **Free or paid?** The strategy notes say a paid unlock; the project is GPL, which
   allows selling it, but also lets anyone share it for free. To settle before other
   people contribute code.
9. **The own driver:** the notes put it after 1.0, the roadmap needs a signed one for
   the first testers. Signing costs money every year.
10. **Work without a place:** the setup wizard and automatic app sorting are still open
    under 0.13, and the EQ editor has no version.
11. **Order after 0.13.** Suggestion: 0.14 full GUI, 0.15 setup wizard and app sorting,
    0.16 installer, signing and updates, 0.17 final hardening and the API freeze, then
    the 1.0 beta.
