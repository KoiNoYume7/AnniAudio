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

// Control API: /api/inputs.

#include "ServerImpl.hpp"

#include <string>

namespace anniaudio::core {

using namespace anniaudio::core::api;

namespace {
constexpr const char* kApplicationSourceRule =
    "an application's 'source' must be an executable name (e.g. \"spotify.exe\") or a process id";
}

void MixerControlServer::Impl::registerInputRoutes()
{
    svr.Post("/api/inputs", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        if (!readBody(req, body, res) || !checkObject(body, res)) return;
        if (!checkInputFields(body, res)) return;

        InputConfig cfg;
        cfg.name = body.value("name", std::string{});
        cfg.type = body.value("type", std::string{ "device" });
        cfg.source = body.value("source", std::string{});
        cfg.denoise = body.value("denoise", false);
        cfg.eqPreset = body.value("eqPreset", std::string{});
        cfg.spatial = body.value("spatial", false);
        cfg.azimuth = body.value("azimuth", 0.0f);
        cfg.elevation = body.value("elevation", 0.0f);
        cfg.hrtfPath = body.value("hrtfPath", std::string{});
        cfg.volume = body.value("volume", 100.0f) / 100.0f;
        cfg.muted = body.value("muted", false);
        if (cfg.name.empty() || cfg.source.empty()) {
            sendError(res, 400, "missing required fields 'name' and 'source'");
            return;
        }
        if (cfg.type == "application" && !isValidApplicationSource(cfg.source)) {
            sendError(res, 400, kApplicationSourceRule);
            return;
        }

        auto id = matrix.addInput(cfg);
        if (!id) {
            sendError(res, 400, "could not add input");
            return;
        }

        markDirty();
        const auto snap = matrix.snapshot();
        const auto* in = byId(snap.inputs, *id);
        sendJson(res, in ? toJson(*in) : nlohmann::json{ { "id", *id } }, 201);
    });

    svr.Patch(R"(/api/inputs/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        InputId id = 0;
        if (!parseRouteId(req.matches[1], id, "input id", res)) return;

        nlohmann::json body;
        if (!readBody(req, body, res)) return;

        // Merge with the current input so a partial PATCH (e.g. only
        // {"denoise": true}) leaves every other field untouched.
        const auto preSnap = matrix.snapshot();
        const auto* cur = byId(preSnap.inputs, id);
        if (cur == nullptr) {
            sendError(res, 404, "input not found");
            return;
        }
        if (!checkObject(body, res)) return;
        if (!checkInputFields(body, res)) return;

        InputConfig cfg;
        cfg.name = body.value("name", cur->name);
        cfg.type = body.value("type", cur->type);
        cfg.source = body.value("source", cur->source);
        cfg.denoise = body.value("denoise", cur->denoise);
        cfg.eqPreset = body.value("eqPreset", cur->eqPreset);
        cfg.spatial = body.value("spatial", cur->spatial);
        cfg.azimuth = body.value("azimuth", cur->azimuth);
        cfg.elevation = body.value("elevation", cur->elevation);
        cfg.hrtfPath = body.value("hrtfPath", cur->hrtfPath);
        cfg.volume = body.value("volume", cur->volume) / 100.0f;
        cfg.muted = body.value("muted", cur->muted);
        if (cfg.type == "application" && !isValidApplicationSource(cfg.source)) {
            sendError(res, 400, kApplicationSourceRule);
            return;
        }
        if (cfg.name.empty() || cfg.source.empty()) {
            sendError(res, 400, "'name' and 'source' cannot be empty");
            return;
        }

        if (!matrix.updateInput(id, cfg)) {
            sendError(res, 404, "input not found");
            return;
        }
        markDirty();

        const auto snap = matrix.snapshot();
        const auto* in = byId(snap.inputs, id);
        sendJson(res, in ? toJson(*in) : nlohmann::json{ { "id", id } }, in ? 200 : 202);
    });

    // Live volume and mute of one input (in place, safe at fader rates).
    // Body: {"volume": 0-200 %, "muted": bool}, at least one.
    svr.Post(R"(/api/inputs/(\d+)/level)", [this](const httplib::Request& req, httplib::Response& res) {
        InputId id = 0;
        if (!parseRouteId(req.matches[1], id, "input id", res)) return;
        nlohmann::json body;
        if (!readBody(req, body, res)) return;
        if (!body.is_object() || (!body.contains("volume") && !body.contains("muted"))) {
            sendError(res, 400, "body needs 'volume' and/or 'muted'");
            return;
        }
        if (!checkPercent(body, "volume", kMaxInputPct, res) || !checkBool(body, "muted", res)) return;
        std::optional<float> vol;
        std::optional<bool> muted;
        if (body.contains("volume")) vol = body["volume"].get<float>();
        if (body.contains("muted")) muted = body["muted"].get<bool>();
        if (!matrix.setInputLevel(id, vol, muted)) {
            sendError(res, 404, "input not found");
            return;
        }
        markDirty();
        const auto snap = matrix.snapshot();
        const auto* in = byId(snap.inputs, id);
        sendJson(res, in ? toJson(*in) : nlohmann::json{ { "id", id } });
    });

    // Live HRTF direction change. Unlike PATCH (which rebuilds the input's
    // routes), this updates the running spatializer in place: glitch-free and
    // safe to call at knob-turn rates. Body: {"azimuth": deg, "elevation": deg}.
    svr.Post(R"(/api/inputs/(\d+)/direction)", [this](const httplib::Request& req, httplib::Response& res) {
        InputId id = 0;
        if (!parseRouteId(req.matches[1], id, "input id", res)) return;
        nlohmann::json body;
        if (!readBody(req, body, res)) return;

        const auto snap = matrix.snapshot();
        const auto* cur = byId(snap.inputs, id);
        if (cur == nullptr) {
            sendError(res, 404, "input not found");
            return;
        }
        if (!body.is_object() || (!body.contains("azimuth") && !body.contains("elevation"))) {
            sendError(res, 400, "body needs 'azimuth' and/or 'elevation'");
            return;
        }
        if (!checkAngle(body, "azimuth", res) || !checkAngle(body, "elevation", res)) return;

        float az = body.value("azimuth", cur->azimuth);
        float el = body.value("elevation", cur->elevation);
        if (!matrix.setInputDirection(id, az, el)) {
            sendError(res, 404, "input not found");
            return;
        }
        markDirty();

        const auto after = matrix.snapshot();
        const auto* in = byId(after.inputs, id);
        sendJson(res,
                 in ? toJson(*in) : nlohmann::json{ { "id", id }, { "azimuth", az }, { "elevation", el } });
    });

    svr.Delete(R"(/api/inputs/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        InputId id = 0;
        if (!parseRouteId(req.matches[1], id, "input id", res)) return;
        if (!matrix.removeInput(id)) {
            sendError(res, 404, "input not found");
            return;
        }
        markDirty();
        res.status = 204;
    });
}

} // namespace anniaudio::core
