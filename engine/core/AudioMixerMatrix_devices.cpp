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

void AudioMixerMatrix::maintenanceLoop()
{
    EnsureComInitializedOnThisThread();
    std::string lastError;
    std::unique_lock<std::mutex> lk(m_impl->maintMtx);
    while (!m_impl->maintQuit) {
        m_impl->maintCv.wait_for(lk, Impl::kMaintenanceInterval, [this] { return m_impl->maintQuit; });
        if (m_impl->maintQuit) break;
        lk.unlock();
        try {
            maintainDevices();
            lastError.clear();
        } catch (const std::exception& e) {
            // The sound goes on without this pass; the next one tries again.
            if (lastError != e.what()) ANNI_LOGE("mixer", "device check failed: %s", e.what());
            lastError = e.what();
        }
        lk.lock();
    }
}

void AudioMixerMatrix::assignCableApps(const std::vector<EndpointInfo>& eps)
{
    SingleCableConfig sc;
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        sc = m_impl->singleCable;
        if (!sc.enabled()) return;
        m_impl->reloadRulesIfChanged();
    }

    // Only the cable's sessions: listing those of every device, as until 0.13.12,
    // was most of what the engine did besides mixing. Without the matrix lock.
    const auto cable = std::find_if(eps.begin(), eps.end(), [&](const EndpointInfo& e) {
        return e.isRender && sameNameCi(e.name, sc.device);
    });
    const auto sessions = cable != eps.end() ? enumSessionsOn(m_impl->passEnumerator.Get(), *cable)
                                             : std::vector<ApplicationInfo>{};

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

