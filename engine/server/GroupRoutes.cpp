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
#include <cmath>
#include <filesystem>
#include <fstream>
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
    if (before.cable != after.cable)
        ANNI_LOGI("mixer", "group '%s' cable set to '%s'", name, after.cable.c_str());
    if (before.muted != after.muted)
        ANNI_LOGI("mixer", "group '%s' %s", name, after.muted ? "muted" : "unmuted");
    if (before.volume != after.volume)
        ANNI_LOGD("mixer", "group '%s' volume %.0f%%", name, static_cast<double>(after.volume));
}

} // namespace

void MixerControlServer::Impl::registerGroupRoutes()
{
    svr.Post("/api/groups", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.is_object()) {
            sendError(res, 400, "body must be a JSON object");
            return;
        }
        if (!checkGroupFields(body, matrix.snapshot(), res)) return;

        GroupConfig cfg;
        cfg.name = body.value("name", std::string{});
        cfg.color = body.value("color", std::string{ "#3b82f6" });
        cfg.cable = body.value("cable", std::string{});
        cfg.volume = body.value("volume", 100.0f) / 100.0f;
        cfg.muted = body.value("muted", false);
        if (body.contains("inputIds") && body["inputIds"].is_array())
            cfg.inputIds = body["inputIds"].get<std::vector<InputId>>();
        if (body.contains("outputIds") && body["outputIds"].is_array())
            cfg.outputIds = body["outputIds"].get<std::vector<std::string>>();

        if (body.contains("knobIndex")) {
            if (body["knobIndex"].is_null()) {
                cfg.knobIndex = std::nullopt;
            } else if (body["knobIndex"].is_number_integer()) {
                cfg.knobIndex = body["knobIndex"].get<int>();
            } else {
                sendError(res, 400, "knobIndex must be an integer or null");
                return;
            }
        }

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
        auto snap = matrix.snapshot();
        for (const auto& g : snap.groups) {
            if (g.id == *id) {
                sendJson(res, toJson(g), 201);
                return;
            }
        }
        sendJson(res, nlohmann::json{ { "id", *id } }, 201);
    });

    svr.Patch(R"(/api/groups/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        GroupId id = 0;
        if (!parseRouteId(req.matches[1], id, "group id", res)) return;

        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }

        auto snap0 = matrix.snapshot();
        const GroupSnapshot* existing = nullptr;
        for (const auto& g : snap0.groups)
            if (g.id == id) {
                existing = &g;
                break;
            }
        if (!existing) {
            sendError(res, 404, "group not found");
            return;
        }
        if (!body.is_object()) {
            sendError(res, 400, "body must be a JSON object");
            return;
        }
        if (!checkGroupFields(body, snap0, res)) return;

        bool changed = false;
        if (body.contains("name") && body["name"].is_string()) {
            if (matrix.setGroupName(id, body["name"].get<std::string>())) changed = true;
        }
        if (body.contains("color") && body["color"].is_string()) {
            if (matrix.setGroupColor(id, body["color"].get<std::string>())) changed = true;
        }
        if (body.contains("cable") && body["cable"].is_string()) {
            if (matrix.setGroupCable(id, body["cable"].get<std::string>())) changed = true;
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
        if (body.contains("knobIndex")) {
            std::optional<int> k;
            if (body["knobIndex"].is_null()) {
                k = std::nullopt;
            } else if (body["knobIndex"].is_number_integer()) {
                k = body["knobIndex"].get<int>();
            } else {
                sendError(res, 400, "knobIndex must be an integer or null");
                return;
            }
            if (matrix.setGroupKnobIndex(id, k)) changed = true;
        }

        if (!changed) {
            sendError(res, 400, "no valid fields to update");
            return;
        }
        markDirty();

        auto snap = matrix.snapshot();
        for (const auto& g : snap.groups) {
            if (g.id == id) {
                logGroupChanges(*existing, g);
                sendJson(res, toJson(g));
                return;
            }
        }
        sendJson(res, toJson(*existing)); // fallback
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
