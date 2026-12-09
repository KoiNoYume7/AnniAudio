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

#include "MixerControlServer.hpp"
#include "AudioMixerMatrix.hpp"
#include "log.hpp"

#include <chrono>
#include <cstdio>
#include <condition_variable>
#include <deque>
#include <filesystem>
#include <fstream>
#include <limits>
#include <algorithm>
#include <cmath>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include <windows.h>

#include <httplib/httplib.h>
#include <nlohmann/json.hpp>

namespace anniaudio::core {

namespace {

nlohmann::json toJson(const InputSnapshot& in)
{
    nlohmann::json j;
    j["id"]       = in.id;
    j["name"]     = in.name;
    j["type"]     = in.type;
    j["source"]   = in.source;
    j["denoise"]  = in.denoise;
    j["eqPreset"] = in.eqPreset;
    j["spatial"]  = in.spatial;
    j["azimuth"]  = in.azimuth;
    j["elevation"]= in.elevation;
    j["hrtfPath"] = in.hrtfPath;
    j["peak"]     = in.peak;
    j["rms"]      = in.rms;
    j["status"]   = in.status;
    j["error"]    = in.error;
    return j;
}

nlohmann::json toJson(const GroupSnapshot& g)
{
    nlohmann::json j;
    j["id"]        = g.id;
    j["name"]      = g.name;
    j["color"]     = g.color;
    j["cable"]     = g.cable;
    j["inputIds"]  = g.inputIds;
    j["outputIds"] = g.outputIds;
    j["outputGains"] = g.outputGains;
    j["volume"]    = g.volume;
    j["muted"]     = g.muted;
    j["peak"]      = g.peak;
    j["rms"]       = g.rms;
    j["knobIndex"] = g.knobIndex.has_value() ? nlohmann::json(*g.knobIndex) : nlohmann::json(nullptr);
    return j;
}

nlohmann::json toJson(const OutputSnapshot& o)
{
    nlohmann::json j;
    j["name"]        = o.name;
    j["master"]      = o.master;
    j["muted"]       = o.muted;
    j["groupIds"]    = o.groupIds;
    j["masterPeak"]  = o.masterPeak;
    j["masterRms"]   = o.masterRms;
    j["status"]      = o.status;
    j["error"]       = o.error;
    return j;
}

nlohmann::json toJson(const EndpointInfo& e)
{
    nlohmann::json j;
    j["id"]          = e.id;
    j["name"]        = e.name;
    j["isRender"]    = e.isRender;
    j["isDefault"]   = e.isDefault;
    j["isAnniAudio"] = e.isAnniAudio;
    return j;
}

nlohmann::json toJson(const ApplicationInfo& a)
{
    nlohmann::json j;
    j["processId"]   = a.processId;
    j["name"]        = a.name;
    j["displayName"] = a.displayName;
    j["windowTitle"] = a.windowTitle;
    j["endpoint"]    = a.endpoint;
    j["isInput"]     = a.isInput;
    j["isActive"]    = a.isActive;
    j["isMuted"]     = a.isMuted;
    j["volume"]      = a.volume;
    j["isSystem"]    = a.isSystem;
    return j;
}

nlohmann::json stateJson(AudioMixerMatrix& matrix)
{
    auto snap = matrix.snapshot();
    nlohmann::json j;
    j["running"]    = snap.running;
    j["controlPort"]= snap.controlPort;
    j["inputs"]     = nlohmann::json::array();
    j["groups"]     = nlohmann::json::array();
    j["outputs"]    = nlohmann::json::array();
    for (const auto& in : snap.inputs) j["inputs"].push_back(toJson(in));
    for (const auto& g  : snap.groups) j["groups"].push_back(toJson(g));
    for (const auto& o  : snap.outputs) j["outputs"].push_back(toJson(o));
    return j;
}

void sendJson(httplib::Response& res, const nlohmann::json& j, int status = 200)
{
    res.status = status;
    res.set_content(j.dump(), "application/json");
}

void sendError(httplib::Response& res, int status, const std::string& message)
{
    sendJson(res, nlohmann::json{ { "error", message } }, status);
}

bool isSafePresetPath(const std::string& path)
{
    if (path.empty()) return false;

    namespace fs = std::filesystem;
    fs::path p(path);

    // Reject absolute paths, Windows drive-relative paths (e.g. C:foo), and any
    // path whose normalized form still contains a parent-directory component.
    if (p.is_absolute()) return false;
    if (path.size() > 2 && path[1] == ':') return false;

    std::string norm = p.lexically_normal().string();
    if (norm.empty()) return false;
    if (norm.find("..") != std::string::npos) return false;
    if (norm[0] == '/' || norm[0] == '\\') return false;

    return true;
}

// Scene names become file names; keep them to a boring safe alphabet.
bool isSafeSceneName(const std::string& name)
{
    if (name.empty() || name.size() > 64) return false;
    for (char c : name) {
        bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                  (c >= '0' && c <= '9') || c == ' ' || c == '-' || c == '_';
        if (!ok) return false;
    }
    return true;
}

std::optional<int> parseOptionalInt(const nlohmann::json& j, const std::string& key)
{
    if (!j.contains(key)) return std::nullopt;
    if (j[key].is_null()) return std::nullopt;
    if (!j[key].is_number_integer()) return std::nullopt;
    return j[key].get<int>();
}

nlohmann::json toJson(const anniaudio::log::Entry& e)
{
    return nlohmann::json{
        { "seq", e.seq }, { "time", e.timeMs },
        { "level", anniaudio::log::levelName(e.level) },
        { "component", e.component }, { "message", e.message } };
}

// Request-body validation. Each helper returns false after sending a 400 that
// names the offending field, so handlers can simply `return` on failure.

bool checkType(const nlohmann::json& body, const char* key, nlohmann::json::value_t want,
               const char* wantName, httplib::Response& res)
{
    if (!body.contains(key)) return true;
    const auto& v = body[key];
    bool ok = (want == nlohmann::json::value_t::number_float) ? v.is_number() : v.type() == want;
    if (!ok) {
        sendError(res, 400, std::string("'") + key + "' must be " + wantName);
        return false;
    }
    return true;
}

bool checkString(const nlohmann::json& b, const char* k, httplib::Response& r)
{ return checkType(b, k, nlohmann::json::value_t::string, "a string", r); }
bool checkBool(const nlohmann::json& b, const char* k, httplib::Response& r)
{ return checkType(b, k, nlohmann::json::value_t::boolean, "true or false", r); }
bool checkNumber(const nlohmann::json& b, const char* k, httplib::Response& r)
{ return checkType(b, k, nlohmann::json::value_t::number_float, "a number", r); }

// Percent value in [0, maxPct].
bool checkPercent(const nlohmann::json& body, const char* key, float maxPct, httplib::Response& res)
{
    if (!body.contains(key)) return true;
    const auto& v = body[key];
    if (!v.is_number() || !std::isfinite(v.get<double>()) ||
        v.get<double>() < 0.0 || v.get<double>() > maxPct) {
        char msg[96];
        std::snprintf(msg, sizeof(msg), "'%s' must be a number from 0 to %.0f", key, maxPct);
        sendError(res, 400, msg);
        return false;
    }
    return true;
}

bool checkInputFields(const nlohmann::json& body, httplib::Response& res)
{
    if (!checkString(body, "name", res) || !checkString(body, "type", res) ||
        !checkString(body, "source", res) || !checkBool(body, "denoise", res) ||
        !checkString(body, "eqPreset", res) || !checkBool(body, "spatial", res) ||
        !checkNumber(body, "azimuth", res) || !checkNumber(body, "elevation", res) ||
        !checkString(body, "hrtfPath", res)) return false;
    if (body.contains("type")) {
        const auto t = body["type"].get<std::string>();
        if (t != "device" && t != "application") {
            sendError(res, 400, "'type' must be \"device\" or \"application\""); return false;
        }
    }
    if (body.contains("eqPreset")) {
        const auto e = body["eqPreset"].get<std::string>();
        if (!e.empty() && e != "voice") {
            sendError(res, 400, "'eqPreset' must be \"\" or \"voice\""); return false;
        }
    }
    return true;
}

// All ids in body[key] must be existing inputs.
bool checkInputIds(const nlohmann::json& body, const char* key, const MixerStateSnapshot& snap,
                   httplib::Response& res)
{
    if (!body.contains(key)) return true;
    const auto& arr = body[key];
    if (!arr.is_array()) { sendError(res, 400, std::string("'") + key + "' must be an array"); return false; }
    for (const auto& v : arr) {
        if (!v.is_number_unsigned()) {
            sendError(res, 400, std::string("'") + key + "' must contain input ids"); return false;
        }
        auto id = v.get<uint64_t>();
        bool found = std::any_of(snap.inputs.begin(), snap.inputs.end(),
                                 [&](const InputSnapshot& in) { return in.id == id; });
        if (!found) {
            sendError(res, 404, "input " + std::to_string(id) + " not found"); return false;
        }
    }
    return true;
}

bool checkStringArray(const nlohmann::json& body, const char* key, httplib::Response& res)
{
    if (!body.contains(key)) return true;
    const auto& arr = body[key];
    bool ok = arr.is_array() && std::all_of(arr.begin(), arr.end(),
                                            [](const nlohmann::json& v) { return v.is_string(); });
    if (!ok) sendError(res, 400, std::string("'") + key + "' must be an array of strings");
    return ok;
}

bool checkGroupFields(const nlohmann::json& body, const MixerStateSnapshot& snap, httplib::Response& res)
{
    if (!checkString(body, "name", res) || !checkString(body, "color", res) ||
        !checkString(body, "cable", res) || !checkBool(body, "muted", res) ||
        !checkPercent(body, "volume", kMaxGroupVolumePct, res) ||
        !checkInputIds(body, "inputIds", snap, res) ||
        !checkStringArray(body, "outputIds", res)) return false;
    if (body.contains("outputGains")) {
        const auto& g = body["outputGains"];
        if (!g.is_object()) { sendError(res, 400, "'outputGains' must be an object"); return false; }
        for (const auto& kv : g.items()) {
            nlohmann::json one{ { kv.key(), kv.value() } };
            if (!checkPercent(one, kv.key().c_str(), kMaxSendGainPct, res)) return false;
        }
    }
    return true;
}

template <typename T>
bool parseRouteId(const std::string& s, T& out, const char* label, httplib::Response& res)
{
    try {
        size_t pos = 0;
        unsigned long long v = std::stoull(s, &pos);
        if (pos != s.size() || v > std::numeric_limits<T>::max()) {
            sendError(res, 400, std::string("invalid ") + label);
            return false;
        }
        out = static_cast<T>(v);
        return true;
    } catch (const std::exception&) {
        sendError(res, 400, std::string("invalid ") + label);
        return false;
    }
}

} // namespace

struct MixerControlServer::Impl {
    AudioMixerMatrix& matrix;
    std::string autosavePath;

