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

// Private implementation of MixerControlServer, shared by the route files
// (StateRoutes.cpp, InputRoutes.cpp, ...). Not part of the public interface.

#pragma once

#include "MixerControlServer.hpp"
#include "ApiAccess.hpp"
#include "ApiJson.hpp"
#include "HttpServer.hpp"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <deque>
#include <filesystem>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>

namespace anniaudio::core {

struct MixerControlServer::Impl {
    AudioMixerMatrix& matrix;
    std::string autosavePath;

    HttpServer svr;
    std::atomic<bool> stopping{ false }; // ends the streams; set under both client locks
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
    std::atomic<uint64_t> nextClientId{ 1 };

    std::mutex dirtyMutex;
    std::condition_variable dirtyCv;
    bool dirty = true;
    std::string lastBroadcastState;

    api::AccessRules access;
    std::string version;
    std::string logFile;
    std::function<void()> onShutdown;
    std::chrono::steady_clock::time_point startedAt = std::chrono::steady_clock::now();

    // One WebSocket client. Its own thread sends to it (wsSendLoop), so a client
    // that does not read only holds up itself: until 0.13.11 the broadcast sent
    // to each in turn, and one stuck client delayed the state of all others by 5 s.
    struct WsClient {
        std::mutex mutex;
        std::condition_variable cv;
        std::string next; // the newest state not sent yet; "" = none
        bool closed = false;
        HttpConnection* connection = nullptr; // to end it from outside; valid while in wsClients
    };
    std::mutex wsClientsMutex;
    std::vector<std::shared_ptr<WsClient>> wsClients;

    explicit Impl(AudioMixerMatrix& m) : matrix(m) {}

    void setAutosavePath(const std::string& path)
    {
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

    // Presets live next to the autosave file (config/mixers/). A preset path
    // is relative to that folder, and gets .json when it has no extension.
    // Until 0.13.9 it was relative to the engine's working folder, so a bare
    // name ("main") landed in whatever folder the engine was started from.
    std::string presetPath(const std::string& path) const
    {
        namespace fs = std::filesystem;
        fs::path dir =
            autosavePath.empty() ? fs::path("config/mixers") : fs::path(autosavePath).parent_path();
        fs::path p = dir / fs::path(path);
        if (!p.has_extension()) p += ".json";
        return p.string();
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
            // Each message is the whole state, so a slow client only needs the
            // newest: queued ones would pile up and it would show the past.
            client->queue.clear();
            client->queue.push_back(chunk);
            client->cv.notify_all();
        }
    }

    void pushToAllWsClients(const std::string& text)
    {
        std::lock_guard<std::mutex> lk(wsClientsMutex);
        for (auto& client : wsClients) {
            std::lock_guard<std::mutex> clk(client->mutex);
            client->next = text; // each is the whole state: only the newest counts
            client->cv.notify_all();
        }
    }

    bool anyoneListens()
    {
        {
            std::lock_guard<std::mutex> lk(clientsMutex);
            if (!clients.empty()) return true;
        }
        std::lock_guard<std::mutex> lk(wsClientsMutex);
        return !wsClients.empty();
    }

    static void wsSendLoop(WsClient& client, httplib::ws::WebSocket& ws);
    void endStreams();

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

            // Nobody listens: no state to build. Forget the last one, so that the
            // next client is told of every change from its first state on.
            if (!anyoneListens()) {
                lastBroadcastState.clear();
                continue;
            }

            std::string current = api::jsonText(api::stateJson(matrix));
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
    void registerSingleCableRoutes();
    nlohmann::json singleCableJson();
    void registerMicPathRoutes();
    void registerTestRoutes();
    nlohmann::json micPathJson();
};

} // namespace anniaudio::core
