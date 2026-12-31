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

// Control API: state, health, shutdown, logs, endpoints, applications, SSE and WebSocket.

#include "ServerImpl.hpp"
#include "crash_report.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace anniaudio::core {

using namespace anniaudio::core::api;

void MixerControlServer::Impl::registerStateRoutes()
{
    svr.Get("/api/state",
            [this](const httplib::Request&, httplib::Response& res) { sendJson(res, stateJson(matrix)); });

    svr.Get("/api/health", [this](const httplib::Request&, httplib::Response& res) {
        auto up =
            std::chrono::duration_cast<std::chrono::seconds>(std::chrono::steady_clock::now() - startedAt)
                .count();
        nlohmann::json j;
        j["ok"] = true;
        j["version"] = version;
        j["pid"] = static_cast<uint32_t>(GetCurrentProcessId());
        j["uptimeSec"] = up;
        j["autosavePath"] = autosavePath;
        j["logFile"] = logFile;
        j["logSeq"] = anniaudio::log::lastSeq();
        // For the watchdog: which Windows defaults it moves to a real device
        // while the engine is down (see default_fallback.hpp).
        j["defaultFallback"] = fallbackJson(matrix.defaultFallback());
        // What went wrong at startup and was worked around (see CONFIG.md).
        j["problems"] = matrix.problems();
        j["lastCrash"] = nullptr;
        if (const auto crash = crash::previous())
            j["lastCrash"] = { { "at", crash->at },
                               { "what", crash->what },
                               { "report", wideToUtf8(crash->file.c_str()) } };
        sendJson(res, j);
    });

    // Graceful stop: flushes autosave and releases the devices, unlike a kill.
    svr.Post("/api/shutdown", [this](const httplib::Request&, httplib::Response& res) {
        if (!onShutdown) {
            sendError(res, 501, "shutdown not supported by this host");
            return;
        }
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
        } catch (const std::exception&) {
            sendError(res, 400, "since/limit must be integers");
            return;
        }
        if (req.has_param("level") && !anniaudio::log::parseLevel(req.get_param_value("level"), minLevel)) {
            sendError(res, 400, "level must be debug, info, warn or error");
            return;
        }
        auto arr = nlohmann::json::array();
        for (const auto& e : anniaudio::log::since(since, anniaudio::log::kRingCapacity)) {
            if (e.level >= minLevel) arr.push_back(toJson(e));
        }
        if (arr.size() > limit)
            arr.erase(arr.begin(), arr.begin() + static_cast<std::ptrdiff_t>(arr.size() - limit));
        sendJson(res, nlohmann::json{ { "entries", arr }, { "lastSeq", anniaudio::log::lastSeq() } });
    });

    // Live log stream (SSE). Each event is one JSON log entry. ?since=<seq>
    // replays newer ring entries first, so a client can resume after reconnect.
    svr.Get("/api/logs/stream", [this](const httplib::Request& req, httplib::Response& res) {
        auto cursor = std::make_shared<uint64_t>(anniaudio::log::lastSeq());
        if (req.has_param("since")) {
            try {
                *cursor = std::stoull(req.get_param_value("since"));
            } catch (const std::exception&) {
                sendError(res, 400, "since must be an integer");
                return;
            }
        }
        res.set_chunked_content_provider(
            "text/event-stream", [this, cursor](size_t, httplib::DataSink& sink) {
                bool got = false;
                for (int i = 0; i < 10 && !got; ++i) {
                    if (stopping) return false;
                    got = anniaudio::log::waitForNew(*cursor, std::chrono::milliseconds(500));
                }
                if (!got) {
                    static const std::string hb = ": hb\n\n";
                    return sink.write(hb.data(), hb.size());
                }
                std::string chunk;
                for (const auto& e : anniaudio::log::since(*cursor, 200)) {
                    chunk += "data: " + jsonText(toJson(e)) + "\n\n";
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

    // Windows' own per-app volume and mute (as in the Windows volume mixer):
    // a system-wide setting of that app. Body: {processId, volume?: 0-100, muted?}.
    svr.Post("/api/applications/volume", [this](const httplib::Request& req, httplib::Response& res) {
        EnsureComInitializedOnThisThread();
        nlohmann::json body;
        try {
            body = parseBody(req.body);
        } catch (const std::exception&) {
            sendError(res, 400, "invalid JSON body");
            return;
        }
        if (!body.is_object() || !body.contains("processId") || !body["processId"].is_number_unsigned() ||
            (!body.contains("volume") && !body.contains("muted"))) {
            sendError(res, 400, "body needs 'processId' plus 'volume' and/or 'muted'");
            return;
        }
        if (!checkPercent(body, "volume", 100.0f, res) || !checkBool(body, "muted", res)) return;
        const uint32_t pid = body["processId"].get<uint32_t>();
        std::optional<float> vol;
        std::optional<bool> muted;
        if (body.contains("volume")) vol = body["volume"].get<float>();
        if (body.contains("muted")) muted = body["muted"].get<bool>();
        std::string why;
        const int n = matrix.setApplicationLevel(pid, vol, muted, &why);
        if (n == 0) {
            sendError(res, why.empty() ? 404 : 500,
                      why.empty() ? "no playing session for process " + std::to_string(pid) : why);
            return;
        }
        for (const auto& a : matrix.listApplications())
            if (a.processId == pid) {
                sendJson(res, toJson(a));
                return;
            }
        sendJson(res, nlohmann::json{ { "processId", pid }, { "sessions", n } });
    });

    svr.Get("/api/events", [this](const httplib::Request&, httplib::Response& res) {
        uint64_t clientId = nextClientId.fetch_add(1);
        auto client = std::make_shared<SseClient>();
        {
            std::lock_guard<std::mutex> lk(clientsMutex);
            client->closed = stopping;
            clients[clientId] = client;
        }

        res.set_chunked_content_provider(
            "text/event-stream",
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
            });

        // Send initial state immediately.
        std::lock_guard<std::mutex> clk(client->mutex);
        client->queue.push_back("data: " + jsonText(stateJson(matrix)) + "\n\n");
        client->cv.notify_all();
    });

    // WebSocket event stream: same JSON state frames as SSE, but as WebSocket text messages.
    // Access is checked by the pre-routing handler before the upgrade.
    svr.WebSocket("/api/ws", [this](const httplib::Request&, httplib::ws::WebSocket& ws) {
        auto client = std::make_shared<WsClient>();
        client->connection = HttpServer::currentConnection();
        {
            std::lock_guard<std::mutex> lk(wsClientsMutex);
            if (stopping) return;
            wsClients.push_back(client);
        }
        std::thread sender;
        const std::function<void()> leave = [this, &client, &sender] {
            {
                std::lock_guard<std::mutex> lk(wsClientsMutex);
                std::erase(wsClients, client);
            }
            {
                std::lock_guard<std::mutex> lk(client->mutex);
                client->closed = true;
                client->cv.notify_all();
            }
            if (sender.joinable()) sender.join();
        };
        // However this ends: the list forgets the connection, the sender stops.
        struct AtExit {
            const std::function<void()>& run;
            ~AtExit() { run(); }
        } atExit{ leave };
        {
            // Registered first: a state broadcast meanwhile is newer than ours.
            std::string now = jsonText(stateJson(matrix));
            std::lock_guard<std::mutex> lk(client->mutex);
            if (client->next.empty()) client->next = std::move(now);
        }
        sender = std::thread([&client, &ws] {
            log::nameThisThread(L"state to a client");
            wsSendLoop(*client, ws);
        });
        while (ws.is_open()) {
            std::string msg;
            auto rr = ws.read(msg);
            if (rr == httplib::ws::ReadResult::Fail) break;
            // Client-to-server messages are reserved for future use.
        }
    });
}

} // namespace anniaudio::core