// One pass, in three steps, so that opening a device never holds `mtx`: a
// Bluetooth headset still connecting can take seconds to open, and holding
// the lock that long froze the control API and the state stream (0.13.4).
//   1. Under mtx: notice lost devices and decide what to open.
//   2. Without it: open them (and list the endpoints and processes first).
//   3. Under mtx: take each result if it still fits (the output was not
//      removed or added meanwhile, the input's config did not change), then
//      rebuild the routes.
void AudioMixerMatrix::maintainDevices()
{
    std::lock_guard<std::mutex> pass(m_impl->passMtx); // one pass at a time
    EnsureComInitializedOnThisThread();
    if (!m_impl->passEnumerator) m_impl->passEnumerator = ownEnumerator();
    const auto eps =
        m_impl->passEnumerator ? enumEndpoints(m_impl->passEnumerator.Get()) : std::vector<EndpointInfo>{};
    assignCableApps(eps);
    bool anyApp = false;
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        anyApp = std::any_of(m_impl->inputs.begin(), m_impl->inputs.end(),
                             [](const auto& kv) { return Impl::followsApp(kv.second.cfg); });
    }
    const auto processes = std::make_shared<const std::vector<ProcessEntry>>(
        anyApp ? listProcesses() : std::vector<ProcessEntry>{});
    const auto& procs = *processes;

    // What step 2 opens.
    struct OutputJob {
        std::string name, device;
        uint32_t latencyMs = 0;
        bool shortAllowed = true;
        bool replace = false; // the automatic output moving to another device
        std::unique_ptr<OutputMixer> out;
        bool ok = false;
    };
    struct InputJob {
        InputId id = 0;
        InputConfig cfg;
        Impl::InputOpen result;
    };
    std::vector<OutputJob> outJobs;
    std::vector<InputJob> inJobs;
    std::string probeJob; // the mic cable's recording side to start reading
    bool changed = false;

    // ---- 1. Under the lock: what changed, what to open ----
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);

        m_impl->lastProcesses = anyApp ? processes : nullptr;

        // The automatic output follows the newest connected device.
        bool orderChanged = false;
        if (m_impl->updateFollow(eps, orderChanged)) {
            m_impl->soundTests.erase(kAutoOutputName);
            m_impl->noShortPeriod.erase(kAutoOutputName);
            if (m_impl->outputs.count(kAutoOutputName) && !m_impl->autoDevice.empty()) {
                OutputJob job;
                job.name = kAutoOutputName;
                job.device = m_impl->autoDevice;
                job.replace = true;
                outJobs.push_back(std::move(job));
            } else {
                switchAutoOutputLocked(); // no device to open: waits as pending
            }
            changed = true;
        }
        if (orderChanged) maybeAutosave();

        // Outputs whose short periods misbehaved: reopen with the normal
        // period (rare; the output object stays, so this one is done here).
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

        // Applications followed by name: which captured apps have exited and
        // which offline ones have started.
        for (auto& kv : m_impl->inputs) {
            auto& entry = kv.second;
            if (!anyApp || !Impl::followsApp(entry.cfg)) continue;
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
            }
        }

        // Inputs whose capture device disappeared: release them; they are
        // opened again below once due.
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
            // Its buses are dropped by rebuildLocked().
            it = m_impl->outputs.erase(it);
            changed = true;
        }

        // Pending outputs that are due.
        for (auto& kv : m_impl->pendingOutputs) {
            auto& p = kv.second;
            // A device that was missing and is now listed (just plugged in or
            // connected over Bluetooth) is tried at once, not after the back-off
            // (up to a minute, which looked like the device was not recognized).
            const std::string device = m_impl->deviceFor(kv.first);
            const bool listed = std::any_of(eps.begin(), eps.end(), [&](const EndpointInfo& e) {
                return e.isRender && sameNameCi(e.name, device);
            });
            const bool arrived = listed && !p.listed; // once, when it appears
            p.listed = listed;
            if (arrived) p.failures = 0; // may need a second try soon: a driver still setting up
            if (!arrived && !Impl::retryDue(p.failedAt, p.failures)) continue;
            OutputJob job;
            job.name = kv.first;
            job.device = device;
            job.latencyMs = m_impl->latencyFor(kv.first);
            job.shortAllowed = m_impl->noShortPeriod.count(kv.first) == 0;
            outJobs.push_back(std::move(job));
        }

        // Inputs that are due and that a route wants.
        for (auto& kv : m_impl->inputs) {
            auto& e = kv.second;
            if (e.processor || e.error.empty() || !m_impl->inputWantedLocked(kv.first)) continue;
            // As for the outputs: one that has just appeared is tried at once.
            const bool listed = std::any_of(eps.begin(), eps.end(), [&](const EndpointInfo& ep) {
                return sameNameCi(ep.name, e.cfg.source);
            });
            const bool arrived = listed && !e.listed;
            e.listed = listed;
            if (arrived) e.failures = 0;
            if (!arrived && !Impl::retryDue(e.failedAt, e.failures)) continue;
            InputJob job;
            job.id = kv.first;
            job.cfg = e.cfg;
            inJobs.push_back(std::move(job));
        }

        // The mic path check reads the cable's recording side.
        if (!m_impl->micPath.enabled()) {
            m_impl->micProbe.reset();
            m_impl->micProbeError.clear();
        } else if (!m_impl->micProbe || !m_impl->micProbe->running() ||
                   m_impl->micProbe->device() != m_impl->micPath.capture) {
            probeJob = m_impl->micPath.capture;
        }
    }

    // ---- 2. Without the lock: open ----
    for (auto& job : outJobs) {
        job.out = std::make_unique<OutputMixer>();
        // Settings that decide how it opens, so it is not opened twice.
        job.out->setLatencyMs(job.latencyMs);
        job.out->setShortPeriodAllowed(job.shortAllowed);
        if (m_impl->openFaultInjected()) job.out->failNextInit("failed by a test hook");
        job.ok = job.out->init(job.device);
    }
    for (auto& job : inJobs) {
        if (m_impl->openFaultInjected()) {
            job.result.error = "failed by a test hook";
            continue;
        }
        job.result = Impl::openInput(job.cfg);
    }
    std::unique_ptr<LevelProbe> probe;
    std::string probeWhy;
    if (!probeJob.empty()) {
        probe = std::make_unique<LevelProbe>();
        if (!probe->start(probeJob, &probeWhy)) probe.reset();
    }

    // ---- 3. Under the lock: take what still fits ----
    // Objects that no longer fit are released after the lock.
    std::vector<std::unique_ptr<OutputMixer>> unused;
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        for (auto& job : outJobs) {
            if (job.replace) {
                auto it = m_impl->outputs.find(job.name);
                if (it == m_impl->outputs.end() || m_impl->autoDevice != job.device) {
                    unused.push_back(std::move(job.out));
                    continue;
                }
                auto& old = it->second;
                if (job.ok) {
                    ANNI_LOGI("mixer", "automatic output: now on '%s' (was '%s')", job.device.c_str(),
                              old->outputName().c_str());
                    job.out->setSoftwareLevels(old->masterVolume(), old->masterMuted());
                    old->stop();
                    m_impl->applyOutputSettings(job.name, *job.out);
                    unused.push_back(std::move(old));
                    it->second = std::move(job.out); // rebuildLocked() gives it its buses
                } else {
                    ANNI_LOGW("mixer", "automatic output: cannot open '%s': %s", job.device.c_str(),
                              job.out->lastError().c_str());
                    Impl::PendingOutput pending;
                    pending.master = old->masterVolume();
                    pending.muted = old->masterMuted();
                    pending.error = job.out->lastError();
                    pending.failedAt = std::chrono::steady_clock::now();
                    pending.failures = 1;
                    old->stop();
                    unused.push_back(std::move(old));
                    unused.push_back(std::move(job.out));
                    m_impl->outputs.erase(it);
                    m_impl->pendingOutputs[job.name] = pending;
                }
                changed = true;
                continue;
            }
            auto pit = m_impl->pendingOutputs.find(job.name);
            if (pit == m_impl->pendingOutputs.end() || m_impl->outputs.count(job.name) ||
                m_impl->deviceFor(job.name) != job.device) {
                unused.push_back(std::move(job.out)); // removed or added meanwhile
                continue;
            }
            auto& p = pit->second;
            if (!job.ok) {
                const bool wasOffline = p.offline;
                if (job.out->deviceMissing() && !wasOffline) {
                    ANNI_LOGI("mixer", "output '%s' is offline (not connected); waiting for it",
                              job.name.c_str());
                }
                p.offline = job.out->deviceMissing();
                // Connected but failing to open (a Bluetooth device still setting
                // up its profile, a device in exclusive use): say so once per
                // new reason.
                if (!p.offline && job.out->lastError() != p.error)
                    ANNI_LOGW("mixer", "output '%s' is connected but cannot be opened (%s); trying again",
                              job.name.c_str(), job.out->lastError().c_str());
                p.error = job.out->lastError();
                p.failedAt = std::chrono::steady_clock::now();
                ++p.failures;
                if (p.offline && wasOffline) Impl::logOfflineRetry("output", job.name, p.failures);
                unused.push_back(std::move(job.out));
                continue;
            }
            job.out->setSoftwareLevels(p.master, p.muted);
            ANNI_LOGI("mixer", "output '%s' is available again", job.name.c_str());
            m_impl->applyOutputSettings(job.name, *job.out);
            m_impl->outputs[job.name] = std::move(job.out);
            m_impl->pendingOutputs.erase(pit);
            changed = true;
        }

        for (auto& job : inJobs) {
            auto it = m_impl->inputs.find(job.id);
            if (it == m_impl->inputs.end() || it->second.processor ||
                inputCfgNeedsRestart(it->second.cfg, job.cfg))
                continue; // removed, opened or changed meanwhile: the result is dropped
            if (m_impl->takeInputLocked(it->second, std::move(job.result))) changed = true;
        }

        if (!probeJob.empty() && m_impl->micPath.enabled() && m_impl->micPath.capture == probeJob) {
            if (probe) {
                m_impl->micProbe = std::move(probe);
                m_impl->micProbeError.clear();
            } else if (probeWhy != m_impl->micProbeError) {
                ANNI_LOGD("mixer", "mic path check: %s", probeWhy.c_str());
                m_impl->micProbeError = probeWhy;
            }
        }

        if (changed) m_impl->rebuildLocked();
        m_impl->planDefaults(eps);
    }
    keepCableDefault(eps);
}

