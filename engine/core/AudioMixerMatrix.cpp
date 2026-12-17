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

#include "AudioMixerMatrix.hpp"
#include "log.hpp"
#include "process_utils.hpp"
#include "single_cable.hpp"

#include "InputProcessor.hpp"
#include "GroupBus.hpp"
#include "LevelProbe.hpp"
#include "OutputMixer.hpp"
#include "audio_utils.hpp"
#include "sweep_finder.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <condition_variable>
#include <filesystem>
#include <cstdio>
#include <fstream>
#include <iterator>
#include <map>
#include <mutex>
#include <nlohmann/json.hpp>
#include <set>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include <windows.h>
#include <mmdeviceapi.h>

namespace anniaudio::core {

using Microsoft::WRL::ComPtr;

namespace {

// Device names in any case, accents included ("MARTÍN" = "Martín"): Windows'
// own case-insensitive comparison on the UTF-16 names.
bool sameNameCi(const std::string& a, const std::string& b)
{
    if (a == b) return true;
    const std::wstring wa = utf8ToWide(a);
    const std::wstring wb = utf8ToWide(b);
    return CompareStringOrdinal(wa.c_str(), static_cast<int>(wa.size()), wb.c_str(),
                                static_cast<int>(wb.size()), TRUE) == CSTR_EQUAL;
}

float pctToLin(float pct)
{
    return pct / 100.0f;
}
float clampPct(float pct, float maxPct)
{
    if (!std::isfinite(pct)) return 0.0f;
    return std::clamp(pct, 0.0f, maxPct);
}

// Debounce window for autosave: a knob sweep produces one write, not fifty.
constexpr auto kAutosaveDelay = std::chrono::milliseconds(250);
// After a failed autosave (the file held open by another program), try again.
constexpr auto kAutosaveRetry = std::chrono::seconds(2);
float linToPct(float lin)
{
    return lin * 100.0f;
}

nlohmann::json toJson(const MixerStateSnapshot& s)
{
    nlohmann::json j;
    j["running"] = s.running;
    j["controlPort"] = s.controlPort;
    j["bindAddress"] = s.bindAddress;
    j["apiKey"] = s.apiKey;
    j["inputs"] = nlohmann::json::array();
    for (const auto& in : s.inputs) {
        nlohmann::json ij;
        ij["id"] = in.id;
        ij["name"] = in.name;
        ij["type"] = in.type;
        ij["source"] = in.source;
        ij["denoise"] = in.denoise;
        ij["volume"] = in.volume;
        ij["muted"] = in.muted;
        ij["eqPreset"] = in.eqPreset;
        ij["spatial"] = in.spatial;
        ij["azimuth"] = in.azimuth;
        ij["elevation"] = in.elevation;
        ij["hrtfPath"] = in.hrtfPath;
        ij["peak"] = in.peak;
        ij["rms"] = in.rms;
        ij["status"] = in.status;
        ij["error"] = in.error;
        j["inputs"].push_back(ij);
    }
    j["groups"] = nlohmann::json::array();
    for (const auto& g : s.groups) {
        nlohmann::json gj;
        gj["id"] = g.id;
        gj["name"] = g.name;
        gj["color"] = g.color;
        gj["inputIds"] = g.inputIds;
        gj["outputIds"] = g.outputIds;
        gj["outputGains"] = g.outputGains;
        gj["volume"] = g.volume;
        gj["muted"] = g.muted;
        gj["peak"] = g.peak;
        gj["rms"] = g.rms;
        gj["knobIndex"] = g.knobIndex.has_value() ? nlohmann::json(*g.knobIndex) : nlohmann::json(nullptr);
        j["groups"].push_back(gj);
    }
    j["outputs"] = nlohmann::json::array();
    for (const auto& o : s.outputs) {
        nlohmann::json oj;
        oj["name"] = o.name;
        oj["master"] = o.master;
        oj["muted"] = o.muted;
        oj["windowsVolume"] = o.windowsVolume;
        oj["latencyMs"] = o.latencyMs;
        oj["groupIds"] = o.groupIds;
        oj["masterPeak"] = o.masterPeak;
        oj["masterRms"] = o.masterRms;
        oj["status"] = o.status;
        oj["error"] = o.error;
        j["outputs"].push_back(oj);
    }
    j["singleCable"] = { { "device", s.singleCable.device },
                         { "defaultGroup", s.singleCable.defaultGroup },
                         { "restoreDefault", s.singleCable.restoreDefault } };
    j["micPath"] = { { "group", s.micPath.group },
                     { "output", s.micPath.output },
                     { "capture", s.micPath.capture },
                     { "restoreDefault", s.micPath.restoreDefault } };
    j["autoOutput"] = { { "order", s.autoOutputOrder } };
    return j;
}

// Send gain of a group towards one output; unity when no entry exists.
float groupGainFor(const GroupConfig& g, const std::string& outName)
{
    auto it = g.outputGains.find(outName);
    return it != g.outputGains.end() ? it->second : 1.0f;
}

InputProcessorConfig toInputProcessorConfig(const InputConfig& in)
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

bool inputCfgNeedsRestart(const InputConfig& a, const InputConfig& b)
{
    return a.type != b.type || a.source != b.source || a.denoise != b.denoise || a.eqPreset != b.eqPreset ||
           a.spatial != b.spatial || a.hrtfPath != b.hrtfPath;
}

const char* palette[] = { "#3b82f6", "#ef4444", "#22c55e", "#eab308", "#a855f7",
                          "#ec4899", "#06b6d4", "#f97316", "#84cc16", "#6366f1" };
std::atomic<size_t> paletteIndex{ 0 };

std::string nextColor()
{
    size_t i = paletteIndex.fetch_add(1) % (sizeof(palette) / sizeof(palette[0]));
    return palette[i];
}

} // namespace

struct AudioMixerMatrix::Impl {
    struct InputEntry {
        InputConfig cfg;
        std::unique_ptr<InputProcessor> processor;
        std::string error;    // why the last open attempt failed; empty when fine
        bool offline = false; // the failure is "device not connected", not an error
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
    void applyOutputSettings(const std::string& name, OutputMixer& out) const
    {
        out.setLatencyMs(latencyFor(name));
        out.setShortPeriodAllowed(noShortPeriod.count(name) == 0);
        // A new output opens with automatic latency; a set value (or a device
        // whose short periods misbehaved) needs the normal buffer, so reopen
        // it before it starts.
        if (out.shortPeriod() && (latencyFor(name) != 0 || noShortPeriod.count(name)) && !out.running()) {
            if (!out.init(deviceFor(name)))
                ANNI_LOGW("mixer", "output '%s': reopening for its latency failed: %s", name.c_str(),
                          out.lastError().c_str());
        }
        applyVolumeLink(name, out);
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

    // Single-cable mode. The scan runs on the maintenance thread, mostly
    // outside `mtx` (listing audio sessions is slow-ish); scanMtx serialises it.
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
    std::mutex scanMtx;
    ComPtr<IMMDeviceEnumerator> scanEnumerator;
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
        HRESULT hr =
            CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&enumerator));
        return SUCCEEDED(hr);
    }

    InputProcessor* ensureInputProcessorLocked(InputId id, const InputConfig& cfg)
    {
        auto it = inputs.find(id);
        if (it == inputs.end()) return nullptr;

        // If the processor exists and the config still matches, just make sure
        // its HRTF direction is up to date (setDirection is a no-op when unchanged).
        if (it->second.processor) {
            if (inputCfgNeedsRestart(it->second.cfg, cfg)) {
                destroyProcessorLocked(it->second);
            } else {
                it->second.processor->setDirection(cfg.azimuth, cfg.elevation);
                return it->second.processor.get();
            }
        }

        if (!it->second.error.empty() && !retryDue(it->second.failedAt, it->second.failures)) {
            return nullptr;
        }

        // InputProcessor logs the reason itself; keep it for the API status.
        auto proc = std::make_unique<InputProcessor>();
        InputProcessorConfig ipc = toInputProcessorConfig(cfg);
        if (!proc->init(ipc) || !proc->start()) {
            const bool wasOffline = it->second.offline;
            it->second.offline = proc->deviceMissing();
            it->second.error = proc->lastError();
            if (it->second.error.empty()) it->second.error = "failed to open";
            if (it->second.offline && !wasOffline) {
                ANNI_LOGI("mixer", "input '%s' is offline (%s); waiting for it", cfg.name.c_str(),
                          it->second.error.c_str());
            }
            it->second.failedAt = std::chrono::steady_clock::now();
            ++it->second.failures;
            // An app followed by name is re-checked every 2 s by maintainDevices(),
            // not on the back-off, so there is no retry schedule to trace.
            if (it->second.offline && wasOffline && !followsApp(cfg))
                logOfflineRetry("input", cfg.name, it->second.failures);
            return nullptr;
        }
        proc->setDirection(cfg.azimuth, cfg.elevation);
        if (it->second.failures > 0) {
            ANNI_LOGI("mixer", "input '%s' is available again", cfg.name.c_str());
        }
        it->second.error.clear();
        it->second.offline = false;
        it->second.failures = 0;
        it->second.cfg = cfg;
        it->second.processor = std::move(proc);
        return it->second.processor.get();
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

AudioMixerMatrix::AudioMixerMatrix() : m_impl(std::make_unique<Impl>())
{
    m_impl->saveThread = std::thread([this] { autosaveLoop(); });
    m_impl->maintThread = std::thread([this] { maintenanceLoop(); });
}

AudioMixerMatrix::~AudioMixerMatrix()
{
    {
        std::lock_guard<std::mutex> lk(m_impl->saveMtx);
        m_impl->saveQuit = true;
    }
    m_impl->saveCv.notify_all();
    if (m_impl->saveThread.joinable()) m_impl->saveThread.join(); // flushes pending save
    {
        std::lock_guard<std::mutex> lk(m_impl->maintMtx);
        m_impl->maintQuit = true;
    }
    m_impl->maintCv.notify_all();
    if (m_impl->maintThread.joinable()) m_impl->maintThread.join();
    stop();
}

bool AudioMixerMatrix::addOutput(const std::string& outputHint, std::string* error)
{
    auto out = std::make_unique<OutputMixer>();
    const bool isAuto = Impl::isAuto(outputHint);
    std::string device;
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        device = m_impl->deviceFor(outputHint);
    }
    if (!out->init(device)) {
        if (error) *error = isAuto ? "no headphones or speakers are connected" : out->lastError();
        return false;
    }

    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        const std::string key = isAuto ? std::string(kAutoOutputName) : out->outputName();
        m_impl->pendingOutputs.erase(key);
        m_impl->applyOutputSettings(key, *out);
        m_impl->outputs[key] = std::move(out);
        m_impl->rebuildLocked();
    }
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::removeOutput(const std::string& outputName)
{
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto it = m_impl->outputs.find(outputName);
        if (it != m_impl->outputs.end()) {
            it->second->stop();
            m_impl->outputs.erase(it);
        } else if (m_impl->pendingOutputs.erase(outputName) == 0) {
            return false;
        }
        m_impl->ownVolumeOutputs.erase(outputName);
        m_impl->outputLatency.erase(outputName);

        // Remove from all group output lists and drop any buses for this output.
        for (auto& gkv : m_impl->groups) {
            auto& outs = gkv.second.outputIds;
            outs.erase(std::remove(outs.begin(), outs.end(), outputName), outs.end());
        }
        m_impl->rebuildLocked();
    }
    maybeAutosave();
    return true;
}

