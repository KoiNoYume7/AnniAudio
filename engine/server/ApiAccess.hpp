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

// Who may use the control API. Pure rules, no server: unit-tested on their own.
//
//  - Programs on this PC (TUI, GUI, plugin, CLI): yes. They run as the user.
//  - Web pages: only from an origin listed in `allowedOrigins`, empty by default.
//    A browser sends requests to 127.0.0.1 for any page that asks, so without
//    this every website could change the mixer, read its log and stop it (0.13.11).
//  - Other devices on the network: only with the API key.

#pragma once

#include <string>
#include <vector>

namespace anniaudio::core::api {

struct AccessRules {
    std::string apiKey; // empty = no key needed
    std::vector<std::string> allowedOrigins;
};

// What a request says about where it comes from ("" = header not sent).
struct RequestSource {
    std::string method;
    std::string host;      // Host
    std::string origin;    // Origin: browsers send it for scripts, programs do not
    std::string fetchSite; // Sec-Fetch-Site: browsers only
    std::string key;       // X-API-Key
};

struct AccessVerdict {
    int status = 0;     // 0 = allowed, else the HTTP status to refuse with
    std::string reason; // for the answer and the log
    bool cors = false;  // an allowed web page: answer with CORS headers
};

AccessVerdict checkAccess(const AccessRules& rules, const RequestSource& from);

// An address only this PC can reach: 127.x.x.x, ::1 or "localhost".
bool isLoopbackAddress(const std::string& address);

// Whether a program on this PC can listen on this address, on any port: false for an
// address of another PC, or of a network that is not connected.
bool canListenOn(const std::string& address);

} // namespace anniaudio::core::api
