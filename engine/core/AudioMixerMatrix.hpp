// AnniAudio - system-wide audio mixer for Windows 11
// Copyright (C) 2026 KoiNoYume7
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.
//
// SPDX-License-Identifier: GPL-3.0-or-later

#pragma once

#include "audio_utils.hpp"
#include "default_fallback.hpp"
#include "default_keeper.hpp"
#include "output_follow.hpp"
#include "single_cable.hpp"

#include <atomic>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace anniaudio::core {

using InputId = uint32_t;
using GroupId = uint32_t;

// An audio source that feeds into one or more groups.
// type = "device" uses a WASAPI endpoint name as source (render loopback or capture).
// type = "application" captures one application via Windows process loopback.
// Its source is an executable name ("spotify.exe"): the mixer captures that
// app's root process tree, shows the input offline while the app is not
// running, and re-attaches when it starts again. A decimal process ID is still
// accepted and captures exactly that process (gone for good once it exits).
struct InputConfig {
    std::string name;
    std::string type = "device";
    // Capture-side DSP applied wherever this input is routed (see
    // InputConfig): RNNoise suppression and/or a named EQ preset.
    bool denoise = false;
    std::string eqPreset; // "" = off; "voice"
    // HRTF binaural positioning (see InputConfig / dsp::Spatializer).
    bool spatial = false;
    float azimuth = 0.0f;   // 0 = front, +90 = left, -90 = right
    float elevation = 0.0f; // 0 = ear level, +90 = above
    std::string hrtfPath;   // SOFA file; empty -> bundled MIT KEMAR
    std::string source;
    // The input's own level into every group it feeds (linear, 1.0 = unity,
    // up to 2.0) and mute: per-app volume for application inputs.
    float volume = 1.0f;
    bool muted = false;
};

// A mix bus (route / group). It has one fader/mute, one colour, a list of
// inputs, and a list of output names it is connected to. All inputs in the
// group are summed and controlled by the group fader.
//
struct GroupConfig {
    std::string name;
    std::string color = "#3b82f6";
    std::vector<InputId> inputIds;
    std::vector<std::string> outputIds;
    // Per-output send gain (output name -> linear gain, 1.0 = unity). The
    // effective group send volume is group volume * send gain, so one
    // group can e.g. run at 100% into headphones but 15% into speakers.
    // Outputs without an entry are at unity.
    std::map<std::string, float> outputGains;
    float volume = 1.0f;
    bool muted = false;
    std::optional<int> knobIndex;
};

struct InputSnapshot {
    InputId id = 0;
    std::string name;
    std::string type;
    std::string source;
    bool denoise = false;
    std::string eqPreset;
    bool spatial = false;
    float azimuth = 0.0f;
    float elevation = 0.0f;
    std::string hrtfPath;
    float volume = 100.0f; // percent, 0-200
    bool muted = false;
    float peak = 0.0f; // after volume and mute
    float rms = 0.0f;
    // How old the newest captured audio is when it reaches the mixer (ms,
    // from WASAPI packet timestamps; 0 = unknown).
    float captureMs = 0.0f;
    // How often packets arrive (ms): about 3 for a recording device with
    // short periods (InputProcessor::periodMs), else 10.
    float periodMs = 0.0f;
    // "active" (capturing), "idle" (not routed to any open output),
    // "offline" (device not connected, or the application not running; used
    // again when it is back) or "error" (could not be opened for another
    // reason; see error).
    std::string status = "idle";
    std::string error;
    uint32_t pid = 0; // process captured by an application input; 0 = none
};

struct GroupSnapshot {
    GroupId id = 0;
    std::string name;
    std::string color;
    std::vector<InputId> inputIds;
    std::vector<std::string> outputIds;
    std::map<std::string, float> outputGains; // output name -> send gain in percent
    float volume = 100.0f;
    bool muted = false;
    std::optional<int> knobIndex;
    float peak = 0.0f;
    float rms = 0.0f;
};