std::vector<std::string> AudioMixerMatrix::outputNames() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    std::vector<std::string> names;
    names.reserve(m_impl->outputs.size());
    for (const auto& kv : m_impl->outputs) names.push_back(kv.first);
    for (const auto& kv : m_impl->pendingOutputs) names.push_back(kv.first);
    return names;
}

float AudioMixerMatrix::outputMasterVolume(const std::string& outputName) const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (auto* m = m_impl->findOutputMixer(outputName)) return linToPct(m->masterVolume());
    auto p = m_impl->pendingOutputs.find(outputName);
    return p != m_impl->pendingOutputs.end() ? linToPct(p->second.master) : 100.0f;
}

float AudioMixerMatrix::outputMasterPeak(const std::string& outputName) const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto* m = m_impl->findOutputMixer(outputName);
    return m ? m->masterPeak() : 0.0f;
}

float AudioMixerMatrix::outputMasterRms(const std::string& outputName) const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto* m = m_impl->findOutputMixer(outputName);
    return m ? m->masterRms() : 0.0f;
}

void AudioMixerMatrix::setOutputMasterVolume(const std::string& outputName, float v)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    const float lin = pctToLin(clampPct(v, kMaxMasterPct));
    if (auto* m = m_impl->findOutputMixer(outputName)) {
        m->setMasterVolume(lin);
    } else if (auto p = m_impl->pendingOutputs.find(outputName); p != m_impl->pendingOutputs.end()) {
        p->second.master = lin;
    }
    maybeAutosave();
}

bool AudioMixerMatrix::setOutputWindowsVolume(const std::string& outputName, bool follow)
{
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto* m = m_impl->findOutputMixer(outputName);
        if (!m && m_impl->pendingOutputs.count(outputName) == 0) return false;
        if (follow) {
            m_impl->ownVolumeOutputs.erase(outputName);
            m_impl->outputLatency.erase(outputName);
        } else {
            m_impl->ownVolumeOutputs.insert(outputName);
        }
        if (m) {
            const bool before = m->windowsVolumeLinked();
            m_impl->applyVolumeLink(outputName, *m);
            if (before && !m->windowsVolumeLinked()) {
                ANNI_LOGI("mixer", "output '%s' uses its own volume again", outputName.c_str());
            }
        }
    }
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setOutputLatency(const std::string& outputName, uint32_t ms)
{
    if (ms != 0) ms = std::clamp(ms, kMinLatencyMs, kMaxLatencyMs);
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto* m = m_impl->findOutputMixer(outputName);
        if (!m && m_impl->pendingOutputs.count(outputName) == 0) return false;
        if (m_impl->latencyFor(outputName) == ms) return true;
        if (ms == 0) {
            m_impl->outputLatency.erase(outputName);
        } else {
            m_impl->outputLatency[outputName] = ms;
        }
        const bool wasAuto = !m || m->latencyMs() == 0;
        if (m) m->setLatencyMs(ms);
        // Automatic latency may open the device with short periods; a set
        // value needs the normal buffer. Switching between them reopens it.
        if (m && wasAuto != (ms == 0)) {
            const bool wasRunning = m->running();
            if (m->init(m_impl->deviceFor(outputName))) {
                if (wasRunning) m->start();
            } else {
                ANNI_LOGW("mixer", "output '%s': reopening for the new latency failed: %s",
                          outputName.c_str(), m->lastError().c_str());
            }
        }
        ANNI_LOGI("mixer", "output '%s': latency %s", outputName.c_str(),
                  ms ? (std::to_string(ms) + " ms").c_str() : "automatic");
    }
    maybeAutosave();
    return true;
}

uint32_t AudioMixerMatrix::outputLatency(const std::string& outputName) const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return m_impl->latencyFor(outputName);
}

namespace {

std::string defaultCaptureName()
{
    EnsureComInitializedOnThisThread();
    ComPtr<IMMDeviceEnumerator> en;
    if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&en))))
        return {};
    auto dev = findDevice(en.Get(), eCapture, "");
    return dev ? friendlyName(dev.Get()) : std::string();
}

int64_t unixNow()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch())
        .count();
}

} // namespace

