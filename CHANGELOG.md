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

## [0.13.15.1] - unreleased

Fixes only: bugs found while reading the engine's big functions for 0.13.16, most of them
older than this year's versions. Each was first shown by a test.

### Fixed
- **An output could go silent for good and still look fine.** Some changes open its device
  again (a new latency, a device that cannot do short periods). When that failed, for example
  because it was unplugged in that moment, nothing tried again. It now shows as offline or as
  an error and comes back like any other output. Nor does it stay silent when it is opened
  again just after its device was lost.
- **A group could get stuck**: if it still named an output that no longer exists, the TUI
  could not connect or disconnect any of its outputs. Such names are left out when the config
  is loaded, with a line in the log.
- **An output written with part of its name** in the config ("Speakers"), or in another case,
  lost its level, mute, latency and routes. They now belong to the device it finds, and so does
  the mic path. A second entry for the same device is left out instead of replacing the first.
- **A whole section of the wrong type in the config** (`"groups": {}`) was dropped without a
  word, and the next save wrote the file without it. It is now reported, and the file is kept as
  it was, like a single unreadable entry.
- **An input could be destroyed while the sound thread was still reading from it**, when a
  group was taken off an output at that very moment. Rare, but it crashed the engine (the new
  test did it every time).
- `"controlPort": 65536` switched the control API off, since the number was cut to 0. Anything
  that is not a port is now reported, and the default is used.
- **A `bindAddress` this PC does not have** ended the engine with "port in use", again and
  again under the watchdog: no sound, and no word about the cause. It now runs, listens on this
  PC only and says why.
- **The wrong device with a similar name**: "Speakers (X)" opened "Back Speakers (X)" when that
  one was listed first. The whole name now wins, for outputs and inputs.
- **The tests used the live mic cable** when a group plays into it without the mic path being
  set: they played silence into it and changed its Windows volume for a moment. Every cable the
  live mixer plays into is now left alone.

### Added
- Test hook `POST /api/test/slow-mix`.

## [0.13.15] - unreleased

Clearing out: what nothing used is gone, and what was written many times over in the
control API is written once. The mixer works and sounds as before.

### Removed
- The `midi` command, a tool from before the control API.
- The copy of a config from before 0.4.0 out of the repository on the first run, and
  everything for `route_cli.exe`, the engine's name back then.
- Six trial programs from the project's first weeks (`poc_eq`, `poc_rnnoise`, `poc_wasapi`,
  `test_input_processor`, `test_new_pipeline`, `test_mixer_matrix`). `poc_hrtf`, which
  renders a file to listen to the 3D audio, stays.
- The example configs `loupedeck.json` and `test_matrix.json`, the driver's `.sln` file
  (it pointed to a file that is not there) and about 60 functions, settings and files
  nothing used, in the engine, the TUI, the GUI, the Loupedeck plugin and the scripts.

### Changed
- The control API reads and checks the body of a request in one place instead of 19.

### Fixed
- **A scene or preset named like a Windows device** (`CON`, `NUL`, `COM1`, ...) is refused with
  the reason if this Windows cannot store it; the engine answered with an internal error.
  Windows 11 can store nearly all of them, so a scene called "Aux" works there as before.
- **A change to a group that was refused could still be carried out in part**: with a wrong
  `knobIndex`, the new volume was already set.
- **Tests and sandboxes left their folders in `%TEMP%`**, 1,731 on the developer's PC. They
  now remove them, also after a failed start, and clear away what a cut-off run left behind
  after a day.
- The example config `config/mixers/default.json` was an empty file, which the engine refuses.
  And on a PC without a config yet, an engine started with an example saved no change at all.
- CI: four tests failed on GitHub's machines since 0.13.14, two because of the names above,
  two because they expected a real sound device.

## [0.13.14] - unreleased

The safety net: when something goes wrong, it leaves a trace, loses nothing and is
more likely to be found before you meet it. The new tests found seven bugs on their way.

### Added
- **Crash reports.** When the engine or its watchdog crashes, it writes what happened and
  where into `%LOCALAPPDATA%\AnniAudio\crashes`: a text to read and a `.dmp` file for a
  debugger. The TUI says so when the engine is back, and its Engine view shows the last
  one. Nothing is sent anywhere.
- **Tests with real sound, in silence.** `--test-devices` gives an engine speakers,
  headphones, a cable and microphones that exist only inside it. Tests now play a tone
  through the whole mixer and measure what arrives: level, mute, mono, two inputs at
  once, a device at 44.1 kHz, clocks that drift, an unplugged device.
- **A long-running test**, `python tools/soak.py`: a day of use in minutes, by chance,
  after which the sound, memory and settings must be as they were. A short one runs with
  every full check, half an hour every night.
- **Random broken input** for the control API and all config files; every night another set.
- CI runs the API tests a second time on the test devices, so the tests that need two
  outputs run there too.

### Changed
- **Saving survives a power cut.** The config, scenes and the watchdog's note are forced
  onto the disk before they replace the old file.
- **Changing effects with 3D on takes a moment instead of 1.5 seconds** (only the
  first use after a start still takes about one). The file with the 3D data was read twice
  for every input, again at every change of its effects; now once for all.
- The watchdog reads the API key from the config. With a key only there, it could not stop
  the engine cleanly or help the Windows default output after a crash. It says so when it has
  no key that fits.
- The names of presets may not contain characters Windows does not allow in file names.

### Fixed
- **The engine did not start for a Windows user whose name has letters like "ü" or "日"**
  in it.
- **A microphone or app that does not run at 48 kHz clicked quietly about 100 times a second.**
  Each packet was converted on its own, with a jump to the next one.
- **A microphone that was plugged in again stayed silent for up to a minute.** It waited for
  the engine's next try; now it is used within two seconds, as headphones already were.
  If its driver needs a moment longer, the next try follows after 5 seconds, for both.
- **Loading a preset replaced the API key**, the network address and the allowed web pages
  with those in the preset, or removed them.
- A group in a config could name an input that no longer exists; the next input that was
  added then joined that group.
- Of two inputs or groups with the same number in a config (copied by hand, or one without a
  number), one disappeared without a word. Now the second gets a new number.
- Saving a preset into a new folder failed.
- The watchdog said "the default output was changed while the engine was down" when the
  engine itself had already put it right.
- The sound test asked to turn the volume up when the microphone records nothing at all.
  It now says that the microphone is muted or blocked.

## [0.13.13] - unreleased

The checks: a quick one for daily work, and a CI that says what it did not check. The
mixer itself works as before.

### Added
- **A quick check** for while you work: `c` in the Checks view, or
  `anniaudio.bat check quick`: 80 s instead of 5 to 8 minutes. The full check (`a`,
  or `check`) stays the one before a commit.
- **Every check says what did not run, and why**, in the Checks view, on the command
  line and on the page of a CI run. In CI, 185 of 457 tests were skipped for want of a
  sound device, and all you saw was a green tick.
- CI installs a virtual sound device (VB-CABLE, a free virtual cable), so most tests that need one
  run there. The page of the run shows which did not.