// The result of a sound test (runSoundTest): a sweep played on an output and
// recorded by a mic. Windows' timestamps on both sides split the delay into
// the part Windows sees and the part after it.
struct SoundTestResult {
    bool ok = false;
    std::string error; // why it failed (ok = false)
    std::string output;
    std::string input; // the mic that listened
    // From the moment Windows plays the sound to the moment the mic records
    // it: what Windows cannot see (a Bluetooth link, the speaker, the air, the
    // mic's own processing), ms.
    float afterWindowsMs = 0.0f;
    // At the time of the test: the audio queued at the device (the mixer's
    // part, as Windows reports it) and the output's measured path from a
    // source to Windows' playback (0 = nothing was playing), ms.
    float queueMs = 0.0f;
    float pathMs = 0.0f;
    float spreadMs = 0.0f; // how far the repeats disagreed
    int heard = 0;         // repeats heard, of kSoundTestRepeats
    float snr = 0.0f;      // of the weakest repeat heard
    int64_t at = 0;        // when (Unix time, s)
};

struct OutputSnapshot {
    std::string name;
    // The device it plays on: its name, or for the automatic output
    // (kAutoOutputName) the device it follows now ("" = none connected).
    std::string device;
    float master = 100.0f;
    bool muted = false;
    // Whether this output follows the device's Windows volume (its setting),
    // and whether it does right now (off when the mixer runs with
    // --no-windows-volume, while offline, or if the device has no control).
    bool windowsVolume = true;
    bool windowsVolumeActive = false;
    // Latency target (ms; 0 = automatic, see OutputMixer::setLatencyMs) and, at runtime
    // (0 when not rendering): the audio queued at the device, the audio
    // waiting at the sources feeding it (ms) and the largest clock correction
    // among those sources (ppm).
    uint32_t latencyMs = 0;
    float bufferMs = 0.0f;
    float sourceMs = 0.0f;
    float driftPpm = 0.0f;
    // Measured recording-to-playback time of the slowest source (ms; 0 =
    // unknown). See OutputMixer::pathMs.
    float pathMs = 0.0f;
    // The device period in use (ms) and whether it is a short one (automatic
    // latency on a device that offers it).
    float periodMs = 0.0f;
    bool shortPeriod = false;
    // Counted since the output started: the device ran dry (audible gaps) and
    // sources feeding it ran dry (waited for).
    uint64_t glitches = 0;
    uint64_t underruns = 0;
    // The last successful sound test on this output (hasSoundTest).
    bool hasSoundTest = false;
    SoundTestResult soundTest;
    std::vector<GroupId> groupIds;
    // How many groups the output is mixing right now: one per group routed to
    // it while it is open, 0 while offline. Fewer means a route is not playing.
    uint32_t mixingGroups = 0;
    float masterPeak = 0.0f;
    float masterRms = 0.0f;
    // "active" (rendering), "idle" (no group routed here, stream paused),
    // "offline" (device not connected; used again when it is back) or
    // "error" (could not be opened for another reason; see error).
    std::string status = "idle";
    std::string error;
};

// Mic path: a group (the processed mic) sends into a virtual cable, and apps
// use that cable's recording side as their microphone.
struct MicPathConfig {
    std::string group;          // the mic group; empty = off
    std::string output;         // the cable's playback side, a mixer output
    std::string capture;        // the cable's recording side, what apps select
    std::string restoreDefault; // the default recording device before (to switch back)
    bool enabled() const { return !group.empty(); }
};

