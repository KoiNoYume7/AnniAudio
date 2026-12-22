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

// httplib's server, plus the one thing it cannot do: end open connections.
// Its stop() waits for every connection to finish, and a stream to a program
// that no longer reads (frozen, or in a debugger) does not finish: the engine
// then hung on its way out until it was killed (0.13.11).

#pragma once

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <exception>
#include <mutex>
#include <string>
#include <vector>

#include <httplib/httplib.h>

#include "log.hpp"

namespace anniaudio::core {

// One open connection. Ending it takes a flag of our own: on Windows a thread
// waiting for data (select) is not woken when this side shuts the socket down,
// only when the other program answers, which a frozen one never does.
struct HttpConnection {
    socket_t socket = INVALID_SOCKET;
    std::atomic<bool> cut{ false };
};

// The connection's stream, with waits that end when the connection is cut.
class CuttableStream final : public httplib::Stream {
public:
    CuttableStream(httplib::Stream& inner, const HttpConnection& connection,
                   std::chrono::microseconds readTimeout, std::chrono::microseconds writeTimeout)
        : inner_(inner),
          connection_(connection),
          readTimeout_(readTimeout),
          writeTimeout_(writeTimeout)
    {
    }

    bool is_readable() const override { return inner_.is_readable(); }
    bool wait_readable() const override
    {
        return inner_.is_readable() || wait(httplib::detail::select_read, readTimeout_);
    }
    bool wait_writable() const override { return wait(httplib::detail::select_write, writeTimeout_); }
    bool is_peer_alive() const override { return !connection_.cut && inner_.is_peer_alive(); }

    ssize_t read(char* ptr, size_t size) override
    {
        if (!wait_readable()) return fail(httplib::Error::Timeout);
        const ssize_t n = inner_.read(ptr, size);
        if (n <= 0) error_ = inner_.get_error();
        return n;
    }
    ssize_t write(const char* ptr, size_t size) override
    {
        if (!wait_writable()) return fail(httplib::Error::Timeout);
        const ssize_t n = inner_.write(ptr, size);
        if (n < 0) error_ = inner_.get_error();
        return n;
    }

    void get_remote_ip_and_port(std::string& ip, int& port) const override
    {
        inner_.get_remote_ip_and_port(ip, port);
    }
    void get_local_ip_and_port(std::string& ip, int& port) const override
    {
        inner_.get_local_ip_and_port(ip, port);
    }
    socket_t socket() const override { return inner_.socket(); }
    time_t duration() const override { return inner_.duration(); }
    void set_read_timeout(time_t sec, time_t usec) override
    {
        readTimeout_ = std::chrono::seconds(sec) + std::chrono::microseconds(usec);
        inner_.set_read_timeout(sec, usec);
    }

private:
    ssize_t fail(httplib::Error error)
    {
        error_ = error;
        return -1;
    }

    template <typename Select> bool wait(Select select, std::chrono::microseconds timeout) const
    {
        constexpr std::chrono::microseconds kSlice = std::chrono::milliseconds(250);
        const auto end = std::chrono::steady_clock::now() + timeout;
        while (!connection_.cut) {
            const auto left =
                std::chrono::duration_cast<std::chrono::microseconds>(end - std::chrono::steady_clock::now());
            const auto slice = std::clamp(left, std::chrono::microseconds(0), kSlice);
            const auto ready = select(connection_.socket, 0, static_cast<time_t>(slice.count()));
            if (ready != 0) return ready > 0;
            if (left <= kSlice) return false;
        }
        return false;
    }

    httplib::Stream& inner_;
    const HttpConnection& connection_;
    std::chrono::microseconds readTimeout_;
    std::chrono::microseconds writeTimeout_;
};

class HttpServer : public httplib::Server {
public:
    // The connection this thread is answering; valid until the handler returns.
    static HttpConnection* currentConnection() { return current(); }

    // Ends one connection from any thread: whoever reads or writes it gets an
    // error within 250 ms. The thread that answers it closes it afterwards.
    static void cut(HttpConnection& connection)
    {
        connection.cut = true;
        httplib::detail::shutdown_socket(connection.socket);
    }

    // After stop(): gives the requests being answered a moment, then cuts the rest.
    void cutConnections(std::chrono::milliseconds grace)
    {
        std::unique_lock<std::mutex> lk(mutex_);
        done_.wait_for(lk, grace, [this] { return open_.empty(); });
        for (HttpConnection* c : open_) cut(*c);
    }

private:
    static HttpConnection*& current()
    {
        thread_local HttpConnection* connection = nullptr;
        return connection;
    }

    // As httplib::Server's own (private there, so it cannot be called), with
    // the open connections kept in a list and streams that can be cut.
    bool process_and_close_socket(socket_t sock) override
    {
        using std::chrono::microseconds;
        using std::chrono::seconds;
        HttpConnection connection;
        connection.socket = sock;
        {
            std::lock_guard<std::mutex> lk(mutex_);
            open_.push_back(&connection);
        }
        current() = &connection;
        std::string remoteAddr, localAddr;
        int remotePort = 0, localPort = 0;
        httplib::detail::get_remote_ip_and_port(sock, remoteAddr, remotePort);
        httplib::detail::get_local_ip_and_port(sock, localAddr, localPort);
        bool ret = false;
        // httplib catches what a route throws, but not a stream's or a
        // WebSocket's: that would leave the thread and end the engine.
        try {
            ret = httplib::detail::process_server_socket(
                svr_sock_, sock, keep_alive_max_count_, keep_alive_timeout_sec_, read_timeout_sec_,
                read_timeout_usec_, write_timeout_sec_, write_timeout_usec_,
                [&](httplib::Stream& inner, bool closeConnection, bool& connectionClosed) {
                    CuttableStream strm(inner, connection,
                                        seconds(read_timeout_sec_) + microseconds(read_timeout_usec_),
                                        seconds(write_timeout_sec_) + microseconds(write_timeout_usec_));
                    return process_request(strm, remoteAddr, remotePort, localAddr, localPort,
                                           closeConnection, connectionClosed, nullptr);
                });
        } catch (const std::exception& e) {
            ANNI_LOGE("mixer-api", "a connection ended with an exception: %s", e.what());
        } catch (...) {
            ANNI_LOGE("mixer-api", "a connection ended with an unknown exception");
        }
        current() = nullptr;
        httplib::detail::shutdown_socket(sock);
        {
            // Off the list before it is closed: its number can be reused then.
            std::lock_guard<std::mutex> lk(mutex_);
            std::erase(open_, &connection);
        }
        done_.notify_all();
        httplib::detail::close_socket(sock);
        return ret;
    }

    std::mutex mutex_;
    std::condition_variable done_;
    std::vector<HttpConnection*> open_;
};

} // namespace anniaudio::core