    httplib::Server svr;
    std::thread listenThread;
    std::thread broadcastThread;

    struct SseClient {
        std::mutex mutex;
        std::condition_variable cv;
        std::deque<std::string> queue;
        bool closed = false;
    };
    std::mutex clientsMutex;
    std::unordered_map<uint64_t, std::shared_ptr<SseClient>> clients;
    std::atomic<uint64_t> nextClientId{1};

    std::mutex dirtyMutex;
    std::condition_variable dirtyCv;
    bool dirty = true;
    std::string lastBroadcastState;

    std::string apiKey;
    std::string version;
    std::string logFile;
    std::function<void()> onShutdown;
    std::chrono::steady_clock::time_point startedAt = std::chrono::steady_clock::now();

    // WebSocket clients; the ws::WebSocket handler threads add/remove themselves.
    std::mutex wsClientsMutex;
    std::set<httplib::ws::WebSocket*> wsClients;

    explicit Impl(AudioMixerMatrix& m) : matrix(m) {}

    void setAutosavePath(const std::string& path) {
        autosavePath = path;
        matrix.setAutosavePath(path);
    }

    // Scenes live in config/scenes/ next to config/mixers/<autosave>.json.
    // A scene is a lightweight level overlay (volumes, mutes, send gains,
    // output masters) applied by NAME, never a topology change, so applying
    // one is instant and glitch-free.
    std::string sceneDir() const
    {
        namespace fs = std::filesystem;
        if (autosavePath.empty()) return "config/scenes";
        fs::path parent = fs::path(autosavePath).parent_path().parent_path();
        if (parent.empty()) return "scenes";
        return (parent / "scenes").string();
    }