struct MixerStateSnapshot {
    bool running = false;
    uint16_t controlPort = 8850;
    std::string bindAddress = "127.0.0.1";
    std::string apiKey;                      // empty = no auth; not broadcast in API state
    std::vector<std::string> allowedOrigins; // web pages that may use the API; not broadcast
    std::vector<InputSnapshot> inputs;
    std::vector<GroupSnapshot> groups;
    std::vector<OutputSnapshot> outputs;
    SingleCableConfig singleCable;
    MicPathConfig micPath;
    // The automatic output's order, most recent first (output_follow.hpp),
    // and the device it plays on now.
    std::vector<std::string> autoOutputOrder;
    std::string autoOutputDevice;
    // Single-cable mode keeping the cable the Windows default (0.13.8).
    KeeperState keeper = KeeperState::Off;
    uint32_t keeperTookBack = 0;
    std::string keeperLastFrom;
    std::string keeperError;
};

// Mixer routing matrix: inputs -> groups -> outputs.
//
// Inputs are captured and processed once by an InputProcessor, then mixed into
// per-(group, output) GroupBus instances, and finally rendered by per-output
// OutputMixers. The public API and persistence format are unchanged.
// Level ranges, in percent. Setters clamp to these; the API rejects values
// outside them.
constexpr float kMaxGroupVolumePct = 200.0f;
constexpr float kMaxSendGainPct = 200.0f;
constexpr float kMaxMasterPct = 200.0f;
constexpr float kMaxInputPct = 200.0f;
// Output latency targets (ms) that can be set; 0 is automatic.
constexpr uint32_t kMinLatencyMs = 10;
constexpr uint32_t kMaxLatencyMs = 200;

class AudioMixerMatrix {
public:
    using RouteId = uint64_t; // internal only; not exposed through the API

    AudioMixerMatrix();
    ~AudioMixerMatrix();

    AudioMixerMatrix(const AudioMixerMatrix&) = delete;
    AudioMixerMatrix& operator=(const AudioMixerMatrix&) = delete;

    // -----------------------------------------------------------------------
    // Outputs
    // -----------------------------------------------------------------------
    // On failure, *error (if given) receives the reason; *exists is set when
    // the device it names is already an output (a part of a name matches a
    // device: "Line 1" opens "Line 1 (Virtual Audio Cable)").
    bool addOutput(const std::string& outputHint, std::string* error = nullptr, bool* exists = nullptr);
    bool removeOutput(const std::string& outputName);
    std::vector<std::string> outputNames() const;

    float outputMasterVolume(const std::string& outputName) const;
    float outputMasterPeak(const std::string& outputName) const;
    float outputMasterRms(const std::string& outputName) const;
    void setOutputMasterVolume(const std::string& outputName, float v);

    // Outputs follow their device's Windows volume and mute by default; see
    // OutputMixer::setWindowsVolumeLinked. Off for one output, the engine
    // applies its own gain instead. Returns false for an unknown output.
    bool setOutputWindowsVolume(const std::string& outputName, bool follow);
    // Mixer-wide switch, before load(): off, no output touches Windows'
    // volume (sandbox and test mixers). Per-output settings are kept.
    void setWindowsVolumeEnabled(bool enabled);

    // Latency target for an output: 0 = automatic, else
    // kMinLatencyMs..kMaxLatencyMs.
    // See OutputMixer::setLatencyMs.
    bool setOutputLatency(const std::string& outputName, uint32_t ms);
    uint32_t outputLatency(const std::string& outputName) const;

    // Sound test: plays a short sweep kSoundTestRepeats times on an output and
    // records it with a capture device (`input`, empty = the Windows default
    // recording device) to measure the delay after Windows. Makes a sound at
    // `level` (0..1 of full scale) whatever the master volume; refuses a muted
    // output. Blocks for about 4 s; one test at a time.
    static constexpr int kSoundTestRepeats = 3;
    SoundTestResult runSoundTest(const std::string& outputName, const std::string& input, float level);

