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

// The inside of AudioMixerMatrix, shared by its source files (not part of the
// engine's interface):
//   AudioMixerMatrix.cpp            outputs, inputs, groups, the routes (rebuildLocked), the state
//   AudioMixerMatrix_config.cpp     loading, saving and the autosave thread
//   AudioMixerMatrix_devices.cpp    the maintenance pass: lost and returning devices, the
//                                   automatic output, single-cable app assignment
//   AudioMixerMatrix_modes.cpp      single-cable mode and mic path settings
//   AudioMixerMatrix_soundtest.cpp  the sound test
// Thread and lock rules: docs/ARCHITECTURE.md ("Who owns what").

#pragma once

#include "AudioMixerMatrix.hpp"
#include "log.hpp"
#include "process_utils.hpp"
#include "single_cable.hpp"

#include "InputProcessor.hpp"
#include "GroupBus.hpp"
#include "LevelProbe.hpp"
#include "OutputMixer.hpp"
#include "audio_utils.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <windows.h>
#include <mmdeviceapi.h>

namespace anniaudio::core {

using Microsoft::WRL::ComPtr;

namespace detail {

// Device names in any case, accents included ("MARTÍN" = "Martín"): Windows'
// own case-insensitive comparison on the UTF-16 names.
inline bool sameNameCi(const std::string& a, const std::string& b)
{
    if (a == b) return true;
    const std::wstring wa = utf8ToWide(a);
    const std::wstring wb = utf8ToWide(b);
    return CompareStringOrdinal(wa.c_str(), static_cast<int>(wa.size()), wb.c_str(),
                                static_cast<int>(wb.size()), TRUE) == CSTR_EQUAL;
}

inline float pctToLin(float pct)
{
    return pct / 100.0f;
}
inline float clampPct(float pct, float maxPct)
{
    if (!std::isfinite(pct)) return 0.0f;
    return std::clamp(pct, 0.0f, maxPct);
}

inline float linToPct(float lin)
{
    return lin * 100.0f;
}

// Send gain of a group towards one output; unity when no entry exists.
inline float groupGainFor(const GroupConfig& g, const std::string& outName)
{
    auto it = g.outputGains.find(outName);
    return it != g.outputGains.end() ? it->second : 1.0f;
}

inline InputProcessorConfig toInputProcessorConfig(const InputConfig& in)
{
    InputProcessorConfig ic;
    ic.name = in.name;
    ic.type = in.type;
    ic.source = in.source;
    ic.denoise = in.denoise;
    ic.eqPreset = in.eqPreset;
    ic.spatial = in.spatial;
    ic.azimuth = in.azimuth;
    ic.elevation = in.elevation;
    ic.hrtfPath = in.hrtfPath;
    ic.volume = in.volume;
    ic.muted = in.muted;
    return ic;
}

inline bool inputCfgNeedsRestart(const InputConfig& a, const InputConfig& b)
{
    return a.type != b.type || a.source != b.source || a.denoise != b.denoise || a.eqPreset != b.eqPreset ||
           a.spatial != b.spatial || a.hrtfPath != b.hrtfPath;
}

inline const char* const palette[] = { "#3b82f6", "#ef4444", "#22c55e", "#eab308", "#a855f7",
                                       "#ec4899", "#06b6d4", "#f97316", "#84cc16", "#6366f1" };
inline std::atomic<size_t> paletteIndex{ 0 };

inline std::string nextColor()
{
    size_t i = paletteIndex.fetch_add(1) % (sizeof(palette) / sizeof(palette[0]));
    return palette[i];
}

// Listing devices and sessions asks Windows and can be slow: the API calls
// use their own enumerator and never hold the matrix lock for it (0.13.4).
inline ComPtr<IMMDeviceEnumerator> ownEnumerator()
{
    EnsureComInitializedOnThisThread();
    ComPtr<IMMDeviceEnumerator> en;
    if (FAILED(createDeviceEnumerator(en))) return nullptr;
    return en;
}

} // namespace detail

using namespace detail;

struct AudioMixerMatrix::Impl {
    struct InputEntry {
        InputConfig cfg;
        std::unique_ptr<InputProcessor> processor;
        std::string error;    // why the last open attempt failed; empty when fine
        bool offline = false; // the failure is "device not connected", not an error
        bool listed = false;  // its device was in the last endpoint list
        std::chrono::steady_clock::time_point failedAt{};
        int failures = 0; // consecutive failed opens, for the retry back-off
    };