SoundTestResult AudioMixerMatrix::runSoundTest(const std::string& outputName, const std::string& input,
                                               float level)
{
    constexpr uint32_t kRate = InputProcessor::kProcessingRate;
    constexpr uint32_t kCh = InputProcessor::kProcessingChannels;
    constexpr size_t kSpacing = kRate * 8 / 10; // between repeats, 0.8 s
    constexpr double kMaxAfterS = 2.0;          // the longest delay looked for
    constexpr double kMaxSpreadMs = 2.0;        // repeats must agree this well

    SoundTestResult r;
    r.output = outputName;
    r.input = input.empty() ? defaultCaptureName() : input;
    if (r.input.empty()) {
        r.error = "no recording device to listen with";
        return r;
    }
    if (m_impl->soundTestRunning.exchange(true)) {
        r.error = "another sound test is running";
        return r;
    }
    struct Done {
        AudioMixerMatrix* m;
        bool startedHere = false;
        ~Done()
        {
            std::lock_guard<std::recursive_mutex> lk(m->m_impl->mtx);
            if (startedHere) {
                bool hasBus = false;
                for (const auto& bkv : m->m_impl->groupBuses)
                    if (bkv.first.second == m->m_impl->soundTestOutput) hasBus = true;
                auto* o = m->m_impl->findOutputMixer(m->m_impl->soundTestOutput);
                if (o && !hasBus && o->running()) o->stop();
            }
            m->m_impl->soundTestOutput.clear();
            m->m_impl->soundTestRunning.store(false);
        }
    } done{ this };

    // The output: playing (started for the test if no group feeds it) and not muted.
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto* o = m_impl->findOutputMixer(outputName);
        if (!o) {
            r.error = m_impl->pendingOutputs.count(outputName) ? "the output is offline" : "output not found";
            return r;
        }
        if (o->masterMuted()) {
            r.error = "the output is muted";
            return r;
        }
        m_impl->soundTestOutput = outputName;
        if (!o->running()) {
            if (!o->start()) {
                r.error = "could not start the output";
                return r;
            }
            done.startedHere = true;
        }
    }

    // The mic, raw: no noise suppression (it would remove the sweep).
    InputProcessor mic;
    InputProcessorConfig mc;
    mc.name = "sound test";
    mc.type = "device";
    mc.source = r.input;
    if (!mic.init(mc) || !mic.start()) {
        r.error = "could not open '" + r.input + "': " + mic.lastError();
        return r;
    }
    const auto& ring = mic.outputRing();
    const auto& clock = mic.sampleClock();
    const auto deadline = [](double s) {
        return std::chrono::steady_clock::now() + std::chrono::milliseconds(static_cast<int>(s * 1000));
    };
    // Let the mic settle (some ramp up their gain), and wait for timestamps.
    int64_t t = 0;
    for (auto until = deadline(1.0); std::chrono::steady_clock::now() < until;) {
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        if (clock.timeOf(ring.head(), t) &&
            std::chrono::steady_clock::now() > until - std::chrono::milliseconds(700))
            break;
    }
    if (!clock.timeOf(ring.head(), t)) {
        r.error = "'" + r.input + "' gives no audio or no timestamps";
        return r;
    }

    // Record from here; play the sweeps.
    const size_t startIdx = ring.head() - ring.head() % kCh;
    const std::vector<float> sweep = dsp::makeSweep(kRate);
    std::vector<float> signal((kSoundTestRepeats - 1) * kSpacing + sweep.size(), 0.0f);
    const float gain = std::clamp(level, 0.0f, 1.0f);
    for (int k = 0; k < kSoundTestRepeats; ++k)
        for (size_t i = 0; i < sweep.size(); ++i) signal[k * kSpacing + i] = gain * sweep[i];
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto* o = m_impl->findOutputMixer(outputName);
        if (!o || !o->playTestSignal(signal)) {
            r.error = "the output went away";
            return r;
        }
        r.pathMs = o->pathMs();
    }
    ANNI_LOGI("mixer", "sound test: '%s' -> '%s' at %.0f %%", outputName.c_str(), r.input.c_str(),
              gain * 100.0f);

    std::vector<float> rec;
    std::vector<float> tmp;
    size_t copied = startIdx;
    OutputMixer::TestSignalTiming timing;
    for (auto until = deadline(8.0); std::chrono::steady_clock::now() < until;) {
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        const size_t head = ring.head() - ring.head() % kCh;
        if (head - copied > ring.capacity()) {
            r.error = "the recording fell behind";
            return r;
        }
        tmp.resize(head - copied);
        ring.peek(tmp.data(), tmp.size(), copied);
        for (size_t i = 0; i + 1 < tmp.size(); i += kCh) rec.push_back(0.5f * (tmp[i] + tmp[i + 1]));
        copied = head;
        {
            std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
            auto* o = m_impl->findOutputMixer(outputName);
            if (!o || !o->running()) {
                r.error = "the output stopped during the test";
                return r;
            }
            timing = o->testSignalTiming();
            r.queueMs = o->bufferedMs();
        }
        const double lastPlay =
            static_cast<double>(timing.playAt) +
            static_cast<double>((kSoundTestRepeats - 1) * kSpacing + sweep.size()) * 1e7 / kRate;
        if (timing.done && timing.playAt != 0 &&
            static_cast<double>(qpcNow100ns()) > lastPlay + kMaxAfterS * 1e7)
            break;
    }
    mic.stop();
    if (!timing.done) {
        r.error = "the output did not play the test sound";
        return r;
    }
    if (timing.playAt == 0) {
        r.error = "the output does not report its play position";
        return r;
    }
    r.queueMs = static_cast<float>(timing.playAt - timing.writtenAt) / 10000.0f;

    // Find each repeat where it can be: from just before Windows plays it.
    int64_t recStart = 0;
    clock.timeOf(startIdx, recStart);
    dsp::SweepFinder finder(sweep);
    finder.analyse(rec.data(), rec.size());
    std::vector<double> after;
    double weakest = 0.0;
    for (int k = 0; k < kSoundTestRepeats; ++k) {
        const double playK =
            static_cast<double>(timing.playAt) + static_cast<double>(k * kSpacing) * 1e7 / kRate;
        const double idx = (playK - static_cast<double>(recStart)) * kRate / 1e7;
        const auto from = static_cast<size_t>(std::max(0.0, idx - 0.05 * kRate));
        const auto to = static_cast<size_t>(std::max(0.0, idx + kMaxAfterS * kRate));
        const auto hit = finder.find(from, to);
        if (!hit.found) continue;
        const auto whole = static_cast<size_t>(hit.at);
        int64_t heardAt = 0;
        if (!clock.timeOf(startIdx + whole * kCh, heardAt)) continue;
        const double heard =
            static_cast<double>(heardAt) + (hit.at - static_cast<double>(whole)) * 1e7 / kRate;
        after.push_back((heard - playK) / 10000.0);
        weakest = after.size() == 1 ? hit.snr : std::min(weakest, hit.snr);
    }
    r.heard = static_cast<int>(after.size());
    r.snr = static_cast<float>(weakest);
    if (after.empty()) {
        r.error = "the mic did not hear the test sound: turn the volume up or bring the mic closer";
        return r;
    }
    std::sort(after.begin(), after.end());
    r.spreadMs = static_cast<float>(after.back() - after.front());
    r.afterWindowsMs = static_cast<float>(after[after.size() / 2]);
    if (after.size() < 2 || r.spreadMs > kMaxSpreadMs) {
        r.error = after.size() < 2 ? "heard only one of the test sounds: too quiet or too noisy"
                                   : "the repeats disagree: too much echo or noise; try with the mic closer";
        return r;
    }
    if (r.afterWindowsMs < -20.0f) {
        r.error = "the mic's timestamps are off (it heard the sound before it was played)";
        return r;
    }
    r.ok = true;
    r.at = unixNow();
    ANNI_LOGI("mixer",
              "sound test: '%s' -> '%s': %.1f ms after Windows (queue %.1f ms, spread %.2f ms, %d/%d heard)",
              outputName.c_str(), r.input.c_str(), r.afterWindowsMs, r.queueMs, r.spreadMs, r.heard,
              kSoundTestRepeats);
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        m_impl->soundTests[outputName] = r;
    }
    return r;
}

void AudioMixerMatrix::setWindowsVolumeEnabled(bool enabled)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    m_impl->windowsVolume = enabled;
    for (auto& kv : m_impl->outputs) m_impl->applyVolumeLink(kv.first, *kv.second);
}

std::optional<InputId> AudioMixerMatrix::addInput(const InputConfig& cfg)
{
    if (cfg.name.empty() || cfg.source.empty()) return std::nullopt;

    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    InputId id = m_impl->nextInputId.fetch_add(1);
    m_impl->inputs[id] = { cfg, nullptr };
    maybeAutosave();
    return id;
}

bool AudioMixerMatrix::removeInput(InputId id)
{
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto it = m_impl->inputs.find(id);
        if (it == m_impl->inputs.end()) return false;

        // Remove from all groups first so rebuildLocked() stops the processor
        // and removes it from all buses before we delete the entry.
        for (auto& gkv : m_impl->groups) {
            auto& ins = gkv.second.inputIds;
            ins.erase(std::remove(ins.begin(), ins.end(), id), ins.end());
        }

        m_impl->rebuildLocked();
        m_impl->inputs.erase(it);
    }
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::updateInput(InputId id, const InputConfig& cfg)
{
    if (cfg.name.empty() || cfg.source.empty()) return false;

    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->inputs.find(id);
    if (it == m_impl->inputs.end()) return false;

    if (inputCfgNeedsRestart(it->second.cfg, cfg)) {
        m_impl->stopInputProcessorLocked(id);
        it->second.error.clear(); // new config: retry right away
        it->second.failures = 0;
    }

    it->second.cfg = cfg;
    if (it->second.processor) it->second.processor->setLevel(cfg.volume, cfg.muted);
    m_impl->rebuildLocked();
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setInputLevel(InputId id, std::optional<float> volumePct, std::optional<bool> muted)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->inputs.find(id);
    if (it == m_impl->inputs.end()) return false;
    auto& cfg = it->second.cfg;
    if (volumePct) cfg.volume = pctToLin(clampPct(*volumePct, kMaxInputPct));
    if (muted) cfg.muted = *muted;
    if (it->second.processor) it->second.processor->setLevel(cfg.volume, cfg.muted);
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setInputDirection(InputId id, float azimuth, float elevation)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->inputs.find(id);
    if (it == m_impl->inputs.end()) return false;

    it->second.cfg.azimuth = azimuth;
    it->second.cfg.elevation = elevation;
    if (it->second.processor) {
        it->second.processor->setDirection(azimuth, elevation);
    }
    maybeAutosave();
    return true;
}

std::optional<GroupId> AudioMixerMatrix::addGroup(const GroupConfig& cfg)
{
    if (cfg.name.empty()) return std::nullopt;

    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    GroupId id = m_impl->nextGroupId.fetch_add(1);
    GroupConfig gc = cfg;
    if (gc.color.empty()) gc.color = nextColor();
    m_impl->groups[id] = std::move(gc);
    m_impl->rebuildLocked();
    maybeAutosave();
    return id;
}

