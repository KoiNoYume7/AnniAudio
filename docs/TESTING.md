<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Testing strategy

How to run the suites is in [BUILDING.md](BUILDING.md#checks). This page says
what the tests are for and where the gaps are.

**The measure is how hard it is to break AnniAudio without a test failing**,
not how many tests pass. So every safeguard is built around a concrete way
things fail, and it is proven by breaking the engine on purpose
([mutation check](#the-mutation-check)).

## Rules for tests

- **Deterministic.** No check depends on timing or on formatting. Wait for a
  condition (`wait_for`, `synced`), never for a fixed time; compare what a
  file *means* (parsed JSON, the fields the user set), never its bytes.
- **Flaky is failing.** A new test runs 20 times in a row before a handover;
  one failed run counts as a failure, and the cause is fixed, not retried.
- **Chosen by risk, not by combination.** Each action runs in the situations
  that could break it (an unplugged output, a cable that is also an output, an
  app that is not running, an old config), not in every combination.
- **Safe.** Sandbox mixers on their own port, outputs muted at 0 %, no Windows
  default or volume changes, silence only and only on the test cable; the live
  mixer is never touched. Details in [CLAUDE.md](../CLAUDE.md#run--verify).

## Quick, full and at night

| | When | What it leaves out |
|---|---|---|
| **Quick check** (`check quick`) | while working, one to one and a half minutes | the GUI, the TUI's screens (`test_app.py`), the files with tests that need the virtual cable, tests that wait on purpose, tests marked slow |
| **Full check** (`check`) | before every commit; CI on every push | the night run's part |
| **Night run** (`.github/workflows/nightly.yml`) | every night until the newest commit on `dev` has passed, and once a week anyway | |

The night run breaks the code on purpose ([mutation check](#the-mutation-check)), runs
the tests on an engine that reports memory errors (AddressSanitizer), and looks
for security notices for the libraries in `engine/third_party`
(`tools/bundled_libs.py`). It also runs half an hour of [daily use](#daily-use-by-chance)
and a bigger set of [random broken input](#random-broken-input), each night with
another seed: the number of the run, so a finding can be repeated.

A test that takes more than about 3 seconds gets `@pytest.mark.slow`. A file that needs
the cable or waits over time belongs to one of the `slow_parts` in
`src/anniaudio/checks.py`.

**A test that did not run is not a pass.** Every check lists what was skipped and why,
CI on the page of the run. With `ANNI_REQUIRE_DEVICES=1` a missing sound device is a failure. A test that
hangs ends its check after 5 minutes, and the check names it. A test run that ends,
however it ends, takes the engines it started with it (a Windows job, `tests/conftest.py`). A test that makes no sense in a situation is not
generated for it (`only_in` in `test_everyday.py`), so a skip always means something
was not checked.

### Test devices

`anniaudio-engine mixer --test-devices` (`SandboxMixer(test_devices=True)`) sees no real
device, only these, which exist inside the engine (`engine/core/test_devices.cpp`):

| Device | |
|---|---|
| Test Speakers, Test Headphones | outputs; what they play can be read back |
| Test Line (Virtual Audio Cable) | a cable with a playback and a recording side |
| Test Mic | a tone of 440 Hz left and 660 Hz right |
| Test Voice | a tone of 1000 Hz, mono, 44.1 kHz |

Nothing can be heard, and a test needs no cable. `GET /api/test/recording` returns what an
output played; `tests/api/signals.py` fits the expected tones to it and returns their level
and what is left over, so a click or a gap shows. `POST /api/test/device` unplugs a device
or lets its clock run fast or slow. With `ANNI_TEST_DEVICES=1` the whole API suite runs on
them (a job of its own in CI). They have no Windows volume, no app sessions and no short
periods: tests of those need real devices.

### Random broken input

`tests/api/test_broken_input.py` sends the control API requests, and gives the engine
config files, scenes, app rules and hotkeys, that chance has broken: a wrong type, a huge
number, a missing or doubled part, cut-off text. The engine must keep running, refuse or
repair, answer in valid JSON and still save a config that loads. `ANNI_RANDOM_SEED`
and `ANNI_RANDOM_COUNT` choose another set; a failure names its seed.
**Hotkeys in these tests must never name a real key** (`without_real_keys`): the engine
would take it from Windows.

### Daily use, by chance

`python tools/soak.py --minutes 5` runs a sandbox on test devices in rounds: volumes,
mutes, unplugging, effects, new groups, scenes, programs that come and go. After each
round everything is put back, and the sound must be right, the saved config as set, and
memory, handles and threads no higher than after the first rounds. The full check runs
half a minute of it (`test_soak.py`).

### Memory errors and the code analyzer

Both are options of the engine build, each in a build folder of its own:

```powershell
cmake -B build-asan -G "Visual Studio 17 2022" -A x64 -DANNI_ASAN=ON      # memory errors, while running
cmake -B build-analyze -G "Visual Studio 17 2022" -A x64 -DANNI_ANALYZE=ON # mistakes, while compiling
cmake --build build-asan --config Release --target anniaudio-checked
```

With `ANNI_ENGINE` set to the engine in `build-asan` and `ANNI_TEST_TIMEOUT=60` (it is
slower), `check api` runs on it. `ASAN_OPTIONS=log_path='C:\some\folder\report'` writes what
it finds to files: a test does not see what an engine says while it ends. Tests that crash
the engine or measure its memory do not run on it (`memory_checker()` in `helpers.py`).
With Bitdefender on the PC this engine can hang at its start when Python starts it (seen
2026-12-30: the scanner's hook and the checker wait for each other). The night run has no
such scanner; by hand, start the engine from a shell. An analyzer
finding in our own code is an error, in CI on every push.

## The six layers

| Layer | What it catches | Where | State |
|---|---|---|---|
| Unit | Wrong logic in one piece (drift control, ring buffer, follow order, app assignment, JSON checks) | `engine/tests/unit` (`check unit`), `tests/tui` for the Python side, the C# client tests | in place |
| Invariants | Rules that hold after **any** action: groups name only known outputs and inputs, every open output mixes each group routed to it (`mixingGroups`), the saved config means the same as the state, a group the action did not touch is unchanged, a refused request changes nothing | `check_invariants` and `refused` in `tests/api/test_everyday.py`, run after every everyday test | 0.13.3, `mixingGroups` 0.13.4 |
| API | Each endpoint's contract: fields, refusals, error messages | `tests/api/test_*.py` (`check api`) | in place |
| Scenario | Everyday actions in realistic situations (route, levels, mute, add/remove, scenes, one-cable mode, mic path, restart) | `tests/api/test_everyday.py` | 0.13.3 |
| Audio signal | The sound itself: a signal goes in and comes out at the right level, on the right outputs, without gaps | the mixing path with fake capture devices (`test_group_bus.cpp`: sum, group level, mute, mono, removed input; 0.13.5), drift and resampling (`test_drift_reader.cpp`), the engine's EQ, denoise and 3D code (`engine/tests/dsp`, `check dsp`; until 0.13.11 that check ran old programs with their own copy of the EQ); **the whole engine on [test devices](#test-devices)** (`test_signals.py`, 0.13.14) | in place; audible audio through real devices only with the user's OK |
| Fault injection | Failures from outside: a device that fails to open, is slow to open, disappears and comes back; an interrupted config write; a malformed config; a port in use | `tests/api/test_over_time.py` (0.13.5) with the test hooks (`--test-hooks`, `POST /api/test/*`: device lost, open failing or slow, crash in a save), missing devices (`test_device_recovery.py`), entries of the wrong type (`test_everyday.py`), the watchdog (`test_watchdog.py`), `test_robustness.py`, crashes and their reports (`test_crash_reports.py`), [random broken input](#random-broken-input) | 0.13.4, 0.13.5, 0.13.14 |
| Over time | Faults that repeat or overlap: a device lost five times in a row, an app that quits and starts again (one-cable mode), several clients at once with a state stream listening | `test_over_time.py`, `test_single_cable.py`, [daily use, by chance](#daily-use-by-chance) | 0.13.5, 0.13.14 |

Before releases (and after versions that touch device handling) a guided
**hardware check** covers what no automatic test can: real Bluetooth, sleep
and wake, USB unplugging, a call in headset mode, a restart of the Windows
audio service. Its steps and expected results are data in
`config/hardware-check.json` (loaded and checked by
`src/anniaudio/hardware_check.py`, which lists the checks a step can expect).
The runner (TUI Checks view `h`, or `anniaudio.bat hardware-check`; see
`docs/TUI.md`) watches the live mixer read-only and judges each step; its
judging is tested with made-up snapshots and against a sandbox whose output a
test hook unplugs (`tests/tui/test_hardware_runner.py`). On its first run it
found that every unplug was logged as an error (fixed in 0.13.7).

### Deliberately left out

- **Every combination of situations and actions.** It would multiply run time
  without matching a real failure; situations are picked per action by risk.
- **Tests against the live mixer or the user's devices.** Automatic tests
  never change the Windows default output or volumes and never play sound.
  Every engine a test starts runs with `--no-default-changes` (0.13.8), so a
  sandbox refuses default changes; tests of a guard like that use a device
  name that does not exist, so a broken guard fails the test without changing
  anything. One-cable mode's keeper is tested as pure logic
  (`test_default_keeper.cpp`).
- **The sound test** (`runSoundTest`) makes a sound, so on real devices tests only
  check its refusals.
- **The GUI's look** beyond the off-screen screenshots and the rows they show.

### Measuring the engine's processor time

`python tools/engine_load.py [engine.exe ...]` (about 50 s per engine) runs a sandbox
with a load that is always the same: four silent players on a free virtual cable and
one group on up to two muted outputs, first alone, then with a GUI's and a TUI's
requests. It prints percent of one core, by thread name. Give it two engines to
compare them; `--budget 10` fails above 10 %. It is not part of `check`: other work
on the PC changes the result, so run it on its own.

### Known holes (no test notices these yet)

- **Forcing a save onto the disk** (`safe_file.cpp`): only a power cut would show that it
  is missing.
- **Crashes that Windows ends at once** (a damaged heap or stack, `__fastfail`): they skip
  every handler in the program, so they leave no report of ours, only the exit code in
  `watchdog.log`.
- **Short device periods** (`IAudioClient3`) and following the Windows volume: test
  devices have neither, so these depend on real devices and do not run in CI.

## The mutation check

```powershell
python tools/mutation_check.py            # all mutations (about half an hour)
python tools/mutation_check.py --list
python tools/mutation_check.py no-autosave
python tools/mutation_check.py --part 1/4   # a quarter (the night run uses four machines)
```

`tools/mutations.py` lists deliberate breakages: each one brings back a bug
that happened, or one that easily could, and names the tests that must fail.
The tool builds a scratch copy of the engine (never the working tree or
`build/`), checks that the unbroken copy passes, then applies one breakage at
a time, builds, runs its tests and undoes it. The Python package is copied
too: a breakage in a file under `src/` (the TUI, its client and routing)
needs no build, and the tests import the copy (`PYTHONPATH`), never the
package the user's TUI runs from. It reports which tests caught
each one; a breakage that survives is a hole, and the exit code is 1. One whose
tests were skipped is "not checked", which is no pass either. `check lint` sees at once when a mutation no
longer fits the code.

**Every bug fix adds its mutation**: the change that brings the bug back,
with the test that now catches it. A hole no test can catch yet is marked with
the reason and the patch that closes it.
