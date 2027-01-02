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

#include "ApiAccess.hpp"

#include <winsock2.h>
#include <ws2tcpip.h>

#include <algorithm>
#include <cctype>

namespace anniaudio::core::api {

namespace {

std::string lower(std::string s)
{
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
}

// "localhost:8850" -> "localhost", "[::1]:8850" -> "::1".
std::string hostName(const std::string& host)
{
    if (!host.empty() && host.front() == '[') {
        const auto end = host.find(']');
        return end == std::string::npos ? host : host.substr(1, end - 1);
    }
    return host.substr(0, host.find(':'));
}

// A header as it may appear in the answer and the log: short and printable.
// The sender chooses its bytes, and JSON refuses invalid UTF-8.
std::string shown(std::string s)
{
    if (s.size() > 100) s.resize(100);
    std::replace_if(s.begin(), s.end(), [](unsigned char c) { return c < 0x20 || c > 0x7E; }, '?');
    return s;
}

// Compares every character, so the time taken says nothing about the key.
bool sameKey(const std::string& a, const std::string& b)
{
    unsigned diff = a.size() == b.size() ? 0u : 1u;
    for (size_t i = 0; i < a.size(); ++i)
        diff |=
            static_cast<unsigned char>(a[i]) ^ static_cast<unsigned char>(b.empty() ? '\0' : b[i % b.size()]);
    return diff == 0;
}

} // namespace

bool isLoopbackAddress(const std::string& address)
{
    const std::string a = lower(address);
    if (a == "localhost" || a == "::1") return true;
    // Only the numeric form: "127.0.0.1.example.com" is a name anyone can own.
    return a.starts_with("127.") && a.find_first_not_of("0123456789.") == std::string::npos;
}

bool canListenOn(const std::string& address)
{
    WSADATA wsa{};
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return false;
    addrinfo hints{};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_flags = AI_PASSIVE;
    addrinfo* found = nullptr;
    bool ok = false;
    if (getaddrinfo(address.c_str(), "0", &hints, &found) == 0) {
        for (const addrinfo* a = found; a && !ok; a = a->ai_next) {
            const SOCKET s = socket(a->ai_family, a->ai_socktype, a->ai_protocol);
            if (s == INVALID_SOCKET) continue;
            ok = ::bind(s, a->ai_addr, static_cast<int>(a->ai_addrlen)) == 0;
            closesocket(s);
        }
        freeaddrinfo(found);
    }
    WSACleanup();
    return ok;
}

AccessVerdict checkAccess(const AccessRules& rules, const RequestSource& from)
{
    AccessVerdict v;
    if (!from.origin.empty()) {
        const std::string origin = lower(from.origin);
        v.cors = std::any_of(rules.allowedOrigins.begin(), rules.allowedOrigins.end(),
                             [&](const std::string& o) { return lower(o) == origin; });
        if (!v.cors)
            return { 403, "web page " + shown(from.origin) + " may not use this API (see allowedOrigins)",
                     false };
    } else if (from.fetchSite == "cross-site" || from.fetchSite == "same-site") {
        // An <img> or a link on a page: no Origin, but the browser says so here.
        return { 403, "web pages may not use this API (see allowedOrigins)", false };
    }

    if (rules.apiKey.empty()) {
        // DNS rebinding: a page's own host name pointed at 127.0.0.1 makes the
        // browser treat this API as part of that page. The Host header still
        // carries the name. With a key the page has no way in either way.
        if (!from.host.empty() && !isLoopbackAddress(hostName(from.host)))
            return { 403, "unexpected host " + shown(from.host), false };
        return v;
    }
    // A browser asks first (OPTIONS) and never puts the key in that question.
    if (v.cors && from.method == "OPTIONS") return v;
    if (!sameKey(from.key, rules.apiKey)) return { 401, "unauthorized", v.cors };
    return v;
}

} // namespace anniaudio::core::api