- A test that hangs ends its check after 5 minutes, which then names it.
- CI also builds the Loupedeck plugin (against a small stand-in for Logi's library) and
  runs Microsoft's code analyzer on the engine.
- A night run: it breaks the code on purpose to see that a test notices, runs the tests on
  an engine that reports memory errors, and looks for security notices for the
  libraries copied into the engine (`tools/bundled_libs.py`).
- GitHub's security scan (CodeQL), and monthly update proposals (Dependabot).
- `tools/rnnoise_model.ps1` downloads the noise suppression model for a first build.

### Changed
- CI runs as separate jobs at the same time instead of one long one.
- A build with nothing to do takes 12 s instead of 43, which every check waited for. `unit`
  and `dsp` no longer build again what the same check has just built.

### Fixed
- **On an older Windows, connecting an app could end the engine.** Asked for the size of its
  recording buffer, Windows Server 2022 answers "success" and returns garbage, and the
  engine then asked for up to 12 GB of memory. It no longer asks. Windows 11 answers
  correctly. Found by the memory checker on its first run in CI.
- `check` with a misspelt name ran nothing and reported success. So did a check that
  could not run for want of its tools, when asked for by name or in CI.
- The TUI moved the focus twice at its start, so on a slow PC a Tab pressed right then was
  undone.
- A test run that is ended in the middle takes its engines with it. A failure's text can
  hold any character without ending the check.
- The few places where the engine ignored an error from Windows while setting up
  (found by the analyzer; none had caused a problem).

### Security
- The bundled libraries were looked up for the first time. cpp-httplib 0.48.0 and KISS FFT
  have six known holes; none is in a part AnniAudio uses (reasons in
  `tools/bundled_libs.py`).

## [0.13.12] - unreleased

Speed: builds, the engine and the checks. Nothing sounds or works differently.
Measured on the same laptop (i7-1355U), before and after.

### Changed
- **A full engine build takes 4 minutes instead of 11** (246 s, was 682 s): the compiler
  works on several files at once, and the two large libraries are read once for
  all files of the control server.
- **The engine needs about a third to a half less processor time** (4 apps on 2 outputs:
  4.9 % of one core with the GUI connected, was 9.2 %; 7.8 % with the TUI as well, was 11.1 %):
  - One-cable mode looked every 2 s for apps on every device, window titles included.
    It now looks at the cable only.
  - The control server woke up 1000 times a second to see whether it should stop. Ten
    times are enough; new connections are noticed at once as before.
  - The mixing filter computes four values at a time (same formula), at half the cost.
  - With no program connected, the state is not built at all.
- `/api/applications` answers in 18 ms instead of 39 ms.
- **The API, TUI and GUI tests take 5 to 6 minutes together instead of 9.** Independent
  parts of the API and TUI tests run at the same time, each with its own test mixer.

### Fixed
- After every start the engine opened all outputs and played silence on those that no
  group uses, until a route was changed. They stay closed now (status `idle`).

### Added
- `tools/engine_load.py` measures the engine's processor time with a load that is always
  the same, by thread, and compares two engines. The engine's threads have names
  for it.

## [0.13.11] - unreleased

The first version of the clean-up before 0.14 (`docs/POLISH-PLAN.md`): who may use
the control API, and checks that test today's code.

### Security
- **Any website could control the mixer.** The API answered requests from every web
  page open in a browser on this PC: a page could change groups, read the log and
  stop the engine. Web pages are now refused, by where the request comes from
  (`Origin`, `Sec-Fetch-Site`), also when the page's own name points at this PC (DNS
  rebinding) and on the WebSocket. Programs work as before, without a key.
- **No network without a key.** With a `bindAddress` the network can reach and no
  `apiKey`, the engine only logged a warning. It now listens on this PC only, keeps
  playing, and reports the problem.

### Fixed
- **One frozen program held up all others.** The state went to the WebSocket clients
  one after the other, so one that stopped reading (a frozen GUI) delayed every
  client by 5 s. It then got nothing more without being told, and showed the past
  for good. Each client now has its own sender. One that does not read for 5 s is
  disconnected; the TUI and GUI connect again by themselves and are up to date.
- **The engine could not stop while such a program was connected**: it waited up to
  5 minutes for it, so `stop-mixer.bat` killed it after 10 s. It now ends its open
  streams itself.
- **One odd request could end the engine.** Asking for an address that is not valid
  text (`/%FF`) crashed it while the Logs view (or any log stream) was open, and any
  program or web page could do that. Such texts are now cleaned before they are sent,
  and an error in one connection can no longer end the engine. The request log shows
  addresses as they were sent, so they cannot fake log lines either.
- **Three more inputs that could end the engine:** a very deeply nested request, and a
  field of the wrong type in `hotkeys.json` (at every start) or in `app-rules.json`
  (in one-cable mode). The request is refused; a wrong entry is skipped and the
  others count. An error during the regular device check is logged and tried again.
- A huge `azimuth` or `elevation` was accepted, saved as `null`, and the input was gone
  after the next start. Angles go from -360 to 360 now; anything else is a 400.
- **The DSP check was green without testing AnniAudio.** It ran programs built in
  July, and two of the three never used the engine's code (the EQ one had its own
  copy). It now builds and runs 13 tests of the engine's own EQ, denoise and 3D code.
- With one-cable mode off, its keeper could still say "waiting" for up to 2 s after a
  change or a start. It says "off" at once.
- A wrong type in one of `controlPort`, `bindAddress` or `apiKey` made the engine
  ignore the ones after it as well, the key included.
- A browser page could not use `PUT` requests, nor any request with a key.

### Added
- `allowedOrigins` in the mixer config: web pages that may use the API, for example
  a local web UI (`docs/CONFIG.md`). Empty by default.
- DSP tests (`engine/tests/dsp`, `anniaudio-dsp-tests.exe`), also in CI.

### Changed
- The unit and DSP checks build what they run, and fail if it does not build. The API
  and GUI tests end in a warning when the engine or GUI they ran is older than its code.

## [0.13.10] - unreleased

The TUI's input delay, and an engine that its own clients could restart.

### Fixed
- **The TUI was slow in every view.** Each state message (five a second)
  repainted the whole screen, whatever had changed, because the app's live data
  was declared in a way that makes Textual do so. Views that were not on screen
  also kept drawing and polling. Measured on a copy of the live state: the
  Events view went from 90 % of a CPU core to 6 %, the Mixer from 73 % to 20 %.
- **A few clients could make the watchdog restart a healthy engine.** The
  control server had 8 threads and every open stream held one, so with enough
  clients `/api/health` went unanswered for 15 s and the engine was restarted,
  interrupting the sound. The pool now grows to 128.
- **The TUI showed a running mixer as not running** after a single late health
  answer, or when the mixer closed an idle connection just as it was reused.
  It now takes three misses while the state stream runs, and repeats such a read.
- **Opening Events stuttered.** Measured latencies counted as changes: about 35
  lines a second, written even while hidden and all drawn on opening.
- **A device that came back kept its grey name** in the TUI (Rich's `Text`
  comparison ignores the base colour).
- A TUI slower than the mixer worked through every old state and showed the
  past; engine and client now keep only the newest.

### Added
- The TUI remembers which groups are open (per live mixer).
- Inputs left over from the cable-per-group model are marked *old app cable*:
  they are named after an app but record a cable, and read as "device".

### Changed
- Logs draws the newest 1000 matching lines (5000 before); filters still search
  the whole buffer. Logs and Events say in their titles what they show.

## [0.13.9] - unreleased

