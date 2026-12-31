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

namespace anniaudio::core {

AudioMixerMatrix::AudioMixerMatrix() : m_impl(std::make_unique<Impl>())
{
    m_impl->saveThread = std::thread([this] {
        log::nameThisThread(L"autosave");
        autosaveLoop();
    });
    m_impl->maintThread = std::thread([this] {
        log::nameThisThread(L"device check");
        maintenanceLoop();
    });
}

AudioMixerMatrix::~AudioMixerMatrix()
{
    // The maintenance thread first: it changes the config too (apps added in
    // single-cable mode, the automatic output's order), and a change made
    // after the last save was lost (0.13.4).
    {
        std::lock_guard<std::mutex> lk(m_impl->maintMtx);
        m_impl->maintQuit = true;
    }
    m_impl->maintCv.notify_all();
    if (m_impl->maintThread.joinable()) m_impl->maintThread.join();
    {
        std::lock_guard<std::mutex> lk(m_impl->saveMtx);
        m_impl->saveQuit = true;
    }
    m_impl->saveCv.notify_all();
    if (m_impl->saveThread.joinable()) m_impl->saveThread.join(); // writes a pending save
    {
        std::lock_guard<std::mutex> lk(m_impl->saveMtx);
        if (m_impl->saveDirty)
            ANNI_LOGE("matrix", "stopping with changes that could not be saved to '%s'",
                      m_autosavePath.c_str());
    }
    stop();
}

bool AudioMixerMatrix::addOutput(const std::string& outputHint, std::string* error, bool* exists)
{
    if (exists) *exists = false;
    auto out = std::make_unique<OutputMixer>();
    const bool isAuto = Impl::isAuto(outputHint);
    std::string device;
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        device = m_impl->deviceFor(outputHint);
    }
    if (m_impl->openFaultInjected()) out->failNextInit("failed by a test hook");
    if (!out->init(device)) {
        if (error) *error = isAuto ? "no headphones or speakers are connected" : out->lastError();
        return false;
    }

    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        const std::string key = isAuto ? std::string(kAutoOutputName) : out->outputName();
        // A part of a name ("Line 1") opens the device it matches. When that
        // device is already an output, refuse: replacing the running output
        // dropped its groups (0.13.4).
        if (m_impl->outputs.count(key)) {
            if (error) *error = "'" + key + "' is already an output";
            if (exists) *exists = true;
            return false;
        }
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
        // Only the volume link changes: this used to reset the output's
        // latency target too, without saying so (0.13.4).
        if (follow) {
            m_impl->ownVolumeOutputs.erase(outputName);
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
    m_impl->rebuildLocked(); // starts the outputs that a group uses, and only those
    return running();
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
    s.allowedOrigins = m_allowedOrigins;
    s.singleCable = m_impl->singleCable;
    s.keeper = m_impl->keeper.state();
    s.keeperTookBack = m_impl->keeper.count();
    s.keeperLastFrom = m_impl->keeper.lastFrom();
    s.keeperError = m_impl->keeper.error();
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
        o.mixingGroups = static_cast<uint32_t>(kv.second->groupBusCount());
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
    auto en = ownEnumerator();
    return en ? enumEndpoints(en.Get()) : std::vector<EndpointInfo>{};
}

int AudioMixerMatrix::setApplicationLevel(uint32_t pid, std::optional<float> volumePct,
                                          std::optional<bool> muted, std::string* error)
{
    auto en = ownEnumerator();
    if (!en) return 0;
    std::optional<float> vol;
    if (volumePct) vol = std::clamp(*volumePct, 0.0f, 100.0f) / 100.0f;
    const int n = core::setApplicationLevel(en.Get(), pid, vol, muted, error);
    if (n > 0)
        ANNI_LOGD("mixer", "app pid %u: Windows volume%s%s", pid,
                  volumePct ? (" " + std::to_string(static_cast<int>(*vol * 100.0f + 0.5f)) + "%").c_str()
                            : "",
                  muted ? (*muted ? ", muted" : ", unmuted") : "");
    return n;
}

std::vector<ApplicationInfo> AudioMixerMatrix::listApplications() const
{
    auto en = ownEnumerator();
    std::shared_ptr<const std::vector<ProcessEntry>> known;
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        known = m_impl->lastProcesses;
    }
    return en ? enumAudioSessions(en.Get(), known.get()) : std::vector<ApplicationInfo>{};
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

    // Drop group buses that are no longer desired, and those whose output is
    // not mixing them: an output replaced by a new object (its device back
    // after a loss, the automatic output moved to another device) starts with
    // no buses, and keeping the old ones left it playing silence (0.13.4).
    for (auto it = groupBuses.begin(); it != groupBuses.end();) {
        auto outIt = outputs.find(it->first.second);
        const bool attached = outIt != outputs.end() && outIt->second->hasGroupBus(it->second.get());
        if (!desired.count(it->first) || !attached) {
            if (attached) outIt->second->removeGroupBus(it->second.get());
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

void AudioMixerMatrix::setTestHooksEnabled(bool enabled)
{
    m_impl->testHooks.store(enabled);
}

bool AudioMixerMatrix::testHooksEnabled() const
{
    return m_impl->testHooks.load();
}

void AudioMixerMatrix::setDefaultChangesAllowed(bool allowed)
{
    m_impl->defaultChanges.store(allowed);
}

bool AudioMixerMatrix::defaultChangesAllowed() const
{
    return m_impl->defaultChanges.load();
}

bool AudioMixerMatrix::injectOutputLoss(const std::string& outputName, std::string* error)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (!m_impl->testHooks.load()) {
        if (error) *error = "test hooks are off (start the mixer with --test-hooks)";
        return false;
    }
    auto* m = m_impl->findOutputMixer(outputName);
    if (!m || m->deviceLost()) {
        if (error) *error = "'" + outputName + "' is not an open output";
        return false;
    }
    ANNI_LOGW("mixer", "test hook: output '%s' loses its device", outputName.c_str());
    m->injectDeviceLoss();
    return true;
}

bool AudioMixerMatrix::setOpenFault(int failNext, uint32_t delayMs, std::string* error)
{
    if (!m_impl->testHooks.load()) {
        if (error) *error = "test hooks are off (start the mixer with --test-hooks)";
        return false;
    }
    ANNI_LOGW("mixer", "test hook: the next %d device open(s) fail; each open waits %u ms", failNext,
              delayMs);
    m_impl->failOpens.store(std::max(failNext, 0));
    m_impl->openDelayMs.store(delayMs);
    return true;
}

bool AudioMixerMatrix::armCrashDuringSave(std::string* error)
{
    if (!m_impl->testHooks.load()) {
        if (error) *error = "test hooks are off (start the mixer with --test-hooks)";
        return false;
    }
    ANNI_LOGW("mixer", "test hook: the next save of the config ends the process half-way");
    m_impl->crashDuringSave.store(true);
    return true;
}

void AudioMixerMatrix::reportProblem(const std::string& problem)
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    m_impl->problems.push_back(problem);
}

std::vector<std::string> AudioMixerMatrix::problems() const
{
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    auto all = m_impl->problems;
    if (m_impl->singleCable.enabled()) {
        auto now = m_impl->keeper.problem(m_impl->singleCable.device);
        if (!now.empty()) all.push_back(std::move(now));
    }
    return all;
}

} // namespace anniaudio::core