    // -----------------------------------------------------------------------
    // Inputs
    // -----------------------------------------------------------------------
    std::optional<InputId> addInput(const InputConfig& cfg);
    bool removeInput(InputId id);
    bool updateInput(InputId id, const InputConfig& cfg); // re-creates routes for groups using it
    // Live HRTF direction change for a spatialized input — updates every group
    // send in place without rebuilding (glitch-free, safe at knob-turn rates).
    // Only meaningful while the input has spatial enabled.
    // Volume (percent, 0-200) and/or mute of one input; applied in place.
    bool setInputLevel(InputId id, std::optional<float> volumePct, std::optional<bool> muted);
    bool setInputDirection(InputId id, float azimuth, float elevation);

    // -----------------------------------------------------------------------
    // Groups
    // -----------------------------------------------------------------------
    std::optional<GroupId> addGroup(const GroupConfig& cfg);
    bool removeGroup(GroupId id);

    bool setGroupName(GroupId id, const std::string& name);
    bool setGroupColor(GroupId id, const std::string& color);
    bool setGroupVolume(GroupId id, float vol);
    bool setGroupMuted(GroupId id, bool muted);
    // Send gain (percent, 100 = unity) for one group -> output route.
    bool setGroupOutputGain(GroupId id, const std::string& output, float gainPct);
    bool setOutputMuted(const std::string& outputName, bool muted);
    bool outputMuted(const std::string& outputName) const;
    bool setGroupKnobIndex(GroupId id, std::optional<int> knobIndex);
    bool setGroupInputIds(GroupId id, std::vector<InputId> ids);
    bool setGroupOutputIds(GroupId id, std::vector<std::string> ids);

    bool addGroupInput(GroupId groupId, InputId inputId);
    bool removeGroupInput(GroupId groupId, InputId inputId);
    bool addGroupOutput(GroupId groupId, const std::string& outputName);
    bool removeGroupOutput(GroupId groupId, const std::string& outputName);

    // -----------------------------------------------------------------------
    // Transport / info
    // -----------------------------------------------------------------------
    bool start();
    void stop();
    bool running() const;

    MixerStateSnapshot snapshot() const;
    std::vector<EndpointInfo> listEndpoints() const;
    // Windows' per-app volume (percent, 0-100) and/or mute of a running app
    // (setApplicationLevel). Returns the sessions changed.
    int setApplicationLevel(uint32_t pid, std::optional<float> volumePct, std::optional<bool> muted,
                            std::string* error = nullptr);
    // What the watchdog does with the Windows defaults if the engine stops
    // (default_fallback.hpp); updated every 2 s by maintainDevices().
    std::vector<FallbackStep> defaultFallback() const;
    // The automatic output ("Automatic output", added like any output): play
    // on this connected device now (it goes to the front of the order).
    bool setAutoOutputDevice(const std::string& device, std::string* error = nullptr);
    std::vector<ApplicationInfo> listApplications() const;

    // -----------------------------------------------------------------------
    // Single-cable mode (see single_cable.hpp)
    // -----------------------------------------------------------------------
    SingleCableConfig singleCable() const;
    // With a device set, defaultGroup must name an existing group. An empty
    // device turns the mode off (restoreDefault is kept).
    bool setSingleCable(const SingleCableConfig& cfg, std::string* error = nullptr);
    // Apps playing on the cable that are in no group, and why (last pass).
    std::vector<CableApp> unassignedCableApps() const;
    MicPathConfig micPath() const;
    // On: the group must exist, the output must not be the single cable, and a
    // capture name is needed. Adds the output if it is not one yet, routes the
    // group to it (its latency stays as it is: automatic is already the
    // lowest that works). Off (empty group) only clears the setting: the output
    // and route stay. restoreDefault is kept as given.
    bool setMicPath(const MicPathConfig& cfg, std::string* error = nullptr);

    // End-to-end check of the mic path. While it is on, the engine reads the
    // cable's recording side (LevelProbe) and compares it with what it sends.
    struct MicPathSignal {
        bool probing = false;  // the recording side is being read
        float sent = 0.0f;     // peak into the cable, last second (linear)
        float received = 0.0f; // peak out of its recording side, last second
        std::string error;     // why the recording side cannot be read
    };
    MicPathSignal micPathSignal() const;

