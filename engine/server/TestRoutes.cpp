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

// Routes for the tests only: 404 unless the mixer runs with --test-hooks.
// They make things go wrong on purpose and work the test devices.

#include "ServerImpl.hpp"

#include "crash_report.hpp"
#include "log.hpp"
#include "test_devices.hpp"

namespace anniaudio::core {

using namespace api;

namespace {

// A JSON object body, or a 400.
std::optional<nlohmann::json> objectBody(const httplib::Request& req, httplib::Response& res)
{
    try {
        auto body = parseBody(req.body);
        if (body.is_object()) return body;
    } catch (const std::exception&) {
    }
    sendError(res, 400, "the body must be a JSON object");
    return std::nullopt;
}

} // namespace

void MixerControlServer::Impl::registerTestRoutes()
{
    if (!matrix.testHooksEnabled()) {
        const auto off = [](const httplib::Request&, httplib::Response& res) {
            sendError(res, 404, "test hooks are off (start the mixer with --test-hooks)");
        };
        svr.Get(R"(/api/test/.*)", off);
        svr.Post(R"(/api/test/.*)", off);
        return;
    }

    svr.Post("/api/test/device-lost", [this](const httplib::Request& req, httplib::Response& res) {
        const auto body = objectBody(req, res);
        if (!body) return;
        if (!body->contains("output") || !(*body)["output"].is_string()) {
            sendError(res, 400, "missing required field 'output'");
            return;
        }
        std::string why;
        if (!matrix.injectOutputLoss((*body)["output"].get<std::string>(), &why)) {
            sendError(res, 409, why);
            return;
        }
        sendJson(res, nlohmann::json{ { "ok", true } }, 200);
    });

    // {"fail": n, "delayMs": ms}: the next n device opens fail; each open first
    // waits ms.
    svr.Post("/api/test/device-open", [this](const httplib::Request& req, httplib::Response& res) {
        const auto body = objectBody(req, res);
        if (!body) return;
        const auto count = [&](const char* key) -> std::optional<int64_t> {
            if (!body->contains(key)) return int64_t{ 0 };
            const auto& v = (*body)[key];
            if (!v.is_number_integer() || v.get<int64_t>() < 0 || v.get<int64_t>() > 60000)
                return std::nullopt;
            return v.get<int64_t>();
        };
        const auto fail = count("fail");
        const auto delay = count("delayMs");
        if (!fail || !delay) {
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

    // {"ms": n}: every output waits n ms before each mix (OutputMixer::slowMixForTests).
    svr.Post("/api/test/slow-mix", [this](const httplib::Request& req, httplib::Response& res) {
        const auto body = objectBody(req, res);
        if (!body) return;
        const auto it = body->find("ms");
        if (it == body->end() || !it->is_number_unsigned() || it->get<uint64_t>() > 1000) {
            sendError(res, 400, "'ms' must be a whole number from 0 to 1000");
            return;
        }
        std::string why;
        if (!matrix.setSlowMix(it->get<uint32_t>(), &why)) {
            sendError(res, 409, why);
            return;
        }
        sendJson(res, nlohmann::json{ { "ok", true } }, 200);
    });

    // The next save of the config ends the engine half-way.
    svr.Post("/api/test/crash-during-save", [this](const httplib::Request&, httplib::Response& res) {
        std::string why;
        if (!matrix.armCrashDuringSave(&why)) {
            sendError(res, 409, why);
            return;
        }
        sendJson(res, nlohmann::json{ { "ok", true } }, 200);
    });

    // {"how": "access" | "throw" | "abort" | "abort-twice" | "overflow"}: the engine crashes,
    // on a thread of its own just after the answer.
    svr.Post("/api/test/crash", [](const httplib::Request& req, httplib::Response& res) {
        const auto body = objectBody(req, res);
        if (!body) return;
        const auto how = body->contains("how") && (*body)["how"].is_string()
                             ? (*body)["how"].get<std::string>()
                             : std::string{};
        if (how != "access" && how != "throw" && how != "abort" && how != "abort-twice" &&
            how != "overflow") {
            sendError(res, 400, "'how' must be access, throw, abort, abort-twice or overflow");
            return;
        }
        sendJson(res, nlohmann::json{ { "ok", true } }, 200);
        std::thread([how] {
            anniaudio::log::nameThisThread(L"test crash");
            std::this_thread::sleep_for(std::chrono::milliseconds(200));
            crash::crashNow(how);
        }).detach();
    });

    if (!testdevices::enabled()) return;

    // {"name", "connected"?, "ppm"?, "level"?}: unplug a test device, change how
    // fast its clock runs or how loud a microphone's tone is.
    svr.Post("/api/test/device", [](const httplib::Request& req, httplib::Response& res) {
        const auto body = objectBody(req, res);
        if (!body) return;
        testdevices::Change c;
        try {
            if (body->contains("connected")) c.connected = (*body)["connected"].get<bool>();
            if (body->contains("ppm")) c.ppm = std::clamp((*body)["ppm"].get<double>(), -5000.0, 5000.0);
            if (body->contains("level")) c.level = std::clamp((*body)["level"].get<float>(), 0.0f, 1.0f);
            if (!testdevices::change(body->value("name", std::string{}), c)) {
                sendError(res, 404, "no such test device");
                return;
            }
        } catch (const nlohmann::json::exception&) {
            sendError(res, 400, "wrong type of a field");
            return;
        }
        sendJson(res, nlohmann::json{ { "ok", true } }, 200);
    });

    // ?name=Test Speakers&frames=48000: what an output played last, as 32-bit
    // floats, left and right in turn. X-Frames-Played: how many since the start.
    svr.Get("/api/test/recording", [](const httplib::Request& req, httplib::Response& res) {
        const size_t frames =
            static_cast<size_t>(std::strtoul(req.get_param_value("frames").c_str(), nullptr, 10));
        std::vector<float> samples;
        uint64_t total = 0;
        if (!testdevices::recording(req.get_param_value("name"), frames, samples, total)) {
            sendError(res, 404, "no such test output");
            return;
        }
        res.set_header("X-Frames-Played", std::to_string(total));
        res.set_content(reinterpret_cast<const char*>(samples.data()), samples.size() * sizeof(float),
                        "application/octet-stream");
    });
}

} // namespace anniaudio::core