    // An output in the config whose device could not be opened (unplugged at
    // startup, lost later and not back yet). It stays in the config and the
    // state, keeps its level and mute, and is retried by maintainDevices().
    struct PendingOutput {
        float master = 1.0f; // linear
        bool muted = false;
        std::string error;
        bool offline = false; // not connected, rather than failing to open
        bool listed = false;  // its device was in the last endpoint list
        std::chrono::steady_clock::time_point failedAt{};
        int failures = 0;
    };

    // A failed device is retried after 5 s, then 10, 20, 40, and at most once
    // a minute. Every mutation (each volume tick while dragging a fader) runs
    // rebuildLocked(); without the throttle a missing device was re-opened and
    // logged on every one of them.
    static constexpr std::chrono::seconds kRetryBase{ 5 };
    static constexpr std::chrono::seconds kRetryMax{ 60 };
    static std::chrono::steady_clock::duration retryDelay(int failures)
    {
        auto d = std::chrono::duration_cast<std::chrono::steady_clock::duration>(kRetryBase);
        for (int i = 1; i < failures && d < kRetryMax; ++i) d *= 2;
        return std::min<std::chrono::steady_clock::duration>(d, kRetryMax);
    }
    static bool retryDue(std::chrono::steady_clock::time_point failedAt, int failures)
    {
        return std::chrono::steady_clock::now() - failedAt >= retryDelay(failures);
    }

    // Debug trace of an offline device's retries, after `failures` failed
    // opens: one line per retry while the delay grows, one more when it
    // reaches the cap, then nothing. A device left unplugged for days used to
    // add a line every minute and push everything else out of /api/logs.
    // An application input that follows an executable name across restarts.
    static bool followsApp(const InputConfig& cfg)
    {
        return cfg.type == "application" && isExecutableName(cfg.source);
    }

    static void logOfflineRetry(const char* kind, const std::string& name, int failures)
    {
        const auto next = retryDelay(failures);
        const long long secs = std::chrono::duration_cast<std::chrono::seconds>(next).count();
        if (next < kRetryMax) {
            ANNI_LOGD("mixer", "%s '%s' still offline; next check in %lld s", kind, name.c_str(), secs);
        } else if (retryDelay(failures - 1) < kRetryMax) {
            ANNI_LOGD("mixer", "%s '%s' still offline; checking every %lld s from now on, quietly", kind,
                      name.c_str(), secs);
        }
    }

    mutable std::recursive_mutex mtx;
    std::map<std::string, std::unique_ptr<OutputMixer>> outputs;
    std::map<std::string, PendingOutput> pendingOutputs;