    std::string scenePath(const std::string& name) const
    {
        return (std::filesystem::path(this->sceneDir()) / (name + ".json")).string();
    }

    void markDirty()
    {
        std::lock_guard<std::mutex> lk(dirtyMutex);
        dirty = true;
        dirtyCv.notify_all();
    }

    void pushToAllClients(const std::string& chunk)
    {
        std::lock_guard<std::mutex> lk(clientsMutex);
        for (auto& [id, client] : clients) {
            std::lock_guard<std::mutex> clk(client->mutex);
            client->queue.push_back(chunk);
            client->cv.notify_all();
        }
    }

    void pushToAllWsClients(const std::string& text)
    {
        std::lock_guard<std::mutex> lk(wsClientsMutex);
        for (auto it = wsClients.begin(); it != wsClients.end();) {
            auto* ws = *it;
            if (!ws->is_open() || !ws->send(text)) {
                it = wsClients.erase(it);
                continue;
            }
            ++it;
        }
    }

    void broadcastLoop()
    {
        // Wait for the listen thread to actually start, otherwise we can exit
        // immediately because svr.is_running() is not yet true.
        for (int i = 0; i < 500 && !svr.is_running(); ++i) {
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }

        while (svr.is_running()) {
            // Wait for an explicit dirty notification or the periodic 200 ms
            // audio-level refresh window. Checking dirty *before* computing
            // state prevents a markDirty() that fires while we are broadcasting
            // from being lost.
            {
                std::unique_lock<std::mutex> lk(dirtyMutex);
                dirtyCv.wait_for(lk, std::chrono::milliseconds(200),
                                  [this] { return dirty || !svr.is_running(); });
                dirty = false;
            }

            std::string current = stateJson(matrix).dump();
            if (current != lastBroadcastState) {
                lastBroadcastState = current;
                pushToAllClients("data: " + current + "\n\n");
                pushToAllWsClients(current);
            }
        }
    }

