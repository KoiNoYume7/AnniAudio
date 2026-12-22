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
    if (lowerAscii(prev.device) != lowerAscii(next.device) || prev.keepDefault != next.keepDefault)
        m_impl->keeper.reset();                                     // the cable has to be the default first
    if (!next.enabled() || !next.keepDefault) m_impl->keeper.off(); // at once, not at the next pass
    if (prev.keepDefault != next.keepDefault && next.enabled())
        ANNI_LOGI("mixer", "single-cable: %s the Windows default output on '%s'",
                  next.keepDefault ? "keeping" : "no longer keeping", next.device.c_str());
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

} // namespace anniaudio::core