bool AudioMixerMatrix::removeGroup(GroupId id)
{
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto it = m_impl->groups.find(id);
        if (it == m_impl->groups.end()) return false;

        m_impl->groups.erase(it);
        m_impl->rebuildLocked();
    }
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setGroupName(GroupId id, const std::string& name)
{
    if (name.empty()) return false;
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->groups.find(id);
    if (it == m_impl->groups.end()) return false;
    // The single-cable default group follows its renames.
    if (!m_impl->singleCable.defaultGroup.empty() &&
        lowerAscii(m_impl->singleCable.defaultGroup) == lowerAscii(it->second.name))
        m_impl->singleCable.defaultGroup = name;
    if (!m_impl->micPath.group.empty() && lowerAscii(m_impl->micPath.group) == lowerAscii(it->second.name))
        m_impl->micPath.group = name;
    it->second.name = name;
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setGroupColor(GroupId id, const std::string& color)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->groups.find(id);
    if (it == m_impl->groups.end()) return false;
    it->second.color = color;
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setGroupVolume(GroupId id, float vol)
{
    vol = pctToLin(clampPct(vol, kMaxGroupVolumePct));
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->groups.find(id);
    if (it == m_impl->groups.end()) return false;
    it->second.volume = vol;

    for (auto& kv : m_impl->groupBuses) {
        if (kv.first.first == id) {
            kv.second->setGain(vol * groupGainFor(it->second, kv.first.second));
        }
    }
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setGroupMuted(GroupId id, bool muted)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->groups.find(id);
    if (it == m_impl->groups.end()) return false;
    it->second.muted = muted;

    for (auto& kv : m_impl->groupBuses) {
        if (kv.first.first == id) kv.second->setMuted(muted);
    }
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setGroupOutputGain(GroupId id, const std::string& output, float gainPct)
{
    float gain = pctToLin(clampPct(gainPct, kMaxSendGainPct));
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->groups.find(id);
    if (it == m_impl->groups.end()) return false;

    if (gain == 1.0f)
        it->second.outputGains.erase(output);
    else
        it->second.outputGains[output] = gain;

    auto busIt = m_impl->groupBuses.find({ id, output });
    if (busIt != m_impl->groupBuses.end()) {
        busIt->second->setGain(it->second.volume * gain);
    }
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setOutputMuted(const std::string& outputName, bool muted)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (auto* m = m_impl->findOutputMixer(outputName)) {
        m->setMasterMuted(muted);
    } else if (auto p = m_impl->pendingOutputs.find(outputName); p != m_impl->pendingOutputs.end()) {
        p->second.muted = muted;
    } else {
        return false;
    }
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::outputMuted(const std::string& outputName) const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (auto* m = m_impl->findOutputMixer(outputName)) return m->masterMuted();
    auto p = m_impl->pendingOutputs.find(outputName);
    return p != m_impl->pendingOutputs.end() && p->second.muted;
}

bool AudioMixerMatrix::setGroupKnobIndex(GroupId id, std::optional<int> knobIndex)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->groups.find(id);
    if (it == m_impl->groups.end()) return false;
    it->second.knobIndex = knobIndex;
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setGroupInputIds(GroupId id, std::vector<InputId> ids)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->groups.find(id);
    if (it == m_impl->groups.end()) return false;

    for (InputId iid : ids) {
        if (m_impl->inputs.find(iid) == m_impl->inputs.end()) return false;
    }
    it->second.inputIds = std::move(ids);
    m_impl->rebuildLocked();
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::setGroupOutputIds(GroupId id, std::vector<std::string> ids)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto it = m_impl->groups.find(id);
    if (it == m_impl->groups.end()) return false;

    // Offline outputs (unplugged, waiting in pendingOutputs) are outputs too:
    // a group keeps feeding them, and a list that still names one must be
    // accepted, or no output could be added to that group (0.13.2).
    for (const auto& n : ids) {
        if (m_impl->outputs.find(n) == m_impl->outputs.end() &&
            m_impl->pendingOutputs.find(n) == m_impl->pendingOutputs.end())
            return false;
    }
    it->second.outputIds = std::move(ids);
    m_impl->rebuildLocked();
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::addGroupInput(GroupId groupId, InputId inputId)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto git = m_impl->groups.find(groupId);
    if (git == m_impl->groups.end()) return false;
    if (m_impl->inputs.find(inputId) == m_impl->inputs.end()) return false;

    auto& ids = git->second.inputIds;
    if (std::find(ids.begin(), ids.end(), inputId) != ids.end()) return true;
    ids.push_back(inputId);
    m_impl->rebuildLocked();
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::removeGroupInput(GroupId groupId, InputId inputId)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto git = m_impl->groups.find(groupId);
    if (git == m_impl->groups.end()) return false;

    auto& ids = git->second.inputIds;
    ids.erase(std::remove(ids.begin(), ids.end(), inputId), ids.end());
    m_impl->rebuildLocked();
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::addGroupOutput(GroupId groupId, const std::string& outputName)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto git = m_impl->groups.find(groupId);
    if (git == m_impl->groups.end()) return false;
    if (m_impl->outputs.find(outputName) == m_impl->outputs.end() &&
        m_impl->pendingOutputs.find(outputName) == m_impl->pendingOutputs.end())
        return false;

    auto& ids = git->second.outputIds;
    if (std::find(ids.begin(), ids.end(), outputName) != ids.end()) return true;
    ids.push_back(outputName);
    m_impl->rebuildLocked();
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::removeGroupOutput(GroupId groupId, const std::string& outputName)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto git = m_impl->groups.find(groupId);
    if (git == m_impl->groups.end()) return false;

    auto& ids = git->second.outputIds;
    ids.erase(std::remove(ids.begin(), ids.end(), outputName), ids.end());
    m_impl->rebuildLocked();
    maybeAutosave();
    return true;
}

bool AudioMixerMatrix::start()
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    m_impl->rebuildLocked();
    bool any = false;
    for (auto& kv : m_impl->outputs) {
        if (!kv.second->running()) {
            if (kv.second->start()) any = true;
        } else {
            any = true;
        }
    }
    return any;
}

void AudioMixerMatrix::stop()
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    for (auto& kv : m_impl->outputs) kv.second->stop();
    for (auto& kv : m_impl->inputs) m_impl->destroyProcessorLocked(kv.second);
    m_impl->micProbe.reset();
}

bool AudioMixerMatrix::running() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    for (const auto& kv : m_impl->outputs) {
        if (kv.second->running()) return true;
    }
    return false;
}

MixerStateSnapshot AudioMixerMatrix::snapshotNoLock() const
{
    MixerStateSnapshot s;
    s.controlPort = m_controlPort;
    s.bindAddress = m_bindAddress;
    s.apiKey = m_apiKey;
    s.singleCable = m_impl->singleCable;
    s.micPath = m_impl->micPath;
    s.autoOutputOrder = m_impl->follow.order();
    s.autoOutputDevice = m_impl->autoDevice;

    for (const auto& kv : m_impl->inputs) {
        InputSnapshot in;
        in.id = kv.first;
        in.name = kv.second.cfg.name;
        in.type = kv.second.cfg.type;
        in.source = kv.second.cfg.source;
        in.denoise = kv.second.cfg.denoise;
        in.volume = linToPct(kv.second.cfg.volume);
        in.muted = kv.second.cfg.muted;
        in.eqPreset = kv.second.cfg.eqPreset;
        in.spatial = kv.second.cfg.spatial;
        in.azimuth = kv.second.cfg.azimuth;
        in.elevation = kv.second.cfg.elevation;
        in.hrtfPath = kv.second.cfg.hrtfPath;
        if (kv.second.processor) {
            if (kv.second.processor->deviceLost()) {
                in.status = "offline";
                in.error = "device disconnected";
            } else {
                in.status = "active";
                in.peak = kv.second.processor->peak();
                in.rms = kv.second.processor->rms();
                in.captureMs = kv.second.processor->captureMs();
                in.periodMs = kv.second.processor->periodMs();
            }
            in.pid = kv.second.processor->capturedPid();
        } else if (!kv.second.error.empty()) {
            in.status = kv.second.offline ? "offline" : "error";
            in.error = kv.second.error;
        }
        s.inputs.push_back(in);
    }
    std::sort(s.inputs.begin(), s.inputs.end(),
              [](const InputSnapshot& a, const InputSnapshot& b) { return a.id < b.id; });

    for (const auto& kv : m_impl->groups) {
        GroupSnapshot g;
        g.id = kv.first;
        g.name = kv.second.name;
        g.color = kv.second.color;
        g.inputIds = kv.second.inputIds;
        g.outputIds = kv.second.outputIds;
        for (const auto& gk : kv.second.outputGains) g.outputGains[gk.first] = linToPct(gk.second);
        g.volume = linToPct(kv.second.volume);
        g.muted = kv.second.muted;
        g.knobIndex = kv.second.knobIndex;

        for (const auto& bkv : m_impl->groupBuses) {
            if (bkv.first.first == kv.first) {
                g.peak = std::max(g.peak, bkv.second->peak());
                g.rms = std::max(g.rms, bkv.second->rms());
            }
        }
        s.groups.push_back(g);
    }
    std::sort(s.groups.begin(), s.groups.end(),
              [](const GroupSnapshot& a, const GroupSnapshot& b) { return a.id < b.id; });

    for (const auto& kv : m_impl->outputs) {
        OutputSnapshot o;
        o.name = kv.first;
        o.device = Impl::isAuto(kv.first) ? m_impl->autoDevice : kv.first;
        o.master = linToPct(kv.second->masterVolume());
        o.muted = kv.second->masterMuted();
        o.windowsVolume = m_impl->ownVolumeOutputs.count(kv.first) == 0;
        o.windowsVolumeActive = kv.second->windowsVolumeLinked();
        o.latencyMs = m_impl->latencyFor(kv.first);
        o.bufferMs = kv.second->running() ? kv.second->bufferedMs() : 0.0f;
        o.sourceMs = kv.second->running() ? kv.second->sourceMs() : 0.0f;
        o.driftPpm = kv.second->running() ? kv.second->driftPpm() : 0.0f;
        o.pathMs = kv.second->running() ? kv.second->pathMs() : 0.0f;
        o.periodMs = kv.second->periodMs();
        o.shortPeriod = kv.second->shortPeriod();
        o.glitches = kv.second->glitches();
        o.underruns = kv.second->underruns();
        if (auto st = m_impl->soundTests.find(kv.first); st != m_impl->soundTests.end()) {
            o.hasSoundTest = true;
            o.soundTest = st->second;
        }
        o.masterPeak = kv.second->masterPeak();
        o.masterRms = kv.second->masterRms();
        if (kv.second->deviceLost()) {
            o.status = "offline";
            o.error = "device disconnected";
        } else if (kv.second->running()) {
            o.status = "active";
        }
        s.outputs.push_back(o);
    }
    for (const auto& kv : m_impl->pendingOutputs) {
        OutputSnapshot o;
        o.name = kv.first;
        o.device = Impl::isAuto(kv.first) ? m_impl->autoDevice : kv.first;
        o.master = linToPct(kv.second.master);
        o.muted = kv.second.muted;
        o.windowsVolume = m_impl->ownVolumeOutputs.count(kv.first) == 0;
        o.latencyMs = m_impl->latencyFor(kv.first);
        o.status = kv.second.offline ? "offline" : "error";
        o.error = kv.second.error.empty() ? "device not available" : kv.second.error;
        s.outputs.push_back(o);
    }
    std::sort(s.outputs.begin(), s.outputs.end(),
              [](const OutputSnapshot& a, const OutputSnapshot& b) { return a.name < b.name; });

    for (auto& o : s.outputs) {
        for (const auto& g : s.groups) {
            if (std::find(g.outputIds.begin(), g.outputIds.end(), o.name) != g.outputIds.end()) {
                o.groupIds.push_back(g.id);
            }
        }
    }

    s.running = false;
    for (const auto& kv : m_impl->outputs) {
        if (kv.second->running()) {
            s.running = true;
            break;
        }
    }
    return s;
}