    void registerRoutes();
    void registerStateRoutes();
    void registerInputRoutes();
    void registerGroupRoutes();
    void registerOutputRoutes();
    void registerSceneAndPresetRoutes();
};

MixerControlServer::MixerControlServer(AudioMixerMatrix& matrix)
    : m_impl(std::make_unique<Impl>(matrix)) {}

MixerControlServer::~MixerControlServer() { stop(); }

bool MixerControlServer::start(uint16_t port,
                               const std::string& bindAddress,
                               const std::string& apiKey)
{
    m_impl->registerRoutes();
    m_impl->apiKey = apiKey;

    m_impl->svr.new_task_queue = [] { return new httplib::ThreadPool(8); };

    if (!apiKey.empty()) {
        m_impl->svr.set_pre_routing_handler([this, apiKey](const httplib::Request& req,
                                                           httplib::Response& res) {
            // When an apiKey is set, every request must carry a matching
            // X-API-Key header (SSE and WebSocket upgrades included).
            if (req.get_header_value("X-API-Key") != apiKey) {
                res.status = 401;
                res.set_content(R"({"error":"unauthorized"})", "application/json");
                return httplib::Server::HandlerResponse::Handled;
            }
            return httplib::Server::HandlerResponse::Unhandled;
        });
    }

    if (!m_impl->svr.bind_to_port(bindAddress, port)) {
        ANNI_LOGE("mixer-api", "could not bind %s:%u (port in use?)", bindAddress.c_str(), port);
        return false;
    }

    m_port = port;
    m_running = true;
    m_impl->listenThread = std::thread([this] { m_impl->svr.listen_after_bind(); });
    m_impl->broadcastThread = std::thread([this] { m_impl->broadcastLoop(); });
    return true;
}

void MixerControlServer::stop()
{
    {
        std::lock_guard<std::mutex> lk(m_impl->wsClientsMutex);
        for (auto* ws : m_impl->wsClients) {
            if (ws && ws->is_open()) ws->close(httplib::ws::CloseStatus::Normal);
        }
        m_impl->wsClients.clear();
    }
    m_impl->svr.stop();
    m_impl->dirtyCv.notify_all();
    if (m_impl->listenThread.joinable()) m_impl->listenThread.join();
    if (m_impl->broadcastThread.joinable()) m_impl->broadcastThread.join();
    m_running = false;
}

void MixerControlServer::setAutosavePath(const std::string& path)
{
    m_impl->setAutosavePath(path);
}

void MixerControlServer::setShutdownHandler(std::function<void()> handler)
{
    m_impl->onShutdown = std::move(handler);
}

void MixerControlServer::setServerInfo(const std::string& version, const std::string& logFile)
{
    m_impl->version = version;
    m_impl->logFile = logFile;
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
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }
        std::string name = body.value("name", std::string{});
        if (!isSafeSceneName(name)) {
            sendError(res, 400, "scene name must be 1-64 chars of letters, digits, space, - or _"); return;
        }

        auto snap = matrix.snapshot();
        nlohmann::json scene;
        scene["name"] = name;
        scene["groups"] = nlohmann::json::array();
        for (const auto& g : snap.groups) {
            scene["groups"].push_back(nlohmann::json{
                { "name", g.name }, { "volume", g.volume }, { "muted", g.muted },
                { "outputGains", g.outputGains } });
        }
        scene["outputs"] = nlohmann::json::array();
        for (const auto& o : snap.outputs) {
            scene["outputs"].push_back(nlohmann::json{
                { "name", o.name }, { "master", o.master }, { "muted", o.muted } });
        }

        std::error_code ec;
        std::filesystem::create_directories(this->sceneDir(), ec);
        std::ofstream f(this->scenePath(name));
        if (!f) { sendError(res, 500, "could not write scene file"); return; }
        f << scene.dump(2);
        sendJson(res, nlohmann::json{ { "name", name } }, 201);
    });

    svr.Post("/api/scenes/apply", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }
        std::string name = body.value("name", std::string{});
        if (!isSafeSceneName(name)) { sendError(res, 400, "invalid scene name"); return; }

        std::ifstream f(this->scenePath(name));
        if (!f) { sendError(res, 404, "scene not found"); return; }
        nlohmann::json scene;
        try { f >> scene; }
        catch (const std::exception&) { sendError(res, 500, "scene file is not valid JSON"); return; }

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
                if (it == groupIds.end()) { missing.push_back(gname); continue; }
                if (g.contains("volume")) matrix.setGroupVolume(it->second, g["volume"].get<float>());
                if (g.contains("muted"))  matrix.setGroupMuted(it->second, g["muted"].get<bool>());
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
                    missing.push_back(oname); continue;
                }
                if (o.contains("master")) matrix.setOutputMasterVolume(oname, o["master"].get<float>());
                if (o.contains("muted"))  matrix.setOutputMuted(oname, o["muted"].get<bool>());
                ++applied;
            }
        }

        markDirty();
        sendJson(res, nlohmann::json{ { "name", name }, { "applied", applied }, { "missing", missing } });
    });

    svr.Post("/api/presets/save", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }

        std::string path = body.value("path", std::string{});
        if (path.empty()) path = autosavePath;
        if (path.empty()) { sendError(res, 400, "missing 'path' and no autosave path configured"); return; }

        if (!isSafePresetPath(path)) {
            sendError(res, 400, "path must be a relative path with no '..' segments"); return;
        }

        if (!matrix.save(path)) {
            sendError(res, 500, "failed to save preset"); return;
        }
        // Saving a copy never changes where autosave writes: the live config
        // stays the file the mixer was started with.
        ANNI_LOGI("mixer-api", "preset saved to '%s'", path.c_str());
        sendJson(res, nlohmann::json{ { "saved", path } });
    });

    svr.Post("/api/presets/load", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }

        std::string path = body.value("path", std::string{});
        if (path.empty()) { sendError(res, 400, "missing 'path'"); return; }
        if (!isSafePresetPath(path)) { sendError(res, 400, "path must be a relative path with no '..' segments"); return; }

        if (!std::filesystem::exists(std::filesystem::u8path(path))) {
            sendError(res, 404, "preset not found"); return;
        }
        if (!matrix.load(path)) { sendError(res, 500, "failed to load preset"); return; }
        // Loading applies the preset to the live mixer; the autosave target is
        // unchanged, so the preset file itself is never overwritten by later
        // edits. Persist the new live state right away.
        if (!autosavePath.empty()) matrix.save(autosavePath);
        ANNI_LOGI("mixer-api", "preset '%s' loaded", path.c_str());
        markDirty();
        sendJson(res, nlohmann::json{ { "loaded", path } });
    });
}