The last little things before 0.14, found in the live mixer's log, in the
code, and by the tests that never ran on the user's PC (a third cable,
Line 3, now lets them run).

### Fixed
- **A display's audio spammed errors when it was gone.** When a device was
  gone before an output could start it (a monitor's audio with the screen
  off, a headset just disconnected), every route change tried again and
  logged `render Start … failed` as an error, several times a second. It is
  now offline like an unplug: one info line, retried with the back-off, back
  with its groups.
- **One-cable mode did not take the default back after a restart.** The
  keeper only acted once it had seen the cable as the default in the running
  engine; after a reboot, or with Line 3 made the default while the mixer was
  stopped, it only waited. A config loaded at startup with `keepDefault` on
  now counts as agreed.
- **Presets with a bare name were saved in the engine's working folder** (a
  stray `main` file in the repo came from that). A preset name is now
  relative to the live config's `mixers\` folder and gets `.json`; an empty
  path saves the autosave file (it was refused); the answer names the full
  path, so the TUI's "Saved to" says where.
- **The hardware check report said "all expectations met" when no step was
  run**, and showed the version as "v?" then. It now says whether all were met,
  some were not, a step was stopped before it was judged, or none was run.
- A test from 0.13.8 compared the whole one-cable state block, which the
  keeper had grown; it never ran because every cable was in use.

### Added
- **The GUI shows what the engine reports as wrong** (`/api/health`
  `problems`): an amber bar with *Copy diagnostics*, read on connecting and
  every 10 s. The shared C# client reads `problems`.
