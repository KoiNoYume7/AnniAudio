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

// Control API: /api/scenes and /api/presets.

#include "ServerImpl.hpp"
#include "log.hpp"
#include "safe_file.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace anniaudio::core {

using namespace anniaudio::core::api;

namespace {
constexpr const char* kPresetPathRule =
    "path must be a relative path: no '..', no characters Windows does not allow in file names, at most "
    "200 bytes";
}

void MixerControlServer::Impl::registerSceneAndPresetRoutes()
{
    svr.Get("/api/scenes", [this](const httplib::Request&, httplib::Response& res) {
        namespace fs = std::filesystem;
        auto arr = nlohmann::json::array();
        std::error_code ec;
        for (const auto& e : fs::directory_iterator(this->sceneDir(), ec)) {
            if (e.path().extension() == ".json") {
                arr.push_back(nlohmann::json{ { "name", e.path().stem().string() } });
            }
        }
        sendJson(res, nlohmann::json{ { "scenes", arr } });
    });

    svr.Post("/api/scenes/save", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try {
            body = parseBody(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        std::string name = body.value("name", std::string{});
        if (!isSafeSceneName(name)) {
            sendError(res, 400, "scene name must be 1-64 chars of letters, digits, space, - or _");
            return;
        }

        auto snap = matrix.snapshot();
        nlohmann::json scene;
        scene["name"] = name;
        scene["groups"] = nlohmann::json::array();
        for (const auto& g : snap.groups) {
            scene["groups"].push_back(nlohmann::json{ { "name", g.name },
                                                      { "volume", g.volume },
                                                      { "muted", g.muted },
                                                      { "outputGains", g.outputGains } });
        }
        scene["outputs"] = nlohmann::json::array();
        for (const auto& o : snap.outputs) {
            scene["outputs"].push_back(
                nlohmann::json{ { "name", o.name }, { "master", o.master }, { "muted", o.muted } });
        }

        std::error_code ec;
        std::filesystem::create_directories(this->sceneDir(), ec);
        std::string why;
        if (!writeFileSafely(this->scenePath(name), scene.dump(2), &why)) {
            ANNI_LOGE("mixer-api", "scene '%s' could not be saved: %s", name.c_str(), why.c_str());
            sendError(res, 500, "could not write scene file");
            return;
        }
        sendJson(res, nlohmann::json{ { "name", name } }, 201);
    });

    svr.Post("/api/scenes/apply", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try {
            body = parseBody(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        std::string name = body.value("name", std::string{});
        if (!isSafeSceneName(name)) {
            sendError(res, 400, "invalid scene name");
            return;
        }

        std::ifstream f(this->scenePath(name));
        if (!f) {
            sendError(res, 404, "scene not found");
            return;
        }
        nlohmann::json scene;
        try {
            f >> scene;
        } catch (const std::exception&) {
            sendError(res, 500, "scene file is not valid JSON");
            return;
        }

        // Apply by name so scenes survive group ids changing between sessions.
        auto snap = matrix.snapshot();
        std::unordered_map<std::string, GroupId> groupIds;
        for (const auto& g : snap.groups) groupIds[g.name] = g.id;

        int applied = 0;
        auto missing = nlohmann::json::array();
        if (scene.contains("groups") && scene["groups"].is_array()) {
            for (const auto& g : scene["groups"]) {
                std::string gname = g.value("name", std::string{});
                auto it = groupIds.find(gname);
                if (it == groupIds.end()) {
                    missing.push_back(gname);
                    continue;
                }
                if (g.contains("volume")) matrix.setGroupVolume(it->second, g["volume"].get<float>());
                if (g.contains("muted")) matrix.setGroupMuted(it->second, g["muted"].get<bool>());
                if (g.contains("outputGains") && g["outputGains"].is_object()) {
                    for (const auto& kv : g["outputGains"].items()) {
                        matrix.setGroupOutputGain(it->second, kv.key(), kv.value().get<float>());
                    }
                }
                ++applied;
            }
        }
        if (scene.contains("outputs") && scene["outputs"].is_array()) {
            for (const auto& o : scene["outputs"]) {
                std::string oname = o.value("name", std::string{});
                if (oname.empty()) continue;
                const auto names = matrix.outputNames();
                if (std::find(names.begin(), names.end(), oname) == names.end()) {
                    missing.push_back(oname);
                    continue;
                }
                if (o.contains("master")) matrix.setOutputMasterVolume(oname, o["master"].get<float>());
                if (o.contains("muted")) matrix.setOutputMuted(oname, o["muted"].get<bool>());
                ++applied;
            }
        }

        markDirty();
        sendJson(res, nlohmann::json{ { "name", name }, { "applied", applied }, { "missing", missing } });
    });

    svr.Post("/api/presets/save", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try {
            body = parseBody(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }

        std::string path = body.value("path", std::string{});
        if (path.empty()) {
            // The autosave file itself (until 0.13.9 its absolute path failed
            // the relative-path check below).
            if (autosavePath.empty()) {
                sendError(res, 400, "missing 'path' and no autosave path configured");
                return;
            }
            path = autosavePath;
        } else if (!isSafePresetPath(path)) {
            sendError(res, 400, kPresetPathRule);
            return;
        } else {
            path = presetPath(path);
        }

        std::error_code ec;
        std::filesystem::create_directories(utf8Path(path).parent_path(), ec); // "tour/friday"
        if (!matrix.save(path)) {
            sendError(res, 500, "failed to save preset");
            return;
        }
        // Saving a copy never changes where autosave writes: the live config
        // stays the file the mixer was started with.
        ANNI_LOGI("mixer-api", "preset saved to '%s'", path.c_str());
        sendJson(res, nlohmann::json{ { "saved", path }, { "path", path } });
    });

    svr.Post("/api/presets/load", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try {
            body = parseBody(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }

        std::string path = body.value("path", std::string{});
        if (path.empty()) {
            sendError(res, 400, "missing 'path'");
            return;
        }
        if (!isSafePresetPath(path)) {
            sendError(res, 400, kPresetPathRule);
            return;
        }
        path = presetPath(path);

        if (!std::filesystem::exists(utf8Path(path))) {
            sendError(res, 404, "preset not found");
            return;
        }
        if (!matrix.loadPreset(path)) {
            sendError(res, 500, "failed to load preset");
            return;
        }
        // Loading applies the preset to the live mixer; the autosave target is
        // unchanged, so the preset file itself is never overwritten by later
        // edits. Persist the new live state right away.
        if (!autosavePath.empty()) matrix.save(autosavePath);
        ANNI_LOGI("mixer-api", "preset '%s' loaded", path.c_str());
        markDirty();
        sendJson(res, nlohmann::json{ { "loaded", path }, { "path", path } });
    });
}

} // namespace anniaudio::core
