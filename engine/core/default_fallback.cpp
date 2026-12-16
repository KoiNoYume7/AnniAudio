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

#include "default_fallback.hpp"

#include <algorithm>
#include <cctype>

namespace anniaudio::core {
namespace {

std::string lower(std::string s)
{
    for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

bool same(const std::string& a, const std::string& b)
{
    return lower(a) == lower(b);
}

bool contains(const std::vector<std::string>& names, const std::string& name)
{
    return std::any_of(names.begin(), names.end(), [&](const std::string& n) { return same(n, name); });
}

const EndpointInfo* defaultOf(const std::vector<EndpointInfo>& eps, bool capture)
{
    for (const auto& e : eps)
        if (e.isRender != capture && e.isDefault) return &e;
    return nullptr;
}

const EndpointInfo* byName(const std::vector<EndpointInfo>& eps, bool capture, const std::string& name)
{
    if (name.empty()) return nullptr;
    for (const auto& e : eps)
        if (e.isRender != capture && same(e.name, name)) return &e;
    return nullptr;
}

const EndpointInfo* byId(const std::vector<EndpointInfo>& eps, const std::string& id)
{
    for (const auto& e : eps)
        if (e.id == id) return &e;
    return nullptr;
}

// A device that can stand in: present, not a cable, not the cable itself.
const EndpointInfo* realOne(const std::vector<EndpointInfo>& eps, bool capture, const std::string& name)
{
    const EndpointInfo* e = byName(eps, capture, name);
    return e && !e->isDefault && !looksLikeVirtualCable(e->name) ? e : nullptr;
}

const EndpointInfo* pickReal(const std::vector<EndpointInfo>& eps, bool capture, const std::string& restore,
                             const std::vector<std::string>& preferred)
{
    if (auto* e = realOne(eps, capture, restore)) return e;
    for (const auto& n : preferred)
        if (auto* e = realOne(eps, capture, n)) return e;
    for (const auto& e : eps)
        if (auto* r = realOne(eps, capture, e.name)) return r;
    return nullptr;
}

} // namespace

bool looksLikeVirtualCable(const std::string& name)
{
    static const char* const hints[] = { "virtual audio cable", "vb-audio", "cable input", "cable output",
                                         "voicemeeter" };
    const std::string n = lower(name);
    return std::any_of(std::begin(hints), std::end(hints),
                       [&](const char* h) { return n.find(h) != std::string::npos; });
}

bool isCableRecordingSide(const std::string& output, const std::string& recording)
{
    if (same(output, recording)) return true;
    std::string o = lower(output);
    const auto at = o.find("cable input");
    if (at == std::string::npos) return false;
    o.replace(at, 11, "cable output");
    return o == lower(recording);
}

std::vector<FallbackStep> planFallback(const std::vector<EndpointInfo>& endpoints, const FallbackUse& use)
{
    std::vector<FallbackStep> steps;
    // The default output: dead while the mixer is down if the mixer records it.
    if (const auto* def = defaultOf(endpoints, false); def && contains(use.recordedOutputs, def->name)) {
        if (const auto* real = pickReal(endpoints, false, use.restoreOutput, use.outputs))
            steps.push_back({ false, { def->id, def->name }, { real->id, real->name } });
    }
    // The default recording device: silent if it is a cable the mixer plays into.
    if (const auto* def = defaultOf(endpoints, true)) {
        const bool fed = std::any_of(use.outputs.begin(), use.outputs.end(), [&](const std::string& o) {
            return isCableRecordingSide(o, def->name);
        });
        if (fed) {
            if (const auto* real = pickReal(endpoints, true, use.restoreRecording, use.microphones))
                steps.push_back({ true, { def->id, def->name }, { real->id, real->name } });
        }
    }
    return steps;
}

std::vector<FallbackStep> stepsToFallBack(const std::vector<FallbackStep>& plan,
                                          const std::vector<EndpointInfo>& endpoints)
{
    std::vector<FallbackStep> out;
    for (const auto& s : plan) {
        const auto* def = defaultOf(endpoints, s.capture);
        if (def && def->id == s.cable.id && byId(endpoints, s.real.id)) out.push_back(s);
    }
    return out;
}

std::vector<FallbackStep> stepsToTakeBack(const std::vector<FallbackStep>& done,
                                          const std::vector<EndpointInfo>& endpoints)
{
    std::vector<FallbackStep> out;
    for (const auto& s : done) {
        const auto* def = defaultOf(endpoints, s.capture);
        if (def && def->id == s.real.id && byId(endpoints, s.cable.id)) out.push_back(s);
    }
    return out;
}

nlohmann::json fallbackJson(const std::vector<FallbackStep>& steps)
{
    nlohmann::json a = nlohmann::json::array();
    for (const auto& s : steps) {
        a.push_back({ { "capture", s.capture },
                      { "cable", { { "id", s.cable.id }, { "name", s.cable.name } } },
                      { "real", { { "id", s.real.id }, { "name", s.real.name } } } });
    }
    return a;
}

std::vector<FallbackStep> fallbackFromJson(const nlohmann::json& j)
{
    std::vector<FallbackStep> out;
    if (!j.is_array()) return out;
    auto dev = [](const nlohmann::json& d, FallbackDevice& to) {
        if (!d.is_object() || !d.contains("id") || !d["id"].is_string() || d["id"].get<std::string>().empty())
            return false;
        to.id = d["id"].get<std::string>();
        to.name = d.value("name", std::string{});
        return true;
    };
    for (const auto& e : j) {
        if (!e.is_object() || !e.contains("capture") || !e["capture"].is_boolean()) continue;
        FallbackStep s;
        s.capture = e["capture"].get<bool>();
        if (!e.contains("cable") || !e.contains("real") || !dev(e["cable"], s.cable) ||
            !dev(e["real"], s.real))
            continue;
        out.push_back(s);
    }
    return out;
}

} // namespace anniaudio::core