- **`check` says *blocked*** (`BLKD`, ⊘ in the Checks view) when a build could
  not finish because a running program holds its output: the mixer running
  from `build\` (the linker's `LNK1168` counted as a real error) or the GUI
  running from its `bin\` folder. Blocked still exits 1.
- The Windows volume test runs on the test cable when
  `ANNI_TEST_WINDOWS_VOLUME` is not set (it was always skipped).
- Tests leave the cables of a stopped live mixer alone too (they read its
  config when it does not answer); before, a stopped mixer's cables counted
  as free.
- `POST /api/test/device-lost` on an open output that is not playing makes
  its next start fail as a gone device would.

### Changed
- CLAUDE.md's opening no longer describes groups as cables or per-app routing.
- The mutation tool copies `config/` into its work copy too (a mutation of the
  hardware check could not load its steps there).

## [0.13.8] - unreleased

The last patch of the 0.13 tidy-up: one-cable mode keeps the cable the Windows
default, test mixers can no longer change Windows defaults at all, and a docs
audit.

### Added
- **One-cable mode takes the Windows default output back.** When something
  else becomes the default (headphones plugged in, a driver, another program),
  apps played past the mixer until someone noticed. Once the cable has been
  the default, the engine now sets it back within 2 s, logs it, and the TUI
  says so. If the default moves away again within 30 s of a take-back, it
  stops and only reports (`/api/health` `problems`), so it never fights you
  or another program; it keeps again once the cable is the default again. A
  cable that never was the default (you declined) is left alone. Setting
  `keepDefault` in `PUT /api/single-cable` and the config (on by default);
  state in `GET /api/single-cable` `keeper`.
- `--no-default-changes`: a mixer that never changes a Windows default device.
  `POST /api/endpoints/default` answers 403 and the keeper only reports.
  Sandboxes and every engine a test starts use it.
- The hardware check expects the cable to be the default again after each
  device step (`cable-default`; skipped without one-cable mode).
- Five mutations (two in the keeper, two for the sandbox guard, one in the TUI).

### Changed
- The TUI's `O` only lets the engine keep the cable the default after you
  agreed to make it the default (or it already was).
- Docs audit: CLAUDE.md's "the default is the System VAC" now describes
  one-cable mode; ARCHITECTURE, the API reference, CONFIG and ROADMAP no
  longer describe the per-group cables removed in 0.13.3; `GET /api/state`'s
  fields are listed.

## [0.13.7] - unreleased

The TUI's developer zone, the same commands from PowerShell, and the guided
hardware check. Build progress comes from MSBuild's output; switching to
Ninja and building in the background stay ideas (`docs/IDEAS.md`).

### Fixed
- **Every unplugged device logged an error.** A device that goes away the
  normal way (unplugged, switched off, a Bluetooth profile change, the Windows
  audio service restarting) is now logged at info; other failures stay errors.
  Found by the hardware check's runner on its first run.
- **Stopping the mixer from the TUI could leave it running.** When the engine
  did not stop within 10 s the TUI killed it alone; the watchdog took that
  for a crash and started it again. Stop now ends the watchdog first.
- The Engine view listed every engine process (sandboxes and tests too) as if
  they were the mixer; it now names the live engine, its watchdog and the
  others.

### Added
- **Engine view:** build the engine, the GUI and the plugin with progress
  (files compiled, projects done, errors, warnings), and say so when a running
  program locks the output; start, stop and restart the mixer and the GUI;
  open the config, log, data and build folders; restart the TUI (`Ctrl+R`).
- **A sandbox from the live config** (`X`): a copy of `main.json` and the
  scenes, made safe (outputs muted at 0 %, no Windows volume, 200 ms latency,
  one-cable mode and mic path off, no port or API key).
- **The guided hardware check** (Checks view `h`): one step of
  `config/hardware-check.json` at a time; it watches the mixer read-only and
  judges each expectation (an output that comes back must play every group
  routed to it), then writes a report to
  `%LOCALAPPDATA%\AnniAudio\hardware-check\`.
- **The same from PowerShell and CI:** `anniaudio.bat build`, `engine`,
  `gui`, `folder`, `sandbox [--from-live]`, `hardware-check`.
- Six mutations for these fixes and guards (one in the engine).

## [0.13.6] - unreleased

The TUI's Mixer view says what is wrong, and its key screen is readable: no
new features.

### Fixed
- **`n` offered apps that were gone.** The list of apps waiting for `n` kept
  apps that had closed or been added with `a` meanwhile, so `n` offered them
  and adding failed or did nothing. The list now drops them on every refresh,
  and with nothing waiting `n` says why (one-cable mode, or every app on the
  default output is placed). A Pilot test drives `n` end to end against a
  sandbox with a temporary rules file.
- **The `?` screen was a wall of wrapped text** that left out keys (`j`/`k`,
  the views, `Ctrl+T`, `F2`) and still described per-app routing, removed in
  0.13.3. It is now built from the same list as the key bindings, grouped by
  task in two columns, with what the view's words mean; a test fails when a
  key is added, changed or dropped without it.
- **A group whose outputs were all unplugged looked routed and fine**, and an
  idle input said `not captured` without the reason (the 0.13.2 Spotify
  report). Rows now say `plays nowhere`, `silent`, `(offline)`, `(muted)`,
  `not running`, `unplugged` and `not captured: <reason>`; the details panel
  says it in full.
- **The ROUTING and STATE columns ran off the table**, so the end of a line
  (where an output's state was) could not be seen. They are cut to the room
  left, ending in `…`, and outputs go by short names (`Buds3 Pro`, `Line 2`).
- The TUI documentation's `n` entry described per-group cables (removed in
  0.13.3), and a paragraph in the middle of the key table broke it.

### Added
- An output that plays fewer groups than are routed to it shows `⚠ mixes 1
  of 2 groups` (the engine's `mixingGroups`; the 0.13.4 silent-output bug).
- Problems the engine worked around at startup (`problems` in `/api/health`)
  show in the sidebar, the Engine view and once as a notice.
- `tools/mutation_check.py` also breaks the Python package (a copy, imported
  by the tests through `PYTHONPATH`), with six TUI mutations.

### Changed
- `views/mixer.py` (1856 lines) is split into `mixer.py`, `mixer_tables.py`,
  `mixer_modes.py`, `mixer_text.py` and `mixer_keys.py`; imports from
  `anniaudio.views.mixer` still work. The `clean` and `muted_output` test
  fixtures moved to `tests/tui/conftest.py`.

## [0.13.5] - unreleased

Tests over time and faults from outside, and what they found: no new
features.

### Fixed
- **A second engine could start on the port of the running one.** The API
  server let Windows share its port (`SO_REUSEADDR`), so starting the engine
  while it ran (a second autostart, a double click) gave two mixers playing
  side by side, with requests going to either. The engine now takes its port
  alone, and before it loads the config: a second engine stops at once with
  exit code 3, without opening a device. The watchdog says so in its log.
- **A config that was not JSON stopped the engine at every start** (under the
  watchdog, again and again, with no audio and no API). Every autosave now
  also keeps `main.json.bak`; a broken `main.json` is kept as
  `main.json.unreadable.json` and the engine starts from the last good copy,
  else from an empty mixer.
- **A muted group's meter kept showing its last level** instead of silence.

### Added
- `problems` in `GET /api/health`: what went wrong at startup and was worked
  around (a config replaced, entries skipped), until the next restart.
- Test hooks `POST /api/test/device-open` (device opens that fail or are slow)
  and `POST /api/test/crash-during-save`; `SandboxMixer.kill()` and
  `start(fresh=False)` for restarts on the files a run left.
- Tests over time (`tests/api/test_over_time.py`): an output lost five times
  in a row, an open that fails and is retried, a slow device that must not
  hold up the API, a crash in the middle of a save, a broken config with and
  without a good copy, a second engine and a foreign program on the port,
  several clients at once with a state stream listening. An app that quits
  and starts again in one-cable mode keeps its one input.
- The mixing path checked with fake capture devices (`test_group_bus.cpp`):
  the sum at the group level, mute, a mono output, a removed input.
- The hardware check's steps and expected results as data
  (`config/hardware-check.json`, `anniaudio.hardware_check`), for the guided
  runner in 0.13.7.
- Six mutations; the known hole "a slow device open holding the lock" is
  closed.

## [0.13.4] - unreleased

A safety patch from a review of the engine's threads, locks and device
handling: no new features.

### Fixed
- **An output whose device came back could play silence.** When a playing
  output's device disappeared and returned within one maintenance pass (a
  driver reset, sleep and resume, a format change), the output reopened but no
  group was mixed into it any more, while the state still showed the routes.
  The automatic output moving to another device had the same flaw. A route now
  counts only if the output really mixes it, and a replaced output gets fresh
  routes.
- **Adding an output by part of its name twice replaced it.** `POST
  /api/outputs` with `"Line 1"` opens the first device it matches; when that
  device was already an output, the running output was replaced and its groups
  went silent. Now `409`.
- **Turning the Windows volume link on reset the latency.** `windowsVolume:
  true` also cleared the output's latency target, without a word and without
  reopening the device, so the state and the device disagreed until a
  restart.
- **One wrong field in the config stopped the engine.** A value of the wrong
  type (`"volume": "loud"`, `"inputIds": "all"`) threw out of loading. Now that
  entry is skipped with a warning, the rest loads, and the file as it was is
  kept as `main.json.unreadable.json` before the next autosave drops the entry
  (error in the log).
- **A slow device froze the API.** The 2-second maintenance pass opened
  returning devices (a Bluetooth headset still connecting can take seconds),
  listed endpoints and processes, and restarted the mic path check while
  holding the mixer's lock: requests and the state stream waited. It now opens
  them without the lock and takes each result only if it still fits. The API's
  device and app lists no longer hold the lock either.
- **A change made while stopping could be lost.** The autosave thread stopped
  before the maintenance thread, which also changes the config. Now the
  maintenance thread stops first, and changes that could not be saved are
  logged as an error.

### Added
- `mixingGroups` on each output in the state: the groups it mixes right now.
  It must equal the groups routed there; the everyday tests check it after
  every action.
- Test hooks for fault injection, off unless the engine runs with
  `--test-hooks`: `POST /api/test/device-lost` makes a playing output act as if
  its device had disappeared. `SandboxMixer(test_hooks=True)`.
- Tests and mutations for each fix; the "no device recovery" mutation is no
  longer a hole. The engine's thread and lock rules are written down in
  `docs/ARCHITECTURE.md` ("Who owns what").

## [0.13.3] - unreleased

A safety patch: no new features.

### Added
- **Everyday actions are tested in realistic situations** (`tests/api/test_everyday.py`):
  routing a group to outputs and send levels, group and output levels and
  mute, adding and removing outputs, inputs, apps and groups, scenes,
  one-cable mode, the mic path and a restart, each in a clean mixer, with an
  unplugged output and microphone, with an app that is not running, with a
  cable that is also an output, and from a config shaped like a real one from
  July 2026. After every action the same rules are checked: the state is
  consistent, the saved config says the same, a group the action did not
  touch is unchanged, and a refused request changes nothing, neither the
  state nor the saved file (compared by meaning, never by bytes or after a
  fixed wait). Run against the 0.13.1 engine they catch the 0.13.2 routing
  bug. A request refused for one bad field is checked to apply none of the
  others.
- **Mutation check** (`python tools/mutation_check.py`): breaks a scratch copy
  of the engine on purpose, one way at a time (`tools/mutations.py`: the
  0.13.2 bug, no autosave, a stuck state stream, an app captured twice, no
  device recovery, unknown outputs accepted, a refused request that still
  changes things, the removed group cable accepted), and reports which tests
  notice. Every bug fix adds its mutation from now on.
- **`docs/TESTING.md`**: the rules for tests (deterministic, 20 clean runs
  before a handover, situations chosen by risk), the six layers and what each
  suite covers, and the gaps 0.13.5 fills (audio signal, fault injection).

### Removed
- **Per-group cables**: a virtual cable per group with apps moved onto it by
  Windows' per-app routing (the TUI's `C` key, app rows under a group, the
  route tracker and `routed-apps-<port>.json`, the "restart the app" warnings,
  the unused route-repair loop, the `winappaudiorouter` dependency). Apps
  only moved after a restart, apps running as administrator could not be
  moved, and the model leaked into the normal way (0.13.2's `n` and `O` bugs).
  Apps now join groups only through one-cable mode, as application inputs
  captured by exe name. **Cables as outputs stay**: a group playing into a
  cable (the mic path, or OBS recording each group as its own track).
- **Config and API:** a group's `cable` is no longer stored or returned. An
  older config still loads; the field is ignored, logged once per group and
  not written back. A request that sets a non-empty `cable` is a 400 that says
  why; an empty one (an older client's "none") is ignored.

### Changed
- The TUI's routing code is `routing.py` only (app rules, assigning new apps).
  The Mixer view's routing column no longer says "loopback". Adding an app
  says when it will also still be heard on its own device, instead of always
  warning. New apps are looked at on the live mixer without any extra package.

## [0.13.2] - unreleased

### Fixed
- **A group feeding an unplugged output could not be routed anywhere else.**
  The engine checked the new output list against the open outputs only, so a
  list that still named the offline one was refused with "no valid fields to
  update". This broke connecting such a group to a new output, to the
  Automatic output, and (since nothing then played on it) made new devices
  such as Bluetooth earbuds look unrecognized and their apps look idle. An
  unknown output name is now a 400 that names it.
- **Reconnected devices open at once.** An output whose device was missing is
  tried as soon as the device is listed again, instead of after the back-off
  (up to a minute). A connected device that fails to open is logged once
  (it was retried without a word).
- **`n` (assign new apps) works without per-app cables.** It offered only
  groups with their own cable, which none have since application inputs
  exist, so the list was empty. It now offers every group and captures the app
  by exe name; when the app plays on a real device it asks first, since you
  would hear it twice. App rules put apps in their group automatically when
  the default device is a cable, instead of reporting "group has no cable".
- **`O` (one-cable mode) offered no cable** when every cable was already a
  mixer output. Cables are listed first, including those that are outputs
  (their output is removed after asking); the mic path's cable is left out.
- The Mixer view says why an input is idle (`not captured`; the details panel
  names the reason: its group plays into no output, or only offline ones).

## [0.13.1] - unreleased

### Added
- **Volume keys control a group.** While the GUI runs (also in the tray), the
  keyboard's volume keys move a group in 2 % steps (up to 100 %, turning up
  unmutes) and mute toggles it; Windows keeps them when set to Windows or
  off, or when the mixer isn't running. Without a choice they control the
  first group.
- **On-screen overlay** at the bottom of the screen: the group, its colour and
  level, for a moment after each key; never takes the focus.
- **Choosing the group:** Ctrl + volume key cycles through the groups and
  *Windows (as usual)*; the tray's *Volume keys* submenu picks one, turns on
  *Follow the app in front*, or turns the keys off. Saved in
  `%APPDATA%\AnniAudio\gui.json`.
- GUI options `--simulate-keys` (with `--focused-exe`) and
  `--screenshot-overlay` for tests; `ANNI_GUI` points the tests at another GUI
  build.

## [0.13.0] - unreleased

### Added
- **AnniAudio lives in the tray.** The GUI keeps an icon in the notification
  area: click opens the window, right-click offers scenes, *Copy diagnostics*
  and *Quit*. Closing the window only hides it (the mixer keeps playing
  either way). Hidden, it drops its live connection. One GUI per mixer port:
  starting it again opens the running one.
- `install-autostart.bat` also starts the GUI hidden in the tray at logon (run
  it again once the GUI is built).
- **Copy diagnostics**: a report with versions, the mixer's health, state,
  devices, apps and recent log, plus the end of the watchdog log, copied to the
  clipboard and saved under `%LOCALAPPDATA%\AnniAudio\diagnostics`. Nothing is
  sent anywhere. In the window, on the "mixer isn't running" warning and in
  the tray menu.
- An app icon (`assets/anniaudio.ico`, drawn by `tools/make_icon.py`) for the
  window, the tray and the exe.
- GUI options `--background`, `--quit` and `--diagnostics out.md`.

### Fixed
- Choosing the Automatic output's device by name in another case failed for
  names with accents or other non-ASCII letters ("MARTÍN" for "Martín"): device
  names now compare like Windows does (since 0.11.1).
- A flaky API test (about 1 run in 8): it read the saved config while the
  engine was swapping the new file in. The test now retries that read.

## [0.12.0] - unreleased

### Added
- **The GUI.** A Windows 11 window for everyday mixing (WinUI 3, C# on
  .NET 10; why in `docs/decisions/0003-gui-technology.md`). Simple mode: one
  row per group and per output with fader, live meter and mute, and the saved
  scenes as buttons. Follows the Windows theme and accent colour, with Mica.
  Live over the WebSocket, reconnects by itself, says when the mixer isn't
  running. Start it with `anniaudio-gui.bat`; see `docs/GUI.md`.
- Decision records in `docs/decisions/`: what was tried or weighed and what
  was decided. 0001: muting an app in Windows also mutes its capture, so
  single-cable mode still needs a cable. 0002: no capture through an APO
  (too fragile); the own driver provides the cable. 0003: the GUI technology.
- A shared C# API client (`gui/AnniAudio.Client`) used by the GUI and the
  Loupedeck plugin.
- Checks: `gui` (builds the GUI, the client and its tests) and `gui-tests`
  (the client and the window against a sandbox mixer); CI builds and runs them.

### Changed
- Roadmap: a closed tester alpha once install is customer-grade (installer
  plus the own signed driver for single-cable mode), with mixed tester setups;
  the "Copy logs / diagnostics" button moves to 0.13. The GUI reaches full
  mixer parity with the TUI before 1.0 (new 0.14, Advanced view); the
  installer moves to 0.15 and hardening to 0.16.
- The Loupedeck plugin sends its requests through the shared client (same
  behaviour; `AnniAudio.Client.dll` ships next to the plugin).

## [0.11.2] - unreleased

### Added
- **Per-app volume and mute inside groups.** Every source has its own volume
  (0–200 %) and mute into the groups it feeds: per-app volume for apps the
  mixer captures. Apps that play through a group's cable get Windows' own
  per-app volume and mute, the same slider as in the Windows volume mixer
  (both show the change).
- TUI: in an expanded group, `←`/`→`, `v` and `m` work on source and app
  rows, which now show a fader. API: `POST /api/inputs/{id}/level`, `volume`
  and `muted` on inputs (also in `POST`/`PATCH`), and
  `POST /api/applications/volume`.

### Fixed
- The mixer started from the TUI's Engine view (or any launch without a
  console) opened a console window: the watchdog now starts the engine
  windowless when it has no console itself (since 0.11.0).

## [0.11.1] - unreleased

### Added
- **Automatic output.** An output named `Automatic output` plays on the
  headphones or speakers connected most recently, the way Windows follows
  plugging and Bluetooth: connect headphones and it moves to them within about
  2 s, switch them off and it goes back to the device before. It never plays on
  a virtual cable or a Bluetooth "Hands-Free" endpoint, and a monitor or TV
  turning on does not take it over (it is used when nothing else is there).
  The order is kept in the config, so it survives a restart. Its groups, send
  gains and settings stay when it changes device.
- TUI: `o` offers it first; `D` on it picks the device it plays on now; its
  detail line shows the device. API: `POST /api/outputs/auto`, `autoOutput` in
  the state, `device` on each output, and `formFactor`, `bus` and `canFollow`
  on each endpoint.

## [0.11.0] - unreleased

### Added
- **Watchdog: `anniaudio-engine watch`.** It runs the mixer and restarts it
  when it crashes or stops answering for 15 s: after 1 s, backing off to 60 s
  while it keeps failing. An engine already running on the port is followed
  instead of started, and a clean stop ends the watchdog too. `start-mixer.bat`,
  the autostart task and the TUI's Engine view now start the mixer this way.
  Re-run `install-autostart.bat` once to update the logon task.
- **Windows defaults fall back while the engine is down.** A cable that only
  works with the mixer, such as the mic path's cable as the default recording
  device, is replaced by a real device after 5 s down (at once on a clean
  stop): the mic group's microphone, or the device it replaced. The watchdog
  takes it back when the engine answers again, but only if the default is
  still the device it chose; a change you made meanwhile is left alone. It
  survives a reboot in between. `--no-fallback` turns it off.
- `/api/health` reports `defaultFallback`, the engine's plan for the above.

### Changed
- `stop-mixer.bat` asks the mixer to stop (so the watchdog stops with it and
  the defaults fall back) and only force-stops what still runs after 10 s.

## [0.10.2] - unreleased

### Changed
- **Automatic latency: the lowest that works.** An output's `latencyMs` of `0`
  now queues two device periods (20 ms with Windows' usual 10 ms period
  instead of 30) and adds one period after each glitch, up to 50 ms. Measured
  mic → speakers: 61 ms instead of about 68, no glitches.
- **Short device periods where the device keeps time.** With automatic
  latency, a device that offers short periods (IAudioClient3, about 3 ms) runs
  with them, and a recording device without noise suppression delivers 3 ms
  packets that sources wait less for (about 5 ms instead of 10). The output
  checks the device's play position against the system clock: a driver that
  runs more than 0.1 % off with short periods (Virtual Audio Cable ran 0.4 %
  fast at 3 ms and 4.6 % at 5 ms, faster than drift correction can follow) or
  keeps glitching is reopened with its normal period, logged once. With a
  device that does keep time, mic → device took 25–30 ms.
- The mic path no longer sets 30 ms on its cable; it keeps automatic. A cable
  set up by an earlier version keeps 30 ms until set to `0` (TUI `L`).

### Added
- Outputs report `periodMs`, `shortPeriod`, `glitches` (the device ran dry:
  audible gaps) and `underruns` (a source ran dry); inputs report `periodMs`.
  The TUI's output detail line shows the period and any glitches.

## [0.10.1] - unreleased

### Added
- **Latency is measured, not estimated.** Each output reports `pathMs`: the
  time from the moment a source's audio was recorded to the moment the device
  plays it, from Windows' own timestamps (capture packet timestamps and the
  device's play position). It covers everything inside Windows, including its
  audio engine and the driver, which `bufferMs` + `sourceMs` left out. Inputs
  report `captureMs`, how old captured audio is when it reaches the mixer. The
  TUI's output detail line shows the measured path.
- **Sound test** (`POST /api/outputs/sound-test`, TUI `T` on an output):
  plays a short chirp three times and times it with a mic, which measures what
  Windows cannot see: a Bluetooth link, the speaker, a TV's processing and the
  mic's own delay. The chirp is found by cross-correlation, earliest strong
  peak first (the direct sound, not a louder echo), to a fraction of a
  millisecond; the repeats must agree within 2 ms. It makes a sound, so it only
  runs when asked and never on a muted output; the result stays on the output
  (`soundTest`) until the mixer restarts.

## [0.10.0] - unreleased

### Changed
- **Low latency by default.** An output's `latencyMs` of `0` now means 30 ms
  queued at the device instead of the whole 200 ms buffer; outputs below 100 ms
  also keep less audio waiting per source (10 ms). Existing configs with `0`
  get the new default; set `200` for the old, most robust behaviour (TUI `L`).
- **Clock drift is corrected instead of skipped.** Capture and render devices
  run on slightly different clocks. Each source is now played very slightly
  faster or slower (a 32-tap sinc resampler steered by a PI controller, within
  ±2000 ppm: inaudible, flat to 18 kHz), so the audio waiting stays on target:
  no growing delay, no periodic skips, no slow running dry. A source that stops
  is waited for and resumes cleanly; a late packet makes that source keep a few
  ms more in hand; only a long stall (sleep/resume) still skips ahead. On real
  devices the correction settles within about a minute.
- **The TUI reacts about three times faster.** Measured against a sandbox with
  all meters moving, a key press reaches the screen in 17 ms instead of 50
  (median; 90th percentile 40 instead of 95). Only table rows and widgets whose
  content changed are repainted (Textual redrew whole tables, and every status
  update forced a full-screen layout), meters and faders render with a few
  colour runs instead of one span per character, and two hidden costs left the
  UI thread: looking up per-app routes took half a second per app (now about a
  millisecond, read straight from Windows), and every HTTP request searched the
  disk for a module that is not installed.

### Added
- `GET /api/state` outputs report `sourceMs` (audio waiting at the sources
  feeding the output) and `driftPpm` (the clock correction); the TUI's output
  detail line shows them with the measured device buffer.

## [0.9.1] - unreleased

### Added
- **Mic path check.** While the mic path is on, the engine reads the cable's
  recording side (the signal Discord and other apps get) and compares it with
  what it sends. `GET /api/mic-path` reports `signal` (`ok`, `quiet`, `missing`
  or `unknown`) with `sentPeak` and `receivedPeak`, and a problem when the mic
  goes into the cable but does not come out. The TUI's INPUTS card shows
  "mic → Line 2 · signal ok".

### Fixed
- **Autosave could lose the last change.** When another program had the
  config file open at the moment of saving (a virus scanner, a backup or sync
  tool, an editor, a test), Windows refused to replace it and the engine gave
  up: the change stayed unsaved until the next one, and was lost if the mixer
  stopped first. It now retries the swap a few times, and if that still fails it
  keeps the change pending and tries again every 2 s, logging one warning and
  an info line when saving works again. Autosave also writes the file outside
  the mixer's lock, so retries never hold up the controls. This was the
  occasional failure of `test_autosave_is_debounced_and_atomic`.

## [0.9.0] - unreleased

The mic path: your processed mic as a microphone for other apps.

### Added
- **Mic path** (`micPath` in the config, `GET`/`PUT /api/mic-path`, `P` in the
  TUI). A group (your mic, with noise removal and voice EQ) plays into a
  virtual cable, and Discord, Teams, OBS or any app selects the cable's
  recording side as its microphone. Turning it on adds the cable as an output,
  routes the group to it and gives it a 30 ms latency target. The status lists
  problems (no microphone in the group, the group or the cable muted, the cable
  not connected) and other outputs the mic group also plays on. On the live
  mixer the TUI offers to make the cable the Windows default recording device,
  and back when the mic path is turned off. The mic cable and the single cable
  cannot be the same device.
- **Output latency** (`latencyMs` on an output, `L` in the TUI). Outputs used
  to keep their whole 200 ms device buffer full, so everything came out about
  200 ms late. An output can now keep only 10–200 ms queued (never less than two
  device periods), with each source allowed to trail less. The state reports
  what is actually queued (`bufferMs`). `0`, the default, is unchanged.
- `POST /api/endpoints/default` takes `capture: true` to set the default
  recording device.

### Changed
- Single-cable mode never adds AnniAudio's own programs (`anniaudio-*.exe`,
  such as another mixer playing on the cable).
- The API tests use only a virtual cable that the live mixer does not use as
  its single cable or mic cable.

## [0.8.1] - 2026-12-15

### Changed
- **Output sliders are the Windows volume.** An output follows its device's
  Windows volume and mute by default: moving the slider (TUI, API, Loupedeck,
  scenes, hotkeys) changes the Windows volume, and changes made in Windows
  (volume flyout, headset buttons) show up in the mixer at once. Before, the
  slider was a separate gain in front of Windows' volume, so the two multiplied
  and the mixer showed 100 % while Windows was at 30 %. The range for such an
  output is 0–100 %. Loading a config never changes a Windows volume: the
  output takes Windows' level. Outputs that follow Windows use an engine gain of
  100 %, so an output that had a lower saved level gets louder by that much.
- `windowsVolume: false` on an output (config, `POST /api/outputs/master`, `W`
  in the TUI) keeps the old behaviour: the engine's own gain, 0–200 %.
- The Loupedeck output dial stops at 100 % on an output that follows Windows.

### Added
- `--no-windows-volume` for `anniaudio-engine mixer`: no output touches a
  Windows volume. Sandbox mixers (`SandboxMixer`) and the API tests use it; the
  tests that follow Windows only read volumes. One test that changes a volume
  and restores it runs only with `ANNI_TEST_WINDOWS_VOLUME=<device>`.

## [0.8.0] - 2026-12-15

Single-cable mode: every app plays into one virtual cable and the mixer puts
each app in a group by itself.

### Added
- **Single-cable mode** in the engine (`singleCable` in the config,
  `GET`/`PUT /api/single-cable`). With a cable set, the engine checks every
  2 s for apps playing on it that no input follows yet, and adds each one as an
  application input (by exe name) to its app rule's group, else to the default
  group. Ignored apps and apps whose group does not exist are reported, and
  logged once. The engine reads the app rules itself (`app-rules.json`, else the
  starter file) and re-reads them when they change.
- `POST /api/endpoints/default` makes an output the Windows default (all roles).
  Clients call it only on the user's request.
- TUI: `O` sets up one-cable mode (the cable, then the default group) or turns
  it off. On the live mixer it asks before making the cable the Windows
  default output and remembers the previous one, offering to switch back when
  the mode is turned off; a sandbox never touches the default. The APPS
  PLAYING card shows the mode and its problems; `n` stays quiet while the
  engine assigns apps.
- TUI: `a` accepts an exe name (the app need not be running). Adding an app
  that another group already follows moves it there, instead of capturing it
  twice.
- `anniaudio-silent-player`, a test helper that writes silence to one output so
  tests get an active app session without a sound.

### Changed
- The code that sets the Windows default output moved from the `default`
  command into the core library, so the API can use it.

## [0.7.0] - 2026-12-14

First step of single-cable mode (see the roadmap): application inputs follow
the app, not one process.

### Added
- **Application inputs follow the app by executable name.** An application
  input's `source` is now the exe (`"spotify.exe"`) instead of a process id.
  The engine captures the app's root process, and with it child processes such
  as browser tabs; it shows the input `offline` ("'spotify.exe' is not
  running") while the app is closed, and picks the app up again within about
  two seconds of it starting. Inputs report the captured process as `pid`.
- The TUI adds applications by exe name (`a`), shows the captured process in
  the details panel, and no longer offers an app as new after it restarted
  when an input already follows it. Moving a group to or from a cable keeps
  its apps followed by name.

### Changed
- Configs from before 0.7.0 stored application inputs by process id, which
  went stale whenever the app restarted. On load they are converted to the exe
  name, taken from the running process or from an input named after its exe;
  the next autosave keeps the new form. A process id is still accepted and
  captures exactly that process.
- The API rejects an application `source` that is neither a process id nor a
  bare `.exe` name (e.g. a path) with 400.

### Fixed
- `anniaudio check` with `ANNI_BUILD_DIR` built the engine there but ran the
  API tests against the one in `build/` (the engine path ignored the build
  folder), so engine changes were tested against the previously built engine.

## [0.6.3] - 2026-12-14

### Fixed
- **Unplugged devices no longer flood the log.** Every once-a-minute retry of
  an offline device logged a debug line, so a device left unplugged for days
  pushed everything else out of `/api/logs`. The retries now leave one debug
  line each while the back-off grows (5, 10, 20, 40 s), one when it reaches the
  one-minute cap, and then nothing until the device is back; going offline and
  coming back are still logged at info.
- **`dev_setup` sets up the `.venv` the TUI actually uses.** It installed the
  Python packages into the system Python, while `anniaudio.bat` runs from
  `.venv`, so it reported tools as missing that were installed and vice versa.
  It now creates or completes `.venv` exactly like the launcher (Anni and
  AnniAudio editable, with the dev tools) and no longer keeps its own copy of
  the package list.
- `dev_setup` keeps `ANNI_ROOT` when it restarts itself as administrator (the
  elevated copy gets a fresh environment); `-AnniRoot <dir>` sets it directly.
- `anniaudio.bat` honours `ANNI_ROOT` too, instead of always looking in
  `..\Anni`.
- `anniaudio --view` takes the names shown in the sidebar (`checks`, `engine`)
  as well as the internal ids, and rejects unknown names instead of quietly
  opening the Mixer.

## [0.6.2] - 2026-12-14

### Changed
- CI uses `actions/checkout@v7` and `actions/setup-python@v7`, which run on
  Node 24; GitHub had deprecated the Node 20 versions used before.
- `anniaudio-engine` and `anniaudioctl` accept `--version` (and the engine
  `--help` / `help` at the top level, exiting 0 instead of reporting an
  unknown command). Their usage text shows the program name instead of the
  full path it was started from, and the engine's columns line up.

## [0.6.1] - 2026-12-14

### Fixed
- CI: two tests assumed the machine has an audio device and failed on the
  device-less GitHub runner. They now check only the response shape there;
  the device checks moved into tests that skip without a render endpoint.

## [0.6.0] - 2026-12-14

Tooling and documentation: the plugin builds again, CI exists, the shared
PowerShell modules live in Anni, and the docs are rewritten.

### Added
- **Continuous integration** (`.github/workflows/ci.yml`): every push and pull
  request is linted (ruff, mypy, licence headers, project tests) and built on
  a Windows runner, which then runs the C++ unit tests and the API and TUI
  suites against sandbox mixers. The RNNoise model is downloaded and its
  checksum verified; clang-format is pinned to the local version (19.1.5).
  Tests that need audio devices skip themselves on the runner.
- `docs/BUILDING.md` (toolchain, build, checks, CI, plugin) and `docs/README.md`
  (an index of every document).
- Loupedeck plugin: `-p:LinkPlugin=false` builds it without registering it with
  the Logi Plugin Service or hot-reloading it.

### Changed
- **Loupedeck plugin targets .NET 10.** The Logi Plugin Service moved to .NET 10,
  and its `PluginApi.dll` can no longer be referenced from the old .NET 8 target
  (error CS1705). `dev_setup` now checks for the .NET 10 SDK.
- **Shared PowerShell modules come from Anni.** `dev_setup.ps1` and
  `driver/tools/build-driver.ps1` import `AnniLog` (now 2.0, with
  `Invoke-AnniCommand` and transcripts) and `AnniArt` from
  `..\Anni\powershell` (or `ANNI_ROOT`). The copies in `.assets/` and
  `driver/tools/lib/` are gone. Requires Anni 0.2.2.
- **Documentation rewritten.** The README is a short, user-facing overview;
  build details moved to `docs/BUILDING.md`, driver signing to
  `driver/README.md`, and `CONTRIBUTING.md` describes the version workflow.
  The Phase-0 research notes and the finished DSP-refactor design moved to
  `docs/history/`. Stale statements fixed: the WebSocket stream exists, the
  graphical UI's stack is not chosen yet, unplugged devices are `offline`.
- `dev_setup` requires Python 3.11, like the package itself.

## [0.5.2] - 2026-12-13

### Fixed
- The engine reported the version its build folder was first configured with
  (e.g. 0.4.0 after building 0.5.1): CMake read `VERSION` only when
  configuring. A change to `VERSION` now re-runs the configure step on the next
  build.

## [0.5.1] - 2026-12-13

Fixes from the first real use of the 0.5.0 TUI.

### Changed
- **Unplugged devices are `offline`, not errors.** The engine reports a
  device that is not connected (unplugged headphones, a cable that is not
  installed) with the new status `offline`, logs it once at info level and
  retries quietly until it is back. `error` now only means the device is there
  but could not be opened. The old `lost` status is gone (it is `offline` too).
  The TUI dims offline devices, does not count them as problems, and reads
  older engines' "not found" errors as offline as well.
- **Connections are visible.** Groups are listed above outputs, both at full
  width, so the routing and state columns fit. A `●` column marks what the
  selected group feeds, or which groups feed the selected output.
- **`c` opens a list** of outputs (or groups, from the outputs pane) with `●`
  on the connected ones; picking one connects or disconnects it. Before, `c`
  used the highlighted row of the other pane, which could not be seen.
- **Arrow keys move the faders:** `←`/`→` ±5 %, `Shift+←`/`→` ±1 %.
- **Groups are spaced apart**, and their inputs and apps are drawn as a tree.
- **Logs say what happened.** The engine logs structural group changes at info
  level ("group 'Media' connected to output '…'", inputs added or removed,
  renames, cable, mute) instead of only "PATCH /api/groups/8 -> 200". TUI
  warnings and errors also appear in the Logs view (component `tui`), and long
  log lines wrap under the message instead of at the left edge.

### Fixed
- The highlighted entry in pick dialogs (outputs, sources, apps, scenes) and
  drop-down menus was invisible: it was drawn in the dialog's own colour.
  Fixed in the shared theme (Anni 0.2.1, now the minimum version), so every
  Anni app gets it.
- Input rows showed their type cut off ("appl", "devi").

## [0.5.0] - 2026-12-13

The look-and-feel release: the TUI is rebuilt on the shared Anni app shell,
with sidebar navigation, live summary cards, and the Anni colour themes. The
Python code is now formatted with ruff and type-checked with strict mypy.

### Changed
- **New TUI layout.** A top bar shows the mixer you control (`LIVE` /
  `SANDBOX`), the connection, engine version, uptime, and a problems pill
  that lists failing inputs and outputs. The sidebar replaces the tabs:
  `1` Mixer, `2` Logs, `3` Checks, `4` Engine, `5` Events, `6` API console;
  it also shows the running engine (version, pid, uptime, port).
- **Mixer view:** summary cards (groups, inputs, outputs, apps playing), a
  fader and a coloured level meter per group and output, the group colour on
  every group row, and a details card for the selected row. Meter colours stay
  visible on the selected row.
- **Themes:** the app is now an `AnniApp` from the shared `..\Anni` package.
  `F2` cycles the Anni palettes, `F3` reloads them, `F4` previews them; the
  choice is remembered across Anni apps. Every colour comes from the palette.
- The Tests tab is now the **Checks** view and the Process tab the **Engine**
  view. `--tab` is now `--view` (the old name still works).
- Dialogs, buttons, inputs and panels share one style.
- `anniaudio.bat` now runs from a virtual environment in `.venv`, created on
  first start, and installs `..\Anni` and AnniAudio into it. It used to
  install from a `tui\requirements.txt` that no longer exists.
- Lint: **ruff** (lint and format) and **mypy --strict** replace pyflakes, in
  `check lint`, `dev_setup` and the `[dev]` extra.

### Fixed
- The mixer engine itself (`anniaudio-engine.exe`) was offered as a new
  application to route (`n`, `a`). Routing it into a group would feed the mix
  back into itself. The app-rules template still ignored the engine's pre-0.4.0
  name; the TUI now never lists the engine, whatever the rules say.
- Exporting logs wrote to `logs\` in the repository; it now writes to
  `%LOCALAPPDATA%\AnniAudio\exports`.
- The app picker's internal list shadowed Textual's `visible` property.
- The Events view no longer fails when both the old and the new state are
  empty.
- The mixer help pointed to `config\app-rules.json`; the rules live in
  `%APPDATA%\AnniAudio\app-rules.json` since 0.4.0.

## [0.4.0] - 2026-12-13

The engine release: your settings move out of the repository, the executables
get their final names, and the engine recovers on its own from sleep and
unplugged devices.

### Changed
- **Your configuration now lives in your user profile**, not in the repository:
  `%APPDATA%\AnniAudio` (mixer, scenes, hotkeys, app rules) and
  `%LOCALAPPDATA%\AnniAudio` (logs, machine-local state). On first start the
  engine copies the old `config\mixers\main.json`, `config\scenes\` and
  `config\hotkeys.json` there once; the originals are left untouched.
  `ANNIAUDIO_CONFIG_DIR` / `ANNIAUDIO_DATA_DIR` override both locations.
- **Executables renamed:** `route_cli.exe` is now `anniaudio-engine.exe`, and
  `anniaudio-cli.exe` is now `anniaudioctl.exe`. The launchers, autostart, TUI,
  and checks use the new names; `stop-mixer.bat` still stops an old `route_cli`.
  `ANNI_ROUTE_CLI` is now `ANNI_ENGINE`.
- `anniaudio-engine mixer` no longer needs a config argument: without one it uses
  your `main.json` (creating an empty mixer if there is none). Starting it with
  one of the example configs in `config\mixers\` autosaves to your `main.json`,
  so the examples stay unchanged.
- The app rules are read from `%APPDATA%\AnniAudio\app-rules.json`; until the
  TUI first saves a rule, `config\app-rules.json` is used as the starting point.
- Engine source split for maintainability: the control API moved to
  `engine/server/` (one file per resource) and the executable's entry point to
  `engine/app/`. No API change.

### Fixed
- **Audio plays seconds late after sleep/resume.** A stalled output could fall
  up to 4 s behind its inputs and stay that far behind. Each output now skips
  ahead when it lags more than 100 ms, so the delay is gone within one render
  period.
- **Devices that disappear come back by themselves.** Unplugged or reset inputs
  and outputs (including after sleep) are re-opened automatically when they
  return, with a back-off from 5 s up to once a minute so a missing device does
  not flood the log. Previously they stayed "lost" until the mixer restarted.
- **An output that is unplugged at startup is no longer deleted** from the
  config. It stays, with its level and mute, shows status `error`, and is used
  again once the device returns.
- The lint check ignored a failing licence-header check.

### Added
- C++ unit tests (`anniaudio-unit-tests.exe`, `.\anniaudio.bat check unit`).
- clang-format style (`.clang-format`, `tools/clang_format.py`), applied to the
  engine and enforced by the lint check.
- The engine builds with `/W4 /WX`: compiler warnings are build failures.
- `anniaudio-engine --help`; the engine reports its version at startup.

## [0.3.0] - 2026-12-09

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