MixerStateSnapshot AudioMixerMatrix::snapshot() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return snapshotNoLock();
}

std::vector<EndpointInfo> AudioMixerMatrix::listEndpoints() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (!m_impl->ensureEnumerator()) return {};
    return enumEndpoints(m_impl->enumerator.Get());
}

int AudioMixerMatrix::setApplicationLevel(uint32_t pid, std::optional<float> volumePct,
                                          std::optional<bool> muted, std::string* error)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (!m_impl->ensureEnumerator()) return 0;
    std::optional<float> vol;
    if (volumePct) vol = std::clamp(*volumePct, 0.0f, 100.0f) / 100.0f;
    const int n = core::setApplicationLevel(m_impl->enumerator.Get(), pid, vol, muted, error);
    if (n > 0)
        ANNI_LOGD("mixer", "app pid %u: Windows volume%s%s", pid,
                  volumePct ? (" " + std::to_string(static_cast<int>(*vol * 100.0f + 0.5f)) + "%").c_str()
                            : "",
                  muted ? (*muted ? ", muted" : ", unmuted") : "");
    return n;
}

std::vector<ApplicationInfo> AudioMixerMatrix::listApplications() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (!m_impl->ensureEnumerator()) return {};
    return enumAudioSessions(m_impl->enumerator.Get());
}

bool AudioMixerMatrix::saveSnapshot(const std::string& path, const MixerStateSnapshot& s, bool quiet,
                                    std::string* error) const
{
    if (path.empty()) return false;
    auto fail = [&](const std::string& why) {
        if (error) *error = why;
        if (!quiet) ANNI_LOGE("matrix", "save to '%s' failed: %s", path.c_str(), why.c_str());
        return false;
    };
    // Write to a temp file and rename over the target, so a crash or kill
    // mid-write can never leave a truncated config behind.
    namespace fs = std::filesystem;
    try {
        const fs::path target = utf8Path(path);
        fs::path tmp = target;
        tmp += ".tmp";
        {
            std::ofstream f(tmp, std::ios::binary | std::ios::trunc);
            if (!f) return fail("cannot write '" + tmp.string() + "'");
            f << toJson(s).dump(2);
            f.flush();
            if (!f) return fail("cannot write '" + tmp.string() + "'");
        }
        // Windows refuses to replace a file another program has open (a test or
        // a virus scanner reading it): that lasts milliseconds, so try again.
        std::error_code ec;
        for (int attempt = 0; attempt < 5; ++attempt) {
            if (attempt > 0) std::this_thread::sleep_for(std::chrono::milliseconds(20 << attempt));
            fs::rename(tmp, target, ec);
            if (!ec) return true;
        }
        const std::string why = ec.message();
        fs::remove(tmp, ec);
        return fail(why);
    } catch (const std::exception& e) {
        return fail(e.what());
    }
}

bool AudioMixerMatrix::save(const std::string& path) const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return saveSnapshot(path, snapshotNoLock());
}

bool AudioMixerMatrix::load(const std::string& path)
{
    std::ifstream f(path);
    if (!f) return false;

    nlohmann::json j;
    try {
        f >> j;
    } catch (...) {
        return false;
    }

    stop();

    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    m_controlPort = j.value("controlPort", m_controlPort);
    m_bindAddress = j.value("bindAddress", m_bindAddress);
    m_apiKey = j.value("apiKey", m_apiKey);
    m_impl->inputs.clear();
    m_impl->groups.clear();
    m_impl->groupBuses.clear();
    m_impl->outputs.clear();
    m_impl->pendingOutputs.clear();
    m_impl->ownVolumeOutputs.clear();
    m_impl->outputLatency.clear();
    m_impl->singleCable = {};
    m_impl->micPath = {};
    if (j.contains("micPath") && j["micPath"].is_object()) {
        const auto& mp = j["micPath"];
        m_impl->micPath.group = mp.value("group", std::string{});
        m_impl->micPath.output = mp.value("output", std::string{});
        m_impl->micPath.capture = mp.value("capture", std::string{});
        m_impl->micPath.restoreDefault = mp.value("restoreDefault", std::string{});
    }
    if (j.contains("singleCable") && j["singleCable"].is_object()) {
        const auto& sc = j["singleCable"];
        m_impl->singleCable.device = sc.value("device", std::string{});
        m_impl->singleCable.defaultGroup = sc.value("defaultGroup", std::string{});
        m_impl->singleCable.restoreDefault = sc.value("restoreDefault", std::string{});
    }
    // The automatic output's order, then where it plays now (before the
    // outputs open, so it opens there).
    {
        std::vector<std::string> order;
        if (j.contains("autoOutput") && j["autoOutput"].is_object() && j["autoOutput"].contains("order") &&
            j["autoOutput"]["order"].is_array()) {
            for (const auto& n : j["autoOutput"]["order"])
                if (n.is_string()) order.push_back(n.get<std::string>());
        }
        m_impl->follow.load(std::move(order));
        m_impl->autoDevice.clear();
        bool orderChanged = false;
        if (m_impl->ensureEnumerator())
            m_impl->updateFollow(enumEndpoints(m_impl->enumerator.Get()), orderChanged);
    }

    // Load the current matrix format: inputs + groups + outputs.
    if (j.contains("outputs") && j["outputs"].is_array()) {
        for (const auto& o : j["outputs"]) {
            std::string name = o.is_string() ? o.get<std::string>() : o.value("name", std::string{});
            float master =
                o.is_object() ? pctToLin(clampPct(o.value("master", 100.0f), kMaxMasterPct)) : 1.0f;
            bool muted = o.is_object() && o.value("muted", false);
            if (name.empty()) continue;
            if (o.is_object() && !o.value("windowsVolume", true)) m_impl->ownVolumeOutputs.insert(name);
            if (o.is_object()) {
                const auto v = o.value("latencyMs", 0.0);
                if (std::isfinite(v) && v > 0) {
                    m_impl->outputLatency[name] =
                        std::clamp(static_cast<uint32_t>(v), kMinLatencyMs, kMaxLatencyMs);
                }
            }
            std::string error;
            bool missing = false;
            if (addOutputLocked(name, &error, &missing)) {
                auto* m = m_impl->findOutputMixer(name);
                if (m) {
                    // Saved levels are the engine's own gain. An output that
                    // follows Windows takes Windows' level instead: loading a
                    // config never changes the Windows volume.
                    m->setSoftwareLevels(master, muted);
                    m_impl->applyOutputSettings(name, *m);
                }
            } else {
                // Keep it: it may be unplugged right now. Dropping it here
                // used to delete it (and its settings) on the next autosave.
                if (missing) {
                    ANNI_LOGI("mixer", "output '%s' is offline (not connected); waiting for it",
                              name.c_str());
                } else {
                    ANNI_LOGW("mixer", "output '%s' is not available (%s); will retry", name.c_str(),
                              error.empty() ? "failed to open" : error.c_str());
                }
                auto& p = m_impl->pendingOutputs[name];
                p.master = master;
                p.muted = muted;
                p.error = error;
                p.offline = missing;
                p.failedAt = std::chrono::steady_clock::now();
                p.failures = 1;
            }
        }
    }

    if (j.contains("inputs") && j["inputs"].is_array()) {
        std::vector<ProcessEntry> procs; // filled on first use
        bool procsLoaded = false;
        for (const auto& i : j["inputs"]) {
            InputConfig ic;
            ic.name = i.value("name", std::string{});
            ic.type = i.value("type", "device");
            ic.source = i.value("source", std::string{});
            ic.denoise = i.value("denoise", false);
            ic.volume = pctToLin(clampPct(i.value("volume", 100.0f), kMaxInputPct));
            ic.muted = i.value("muted", false);
            ic.eqPreset = i.value("eqPreset", std::string{});
            ic.spatial = i.value("spatial", false);
            ic.azimuth = i.value("azimuth", 0.0f);
            ic.elevation = i.value("elevation", 0.0f);
            ic.hrtfPath = i.value("hrtfPath", std::string{});
            if (ic.source.empty()) continue;
            if (ic.name.empty()) ic.name = ic.source;
            if (ic.type == "application" && !isExecutableName(ic.source)) {
                // Configs before 0.7.0 stored application inputs by process ID,
                // which is stale after the app restarts. Follow the app by name
                // instead: the running process's exe, else an input named
                // after its exe ("brave.exe", as the TUI named them).
                if (!procsLoaded) {
                    procs = listProcesses();
                    procsLoaded = true;
                }
                std::string exe =
                    exeOfPid(procs, static_cast<uint32_t>(std::strtoul(ic.source.c_str(), nullptr, 10)));
                const std::string lname = lowerAscii(ic.name);
                if (exe.empty() && lname.size() > 4 && lname.compare(lname.size() - 4, 4, ".exe") == 0)
                    exe = lname;
                if (!exe.empty()) {
                    ANNI_LOGI("mixer", "input '%s' now follows %s instead of process %s", ic.name.c_str(),
                              exe.c_str(), ic.source.c_str());
                    ic.source = exe;
                }
            }
            InputId iid = i.value("id", 0);
            if (iid == 0)
                iid = m_impl->nextInputId.fetch_add(1);
            else
                m_impl->nextInputId.store(std::max(m_impl->nextInputId.load(), (InputId)(iid + 1)));
            m_impl->inputs[iid] = { ic, nullptr };
        }
    }

    if (j.contains("groups") && j["groups"].is_array()) {
        for (const auto& g : j["groups"]) {
            GroupConfig gc;
            gc.name = g.value("name", std::string{});
            gc.color = g.value("color", std::string{ "#3b82f6" });
            // Per-group cables (a cable per group, apps moved onto it by Windows
            // per-app routing) were removed in 0.13.3. An older config keeps
            // loading; the field is ignored and not written back.
            if (const auto old = g.value("cable", std::string{}); !old.empty())
                ANNI_LOGI("mixer",
                          "group '%s': its own cable '%s' is no longer used (removed in 0.13.3); "
                          "apps join groups through single-cable mode",
                          gc.name.c_str(), old.c_str());
            gc.volume = pctToLin(clampPct(g.value("volume", 100.0f), kMaxGroupVolumePct));
            gc.muted = g.value("muted", false);
            if (g.contains("inputIds")) gc.inputIds = g["inputIds"].get<std::vector<InputId>>();
            if (g.contains("outputIds")) gc.outputIds = g["outputIds"].get<std::vector<std::string>>();
            if (g.contains("outputGains") && g["outputGains"].is_object()) {
                for (const auto& kv : g["outputGains"].items()) {
                    gc.outputGains[kv.key()] = pctToLin(clampPct(kv.value().get<float>(), kMaxSendGainPct));
                }
            }
            if (g.contains("knobIndex") && !g["knobIndex"].is_null()) {
                gc.knobIndex = g["knobIndex"].get<int>();
            }
            if (gc.color.empty()) gc.color = nextColor();
            if (gc.name.empty()) continue;
            GroupId gid = g.value("id", 0);
            if (gid == 0)
                gid = m_impl->nextGroupId.fetch_add(1);
            else
                m_impl->nextGroupId.store(std::max(m_impl->nextGroupId.load(), (GroupId)(gid + 1)));
            m_impl->groups[gid] = std::move(gc);
        }
    }

    m_impl->rebuildLocked();
    for (auto& kv : m_impl->outputs) {
        if (!kv.second->running()) kv.second->start();
    }
    return true;
}

