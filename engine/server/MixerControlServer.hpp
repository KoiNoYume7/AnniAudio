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

#pragma once

#include <atomic>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>

namespace anniaudio::core {

class AudioMixerMatrix;

// Local HTTP + Server-Sent-Events (+ optional WebSocket) control API for a
// running AudioMixerMatrix. See docs/MIXER-CONTROL-API.md for the full design
// and endpoint list.
//
// Defaults to loopback-only (127.0.0.1) with no authentication. Binding to any
// other interface should always be paired with a non-empty apiKey.
class MixerControlServer {
public:
    explicit MixerControlServer(AudioMixerMatrix& matrix);
    ~MixerControlServer();

    MixerControlServer(const MixerControlServer&) = delete;
    MixerControlServer& operator=(const MixerControlServer&) = delete;

    // Takes bindAddress:port for this server alone. Returns false if it cannot
    // (another program, or another engine, has it; or an invalid address).
    // Requests wait until serve(). If apiKey is non-empty, every request must
    // carry an "X-API-Key" header matching it (SSE and WebSocket upgrades
    // included).
    bool bind(uint16_t port, const std::string& bindAddress = "127.0.0.1",
              const std::string& apiKey = std::string{});
    // Starts answering requests on the port bind() took.
    void serve();
    // bind() then serve().
    bool start(uint16_t port, const std::string& bindAddress = "127.0.0.1",
               const std::string& apiKey = std::string{});
    void stop();

    bool running() const noexcept { return m_running.load(); }
    uint16_t port() const noexcept { return m_port; }

    void setAutosavePath(const std::string& path);

    // Reported by GET /api/health. Call before start().
    void setServerInfo(const std::string& version, const std::string& logFile);

    // Called (on a server thread) for POST /api/shutdown. Without a handler
    // the route answers 501.
    void setShutdownHandler(std::function<void()> handler);

private:
    struct Impl;
    std::unique_ptr<Impl> m_impl;
    std::atomic<bool> m_running{ false };
    uint16_t m_port = 0;
};

} // namespace anniaudio::core
