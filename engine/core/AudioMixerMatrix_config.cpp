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

#include "AudioMixerMatrixImpl.hpp"
#include "config_port.hpp"
#include "safe_file.hpp"

#include <nlohmann/json.hpp>

namespace anniaudio::core {

namespace {

// Debounce window for autosave: a knob sweep produces one write, not fifty.
constexpr auto kAutosaveDelay = std::chrono::milliseconds(250);
// After a failed autosave (the file held open by another program), try again.
constexpr auto kAutosaveRetry = std::chrono::seconds(2);

constexpr int64_t kMaxConfigId = 1'000'000'000; // leaves room for new ones after it

nlohmann::json toJson(const MixerStateSnapshot& s)
{
    nlohmann::json j;
    j["running"] = s.running;
    j["controlPort"] = s.controlPort;
    j["bindAddress"] = s.bindAddress;
    j["apiKey"] = s.apiKey;
    if (!s.allowedOrigins.empty()) j["allowedOrigins"] = s.allowedOrigins;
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
                         { "restoreDefault", s.singleCable.restoreDefault },
                         { "keepDefault", s.singleCable.keepDefault } };
    j["micPath"] = { { "group", s.micPath.group },
                     { "output", s.micPath.output },
                     { "capture", s.micPath.capture },
                     { "restoreDefault", s.micPath.restoreDefault } };
    j["autoOutput"] = { { "order", s.autoOutputOrder } };
    return j;
}

// The id of an input or a group in the config; 0 (none) when it is not a number
// an id can be.
uint32_t idOf(const nlohmann::json& entry)
{
    if (!entry.is_object() || !entry.contains("id") || !entry["id"].is_number_integer()) return 0;
    const auto id = entry["id"].get<int64_t>();
    return id > 0 && id <= kMaxConfigId ? static_cast<uint32_t>(id) : 0;
}

void reserveIds(const nlohmann::json& config, const char* list, std::atomic<uint32_t>& next)
{
    if (!config.contains(list) || !config[list].is_array()) return;
    for (const auto& entry : config[list]) next.store(std::max(next.load(), idOf(entry) + 1));
}

// To -180..180, as the API wants it.
float wrapAngle(float degrees)
{
    return std::isfinite(degrees) ? std::remainder(degrees, 360.0f) : 0.0f;
}

} // namespace

bool AudioMixerMatrix::saveSnapshot(const std::string& path, const MixerStateSnapshot& s, bool quiet,
                                    std::string* error, bool keepBackup) const
{
    if (path.empty()) return false;
    auto fail = [&](const std::string& why) {
        if (error) *error = why;
        if (!quiet) ANNI_LOGE("matrix", "save to '%s' failed: %s", path.c_str(), why.c_str());
        return false;
    };
    try {
        SafeWriteOptions how;
        how.keepBackup = keepBackup;
        how.crashHalfway = m_impl->crashDuringSave.exchange(false); // test hook
        std::string why;
        return writeFileSafely(utf8Path(path), toJson(s).dump(2), &why, how) || fail(why);
    } catch (const std::exception& e) {
        return fail(e.what());
    }
}

bool AudioMixerMatrix::save(const std::string& path) const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    return saveSnapshot(path, snapshotNoLock());
}

bool AudioMixerMatrix::loadPreset(const std::string& path)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    // Who may use the control API is not part of a preset: an old one brought its
    // old key (or none) back at the next start.
    const auto port = m_controlPort;
    const auto address = m_bindAddress;
    const auto key = m_apiKey;
    const auto origins = m_allowedOrigins;
    const bool ok = load(path);
    m_controlPort = port;
    m_bindAddress = address;
    m_apiKey = key;
    m_allowedOrigins = origins;
    return ok;
}

