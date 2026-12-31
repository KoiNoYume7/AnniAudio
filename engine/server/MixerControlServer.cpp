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

// Control server lifecycle: binding, authentication, broadcasting, route registration.

#include "ServerImpl.hpp"

#include <windows.h>

#include <utility>

namespace anniaudio::core {

namespace {
constexpr size_t kServerThreads = 16;
constexpr size_t kMaxServerThreads = 128;
} // namespace

using namespace anniaudio::core::api;

MixerControlServer::MixerControlServer(AudioMixerMatrix& matrix) : m_impl(std::make_unique<Impl>(matrix)) {}

MixerControlServer::~MixerControlServer()
{
    stop();
}

bool MixerControlServer::start(uint16_t port, const std::string& bindAddress, const std::string& apiKey)
{
    if (!bind(port, bindAddress, apiKey)) return false;
    serve();
    return true;
}

bool MixerControlServer::bind(uint16_t port, const std::string& bindAddress, const std::string& apiKey)
{
    if (apiKey.empty() && !isLoopbackAddress(bindAddress)) {
        ANNI_LOGE("mixer-api", "not listening on %s without an API key", bindAddress.c_str());
        return false;
    }
    m_impl->registerRoutes();
    m_impl->access.apiKey = apiKey;

    // Every open stream (/api/events, /api/ws, /api/logs/stream) and every
    // kept-open connection holds a worker for as long as it lasts. With a fixed
    // pool of 8, a few clients used them all up: /api/health went unanswered
    // and the watchdog restarted a healthy engine (0.13.10). The pool now grows
    // when no worker is free; extra workers end after a few idle seconds.
    m_impl->svr.new_task_queue = [] { return new httplib::ThreadPool(kServerThreads, kMaxServerThreads); };

    // Before every route, WebSocket upgrades included.
    m_impl->svr.set_pre_routing_handler([this](const httplib::Request& req, httplib::Response& res) {
        const auto v = checkAccess(
            m_impl->access, { req.method, req.get_header_value("Host"), req.get_header_value("Origin"),
                              req.get_header_value("Sec-Fetch-Site"), req.get_header_value("X-API-Key") });
        if (v.cors) {
            res.set_header("Access-Control-Allow-Origin", req.get_header_value("Origin"));
            res.set_header("Vary", "Origin");
            res.set_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS");
            res.set_header("Access-Control-Allow-Headers", "Content-Type, X-API-Key");
        }
        if (v.status == 0) return httplib::Server::HandlerResponse::Unhandled;
        sendError(res, v.status, v.reason);
        return httplib::Server::HandlerResponse::Handled;
    });

    // httplib sets SO_REUSEADDR, which on Windows lets a second program bind
    // a port that is already listening: a second engine then started next to
    // the first one, both playing. Without it the bind fails instead.
    m_impl->svr.set_socket_options([](socket_t) {});
    // How long stop() may take to be noticed. A new connection is seen at once
    // either way; httplib's 1 ms on Windows woke the processor 1000 times a second.
    m_impl->svr.set_idle_interval(std::chrono::milliseconds(100));
    if (!m_impl->svr.bind_to_port(bindAddress, port)) {
        ANNI_LOGE("mixer-api", "could not bind %s:%u (port in use?)", bindAddress.c_str(), port);
        return false;
    }
    m_port = port;
    return true;
}

void MixerControlServer::serve()
{
    m_running = true;
    m_impl->listenThread = std::thread([this] {
        log::nameThisThread(L"http listen");
        m_impl->svr.listen_after_bind();
    });
    m_impl->broadcastThread = std::thread([this] {
        log::nameThisThread(L"state broadcast");
        m_impl->broadcastLoop();
    });
}

void MixerControlServer::stop()
{
    m_impl->endStreams();
    m_impl->svr.stop();
    m_impl->svr.cutConnections(std::chrono::seconds(1));
    m_impl->dirtyCv.notify_all();
    if (m_impl->listenThread.joinable()) m_impl->listenThread.join();
    if (m_impl->broadcastThread.joinable()) m_impl->broadcastThread.join();
    m_running = false;
}

void MixerControlServer::setAllowedOrigins(std::vector<std::string> origins)
{
    m_impl->access.allowedOrigins = std::move(origins);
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

// Sends the newest state to one client until it closes. When a send fails (the
// client did not read for 5 s), the connection ends: part of the message may be
// on its way already, so nothing can follow it. A client that was frozen sees
// that when it reads again, connects anew and gets the current state.
void MixerControlServer::Impl::wsSendLoop(WsClient& client, httplib::ws::WebSocket& ws)
{
    std::unique_lock<std::mutex> lk(client.mutex);
    for (;;) {
        client.cv.wait(lk, [&] { return client.closed || !client.next.empty(); });
        if (client.closed) break;
        const std::string text = std::exchange(client.next, {});
        lk.unlock();
        const bool sent = ws.send(text);
        lk.lock();
        if (sent || client.closed) continue;
        ANNI_LOGI("mixer-api", "a WebSocket client stopped reading; its connection is closed");
        HttpServer::cut(*client.connection); // valid: /api/ws waits for this thread
        break;
    }
}

// Ends every open stream, also one to a program that no longer reads. Clients
// see the connection close and try to connect again.
void MixerControlServer::Impl::endStreams()
{
    std::scoped_lock lk(clientsMutex, wsClientsMutex);
    stopping = true;
    for (auto& [id, client] : clients) {
        std::lock_guard<std::mutex> clk(client->mutex);
        client->closed = true;
        client->cv.notify_all();
    }
    for (auto& client : wsClients) HttpServer::cut(*client->connection);
}

void MixerControlServer::Impl::registerRoutes()
{
    // Safety net: malformed bodies (wrong JSON types, huge IDs, etc.) must not
    // terminate the server. Handlers still validate locally where possible; this
    // catches anything that slips through and returns a controlled 400/500.
    svr.set_exception_handler([](const httplib::Request& req, httplib::Response& res, std::exception_ptr ep) {
        try {
            if (ep) std::rethrow_exception(ep);
        } catch (const nlohmann::json::exception& e) {
            ANNI_LOGW("mixer-api", "bad request body on %s %s: %s", req.method.c_str(), req.path.c_str(),
                      e.what());
            sendError(res, 400, "invalid request body");
            return;
        } catch (const std::exception& e) {
            ANNI_LOGE("mixer-api", "unhandled exception on %s %s: %s", req.method.c_str(), req.path.c_str(),
                      e.what());
        } catch (...) {
            ANNI_LOGE("mixer-api", "unhandled non-standard exception on %s %s", req.method.c_str(),
                      req.path.c_str());
        }
        nlohmann::json j{ { "error", "internal server error" } };
        res.status = 500;
        res.set_content(jsonText(j), "application/json");
    });

    // Request log: every mutation and every error response, at debug level
    // (polling GETs would drown the log, and /api/logs must not log itself).
    svr.set_logger([](const httplib::Request& req, const httplib::Response& res) {
        if (req.method == "OPTIONS") return;
        if (req.method == "GET" && res.status < 400) return;
        auto level = res.status >= 500   ? anniaudio::log::Level::Error
                     : res.status >= 400 ? anniaudio::log::Level::Warn
                                         : anniaudio::log::Level::Debug;
        std::string detail;
        if (res.status >= 400 && res.body.size() < 300) detail = " " + res.body;
        // The address as it was sent: decoded, it could hold line breaks.
        anniaudio::log::write(level, "http", "%s %.300s -> %d%s", req.method.c_str(), req.target.c_str(),
                              res.status, detail.c_str());
    });

    svr.Options(R"(.*)", [](const httplib::Request&, httplib::Response& res) { res.status = 204; });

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

    // -----------------------------------------------------------------------
    // Single-cable mode, Windows default output
    // -----------------------------------------------------------------------
    registerSingleCableRoutes();
    registerMicPathRoutes();
    registerTestRoutes(); // only with --test-hooks
}

} // namespace anniaudio::core