void MixerControlServer::Impl::registerStateRoutes()
{
    svr.Get("/api/state", [this](const httplib::Request&, httplib::Response& res) {
        sendJson(res, stateJson(matrix));
    });

    svr.Get("/api/health", [this](const httplib::Request&, httplib::Response& res) {
        auto up = std::chrono::duration_cast<std::chrono::seconds>(
            std::chrono::steady_clock::now() - startedAt).count();
        nlohmann::json j;
        j["ok"]           = true;
        j["version"]      = version;
        j["pid"]          = static_cast<uint32_t>(GetCurrentProcessId());
        j["uptimeSec"]    = up;
        j["autosavePath"] = autosavePath;
        j["logFile"]      = logFile;
        j["logSeq"]       = anniaudio::log::lastSeq();
        sendJson(res, j);
    });

    // Graceful stop: flushes autosave and releases the devices, unlike a kill.
    svr.Post("/api/shutdown", [this](const httplib::Request&, httplib::Response& res) {
        if (!onShutdown) { sendError(res, 501, "shutdown not supported by this host"); return; }
        ANNI_LOGI("mixer-api", "shutdown requested via API");
        sendJson(res, nlohmann::json{ { "shuttingDown", true } }, 202);
        // Run after the response is sent; the handler stops this server.
        std::thread([cb = onShutdown] {
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            cb();
        }).detach();
    });

    // Log tail. ?since=<seq> returns entries newer than seq (0 = everything
    // still in the ring); ?limit caps the count; ?level drops lower levels.
    svr.Get("/api/logs", [](const httplib::Request& req, httplib::Response& res) {
        uint64_t since = 0;
        size_t limit = 500;
        anniaudio::log::Level minLevel = anniaudio::log::Level::Debug;
        try {
            if (req.has_param("since")) since = std::stoull(req.get_param_value("since"));
            if (req.has_param("limit")) limit = static_cast<size_t>(std::stoul(req.get_param_value("limit")));
        } catch (const std::exception&) { sendError(res, 400, "since/limit must be integers"); return; }
        if (req.has_param("level") &&
            !anniaudio::log::parseLevel(req.get_param_value("level"), minLevel)) {
            sendError(res, 400, "level must be debug, info, warn or error"); return;
        }
        auto arr = nlohmann::json::array();
        for (const auto& e : anniaudio::log::since(since, anniaudio::log::kRingCapacity)) {
            if (e.level >= minLevel) arr.push_back(toJson(e));
        }
        if (arr.size() > limit) arr.erase(arr.begin(), arr.begin() + static_cast<std::ptrdiff_t>(arr.size() - limit));
        sendJson(res, nlohmann::json{ { "entries", arr }, { "lastSeq", anniaudio::log::lastSeq() } });
    });

    // Live log stream (SSE). Each event is one JSON log entry. ?since=<seq>
    // replays newer ring entries first, so a client can resume after reconnect.
    svr.Get("/api/logs/stream", [this](const httplib::Request& req, httplib::Response& res) {
        auto cursor = std::make_shared<uint64_t>(anniaudio::log::lastSeq());
        if (req.has_param("since")) {
            try { *cursor = std::stoull(req.get_param_value("since")); }
            catch (const std::exception&) { sendError(res, 400, "since must be an integer"); return; }
        }
        res.set_chunked_content_provider("text/event-stream",
            [this, cursor](size_t, httplib::DataSink& sink) {
                if (!svr.is_running()) return false;
                if (!anniaudio::log::waitForNew(*cursor, std::chrono::seconds(5))) {
                    static const std::string hb = ": hb\n\n";
                    return sink.write(hb.data(), hb.size());
                }
                std::string chunk;
                for (const auto& e : anniaudio::log::since(*cursor, 200)) {
                    chunk += "data: " + toJson(e).dump() + "\n\n";
                    *cursor = e.seq;
                }
                return chunk.empty() ? true : sink.write(chunk.data(), chunk.size());
            });
    });

    svr.Get("/api/endpoints", [this](const httplib::Request&, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        auto eps = matrix.listEndpoints();
        auto arr = nlohmann::json::array();
        for (auto& e : eps) arr.push_back(toJson(e));
        sendJson(res, nlohmann::json{ { "endpoints", arr } });
    });

    svr.Get("/api/applications", [this](const httplib::Request&, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        auto apps = matrix.listApplications();
        auto arr = nlohmann::json::array();
        for (const auto& a : apps) arr.push_back(toJson(a));
        sendJson(res, nlohmann::json{ { "applications", arr } });
    });

    svr.Get("/api/events", [this](const httplib::Request& req, httplib::Response& res) {
        uint64_t clientId = nextClientId.fetch_add(1);
        auto client = std::make_shared<SseClient>();
        {
            std::lock_guard<std::mutex> lk(clientsMutex);
            clients[clientId] = client;
        }

        res.set_chunked_content_provider("text/event-stream",
            [this, client, clientId](size_t, httplib::DataSink& sink) {
                std::unique_lock<std::mutex> lk(client->mutex);
                bool got = client->cv.wait_for(lk, std::chrono::seconds(5),
                    [&] { return !client->queue.empty() || client->closed; });
                if (client->closed) return false;
                if (got && !client->queue.empty()) {
                    auto chunk = std::move(client->queue.front());
                    client->queue.pop_front();
                    lk.unlock();
                    return sink.write(chunk.data(), chunk.size());
                }
                // heartbeat: keep idle SSE connections alive
                lk.unlock();
                std::string hb = ": hb\n\n";
                return sink.write(hb.data(), hb.size());
            },
            [this, client, clientId](bool) {
                // Erase under the map lock first, then mark the client closed and
                // wake its content-provider so it exits promptly. This matches the
                // clientsMutex -> client->mutex lock order used by pushToAllClients
                // and avoids a lock-order inversion with the broadcast thread.
                {
                    std::lock_guard<std::mutex> clk(clientsMutex);
                    clients.erase(clientId);
                }
                {
                    std::lock_guard<std::mutex> lk(client->mutex);
                    client->closed = true;
                    client->cv.notify_all();
                }
            }
        );

        // Send initial state immediately.
        std::lock_guard<std::mutex> clk(client->mutex);
        client->queue.push_back("data: " + stateJson(matrix).dump() + "\n\n");
        client->cv.notify_all();
    });

    // WebSocket event stream: same JSON state frames as SSE, but as WebSocket text messages.
    // Authentication (if configured) is handled by the pre-routing handler before upgrade.
    svr.WebSocket("/api/ws", [this](const httplib::Request&, httplib::ws::WebSocket& ws) {
        {
            std::lock_guard<std::mutex> lk(wsClientsMutex);
            wsClients.insert(&ws);
        }
        ws.send(stateJson(matrix).dump());
        while (svr.is_running() && ws.is_open()) {
            std::string msg;
            auto rr = ws.read(msg);
            if (rr == httplib::ws::ReadResult::Fail) break;
            // Client-to-server messages are reserved for future use.
        }
        {
            std::lock_guard<std::mutex> lk(wsClientsMutex);
            wsClients.erase(&ws);
        }
    });
}