bool AudioMixerMatrix::load(const std::string& path)
{
    std::ifstream f(utf8Path(path));
    if (!f) return false;

    nlohmann::json j;
    try {
        f >> j;
    } catch (...) {
        return false;
    }
    if (!j.is_object()) return false;

    stop();

    // An entry with a field of the wrong type ("volume": "loud") is skipped
    // with a warning; it used to throw out of load() and stop the engine.
    int skipped = 0;
    auto tolerant = [&skipped](const std::string& what, const auto& fn) {
        try {
            fn();
        } catch (const std::exception& e) {
            ++skipped;
            ANNI_LOGW("mixer", "config: skipped %s: it could not be read (%s)", what.c_str(), e.what());
        }
    };

    // A whole section of the wrong type counts as one skipped part: until 0.13.15.1
    // it was left out without a word, and the next save wrote the file without it.
    auto section = [&skipped](const nlohmann::json& in, const char* key,
                              nlohmann::json::value_t type) -> const nlohmann::json* {
        const auto it = in.find(key);
        if (it == in.end() || it->is_null()) return nullptr;
        if (it->type() == type) return &*it;
        ++skipped;
        ANNI_LOGW("mixer", "config: skipped '%s': it must be %s", key,
                  type == nlohmann::json::value_t::array ? "a list" : "an object");
        return nullptr;
    };
    constexpr auto kList = nlohmann::json::value_t::array;
    constexpr auto kObject = nlohmann::json::value_t::object;

    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    tolerant("controlPort", [&] { m_controlPort = configPort(j, m_controlPort); });
    tolerant("bindAddress", [&] { m_bindAddress = j.value("bindAddress", m_bindAddress); });
    tolerant("apiKey", [&] { m_apiKey = j.value("apiKey", m_apiKey); });
    tolerant("allowedOrigins", [&] { m_allowedOrigins = j.value("allowedOrigins", m_allowedOrigins); });
    m_impl->inputs.clear();
    m_impl->groups.clear();
    m_impl->groupBuses.clear();
    m_impl->outputs.clear();
    m_impl->pendingOutputs.clear();
    m_impl->ownVolumeOutputs.clear();
    m_impl->outputLatency.clear();
    m_impl->singleCable = {};
    m_impl->keeper.off();
    m_impl->micPath = {};
    if (const auto* saved = section(j, "micPath", kObject)) {
        tolerant("micPath", [&] {
            const auto& mp = *saved;
            MicPathConfig m;
            m.group = mp.value("group", std::string{});
            m.output = mp.value("output", std::string{});
            m.capture = mp.value("capture", std::string{});
            m.restoreDefault = mp.value("restoreDefault", std::string{});
            m_impl->micPath = m;
        });
    }
    if (const auto* saved = section(j, "singleCable", kObject)) {
        tolerant("singleCable", [&] {
            const auto& sc = *saved;
            SingleCableConfig c;
            c.device = sc.value("device", std::string{});
            c.defaultGroup = sc.value("defaultGroup", std::string{});
            c.restoreDefault = sc.value("restoreDefault", std::string{});
            if (sc.contains("keepDefault") && sc["keepDefault"].is_boolean())
                c.keepDefault = sc["keepDefault"].get<bool>();
            m_impl->singleCable = c;
            // Agreed before this start: take the default back even if it
            // moved while the engine was not running.
            if (c.enabled() && c.keepDefault) m_impl->keeper.arm();
        });
    }
    // The automatic output's order, then where it plays now (before the
    // outputs open, so it opens there).
    {
        std::vector<std::string> order;
        const auto* saved = section(j, "autoOutput", kObject);
        if (const auto* names = saved ? section(*saved, "order", kList) : nullptr) {
            for (const auto& n : *names)
                if (n.is_string()) order.push_back(n.get<std::string>());
        }
        m_impl->follow.load(std::move(order));
        m_impl->autoDevice.clear();
        bool orderChanged = false;
        if (m_impl->ensureEnumerator())
            m_impl->updateFollow(enumEndpoints(m_impl->enumerator.Get()), orderChanged);
    }

    // Load the current matrix format: inputs + groups + outputs.
    // Names that found a device with another one ("Speakers", or another case) and
    // the name its output has: the groups and the mic path may use either.
    std::map<std::string, std::string> openedAs;
    const auto nameOf = [&openedAs](const std::string& name) {
        const auto it = openedAs.find(name);
        return it == openedAs.end() ? name : it->second;
    };
    if (const auto* outputs = section(j, "outputs", kList)) {
        size_t index = 0;
        for (const auto& o : *outputs) {
            tolerant("output #" + std::to_string(++index), [&] {
                // Everything is read before anything is kept.
                const std::string name =
                    o.is_string() ? o.get<std::string>() : o.value("name", std::string{});
                const float master =
                    o.is_object() ? pctToLin(clampPct(o.value("master", 100.0f), kMaxMasterPct)) : 1.0f;
                const bool muted = o.is_object() && o.value("muted", false);
                const bool ownVolume = o.is_object() && !o.value("windowsVolume", true);
                const double latency = o.is_object() ? o.value("latencyMs", 0.0) : 0.0;
                if (name.empty()) return;

                std::string error;
                bool missing = false;
                bool exists = false;
                const std::string opened = addOutputLocked(name, &error, &missing, &exists);
                const std::string key = opened.empty() ? name : opened;
                if (key != name) openedAs[name] = key;
                if (exists) {
                    ANNI_LOGW("mixer", "config: output '%s' is '%s', which is there already; left out",
                              name.c_str(), key.c_str());
                    return;
                }
                if (ownVolume) m_impl->ownVolumeOutputs.insert(key);
                if (std::isfinite(latency) && latency > 0)
                    m_impl->outputLatency[key] = static_cast<uint32_t>(std::clamp(
                        latency, static_cast<double>(kMinLatencyMs), static_cast<double>(kMaxLatencyMs)));
                if (auto* m = m_impl->findOutputMixer(key)) {
                    // Saved levels are the engine's own gain. An output that
                    // follows Windows takes Windows' level instead: loading a
                    // config never changes the Windows volume.
                    m->setSoftwareLevels(master, muted);
                    m_impl->applyOutputSettings(key, *m);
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
            });
        }
    }
    m_impl->micPath.output = nameOf(m_impl->micPath.output);

    // An entry without an id gets one that no other entry has, wherever it is.
    reserveIds(j, "inputs", m_impl->nextInputId);
    reserveIds(j, "groups", m_impl->nextGroupId);

    if (const auto* inputs = section(j, "inputs", kList)) {
        std::vector<ProcessEntry> procs; // filled on first use
        bool procsLoaded = false;
        size_t index = 0;
        for (const auto& i : *inputs) {
            tolerant("input #" + std::to_string(++index), [&] {
                InputConfig ic;
                ic.name = i.value("name", std::string{});
                ic.type = i.value("type", "device");
                ic.source = i.value("source", std::string{});
                ic.denoise = i.value("denoise", false);
                ic.volume = pctToLin(clampPct(i.value("volume", 100.0f), kMaxInputPct));
                ic.muted = i.value("muted", false);
                ic.eqPreset = i.value("eqPreset", std::string{});
                ic.spatial = i.value("spatial", false);
                ic.azimuth = wrapAngle(i.value("azimuth", 0.0f));
                ic.elevation = std::clamp(wrapAngle(i.value("elevation", 0.0f)), -90.0f, 90.0f);
                ic.hrtfPath = i.value("hrtfPath", std::string{});
                if (ic.source.empty()) return;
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
                InputId iid = idOf(i);
                if (iid != 0 && m_impl->inputs.count(iid) != 0) {
                    ANNI_LOGW("mixer", "config: input '%s' has the same id as '%s'; it gets a new one",
                              ic.name.c_str(), m_impl->inputs[iid].cfg.name.c_str());
                    iid = 0;
                }
                if (iid == 0) iid = m_impl->nextInputId.fetch_add(1);
                m_impl->inputs[iid] = { ic, nullptr };
            });
        }
    }

    if (const auto* groups = section(j, "groups", kList)) {
        size_t index = 0;
        for (const auto& g : *groups) {
            tolerant("group #" + std::to_string(++index), [&] {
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
                if (g.contains("outputIds")) {
                    for (const auto& o : g["outputIds"].get<std::vector<std::string>>()) {
                        const std::string out = nameOf(o);
                        if (std::find(gc.outputIds.begin(), gc.outputIds.end(), out) == gc.outputIds.end())
                            gc.outputIds.push_back(out);
                    }
                }
                if (const auto* gains = section(g, "outputGains", kObject)) {
                    for (const auto& kv : gains->items()) {
                        gc.outputGains[nameOf(kv.key())] =
                            pctToLin(clampPct(kv.value().get<float>(), kMaxSendGainPct));
                    }
                }
                if (g.contains("knobIndex") && !g["knobIndex"].is_null()) {
                    gc.knobIndex = g["knobIndex"].get<int>();
                }
                if (gc.color.empty()) gc.color = nextColor();
                if (gc.name.empty()) return;
                GroupId gid = idOf(g);
                if (gid != 0 && m_impl->groups.count(gid) != 0) {
                    ANNI_LOGW("mixer", "config: group '%s' has the same id as '%s'; it gets a new one",
                              gc.name.c_str(), m_impl->groups[gid].name.c_str());
                    gid = 0;
                }
                if (gid == 0) gid = m_impl->nextGroupId.fetch_add(1);
                m_impl->groups[gid] = std::move(gc);
            });
        }
    }

    // A group may name an input that is not there (one just skipped, an edit by
    // hand). Until 0.13.14 the number stayed, and the next input that was added got
    // it and with it a place in that group.
    for (auto& kv : m_impl->groups) {
        const auto gone =
            std::erase_if(kv.second.inputIds, [this](InputId id) { return m_impl->inputs.count(id) == 0; });
        if (gone > 0)
            ANNI_LOGW("mixer", "config: group '%s' names %zu input(s) that do not exist; left out",
                      kv.second.name.c_str(), gone);
        // The same for outputs. Every route change that still listed one was refused,
        // and the TUI always sends the whole list.
        std::erase_if(kv.second.outputIds, [&](const std::string& name) {
            if (m_impl->outputs.count(name) || m_impl->pendingOutputs.count(name)) return false;
            ANNI_LOGW("mixer", "config: group '%s' names the output '%s', which does not exist; left out",
                      kv.second.name.c_str(), name.c_str());
            return true;
        });
    }

    // What was skipped is dropped by the next autosave: keep the file as it
    // was, so nothing the user wrote is lost without a trace.
    if (skipped > 0) {
        std::error_code ec;
        const auto keep = utf8Path(path + ".unreadable.json");
        std::filesystem::copy_file(utf8Path(path), keep, std::filesystem::copy_options::overwrite_existing,
                                   ec);
        const std::string problem = std::to_string(skipped) +
                                    " part(s) of the config could not be read and were "
                                    "skipped; the file as it was is kept as '" +
                                    (ec ? std::string("(could not copy it)") : path + ".unreadable.json") +
                                    "'";
        ANNI_LOGE("mixer", "config: %s", problem.c_str());
        m_impl->problems.push_back(problem);
    }

    m_impl->rebuildLocked(); // starts the outputs that a group uses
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
    if (!m_autosavePath.empty()) saveSnapshot(m_autosavePath, snapshotNoLock(), false, nullptr, true);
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
        const bool ok = path.empty() || saveSnapshot(path, snap, true, &why, true);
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

} // namespace anniaudio::core