    // Windows-volume link: the mixer-wide switch and the outputs that opted
    // out (by name, so the setting survives the device going offline).
    bool windowsVolume = true;
    std::set<std::string> ownVolumeOutputs;
    // Output latency targets by name (absent = the default).
    std::map<std::string, uint32_t> outputLatency;
    uint32_t latencyFor(const std::string& name) const
    {
        auto it = outputLatency.find(name);
        return it == outputLatency.end() ? 0 : it->second;
    }
    // Per-output settings for a newly opened OutputMixer.
    void applyOutputSettings(const std::string& name, OutputMixer& out)
    {
        out.setLatencyMs(latencyFor(name));
        out.setShortPeriodAllowed(noShortPeriod.count(name) == 0);
        // A new output opens with automatic latency; a set value (or a device
        // whose short periods misbehaved) needs the normal buffer, so reopen
        // it before it starts.
        if (out.shortPeriod() && (latencyFor(name) != 0 || noShortPeriod.count(name)) && !out.running())
            reopenLocked(name, out);
        applyVolumeLink(name, out);
    }
    // Opens the device of an output again, for settings that decide how. rebuildLocked()
    // has to follow: it makes one that failed pending, and starts one that did not run
    // because its device had just been lost. Caller holds mtx.
    bool reopenLocked(const std::string& name, OutputMixer& out)
    {
        const float master = out.masterVolume(); // Windows' while it is linked
        const bool muted = out.masterMuted();
        const bool wasRunning = out.running();
        if (takeOpenFault()) out.failNextInit("failed by a test hook");
        if (out.init(deviceFor(name))) {
            if (wasRunning) out.start();
            return true;
        }
        out.setSoftwareLevels(master, muted); // kept while it waits
        return false;
    }
    // An output whose device could not be opened again plays nothing. Until
    // 0.13.15.1 it stayed among the open ones, looked fine and was never tried
    // again; now it waits like one that failed to open at the start. True when
    // there was one. Caller holds mtx and rebuilds the routes afterwards.
    bool closedOutputsToPendingLocked()
    {
        bool any = false;
        for (auto it = outputs.begin(); it != outputs.end();) {
            OutputMixer& out = *it->second;
            if (out.isOpen()) {
                ++it;
                continue;
            }
            PendingOutput p;
            p.master = out.masterVolume();
            p.muted = out.masterMuted();
            p.error = out.lastError();
            p.offline = out.deviceMissing();
            p.failedAt = std::chrono::steady_clock::now();
            p.failures = 1;
            if (p.offline)
                ANNI_LOGI("mixer", "output '%s' went offline (%s); waiting for it", it->first.c_str(),
                          p.error.c_str());
            else
                ANNI_LOGW("mixer", "output '%s' could not be opened again (%s); trying again",
                          it->first.c_str(), p.error.c_str());
            pendingOutputs[it->first] = p;
            it = outputs.erase(it);
            any = true;
        }
        return any;
    }
    bool followsWindows(const std::string& name) const
    {
        return windowsVolume && ownVolumeOutputs.count(name) == 0;
    }
    void applyVolumeLink(const std::string& name, OutputMixer& out) const
    {
        const bool before = out.windowsVolumeLinked();
        out.setWindowsVolumeLinked(followsWindows(name));
        if (out.windowsVolumeLinked() && !before) {
            ANNI_LOGI("mixer", "output '%s' follows its Windows volume (%.0f%%%s)", name.c_str(),
                      out.masterVolume() * 100.0f, out.masterMuted() ? ", muted" : "");
        }
    }
    std::map<InputId, InputEntry> inputs;
    std::map<GroupId, GroupConfig> groups;
    std::map<std::pair<GroupId, std::string>, std::shared_ptr<GroupBus>> groupBuses;

    std::atomic<InputId> nextInputId{ 1 };
    std::atomic<GroupId> nextGroupId{ 1 };

    ComPtr<IMMDeviceEnumerator> enumerator;

    // Debounced autosave (see AudioMixerMatrix::autosaveLoop).
    std::mutex saveMtx;
    std::condition_variable saveCv;
    bool saveDirty = false;
    bool saveQuit = false;
    bool saveFailing = false; // the last autosave failed; logged once
    std::thread saveThread;