void MixerControlServer::Impl::registerInputRoutes()
{
    svr.Post("/api/inputs", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }
        if (!body.is_object()) { sendError(res, 400, "body must be a JSON object"); return; }
        if (!checkInputFields(body, res)) return;

        InputConfig cfg;
        cfg.name     = body.value("name", std::string{});
        cfg.type     = body.value("type", std::string{"device"});
        cfg.source   = body.value("source", std::string{});
        cfg.denoise  = body.value("denoise", false);
        cfg.eqPreset = body.value("eqPreset", std::string{});
        cfg.spatial  = body.value("spatial", false);
        cfg.azimuth  = body.value("azimuth", 0.0f);
        cfg.elevation= body.value("elevation", 0.0f);
        cfg.hrtfPath = body.value("hrtfPath", std::string{});
        if (cfg.name.empty() || cfg.source.empty()) {
            sendError(res, 400, "missing required fields 'name' and 'source'"); return;
        }

        auto id = matrix.addInput(cfg);
        if (!id) { sendError(res, 400, "could not add input"); return; }

        markDirty();
        auto snap = matrix.snapshot();
        for (const auto& in : snap.inputs) {
            if (in.id == *id) { sendJson(res, toJson(in), 201); return; }
        }
        sendJson(res, nlohmann::json{{"id", *id}}, 201);
    });

    svr.Patch(R"(/api/inputs/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        InputId id = 0;
        if (!parseRouteId(req.matches[1], id, "input id", res)) return;

        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }

        // Merge with the current input so a partial PATCH (e.g. only
        // {"denoise": true}) leaves every other field untouched.
        auto preSnap = matrix.snapshot();
        const InputSnapshot* cur = nullptr;
        for (const auto& in : preSnap.inputs) {
            if (in.id == id) { cur = &in; break; }
        }
        if (cur == nullptr) { sendError(res, 404, "input not found"); return; }
        if (!body.is_object()) { sendError(res, 400, "body must be a JSON object"); return; }
        if (!checkInputFields(body, res)) return;

        InputConfig cfg;
        cfg.name     = body.value("name", cur->name);
        cfg.type     = body.value("type", cur->type);
        cfg.source   = body.value("source", cur->source);
        cfg.denoise  = body.value("denoise", cur->denoise);
        cfg.eqPreset = body.value("eqPreset", cur->eqPreset);
        cfg.spatial  = body.value("spatial", cur->spatial);
        cfg.azimuth  = body.value("azimuth", cur->azimuth);
        cfg.elevation= body.value("elevation", cur->elevation);
        cfg.hrtfPath = body.value("hrtfPath", cur->hrtfPath);
        if (cfg.name.empty() || cfg.source.empty()) {
            sendError(res, 400, "'name' and 'source' cannot be empty"); return;
        }

        if (!matrix.updateInput(id, cfg)) { sendError(res, 404, "input not found"); return; }
        markDirty();

        auto snap = matrix.snapshot();
        for (const auto& in : snap.inputs) {
            if (in.id == id) { sendJson(res, toJson(in)); return; }
        }
        sendJson(res, nlohmann::json{{"id", id}}, 202);
    });

    // Live HRTF direction change. Unlike PATCH (which rebuilds the input's
    // routes), this updates the running spatializer in place — glitch-free and
    // safe to call at knob-turn rates. Body: {"azimuth": deg, "elevation": deg}.
    svr.Post(R"(/api/inputs/(\d+)/direction)", [this](const httplib::Request& req, httplib::Response& res) {
        InputId id = 0;
        if (!parseRouteId(req.matches[1], id, "input id", res)) return;
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }

        auto snap = matrix.snapshot();
        const InputSnapshot* cur = nullptr;
        for (const auto& in : snap.inputs) if (in.id == id) { cur = &in; break; }
        if (cur == nullptr) { sendError(res, 404, "input not found"); return; }
        if (!body.is_object() || (!body.contains("azimuth") && !body.contains("elevation"))) {
            sendError(res, 400, "body needs 'azimuth' and/or 'elevation'"); return;
        }
        if (!checkNumber(body, "azimuth", res) || !checkNumber(body, "elevation", res)) return;

        float az = body.value("azimuth", cur->azimuth);
        float el = body.value("elevation", cur->elevation);
        if (!matrix.setInputDirection(id, az, el)) { sendError(res, 404, "input not found"); return; }
        markDirty();

        auto after = matrix.snapshot();
        for (const auto& in : after.inputs) if (in.id == id) { sendJson(res, toJson(in)); return; }
        sendJson(res, nlohmann::json{{"id", id}, {"azimuth", az}, {"elevation", el}});
    });

    svr.Delete(R"(/api/inputs/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        InputId id = 0;
        if (!parseRouteId(req.matches[1], id, "input id", res)) return;
        if (!matrix.removeInput(id)) { sendError(res, 404, "input not found"); return; }
        markDirty();
        res.status = 204;
    });
}

