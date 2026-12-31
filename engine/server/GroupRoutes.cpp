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

// Control API: /api/groups.

#include "ServerImpl.hpp"

#include <algorithm>
#include <string>
#include <vector>

namespace anniaudio::core {

using namespace anniaudio::core::api;

namespace {

// Structural changes are logged at info level so the log says what a request
// did ("connected to ..."), not just "PATCH -> 200". Level changes (faders)
// stay at debug: dragging one sends dozens of requests.
void logGroupChanges(const GroupSnapshot& before, const GroupSnapshot& after)
{
    const char* name = after.name.c_str();
    if (before.name != after.name)
        ANNI_LOGI("mixer", "group '%s' renamed to '%s'", before.name.c_str(), name);
    for (const auto& o : after.outputIds)
        if (std::find(before.outputIds.begin(), before.outputIds.end(), o) == before.outputIds.end())
            ANNI_LOGI("mixer", "group '%s' connected to output '%s'", name, o.c_str());
    for (const auto& o : before.outputIds)
        if (std::find(after.outputIds.begin(), after.outputIds.end(), o) == after.outputIds.end())
            ANNI_LOGI("mixer", "group '%s' disconnected from output '%s'", name, o.c_str());
    for (auto i : after.inputIds)
        if (std::find(before.inputIds.begin(), before.inputIds.end(), i) == before.inputIds.end())
            ANNI_LOGI("mixer", "group '%s': input %u added", name, static_cast<unsigned>(i));
    for (auto i : before.inputIds)
        if (std::find(after.inputIds.begin(), after.inputIds.end(), i) == after.inputIds.end())
            ANNI_LOGI("mixer", "group '%s': input %u removed", name, static_cast<unsigned>(i));
    if (before.muted != after.muted)
        ANNI_LOGI("mixer", "group '%s' %s", name, after.muted ? "muted" : "unmuted");
    if (before.volume != after.volume)
        ANNI_LOGD("mixer", "group '%s' volume %.0f%%", name, static_cast<double>(after.volume));
}

// Checked by checkGroupFields: a number, or null for none.
std::optional<int> knobIndexOf(const nlohmann::json& body)
{
    const auto& k = body["knobIndex"];
    return k.is_null() ? std::nullopt : std::optional<int>(k.get<int>());
}

} // namespace

void MixerControlServer::Impl::registerGroupRoutes()
{
    svr.Post("/api/groups", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        if (!readBody(req, body, res) || !checkObject(body, res)) return;
        if (!checkGroupFields(body, matrix.snapshot(), res)) return;

        GroupConfig cfg;
        cfg.name = body.value("name", std::string{});
        cfg.color = body.value("color", std::string{ "#3b82f6" });
        cfg.volume = body.value("volume", 100.0f) / 100.0f;
        cfg.muted = body.value("muted", false);
        if (body.contains("inputIds") && body["inputIds"].is_array())
            cfg.inputIds = body["inputIds"].get<std::vector<InputId>>();
        if (body.contains("outputIds") && body["outputIds"].is_array())
            cfg.outputIds = body["outputIds"].get<std::vector<std::string>>();

        if (body.contains("knobIndex")) cfg.knobIndex = knobIndexOf(body);

        if (cfg.name.empty()) {
            sendError(res, 400, "missing required field 'name'");
            return;
        }

        auto id = matrix.addGroup(cfg);
        if (!id) {
            sendError(res, 400, "could not create group");
            return;
        }

        markDirty();
        const auto snap = matrix.snapshot();
        const auto* g = byId(snap.groups, *id);
        sendJson(res, g ? toJson(*g) : nlohmann::json{ { "id", *id } }, 201);
    });

    svr.Patch(R"(/api/groups/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        GroupId id = 0;
        if (!parseRouteId(req.matches[1], id, "group id", res)) return;

        nlohmann::json body;
        if (!readBody(req, body, res)) return;

        const auto snap0 = matrix.snapshot();
        const auto* existing = byId(snap0.groups, id);
        if (!existing) {
            sendError(res, 404, "group not found");
            return;
        }
        if (!checkObject(body, res)) return;
        if (!checkGroupFields(body, snap0, res)) return;

        bool changed = false;
        if (body.contains("name") && body["name"].is_string()) {
            if (matrix.setGroupName(id, body["name"].get<std::string>())) changed = true;
        }
        if (body.contains("color") && body["color"].is_string()) {
            if (matrix.setGroupColor(id, body["color"].get<std::string>())) changed = true;
        }
        if (body.contains("volume") && body["volume"].is_number()) {
            if (matrix.setGroupVolume(id, body["volume"].get<float>())) changed = true;
        }
        if (body.contains("muted") && body["muted"].is_boolean()) {
            if (matrix.setGroupMuted(id, body["muted"].get<bool>())) changed = true;
        }
        if (body.contains("inputIds") && body["inputIds"].is_array()) {
            auto ids = body["inputIds"].get<std::vector<InputId>>();
            if (matrix.setGroupInputIds(id, ids)) changed = true;
        }
        if (body.contains("outputIds") && body["outputIds"].is_array()) {
            auto ids = body["outputIds"].get<std::vector<std::string>>();
            if (matrix.setGroupOutputIds(id, ids)) changed = true;
        }
        if (body.contains("outputGains") && body["outputGains"].is_object()) {
            for (const auto& kv : body["outputGains"].items()) {
                if (kv.value().is_number() &&
                    matrix.setGroupOutputGain(id, kv.key(), kv.value().get<float>()))
                    changed = true;
            }
        }
        if (body.contains("knobIndex") && matrix.setGroupKnobIndex(id, knobIndexOf(body))) changed = true;

        if (!changed) {
            sendError(res, 400, "no valid fields to update");
            return;
        }
        markDirty();

        const auto snap = matrix.snapshot();
        const auto* now = byId(snap.groups, id);
        if (now) logGroupChanges(*existing, *now);
        sendJson(res, toJson(now ? *now : *existing)); // removed meanwhile: as it was
    });

    svr.Delete(R"(/api/groups/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        GroupId id = 0;
        if (!parseRouteId(req.matches[1], id, "group id", res)) return;
        if (!matrix.removeGroup(id)) {
            sendError(res, 404, "group not found");
            return;
        }
        markDirty();
        res.status = 204;
    });
}

} // namespace anniaudio::core
