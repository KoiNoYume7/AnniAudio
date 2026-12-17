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

// Control API: /api/outputs.

#include "ServerImpl.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>
#include <vector>

namespace anniaudio::core {

using namespace anniaudio::core::api;

void MixerControlServer::Impl::registerOutputRoutes()
{
    svr.Post("/api/outputs", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }

        if (!body.contains("name") || !body["name"].is_string() || body["name"].get<std::string>().empty()) {
            sendError(res, 400, "missing required field 'name'");
            return;
        }

        std::string name = body["name"].get<std::string>();
        if (sameName(name, kAutoOutputName)) name = kAutoOutputName;
        for (const auto& existing : matrix.outputNames()) {
            if (existing == name) {
                sendError(res, 409, "output already exists");
                return;
            }
        }

        std::string why;
        bool exists = false;
        if (!matrix.addOutput(name, &why, &exists)) {
            sendError(res, exists ? 409 : 400, why.empty() ? "could not open output endpoint" : why);
            return;
        }

        markDirty();
        nlohmann::json j;
        j["name"] = name;
        j["master"] = matrix.outputMasterVolume(name);
        sendJson(res, j, 201);
    });

    svr.Delete("/api/outputs", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.contains("name") || !body["name"].is_string()) {
            sendError(res, 400, "missing required field 'name'");
            return;
        }
        if (!matrix.removeOutput(body["name"].get<std::string>())) {
            sendError(res, 404, "output not found");
            return;
        }
        markDirty();
        res.status = 204;
    });

    // Sound test: plays a short sweep on the output and listens with a mic
    // (blocks for about 4 s). A measurement that fails (not heard) is a 200
    // with ok = false and the reason; a bad request is an error status.
    svr.Post("/api/outputs/sound-test", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.is_object() || !body.contains("name")) {
            sendError(res, 400, "missing required field 'name'");
            return;
        }
        if (!checkString(body, "name", res) || !checkString(body, "input", res) ||
            !checkPercent(body, "level", 100.0f, res))
            return;
        const std::string name = body["name"].get<std::string>();
        const std::string input = body.value("input", std::string());
        const float level = body.contains("level") ? body["level"].get<float>() / 100.0f : 0.3f;
        if (level <= 0.0f) {
            sendError(res, 400, "'level' must be above 0");
            return;
        }
        const auto snap = matrix.snapshot();
        const auto it = std::find_if(snap.outputs.begin(), snap.outputs.end(),
                                     [&](const OutputSnapshot& o) { return o.name == name; });
        if (it == snap.outputs.end()) {
            sendError(res, 404, "output not found");
            return;
        }
        if (it->status == "offline" || it->status == "error") {
            sendError(res, 409, "the output is " + it->status);
            return;
        }
        if (it->muted) {
            sendError(res, 409, "the output is muted");
            return;
        }
        const SoundTestResult r = matrix.runSoundTest(name, input, level);
        if (r.ok) markDirty();
        sendJson(res, toJson(r));
    });

    // The automatic output: play on this connected device now (it moves to
    // the front of the order the output follows).
    svr.Post("/api/outputs/auto", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.is_object() || !body.contains("device") || !body["device"].is_string() ||
            body["device"].get<std::string>().empty()) {
            sendError(res, 400, "missing required field 'device'");
            return;
        }
        std::string why;
        if (!matrix.setAutoOutputDevice(body["device"].get<std::string>(), &why)) {
            sendError(res, 400, why);
            return;
        }
        markDirty();
        const auto s = matrix.snapshot();
        sendJson(res, nlohmann::json{ { "device", s.autoOutputDevice }, { "order", s.autoOutputOrder } });
    });

    // Tests only: 404 unless the mixer runs with --test-hooks.
    svr.Post("/api/test/device-lost", [this](const httplib::Request& req, httplib::Response& res) {
        if (!matrix.testHooksEnabled()) {
            sendError(res, 404, "test hooks are off (start the mixer with --test-hooks)");
            return;
        }
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.contains("output") || !body["output"].is_string()) {
            sendError(res, 400, "missing required field 'output'");
            return;
        }
        std::string why;
        if (!matrix.injectOutputLoss(body["output"].get<std::string>(), &why)) {
            sendError(res, 409, why);
            return;
        }
        sendJson(res, nlohmann::json{ { "ok", true } }, 200);
    });

    // Tests only: {"fail": n, "delayMs": ms}: the next n device opens of the
    // maintenance pass fail; each of its opens first waits ms.
    svr.Post("/api/test/device-open", [this](const httplib::Request& req, httplib::Response& res) {
        if (!matrix.testHooksEnabled()) {
            sendError(res, 404, "test hooks are off (start the mixer with --test-hooks)");
            return;
        }
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        const auto count = [&](const char* key) -> std::optional<int64_t> {
            if (!body.contains(key)) return int64_t{ 0 };
            const auto& v = body[key];
            if (!v.is_number_integer() || v.get<int64_t>() < 0 || v.get<int64_t>() > 60000)
                return std::nullopt;
            return v.get<int64_t>();
        };
        const auto fail = count("fail");
        const auto delay = count("delayMs");
        if (!body.is_object() || !fail || !delay) {
            sendError(res, 400, "'fail' and 'delayMs' must be whole numbers from 0 to 60000");
            return;
        }
        std::string why;
        if (!matrix.setOpenFault(static_cast<int>(*fail), static_cast<uint32_t>(*delay), &why)) {
            sendError(res, 409, why);
            return;
        }
        sendJson(res, nlohmann::json{ { "ok", true } }, 200);
    });

    // Tests only: the next save of the config ends the engine half-way.
    svr.Post("/api/test/crash-during-save", [this](const httplib::Request&, httplib::Response& res) {
        if (!matrix.testHooksEnabled()) {
            sendError(res, 404, "test hooks are off (start the mixer with --test-hooks)");
            return;
        }
        std::string why;
        if (!matrix.armCrashDuringSave(&why)) {
            sendError(res, 409, why);
            return;
        }
        sendJson(res, nlohmann::json{ { "ok", true } }, 200);
    });

    svr.Post("/api/outputs/master", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.is_object() || !body.contains("name") ||
            (!body.contains("volume") && !body.contains("muted") && !body.contains("windowsVolume") &&
             !body.contains("latencyMs"))) {
            sendError(
                res, 400,
                "missing required field 'name' plus 'volume', 'muted', 'windowsVolume' and/or 'latencyMs'");
            return;
        }
        if (body.contains("latencyMs")) {
            const auto& l = body["latencyMs"];
            const double v = l.is_number() ? l.get<double>() : -1.0;
            const bool ok = std::isfinite(v) && (v == 0 || (v >= kMinLatencyMs && v <= kMaxLatencyMs));
            if (!ok) {
                sendError(res, 400,
                          "'latencyMs' must be 0 (automatic) or " + std::to_string(kMinLatencyMs) + ".." +
                              std::to_string(kMaxLatencyMs));
                return;
            }
        }
        if (!checkString(body, "name", res) || !checkBool(body, "muted", res) ||
            !checkBool(body, "windowsVolume", res) || !checkPercent(body, "volume", kMaxMasterPct, res))
            return;
        std::string name = body["name"].get<std::string>();
        const auto names = matrix.outputNames(); // one copy: find() needs a single range
        if (std::find(names.begin(), names.end(), name) == names.end()) {
            sendError(res, 404, "output not found");
            return;
        }
        if (body.contains("latencyMs"))
            matrix.setOutputLatency(name, static_cast<uint32_t>(body["latencyMs"].get<double>()));
        // The link first: a volume in the same request then goes where it now points.
        if (body.contains("windowsVolume"))
            matrix.setOutputWindowsVolume(name, body["windowsVolume"].get<bool>());
        if (body.contains("volume")) matrix.setOutputMasterVolume(name, body["volume"].get<float>());
        if (body.contains("muted")) matrix.setOutputMuted(name, body["muted"].get<bool>());
        markDirty();
        nlohmann::json j;
        j["name"] = name;
        j["master"] = matrix.outputMasterVolume(name);
        j["muted"] = matrix.outputMuted(name);
        for (const auto& o : matrix.snapshot().outputs) {
            if (o.name != name) continue;
            j["windowsVolume"] = o.windowsVolume;
            j["windowsVolumeActive"] = o.windowsVolumeActive;
            j["latencyMs"] = o.latencyMs;
        }
        sendJson(res, j);
    });
}

} // namespace anniaudio::core