    // Device recovery (see AudioMixerMatrix::maintainDevices).
    static constexpr std::chrono::seconds kMaintenanceInterval{ 2 };
    std::mutex maintMtx;
    std::condition_variable maintCv;
    bool maintQuit = false;
    std::thread maintThread;
    // One maintenance pass at a time (the thread, or a test calling it), and
    // the pass's own enumerator, used without mtx.
    std::mutex passMtx;
    std::atomic<bool> testHooks{ false };
    std::atomic<bool> defaultChanges{ true };
    DefaultKeeper keeper; // under mtx
    // Test hooks (setOpenFault, armCrashDuringSave).
    std::atomic<int> failOpens{ 0 };
    std::atomic<uint32_t> openDelayMs{ 0 };
    std::atomic<bool> crashDuringSave{ false };
    // Called before each open of the maintenance pass and of an output being
    // added, without mtx: waits as
    // a slow driver would and says whether this open is to fail.
    bool openFaultInjected()
    {
        if (!testHooks.load()) return false;
        if (const uint32_t ms = openDelayMs.load())
            std::this_thread::sleep_for(std::chrono::milliseconds(ms));
        return takeOpenFault();
    }
    // Without the wait, for an open under mtx.
    bool takeOpenFault()
    {
        if (!testHooks.load()) return false;
        int n = failOpens.load();
        while (n > 0 && !failOpens.compare_exchange_weak(n, n - 1)) {}
        return n > 0;
    }
    std::vector<std::string> problems; // reportProblem(); under mtx
    ComPtr<IMMDeviceEnumerator> passEnumerator;
    // What the last pass (every 2 s) saw running, null when it had no need to
    // look; under mtx. Lists for display use it instead of making their own.
    std::shared_ptr<const std::vector<ProcessEntry>> lastProcesses;

    // Single-cable mode. The scan is part of the maintenance pass, mostly outside
    // `mtx` (listing audio sessions takes a few ms).
    SingleCableConfig singleCable;
    MicPathConfig micPath;
    // What the watchdog does with the Windows defaults while the engine is
    // down (default_fallback.hpp); worked out by maintainDevices().
    std::vector<FallbackStep> fallbackPlan;

    // The automatic output (output_follow.hpp): the order of the devices it
    // follows and the one it plays on now ("" = none connected).
    FollowOrder follow;
    std::string autoDevice;
    static bool isAuto(const std::string& name) { return name == kAutoOutputName; }
    // What to open for an output name: the device the automatic output follows.
    std::string deviceFor(const std::string& name) const
    {
        if (!isAuto(name)) return name;
        return autoDevice.empty() ? std::string("headphones or speakers") : autoDevice;
    }
    static std::vector<FollowDevice> followDevices(const std::vector<EndpointInfo>& eps,
                                                   std::string* windowsDefault)
    {
        std::vector<FollowDevice> out;
        for (const auto& e : eps) {
            if (!e.isRender) continue;
            if (e.isDefault && windowsDefault) *windowsDefault = e.name;
            out.push_back({ e.name, e.formFactor, e.enumerator });
        }
        return out;
    }
    // Feeds the devices to the order; true when the device to play on changed.
    // `orderChanged` is set when the order (saved in the config) changed.
    bool updateFollow(const std::vector<EndpointInfo>& eps, bool& orderChanged)
    {
        std::string def;
        const auto devs = followDevices(eps, &def);
        orderChanged = follow.update(devs, def) || orderChanged;
        const std::string next = follow.pick(devs);
        if (next == autoDevice) return false;
        autoDevice = next;
        return true;
    }