void AudioMixerMatrix::setAutosavePath(const std::string& path)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    m_autosavePath = path;
}

void AudioMixerMatrix::setControlPort(uint16_t port)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    m_controlPort = port;
}

bool AudioMixerMatrix::autosaveEnabled() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return !m_autosavePath.empty();
}

std::string AudioMixerMatrix::autosavePath() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return m_autosavePath;
}

// Mutators call this (often while holding mtx); it only flags the config as
// dirty. autosaveLoop() writes it once things have been quiet for
// kAutosaveDelay, outside the hot path of knob turns.
void AudioMixerMatrix::maybeAutosave() const
{
    {
        std::lock_guard<std::mutex> lk(m_impl->saveMtx);
        m_impl->saveDirty = true;
    }
    m_impl->saveCv.notify_all();
}

void AudioMixerMatrix::flushAutosave()
{
    {
        std::lock_guard<std::mutex> lk(m_impl->saveMtx);
        if (!m_impl->saveDirty) return;
        m_impl->saveDirty = false;
    }
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (!m_autosavePath.empty()) saveSnapshot(m_autosavePath, snapshotNoLock());
}

void AudioMixerMatrix::autosaveLoop()
{
    std::unique_lock<std::mutex> lk(m_impl->saveMtx);
    for (;;) {
        m_impl->saveCv.wait(lk, [this] { return m_impl->saveDirty || m_impl->saveQuit; });
        if (!m_impl->saveDirty) return; // quitting with nothing pending
        // Keep pushing the deadline while changes keep arriving.
        while (!m_impl->saveQuit) {
            m_impl->saveDirty = false;
            if (!m_impl->saveCv.wait_for(lk, kAutosaveDelay,
                                         [this] { return m_impl->saveDirty || m_impl->saveQuit; }))
                break;
        }
        bool quit = m_impl->saveQuit;
        m_impl->saveDirty = false;
        lk.unlock();
        // Snapshot under the lock, write without it: retries never hold up the mixer.
        std::string path;
        MixerStateSnapshot snap;
        {
            std::lock_guard<std::recursive_mutex> mlk(m_impl->mtx);
            path = m_autosavePath;
            if (!path.empty()) snap = snapshotNoLock();
        }
        std::string why;
        const bool ok = path.empty() || saveSnapshot(path, snap, true, &why);
        lk.lock();
        if (ok) {
            if (m_impl->saveFailing) ANNI_LOGI("matrix", "autosave works again ('%s')", path.c_str());
            m_impl->saveFailing = false;
        } else {
            // Never drop a change: keep it pending and try again shortly.
            if (!m_impl->saveFailing) {
                ANNI_LOGW("matrix", "autosave to '%s' failed (%s); retrying every 2 s", path.c_str(),
                          why.c_str());
            } else {
                ANNI_LOGD("matrix", "autosave still failing: %s", why.c_str());
            }
            m_impl->saveFailing = true;
            if (quit) m_impl->saveDirty = true; // still pending for flushAutosave()
            if (!quit) {
                m_impl->saveCv.wait_for(lk, kAutosaveRetry, [this] { return m_impl->saveQuit; });
                m_impl->saveDirty = true;
                continue;
            }
        }
        if (quit) return;
    }
}

void AudioMixerMatrix::Impl::rebuildLocked()
{
    // Inputs no longer used by any group have nothing to report.
    std::set<InputId> wanted;
    for (const auto& gkv : groups) wanted.insert(gkv.second.inputIds.begin(), gkv.second.inputIds.end());
    for (auto& kv : inputs) {
        if (!kv.second.processor && !wanted.count(kv.first)) {
            kv.second.error.clear();
            kv.second.failures = 0;
        }
    }

    // Build the desired set of (group, output) buses.
    std::set<std::pair<GroupId, std::string>> desired;
    for (const auto& gkv : groups) {
        for (const auto& outName : gkv.second.outputIds) {
            if (outputs.find(outName) != outputs.end()) desired.insert({ gkv.first, outName });
        }
    }

    // Drop group buses that are no longer desired.
    for (auto it = groupBuses.begin(); it != groupBuses.end();) {
        if (!desired.count(it->first)) {
            auto outIt = outputs.find(it->first.second);
            if (outIt != outputs.end()) outIt->second->removeGroupBus(it->second.get());
            it = groupBuses.erase(it);
        } else {
            ++it;
        }
    }

    // Create or update each desired group bus.
    for (const auto& key : desired) {
        auto git = groups.find(key.first);
        auto outIt = outputs.find(key.second);
        if (git == groups.end() || outIt == outputs.end()) continue;
        const GroupConfig& g = git->second;

        std::shared_ptr<GroupBus> bus;
        auto it = groupBuses.find(key);
        if (it == groupBuses.end()) {
            bus = std::make_shared<GroupBus>();
            groupBuses[key] = bus;
            outIt->second->addGroupBus(bus);
        } else {
            bus = it->second;
        }

        bus->setGain(g.volume * groupGainFor(g, key.second));
        bus->setMuted(g.muted);

        // Determine the set of InputProcessor pointers this bus should mix.
        std::set<InputProcessor*> desiredProcs;
        for (InputId iid : g.inputIds) {
            auto iit = inputs.find(iid);
            if (iit == inputs.end()) continue;
            InputProcessor* proc = ensureInputProcessorLocked(iid, iit->second.cfg);
            if (proc) desiredProcs.insert(proc);
        }

        // Remove inputs no longer in the group.
        for (InputProcessor* p : bus->inputProcessors()) {
            if (!desiredProcs.count(p)) bus->removeInput(*p);
        }

        // Add new inputs.
        for (InputProcessor* p : desiredProcs) {
            bus->addInput(*p);
        }
    }

    pruneUnusedInputProcessorsLocked();

    // Stop outputs that no longer have buses; start outputs that do.
    for (auto& kv : outputs) {
        bool hasBus = false;
        for (const auto& bkv : groupBuses) {
            if (bkv.first.second == kv.first) {
                hasBus = true;
                break;
            }
        }
        if (hasBus) {
            if (!kv.second->running()) kv.second->start();
        } else {
            if (kv.second->running() && kv.first != soundTestOutput) kv.second->stop();
        }
    }
}