    // app-rules.json: the user's copy, else `fallback` (the starter template).
    void setAppRulesPaths(const std::string& user, const std::string& fallback);

    // -----------------------------------------------------------------------
    // Preset persistence & autosave
    // -----------------------------------------------------------------------
    bool save(const std::string& path) const;
    bool load(const std::string& path);
    // load() for a preset: the control API's port, address, key and web pages stay.
    bool loadPreset(const std::string& path);
    void setAutosavePath(const std::string& path);
    void setControlPort(uint16_t port);
    bool autosaveEnabled() const;
    std::string autosavePath() const;
    // Write any pending autosave now (autosave is otherwise debounced).
    void flushAutosave();

    // Device recovery, run every kMaintenanceInterval by a background thread
    // (public so tests and tools can trigger a pass). Re-opens inputs and
    // outputs whose device disappeared (unplugged, sleep/resume, driver reset)
    // or could not be opened, with a growing back-off so a device that stays
    // missing is not retried, or logged, more than once a minute.
    void maintainDevices();

    // Tests only, off unless enabled (anniaudio-engine mixer --test-hooks):
    // the output acts as if its device had disappeared (OutputMixer::
    // injectDeviceLoss); the next maintenance pass handles it like an unplug.
    void setTestHooksEnabled(bool enabled);
    bool testHooksEnabled() const;
    // Whether this engine may change Windows default devices: off for test and
    // sandbox mixers (anniaudio-engine mixer --no-default-changes). Off, POST
    // /api/endpoints/default is refused and single-cable mode only reports a
    // default it would take back.
    void setDefaultChangesAllowed(bool allowed);
    bool defaultChangesAllowed() const;
    bool injectOutputLoss(const std::string& outputName, std::string* error = nullptr);
    // Tests only: the next `failNext` device opens of the maintenance pass
    // fail as a real failure would (an error, not "not connected"), and each of
    // its opens first waits `delayMs`, as a slow driver does (0: no wait).
    bool setOpenFault(int failNext, uint32_t delayMs, std::string* error = nullptr);
    // Tests only: the next save of the config writes half its temporary file
    // and then ends the process, as a crash or power cut in the middle would.
    bool armCrashDuringSave(std::string* error = nullptr);

    // What went wrong at startup and was worked around (a config that could
    // not be read, entries skipped), for GET /api/health; logged as errors too.
    void reportProblem(const std::string& problem);
    std::vector<std::string> problems() const;

private:
    void keepCableDefault(const std::vector<EndpointInfo>& eps);
    struct Impl;
    std::unique_ptr<Impl> m_impl;
    mutable std::string m_autosavePath;
    mutable uint16_t m_controlPort = 8850;
    mutable std::string m_bindAddress = "127.0.0.1";
    mutable std::string m_apiKey;
    mutable std::vector<std::string> m_allowedOrigins;

    MixerStateSnapshot snapshotNoLock() const;
    // Writes the config file; logs and returns false on failure (unless quiet,
    // then *error receives the reason).
    // keepBackup: also copy what is written to <path>.bak (before it replaces
    // <path>), the copy a config broken later is recovered from (the autosave
    // does).
    bool saveSnapshot(const std::string& path, const MixerStateSnapshot& s, bool quiet = false,
                      std::string* error = nullptr, bool keepBackup = false) const;
    void maybeAutosave() const; // marks the config dirty; written by autosaveLoop()
    void autosaveLoop();
    void maintenanceLoop();
    void assignCableApps(
        const std::vector<EndpointInfo>& eps); // single-cable mode: put new apps on the cable in groups
    bool rebuildGroupRoutesLocked(GroupId id);
    bool addOutputLocked(const std::string& outputHint, std::string* error = nullptr,
                         bool* missing = nullptr);
    // The automatic output's device changed: reopen it there (or wait).
    void switchAutoOutputLocked();
};

} // namespace anniaudio::core
