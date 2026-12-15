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

// Control API: /api/mic-path.

#include "LevelProbe.hpp"
#include "ServerImpl.hpp"

#include <algorithm>
#include <string>

namespace anniaudio::core {

using namespace anniaudio::core::api;

nlohmann::json MixerControlServer::Impl::micPathJson()
{
    const auto cfg = matrix.micPath();
    const auto snap = matrix.snapshot();
    nlohmann::json j;
    j["group"] = cfg.group;
    j["output"] = cfg.output;
    j["capture"] = cfg.capture;
    j["restoreDefault"] = cfg.restoreDefault;
    j["enabled"] = cfg.enabled();
    j["signal"] = ""; // "", unknown, quiet, ok or missing
    j["sentPeak"] = 0.0;
    j["receivedPeak"] = 0.0;

    std::string currentDefault;
    bool capturePresent = false, isDefault = false;
    for (const auto& e : matrix.listEndpoints()) {
        if (e.isRender) continue;
        if (e.isDefault) currentDefault = e.name;
        if (cfg.enabled() && sameName(e.name, cfg.capture)) {
            capturePresent = true;
            isDefault = e.isDefault;
        }
    }
    j["capturePresent"] = capturePresent;
    j["isDefault"] = isDefault;
    j["currentDefault"] = currentDefault;

    auto problems = nlohmann::json::array();
    auto inputs = nlohmann::json::array();
    auto alsoTo = nlohmann::json::array();
    std::string outputStatus;
    uint32_t latencyMs = 0;
    float bufferMs = 0.0f;
    if (cfg.enabled()) {
        const GroupSnapshot* group = nullptr;
        for (const auto& g : snap.groups)
            if (sameName(g.name, cfg.group)) group = &g;
        const OutputSnapshot* out = nullptr;
        for (const auto& o : snap.outputs)
            if (sameName(o.name, cfg.output)) out = &o;
        if (out) {
            outputStatus = out->status;
            latencyMs = out->latencyMs;
            bufferMs = out->bufferMs;
        }

        if (!group) {
            problems.push_back("the mic group '" + cfg.group + "' does not exist");
        } else {
            for (auto id : group->inputIds) {
                for (const auto& i : snap.inputs) {
                    if (i.id == id) inputs.push_back(i.name);
                }
            }
            if (inputs.empty()) problems.push_back("'" + cfg.group + "' has no microphone in it");
            if (group->muted) problems.push_back("'" + cfg.group + "' is muted");
            for (const auto& o : group->outputIds)
                if (!sameName(o, cfg.output)) alsoTo.push_back(o);
            if (out && std::find(group->outputIds.begin(), group->outputIds.end(), out->name) ==
                           group->outputIds.end())
                problems.push_back("'" + cfg.group + "' does not send to '" + cfg.output + "'");
        }
        if (!out)
            problems.push_back("'" + cfg.output + "' is not a mixer output");
        else if (out->status == "offline")
            problems.push_back("'" + cfg.output + "' is not connected");
        else if (out->status == "error")
            problems.push_back("'" + cfg.output + "' cannot be opened: " + out->error);
        else if (out->muted)
            problems.push_back("'" + cfg.output + "' is muted");
        if (!capturePresent)
            problems.push_back("the recording device '" + cfg.capture + "' is not connected");

        // End to end: what goes into the cable must come out of its recording
        // side. Levels are the peaks of about the last second.
        const auto sig = matrix.micPathSignal();
        j["sentPeak"] = sig.sent;
        j["receivedPeak"] = sig.received;
        const std::string verdict = classifyMicSignal(sig.probing, sig.sent, sig.received);
        j["signal"] = verdict;
        if (verdict == "missing") {
            problems.push_back("your mic reaches '" + cfg.output + "' but does not come out of '" +
                               cfg.capture + "'");
        }
    }
    j["inputs"] = inputs;
    j["alsoTo"] = alsoTo; // other outputs the mic group feeds (hearing yourself?)
    j["outputStatus"] = outputStatus;
    j["latencyMs"] = latencyMs;
    j["bufferMs"] = bufferMs;
    j["problems"] = problems;
    return j;
}

void MixerControlServer::Impl::registerMicPathRoutes()
{
    svr.Get("/api/mic-path", [this](const httplib::Request&, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        sendJson(res, micPathJson());
    });

    svr.Put("/api/mic-path", [this](const httplib::Request& req, httplib::Response& res) {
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
        for (const char* k : { "group", "output", "capture", "restoreDefault" })
            if (!checkString(body, k, res)) return;
        auto cfg = matrix.micPath();
        if (body.contains("group")) cfg.group = body["group"].get<std::string>();
        if (body.contains("output")) cfg.output = body["output"].get<std::string>();
        if (body.contains("capture")) cfg.capture = body["capture"].get<std::string>();
        if (body.contains("restoreDefault")) cfg.restoreDefault = body["restoreDefault"].get<std::string>();
        if (cfg.enabled() && (body.contains("output") || body.contains("capture"))) {
            bool render = false, capture = false;
            for (const auto& e : matrix.listEndpoints()) {
                render = render || (e.isRender && sameName(e.name, cfg.output));
                capture = capture || (!e.isRender && sameName(e.name, cfg.capture));
            }
            const auto names = matrix.outputNames();
            const bool isOutput = std::any_of(names.begin(), names.end(),
                                              [&](const std::string& n) { return sameName(n, cfg.output); });
            if (body.contains("output") && !render && !isOutput) {
                sendError(res, 400, "'" + cfg.output + "' is not a connected output device");
                return;
            }
            if (body.contains("capture") && !capture) {
                sendError(res, 400, "'" + cfg.capture + "' is not a connected recording device");
                return;
            }
        }
        std::string why;
        if (!matrix.setMicPath(cfg, &why)) {
            sendError(res, 400, why);
            return;
        }
        markDirty();
        sendJson(res, micPathJson());
    });
}

} // namespace anniaudio::core