void MixerControlServer::Impl::registerGroupRoutes()
{
    svr.Post("/api/groups", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }
        if (!body.is_object()) { sendError(res, 400, "body must be a JSON object"); return; }
        if (!checkGroupFields(body, matrix.snapshot(), res)) return;

        GroupConfig cfg;
        cfg.name   = body.value("name", std::string{});
        cfg.color  = body.value("color", std::string{"#3b82f6"});
        cfg.cable  = body.value("cable", std::string{});
        cfg.volume = body.value("volume", 100.0f) / 100.0f;
        cfg.muted  = body.value("muted", false);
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
                sendError(res, 400, "knobIndex must be an integer or null"); return;
            }
        }

        if (cfg.name.empty()) { sendError(res, 400, "missing required field 'name'"); return; }

        auto id = matrix.addGroup(cfg);
        if (!id) { sendError(res, 400, "could not create group"); return; }

        markDirty();
        auto snap = matrix.snapshot();
        for (const auto& g : snap.groups) {
            if (g.id == *id) { sendJson(res, toJson(g), 201); return; }
        }
        sendJson(res, nlohmann::json{{"id", *id}}, 201);
    });

    svr.Patch(R"(/api/groups/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        GroupId id = 0;
        if (!parseRouteId(req.matches[1], id, "group id", res)) return;

        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }

        auto snap0 = matrix.snapshot();
        const GroupSnapshot* existing = nullptr;
        for (const auto& g : snap0.groups) if (g.id == id) { existing = &g; break; }
        if (!existing) { sendError(res, 404, "group not found"); return; }
        if (!body.is_object()) { sendError(res, 400, "body must be a JSON object"); return; }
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
                    matrix.setGroupOutputGain(id, kv.key(), kv.value().get<float>())) changed = true;
            }
        }
        if (body.contains("knobIndex")) {
            std::optional<int> k;
            if (body["knobIndex"].is_null()) {
                k = std::nullopt;
            } else if (body["knobIndex"].is_number_integer()) {
                k = body["knobIndex"].get<int>();
            } else {
                sendError(res, 400, "knobIndex must be an integer or null"); return;
            }
            if (matrix.setGroupKnobIndex(id, k)) changed = true;
        }

        if (!changed) { sendError(res, 400, "no valid fields to update"); return; }
        markDirty();

        auto snap = matrix.snapshot();
        for (const auto& g : snap.groups) {
            if (g.id == id) { sendJson(res, toJson(g)); return; }
        }
        sendJson(res, toJson(*existing)); // fallback
    });

    svr.Delete(R"(/api/groups/(\d+))", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        GroupId id = 0;
        if (!parseRouteId(req.matches[1], id, "group id", res)) return;
        if (!matrix.removeGroup(id)) { sendError(res, 404, "group not found"); return; }
        markDirty();
        res.status = 204;
    });
}

