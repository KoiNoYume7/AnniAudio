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

// Control API: /api/single-cable, and setting the Windows default output or
// recording device.

#include "ServerImpl.hpp"
#include "log.hpp"

#include <cctype>

#include <string>
#include <vector>

namespace anniaudio::core {

using namespace anniaudio::core::api;

nlohmann::json MixerControlServer::Impl::singleCableJson()
{
    const auto cfg = matrix.singleCable();
    const auto eps = matrix.listEndpoints();
    const auto snap = matrix.snapshot();
    nlohmann::json j;
    j["device"] = cfg.device;
    j["defaultGroup"] = cfg.defaultGroup;
    j["restoreDefault"] = cfg.restoreDefault;
    j["keepDefault"] = cfg.keepDefault;
    j["enabled"] = cfg.enabled();
    j["keeper"] = { { "state", keeperStateName(snap.keeper) },
                    { "tookBack", snap.keeperTookBack },
                    { "lastFrom", snap.keeperLastFrom },
                    { "error", snap.keeperError } };

    std::string currentDefault;
    bool present = false, isDefault = false;
    for (const auto& e : eps) {
        if (!e.isRender) continue;
        if (e.isDefault) currentDefault = e.name;
        if (cfg.enabled() && sameName(e.name, cfg.device)) {
            present = true;
            isDefault = e.isDefault;
        }
    }
    j["present"] = present;
    j["isDefault"] = isDefault;
    j["currentDefault"] = currentDefault;

    auto problems = nlohmann::json::array();
    auto unassigned = nlohmann::json::array();
    if (cfg.enabled()) {
        if (!present)
            problems.push_back("'" + cfg.device + "' is not connected");
        else if (!isDefault)
            problems.push_back("'" + cfg.device +
                               "' is not the Windows default output, so apps do not play into it");
        bool groupFound = false;
        for (const auto& g : snap.groups) groupFound = groupFound || sameName(g.name, cfg.defaultGroup);
        if (!groupFound) problems.push_back("the default group '" + cfg.defaultGroup + "' does not exist");
        for (const auto& o : snap.outputs) {
            if (sameName(o.name, cfg.device))
                problems.push_back("'" + cfg.device + "' is also a mixer output");
        }
        for (const auto& a : matrix.unassignedCableApps())
            unassigned.push_back({ { "exe", a.exe }, { "group", a.group }, { "reason", a.reason } });
    }
    j["problems"] = problems;
    j["unassigned"] = unassigned;
    return j;
}

void MixerControlServer::Impl::registerSingleCableRoutes()
{
    svr.Get("/api/single-cable", [this](const httplib::Request&, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        sendJson(res, singleCableJson());
    });

    svr.Put("/api/single-cable", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.is_object()) {
            sendError(res, 400, "expected a JSON object");
            return;
        }
        if (!checkString(body, "device", res) || !checkString(body, "defaultGroup", res) ||
            !checkString(body, "restoreDefault", res) || !checkBool(body, "keepDefault", res))
            return;
        auto cfg = matrix.singleCable();
        if (body.contains("device")) cfg.device = body["device"].get<std::string>();
        if (body.contains("defaultGroup")) cfg.defaultGroup = body["defaultGroup"].get<std::string>();
        if (body.contains("restoreDefault")) cfg.restoreDefault = body["restoreDefault"].get<std::string>();
        if (body.contains("keepDefault")) cfg.keepDefault = body["keepDefault"].get<bool>();
        if (cfg.enabled() && body.contains("device")) {
            bool isRender = false;
            for (const auto& e : matrix.listEndpoints())
                isRender = isRender || (e.isRender && sameName(e.name, cfg.device));
            if (!isRender) {
                sendError(res, 400, "'" + cfg.device + "' is not a connected output device");
                return;
            }
        }
        std::string why;
        if (!matrix.setSingleCable(cfg, &why)) {
            sendError(res, 400, why);
            return;
        }
        markDirty();
        sendJson(res, singleCableJson());
    });

    // Switches the Windows default output, or with capture: true the default
    // recording device (every role). A system-wide change:
    // clients must only call it on the user's explicit request.
    svr.Post("/api/endpoints/default", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.is_object() || !body.contains("name") || !body["name"].is_string()) {
            sendError(res, 400, "missing required field 'name'");
            return;
        }
        if (!checkBool(body, "capture", res)) return;
        // Before looking the device up: a test or sandbox mixer refuses any name.
        if (!matrix.defaultChangesAllowed()) {
            sendError(res, 403, "this mixer does not change Windows default devices (--no-default-changes)");
            return;
        }
        const std::string name = body["name"].get<std::string>();
        const bool capture = body.value("capture", false); // a recording device
        std::string id, previous;
        for (const auto& e : matrix.listEndpoints()) {
            if (e.isRender == capture) continue;
            if (e.isDefault) previous = e.name;
            if (sameName(e.name, name)) id = e.id;
        }
        if (id.empty()) {
            sendError(res, 404,
                      std::string("no ") + (capture ? "recording" : "output") + " device named '" + name +
                          "'");
            return;
        }
        std::string why;
        if (!setDefaultEndpoint(id, &why)) {
            sendError(res, 500, why);
            return;
        }
        ANNI_LOGI("http", "Windows default %s set to '%s' (was '%s')",
                  capture ? "recording device" : "output", name.c_str(), previous.c_str());
        markDirty();
        sendJson(res, nlohmann::json{ { "name", name }, { "previous", previous } });
    });
}

} // namespace anniaudio::core