bool AudioMixerMatrix::addOutputLocked(const std::string& outputHint, std::string* error, bool* missing)
{
    auto out = std::make_unique<OutputMixer>();
    const bool isAuto = Impl::isAuto(outputHint);
    if (!out->init(m_impl->deviceFor(outputHint))) {
        if (error) *error = isAuto ? "no headphones or speakers are connected" : out->lastError();
        if (missing) *missing = out->deviceMissing();
        return false;
    }
    m_impl->outputs[isAuto ? std::string(kAutoOutputName) : out->outputName()] = std::move(out);
    return true;
}

void AudioMixerMatrix::maintenanceLoop()
{
    EnsureComInitializedOnThisThread();
    std::unique_lock<std::mutex> lk(m_impl->maintMtx);
    while (!m_impl->maintQuit) {
        m_impl->maintCv.wait_for(lk, Impl::kMaintenanceInterval, [this] { return m_impl->maintQuit; });
        if (m_impl->maintQuit) break;
        lk.unlock();
        maintainDevices();
        lk.lock();
    }
}

MicPathConfig AudioMixerMatrix::micPath() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return m_impl->micPath;
}

bool AudioMixerMatrix::setMicPath(const MicPathConfig& cfg, std::string* error)
{
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        MicPathConfig next = cfg;
        if (next.enabled()) {
            auto fail = [error](const std::string& why) {
                if (error) *error = why;
                return false;
            };
            std::optional<GroupId> gid;
            for (const auto& kv : m_impl->groups) {
                if (lowerAscii(kv.second.name) == lowerAscii(next.group)) {
                    next.group = kv.second.name;
                    gid = kv.first;
                }
            }
            if (!gid) return fail("group '" + next.group + "' does not exist");
            if (next.output.empty()) return fail("the mic path needs a cable (output)");
            if (next.capture.empty()) return fail("the mic path needs the cable's recording side (capture)");
            if (m_impl->singleCable.enabled() &&
                lowerAscii(m_impl->singleCable.device) == lowerAscii(next.output))
                return fail("'" + next.output + "' is the single cable every app plays into");

            // The output: an existing one (any case), else open it now.
            auto findName = [this](const std::string& want) -> std::string {
                for (const auto& kv : m_impl->outputs)
                    if (lowerAscii(kv.first) == lowerAscii(want)) return kv.first;
                for (const auto& kv : m_impl->pendingOutputs)
                    if (lowerAscii(kv.first) == lowerAscii(want)) return kv.first;
                return {};
            };
            std::string name = findName(next.output);
            if (name.empty()) {
                std::string why;
                if (!addOutputLocked(next.output, &why))
                    return fail(why.empty() ? "could not open the cable" : why);
                name = findName(next.output);
                if (auto* m = m_impl->findOutputMixer(name)) m_impl->applyOutputSettings(name, *m);
            }
            next.output = name;
            auto& ids = m_impl->groups[*gid].outputIds;
            if (std::find(ids.begin(), ids.end(), name) == ids.end()) ids.push_back(name);
            m_impl->rebuildLocked();
        }
        const MicPathConfig prev = m_impl->micPath;
        m_impl->micPath = next;
        m_impl->syncMicProbe();
        if (prev.group != next.group || prev.output != next.output || prev.capture != next.capture) {
            if (next.enabled())
                ANNI_LOGI("mixer", "mic path on: '%s' -> '%s'; apps use '%s' as their microphone",
                          next.group.c_str(), next.output.c_str(), next.capture.c_str());
            else
                ANNI_LOGI("mixer", "mic path off");
        }
    }
    maybeAutosave();
    return true;
}

AudioMixerMatrix::MicPathSignal AudioMixerMatrix::micPathSignal() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    MicPathSignal s;
    if (!m_impl->micPath.enabled()) return s;
    if (auto* m = m_impl->findOutputMixer(m_impl->micPath.output)) s.sent = m->heldPeak();
    if (m_impl->micProbe && m_impl->micProbe->running()) {
        s.probing = true;
        s.received = m_impl->micProbe->peak();
    }
    s.error = m_impl->micProbeError;
    return s;
}

SingleCableConfig AudioMixerMatrix::singleCable() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return m_impl->singleCable;
}

bool AudioMixerMatrix::setSingleCable(const SingleCableConfig& cfg, std::string* error)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    SingleCableConfig next = cfg;
    if (next.enabled()) {
        if (next.defaultGroup.empty()) {
            if (error) *error = "single-cable mode needs a default group";
            return false;
        }
        bool found = false;
        for (const auto& kv : m_impl->groups) {
            if (lowerAscii(kv.second.name) == lowerAscii(next.defaultGroup)) {
                next.defaultGroup = kv.second.name;
                found = true;
            }
        }
        if (!found) {
            if (error) *error = "group '" + next.defaultGroup + "' does not exist";
            return false;
        }
        for (const auto& kv : m_impl->outputs) {
            if (lowerAscii(kv.first) == lowerAscii(next.device)) {
                if (error) *error = "'" + next.device + "' is a mixer output; the cable must not be one";
                return false;
            }
        }
        if (m_impl->micPath.enabled() && lowerAscii(m_impl->micPath.output) == lowerAscii(next.device)) {
            if (error) *error = "'" + next.device + "' is the mic cable";
            return false;
        }
    }
    const SingleCableConfig prev = m_impl->singleCable;
    m_impl->singleCable = next;
    m_impl->reportedUnassigned.clear();
    if (!next.enabled()) m_impl->unassigned.clear();
    if (prev.device != next.device || prev.defaultGroup != next.defaultGroup) {
        if (next.enabled())
            ANNI_LOGI("mixer", "single-cable mode on: apps on '%s' go to their rule's group, else '%s'",
                      next.device.c_str(), next.defaultGroup.c_str());
        else
            ANNI_LOGI("mixer", "single-cable mode off");
    }
    maybeAutosave();
    return true;
}

std::vector<CableApp> AudioMixerMatrix::unassignedCableApps() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return m_impl->unassigned;
}

void AudioMixerMatrix::setAppRulesPaths(const std::string& user, const std::string& fallback)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    m_impl->rulesUser = user;
    m_impl->rulesFallback = fallback;
    m_impl->rulesLoadedFrom.clear();
}

void AudioMixerMatrix::assignCableApps()
{
    std::lock_guard<std::mutex> scan(m_impl->scanMtx);
    SingleCableConfig sc;
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        sc = m_impl->singleCable;
        if (!sc.enabled()) return;
        m_impl->reloadRulesIfChanged();
    }

    // Listing sessions takes a while; do it without holding the matrix lock.
    EnsureComInitializedOnThisThread();
    if (!m_impl->scanEnumerator) {
        CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                         IID_PPV_ARGS(&m_impl->scanEnumerator));
        if (!m_impl->scanEnumerator) return;
    }
    const auto sessions = enumAudioSessions(m_impl->scanEnumerator.Get());

    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (m_impl->singleCable.device != sc.device) return; // changed meanwhile; next pass
    std::set<std::string> followed;
    for (const auto& kv : m_impl->inputs) {
        if (Impl::followsApp(kv.second.cfg)) followed.insert(lowerAscii(kv.second.cfg.source));
    }
    std::vector<std::string> groupNames;
    for (const auto& kv : m_impl->groups) groupNames.push_back(kv.second.name);
    const auto plan = planAssignments(sessions, sc.device, GetCurrentProcessId(), followed, m_impl->rules,
                                      m_impl->singleCable.defaultGroup, groupNames);

    for (const auto& app : plan.assign) {
        GroupId gid = 0;
        for (const auto& kv : m_impl->groups) {
            if (kv.second.name == app.group) gid = kv.first;
        }
        InputConfig ic;
        ic.name = app.exe;
        ic.type = "application";
        ic.source = app.exe;
        const auto iid = gid ? addInput(ic) : std::nullopt;
        if (!iid || !addGroupInput(gid, *iid)) {
            ANNI_LOGW("mixer", "single-cable: could not add %s to '%s'", app.exe.c_str(), app.group.c_str());
            continue;
        }
        ANNI_LOGI("mixer", "single-cable: %s plays on the cable; added it to '%s'", app.exe.c_str(),
                  app.group.c_str());
    }

    m_impl->unassigned = plan.unassigned;
    for (const auto& app : plan.unassigned) {
        if (!m_impl->reportedUnassigned.insert(lowerAscii(app.exe) + "|" + app.reason).second) continue;
        if (app.reason.rfind("ignored", 0) == 0)
            ANNI_LOGD("mixer", "single-cable: %s plays on the cable but is %s", app.exe.c_str(),
                      app.reason.c_str());
        else
            ANNI_LOGW("mixer", "single-cable: %s plays on the cable but is in no group (%s)", app.exe.c_str(),
                      app.reason.c_str());
    }
}