void MixerControlServer::Impl::registerOutputRoutes()
{
    svr.Post("/api/outputs", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }

        if (!body.contains("name") || !body["name"].is_string() ||
            body["name"].get<std::string>().empty()) {
            sendError(res, 400, "missing required field 'name'"); return;
        }

        std::string name = body["name"].get<std::string>();
        for (const auto& existing : matrix.outputNames()) {
            if (existing == name) { sendError(res, 409, "output already exists"); return; }
        }

        std::string why;
        if (!matrix.addOutput(name, &why)) {
            sendError(res, 400, why.empty() ? "could not open output endpoint" : why); return;
        }

        markDirty();
        nlohmann::json j;
        j["name"]   = name;
        j["master"] = matrix.outputMasterVolume(name);
        sendJson(res, j, 201);
    });

    svr.Delete("/api/outputs", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }
        if (!body.contains("name") || !body["name"].is_string()) {
            sendError(res, 400, "missing required field 'name'"); return;
        }
        if (!matrix.removeOutput(body["name"].get<std::string>())) {
            sendError(res, 404, "output not found"); return;
        }
        markDirty();
        res.status = 204;
    });

    svr.Post("/api/outputs/master", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try { body = nlohmann::json::parse(req.body); }
        catch (const std::exception&) { sendError(res, 400, "invalid JSON body"); return; }
        if (!body.is_object() || !body.contains("name") ||
            (!body.contains("volume") && !body.contains("muted"))) {
            sendError(res, 400, "missing required field 'name' plus 'volume' and/or 'muted'"); return;
        }
        if (!checkString(body, "name", res) || !checkBool(body, "muted", res) ||
            !checkPercent(body, "volume", kMaxMasterPct, res)) return;
        std::string name = body["name"].get<std::string>();
        const auto names = matrix.outputNames(); // one copy: find() needs a single range
        if (std::find(names.begin(), names.end(), name) == names.end()) {
            sendError(res, 404, "output not found"); return;
        }
        if (body.contains("volume")) matrix.setOutputMasterVolume(name, body["volume"].get<float>());
        if (body.contains("muted"))  matrix.setOutputMuted(name, body["muted"].get<bool>());
        markDirty();
        nlohmann::json j;
        j["name"]   = name;
        j["master"] = matrix.outputMasterVolume(name);
        j["muted"]  = matrix.outputMuted(name);
        sendJson(res, j);
    });
}

void MixerControlServer::Impl::registerRoutes()
{
    svr.set_default_headers({
        { "Access-Control-Allow-Origin", "*" },
        { "Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS" },
        { "Access-Control-Allow-Headers", "Content-Type, X-API-Key" },
    });

    // Safety net: malformed bodies (wrong JSON types, huge IDs, etc.) must not
    // terminate the server. Handlers still validate locally where possible; this
    // catches anything that slips through and returns a controlled 400/500.
    svr.set_exception_handler([](const httplib::Request& req, httplib::Response& res, std::exception_ptr ep) {
        try {
            if (ep) std::rethrow_exception(ep);
        } catch (const nlohmann::json::exception& e) {
            ANNI_LOGW("mixer-api", "bad request body on %s %s: %s",
                      req.method.c_str(), req.path.c_str(), e.what());
            sendError(res, 400, "invalid request body");
            return;
        } catch (const std::exception& e) {
            ANNI_LOGE("mixer-api", "unhandled exception on %s %s: %s",
                      req.method.c_str(), req.path.c_str(), e.what());
        } catch (...) {
            ANNI_LOGE("mixer-api", "unhandled non-standard exception on %s %s",
                      req.method.c_str(), req.path.c_str());
        }
        nlohmann::json j{ { "error", "internal server error" } };
        res.status = 500;
        res.set_content(j.dump(), "application/json");
    });

    // Request log: every mutation and every error response, at debug level
    // (polling GETs would drown the log, and /api/logs must not log itself).
    svr.set_logger([](const httplib::Request& req, const httplib::Response& res) {
        if (req.method == "OPTIONS") return;
        if (req.method == "GET" && res.status < 400) return;
        auto level = res.status >= 500 ? anniaudio::log::Level::Error
                   : res.status >= 400 ? anniaudio::log::Level::Warn
                                       : anniaudio::log::Level::Debug;
        std::string detail;
        if (res.status >= 400 && res.body.size() < 300) detail = " " + res.body;
        anniaudio::log::write(level, "http", "%s %s -> %d%s",
                              req.method.c_str(), req.path.c_str(), res.status, detail.c_str());
    });

    svr.Options(R"(.*)", [](const httplib::Request&, httplib::Response& res) {
        res.status = 204;
    });

    // -----------------------------------------------------------------------
    // State, endpoints, applications, SSE, WebSocket
    // -----------------------------------------------------------------------
    registerStateRoutes();

    // -----------------------------------------------------------------------
    // Inputs
    // -----------------------------------------------------------------------
    registerInputRoutes();

    // -----------------------------------------------------------------------
    // Groups
    // -----------------------------------------------------------------------
    registerGroupRoutes();

    // -----------------------------------------------------------------------
    // Outputs
    // -----------------------------------------------------------------------
    registerOutputRoutes();

    // -----------------------------------------------------------------------
    // Scenes & presets
    // -----------------------------------------------------------------------
    registerSceneAndPresetRoutes();
}

} // namespace anniaudio::core