// Single-cable mode: when the Windows default output moved away from the
// cable, make the cable the default again (default_keeper.hpp). The change
// itself is made without holding mtx.
void AudioMixerMatrix::keepCableDefault(const std::vector<EndpointInfo>& eps)
{
    KeeperAction act;
    std::string cable;
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        const auto& sc = m_impl->singleCable;
        KeeperView v;
        v.enabled = sc.enabled() && sc.keepDefault;
        v.allowed = m_impl->defaultChanges.load();
        for (const auto& e : eps) {
            if (!e.isRender) continue;
            if (e.isDefault) v.currentDefault = e.name;
            if (v.enabled && lowerAscii(e.name) == lowerAscii(sc.device)) {
                v.present = true;
                v.isDefault = e.isDefault;
                v.cableId = e.id;
            }
        }
        const KeeperState before = m_impl->keeper.state();
        act = m_impl->keeper.decide(v, std::chrono::steady_clock::now());
        cable = sc.device;
        const KeeperState after = m_impl->keeper.state();
        if (after != before && after == KeeperState::GaveUp)
            ANNI_LOGW("mixer", "single-cable: %s", m_impl->keeper.problem(cable).c_str());
        if (after != before && after == KeeperState::NotAllowed)
            ANNI_LOGI("mixer",
                      "single-cable: the Windows default output is '%s', not '%s'; not taking it back "
                      "(--no-default-changes)",
                      v.currentDefault.c_str(), cable.c_str());
        if (after != before && before == KeeperState::GaveUp && after == KeeperState::Keeping)
            ANNI_LOGI("mixer", "single-cable: '%s' is the Windows default output again; keeping it",
                      cable.c_str());
    }
    if (!act.takeBack) return;
    std::string why;
    const bool ok = setDefaultEndpoint(act.cableId, &why);
    std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
    if (lowerAscii(m_impl->singleCable.device) != lowerAscii(cable)) return; // changed meanwhile
    const bool fresh = m_impl->keeper.tookBack(ok, act.from, why, std::chrono::steady_clock::now());
    if (ok) {
        ANNI_LOGI("mixer",
                  "single-cable: the Windows default output had moved to '%s'; made '%s' the default again",
                  act.from.c_str(), cable.c_str());
        if (m_impl->singleCable.restoreDefault.empty() && lowerAscii(act.from) != lowerAscii(cable)) {
            m_impl->singleCable.restoreDefault = act.from; // what turning the mode off goes back to
            maybeAutosave();
        }
    } else if (fresh) {
        ANNI_LOGW("mixer", "single-cable: %s", m_impl->keeper.problem(cable).c_str());
    }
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
    auto en = ownEnumerator();
    if (!en) {
        if (error) *error = "cannot list the audio devices";
        return false;
    }
    const auto eps = enumEndpoints(en.Get());
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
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