    void planDefaults(const std::vector<EndpointInfo>& eps)
    {
        FallbackUse use;
        for (const auto& kv : inputs)
            if (kv.second.cfg.type == "device") use.recordedOutputs.push_back(kv.second.cfg.source);
        if (singleCable.enabled()) use.recordedOutputs.push_back(singleCable.device);
        for (const auto& kv : outputs)
            if (kv.second->running()) use.outputs.push_back(kv.first);
        for (const auto& kv : outputs)
            if (!kv.second->running()) use.outputs.push_back(kv.first);
        for (const auto& kv : pendingOutputs) use.outputs.push_back(kv.first);
        for (const auto& g : groups) {
            if (!micPath.enabled() || g.second.name != micPath.group) continue;
            for (InputId id : g.second.inputIds) {
                auto it = inputs.find(id);
                if (it != inputs.end() && it->second.cfg.type == "device")
                    use.microphones.push_back(it->second.cfg.source);
            }
        }
        for (const auto& kv : inputs)
            if (kv.second.cfg.type == "device") use.microphones.push_back(kv.second.cfg.source);
        use.restoreOutput = singleCable.restoreDefault;
        use.restoreRecording = micPath.restoreDefault;
        fallbackPlan = planFallback(eps, use);
    }
    // Reads the mic cable's recording side while the mic path is on.
    std::unique_ptr<LevelProbe> micProbe;
    // Sound tests: the last good result per output, and the output a running
    // test keeps started (the rebuild leaves it alone).
    std::map<std::string, SoundTestResult> soundTests;
    // Outputs whose short periods misbehaved this run: opened with the normal
    // period from then on.
    std::set<std::string> noShortPeriod;
    std::string soundTestOutput;
    std::atomic<bool> soundTestRunning{ false };
    std::string micProbeError;
    // Start, restart or stop the probe to match the mic path. Caller holds mtx.
    void syncMicProbe()
    {
        if (!micPath.enabled()) {
            micProbe.reset();
            micProbeError.clear();
            return;
        }
        if (micProbe && micProbe->running() && micProbe->device() == micPath.capture) return;
        if (!micProbe) micProbe = std::make_unique<LevelProbe>();
        std::string why;
        if (micProbe->start(micPath.capture, &why)) {
            micProbeError.clear();
        } else if (why != micProbeError) {
            ANNI_LOGD("mixer", "mic path check: %s", why.c_str());
            micProbeError = why;
        }
    }
    std::string rulesUser, rulesFallback;
    std::string rulesLoadedFrom;
    std::filesystem::file_time_type rulesStamp{};
    AppRules rules;
    std::vector<CableApp> unassigned;
    std::set<std::string> reportedUnassigned; // "exe|reason", logged once