void AudioMixerMatrix::maintainDevices()
{
    assignCableApps();

    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    bool changed = false;
    m_impl->syncMicProbe();
    const auto eps =
        m_impl->ensureEnumerator() ? enumEndpoints(m_impl->enumerator.Get()) : std::vector<EndpointInfo>{};

    // The automatic output follows the newest connected device.
    bool orderChanged = false;
    if (m_impl->updateFollow(eps, orderChanged)) {
        switchAutoOutputLocked();
        changed = true;
    }
    if (orderChanged) maybeAutosave();

    // Outputs whose short periods misbehaved: reopen with the normal period.
    for (auto& kv : m_impl->outputs) {
        if (!kv.second->shortPeriodFailed()) continue;
        ANNI_LOGW("mixer",
                  "output '%s': short periods do not work on this device (%s); using its normal period",
                  kv.first.c_str(), kv.second->shortPeriodProblem().c_str());
        m_impl->noShortPeriod.insert(kv.first);
        kv.second->setShortPeriodAllowed(false);
        const bool wasRunning = kv.second->running();
        if (kv.second->init(m_impl->deviceFor(kv.first))) {
            if (wasRunning) kv.second->start();
        } else {
            ANNI_LOGW("mixer", "output '%s': reopening failed: %s", kv.first.c_str(),
                      kv.second->lastError().c_str());
        }
    }

    // Applications followed by name: one process snapshot per tick tells which
    // captured apps have exited and which offline ones have started.
    const bool anyApp = std::any_of(m_impl->inputs.begin(), m_impl->inputs.end(),
                                    [](const auto& kv) { return Impl::followsApp(kv.second.cfg); });
    if (anyApp) {
        const auto procs = listProcesses();
        for (auto& kv : m_impl->inputs) {
            auto& entry = kv.second;
            if (!Impl::followsApp(entry.cfg)) continue;
            const std::string exe = lowerAscii(entry.cfg.source);
            if (entry.processor) {
                if (exeOfPid(procs, entry.processor->capturedPid()) == exe) continue;
                ANNI_LOGI("mixer", "input '%s' went offline (%s closed); waiting for it",
                          entry.cfg.name.c_str(), entry.cfg.source.c_str());
                m_impl->destroyProcessorLocked(entry);
                entry.error = "'" + entry.cfg.source + "' is not running";
                entry.offline = true;
                entry.failures = 1;
                entry.failedAt = {}; // retried right away: it may have restarted already
                changed = true;
            } else if (entry.offline && findAppRoot(procs, exe)) {
                entry.failedAt = {}; // started: re-attach now, not on the back-off
                changed = true;
            }
        }
    }

    // Inputs whose capture device disappeared: release them and let
    // rebuildLocked() re-open them (with back-off) once they are back.
    for (auto& kv : m_impl->inputs) {
        auto& entry = kv.second;
        if (entry.processor && entry.processor->deviceLost()) {
            ANNI_LOGI("mixer", "input '%s' went offline (device disconnected); waiting for it",
                      entry.cfg.name.c_str());
            m_impl->destroyProcessorLocked(entry);
            entry.error = "device disconnected";
            entry.offline = true;
            entry.failedAt = {}; // first retry right away (a reset may be instant)
            entry.failures = 1;
            changed = true;
        } else if (!entry.processor && !entry.error.empty() &&
                   Impl::retryDue(entry.failedAt, entry.failures)) {
            changed = true; // rebuildLocked() retries it if a group still wants it
        }
    }

    // Outputs whose render device disappeared become pending outputs.
    for (auto it = m_impl->outputs.begin(); it != m_impl->outputs.end();) {
        if (!it->second->deviceLost()) {
            ++it;
            continue;
        }
        ANNI_LOGI("mixer", "output '%s' went offline (device disconnected); waiting for it",
                  it->first.c_str());
        Impl::PendingOutput pending;
        pending.master = it->second->masterVolume();
        pending.muted = it->second->masterMuted();
        pending.error = "device disconnected";
        pending.offline = true;
        pending.failures = 1; // failedAt stays at epoch: retry right away
        it->second->stop();
        m_impl->pendingOutputs[it->first] = pending;
        // Buses referencing the old OutputMixer are dropped by rebuildLocked().
        it = m_impl->outputs.erase(it);
        changed = true;
    }

    // Pending outputs that are due: try to open them again.
    for (auto it = m_impl->pendingOutputs.begin(); it != m_impl->pendingOutputs.end();) {
        auto& p = it->second;
        // A device that was missing and is now listed (just plugged in or
        // connected over Bluetooth) is tried at once, not after the back-off
        // (up to a minute, which looked like the device was not recognized).
        const std::string device = m_impl->deviceFor(it->first);
        const bool listed = std::any_of(eps.begin(), eps.end(), [&](const EndpointInfo& e) {
            return e.isRender && sameNameCi(e.name, device);
        });
        const bool arrived = listed && !p.listed; // once, when it appears
        p.listed = listed;
        if (!arrived && !Impl::retryDue(p.failedAt, p.failures)) {
            ++it;
            continue;
        }
        auto out = std::make_unique<OutputMixer>();
        if (!out->init(device)) {
            const bool wasOffline = p.offline;
            if (out->deviceMissing() && !wasOffline) {
                ANNI_LOGI("mixer", "output '%s' is offline (not connected); waiting for it",
                          it->first.c_str());
            }
            p.offline = out->deviceMissing();
            // Connected but failing to open (a Bluetooth device still setting up
            // its profile, a device in exclusive use): say so once per new
            // reason; it used to be retried without a word.
            if (!p.offline && out->lastError() != p.error)
                ANNI_LOGW("mixer", "output '%s' is connected but cannot be opened (%s); trying again",
                          it->first.c_str(), out->lastError().c_str());
            p.error = out->lastError();
            p.failedAt = std::chrono::steady_clock::now();
            ++p.failures;
            if (p.offline && wasOffline) Impl::logOfflineRetry("output", it->first, p.failures);
            ++it;
            continue;
        }
        out->setSoftwareLevels(p.master, p.muted);
        ANNI_LOGI("mixer", "output '%s' is available again", it->first.c_str());
        m_impl->applyOutputSettings(it->first, *out);
        m_impl->outputs[it->first] = std::move(out);
        it = m_impl->pendingOutputs.erase(it);
        changed = true;
    }

    if (changed) m_impl->rebuildLocked();
    m_impl->planDefaults(eps);
}

void AudioMixerMatrix::switchAutoOutputLocked()
{
    m_impl->soundTests.erase(kAutoOutputName);
    m_impl->noShortPeriod.erase(kAutoOutputName);
    const std::string& dev = m_impl->autoDevice;
    if (auto pit = m_impl->pendingOutputs.find(kAutoOutputName); pit != m_impl->pendingOutputs.end()) {
        // Waiting for a device: try the new one at the next maintenance pass.
        pit->second.failedAt = {};
        pit->second.failures = 1;
        if (!dev.empty()) ANNI_LOGI("mixer", "automatic output: '%s' is connected", dev.c_str());
        return;
    }
    auto it = m_impl->outputs.find(kAutoOutputName);
    if (it == m_impl->outputs.end()) return;
    auto& old = it->second;
    const float master = old->masterVolume();
    const bool muted = old->masterMuted();
    auto out = std::make_unique<OutputMixer>();
    if (!dev.empty() && out->init(dev)) {
        ANNI_LOGI("mixer", "automatic output: now on '%s' (was '%s')", dev.c_str(),
                  old->outputName().c_str());
        old->stop();
        out->setSoftwareLevels(master, muted);
        m_impl->applyOutputSettings(kAutoOutputName, *out);
        it->second = std::move(out); // buses on the old one are rebuilt by rebuildLocked()
        m_impl->rebuildLocked();
        return;
    }
    if (dev.empty()) {
        ANNI_LOGI("mixer", "automatic output: no headphones or speakers connected; waiting for one");
    } else {
        ANNI_LOGW("mixer", "automatic output: cannot open '%s': %s", dev.c_str(), out->lastError().c_str());
    }
    Impl::PendingOutput pending;
    pending.master = master;
    pending.muted = muted;
    pending.error = dev.empty() ? "no headphones or speakers are connected" : out->lastError();
    pending.offline = dev.empty();
    pending.failedAt = std::chrono::steady_clock::now();
    pending.failures = 1;
    old->stop();
    m_impl->pendingOutputs[kAutoOutputName] = pending;
    m_impl->outputs.erase(it);
    m_impl->rebuildLocked();
}

bool AudioMixerMatrix::setAutoOutputDevice(const std::string& device, std::string* error)
{
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        if (!m_impl->ensureEnumerator()) {
            if (error) *error = "cannot list the audio devices";
            return false;
        }
        const auto eps = enumEndpoints(m_impl->enumerator.Get());
        const auto devs = Impl::followDevices(eps, nullptr);
        std::string name = device;
        for (const auto& d : devs)
            if (sameNameCi(d.name, device)) name = d.name;
        if (!m_impl->follow.promote(name, devs)) {
            if (error)
                *error = "'" + device +
                         "' cannot be the automatic output: not connected, a virtual cable or a hands-free "
                         "endpoint";
            return false;
        }
        const std::string next = m_impl->follow.pick(devs);
        if (next != m_impl->autoDevice) {
            m_impl->autoDevice = next;
            switchAutoOutputLocked();
        }
    }
    maybeAutosave();
    return true;
}

std::vector<FallbackStep> AudioMixerMatrix::defaultFallback() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return m_impl->fallbackPlan;
}

} // namespace anniaudio::core