    // Re-reads app-rules.json when it (or which file is used) changed.
    void reloadRulesIfChanged()
    {
        namespace fs = std::filesystem;
        std::error_code ec;
        std::string path = rulesUser;
        if (path.empty() || !fs::exists(utf8Path(path), ec)) path = rulesFallback;
        if (path.empty() || !fs::exists(utf8Path(path), ec)) {
            if (!rulesLoadedFrom.empty()) rules = {};
            rulesLoadedFrom.clear();
            return;
        }
        const auto stamp = fs::last_write_time(utf8Path(path), ec);
        if (ec || (path == rulesLoadedFrom && stamp == rulesStamp)) return;
        std::ifstream f(utf8Path(path), std::ios::binary);
        std::string text((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
        rules = parseAppRules(text);
        rulesLoadedFrom = path;
        rulesStamp = stamp;
        ANNI_LOGD("mixer", "app rules: %zu rule(s), %zu ignored, from '%s'", rules.rules.size(),
                  rules.ignore.size(), path.c_str());
    }

    OutputMixer* findOutputMixer(const std::string& name) const
    {
        auto it = outputs.find(name);
        return it != outputs.end() ? it->second.get() : nullptr;
    }

    bool ensureEnumerator()
    {
        if (enumerator) return true;
        HRESULT hr = createDeviceEnumerator(enumerator);
        return SUCCEEDED(hr);
    }

    InputProcessor* ensureInputProcessorLocked(InputId id)
    {
        auto it = inputs.find(id);
        if (it == inputs.end()) return nullptr;

        // It runs already: just make sure its 3D direction is up to date
        // (setDirection is a no-op when unchanged).
        const InputConfig& cfg = it->second.cfg;
        if (it->second.processor) {
            it->second.processor->setDirection(cfg.azimuth, cfg.elevation);
            return it->second.processor.get();
        }

        if (!it->second.error.empty() && !retryDue(it->second.failedAt, it->second.failures)) {
            return nullptr;
        }
        return takeInputLocked(it->second, openInput(cfg));
    }

    // Opening an input, in two halves: openInput() does the slow device work
    // and needs no lock (maintainDevices() runs it outside mtx);
    // takeInputLocked() records the result. InputProcessor logs the reason
    // for a failure itself; it is kept for the API status.
    struct InputOpen {
        std::unique_ptr<InputProcessor> proc;
        std::string error;
        bool missing = false;
    };
    static InputOpen openInput(const InputConfig& cfg)
    {
        InputOpen r;
        auto proc = std::make_unique<InputProcessor>();
        if (!proc->init(toInputProcessorConfig(cfg)) || !proc->start()) {
            r.missing = proc->deviceMissing();
            r.error = proc->lastError();
            if (r.error.empty()) r.error = "failed to open";
            return r;
        }
        r.proc = std::move(proc);
        return r;
    }
    InputProcessor* takeInputLocked(InputEntry& e, InputOpen r)
    {
        const InputConfig& cfg = e.cfg;
        if (!r.proc) {
            const bool wasOffline = e.offline;
            e.offline = r.missing;
            e.error = r.error;
            if (e.offline && !wasOffline) {
                ANNI_LOGI("mixer", "input '%s' is offline (%s); waiting for it", cfg.name.c_str(),
                          e.error.c_str());
            }
            e.failedAt = std::chrono::steady_clock::now();
            ++e.failures;
            // An app followed by name is re-checked every 2 s by maintainDevices(),
            // not on the back-off, so there is no retry schedule to trace.
            if (e.offline && wasOffline && !followsApp(cfg)) logOfflineRetry("input", cfg.name, e.failures);
            return nullptr;
        }
        // The level and direction may have changed while it was opening.
        r.proc->setLevel(cfg.volume, cfg.muted);
        r.proc->setDirection(cfg.azimuth, cfg.elevation);
        if (e.failures > 0) ANNI_LOGI("mixer", "input '%s' is available again", cfg.name.c_str());
        e.error.clear();
        e.offline = false;
        e.failures = 0;
        e.processor = std::move(r.proc);
        return e.processor.get();
    }
    // Whether rebuildLocked() would open this input: a group with an open
    // output wants it.
    bool inputWantedLocked(InputId id) const
    {
        for (const auto& g : groups) {
            if (std::find(g.second.inputIds.begin(), g.second.inputIds.end(), id) == g.second.inputIds.end())
                continue;
            for (const auto& o : g.second.outputIds)
                if (outputs.count(o)) return true;
        }
        return false;
    }

    // Detach a processor from every bus (waiting out any mix that is reading
    // it) before destroying it. Destroying first left buses holding a dangling
    // pointer that the render thread kept mixing from: toggling denoise/EQ on a
    // live input crashed the mixer with an access violation.
    void destroyProcessorLocked(InputEntry& entry)
    {
        if (!entry.processor) return;
        for (auto& kv : groupBuses) kv.second->removeInput(*entry.processor);
        entry.processor.reset();
    }

    void stopInputProcessorLocked(InputId id)
    {
        auto it = inputs.find(id);
        if (it != inputs.end()) destroyProcessorLocked(it->second);
    }

    void pruneUnusedInputProcessorsLocked()
    {
        std::set<InputId> used;
        for (const auto& kv : groupBuses) {
            for (InputProcessor* p : kv.second->inputProcessors()) {
                for (const auto& ik : inputs) {
                    if (ik.second.processor.get() == p) {
                        used.insert(ik.first);
                        break;
                    }
                }
            }
        }
        for (auto& kv : inputs) {
            if (!used.count(kv.first)) destroyProcessorLocked(kv.second);
        }
    }

    void rebuildLocked();
};

} // namespace anniaudio::core
