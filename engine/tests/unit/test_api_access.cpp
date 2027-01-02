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

// Who may use the control API (ApiAccess).

#include "UnitTest.hpp"

#include "ApiAccess.hpp"

using anniaudio::core::api::AccessRules;
using anniaudio::core::api::canListenOn;
using anniaudio::core::api::checkAccess;
using anniaudio::core::api::isLoopbackAddress;
using anniaudio::core::api::RequestSource;

namespace {

RequestSource program(const std::string& host = "127.0.0.1:8850")
{
    return { "POST", host, "", "", "" };
}

RequestSource page(const std::string& origin)
{
    return { "POST", "127.0.0.1:8850", origin, "cross-site", "" };
}

} // namespace

TEST_CASE("access: programs on this PC need nothing")
{
    const AccessRules rules;
    for (const char* host :
         { "127.0.0.1:8850", "localhost:8850", "LOCALHOST", "[::1]:8850", "127.0.0.1", "" })
        CHECK(checkAccess(rules, program(host)).status == 0);
}

TEST_CASE("access: web pages are refused, whatever they are")
{
    const AccessRules rules;
    for (const char* origin :
         { "https://example.com", "http://localhost:5199", "http://127.0.0.1:8850", "null" })
        CHECK(checkAccess(rules, page(origin)).status == 403);
    // <img src="http://127.0.0.1:8850/..."> sends no Origin.
    CHECK(checkAccess(rules, { "GET", "127.0.0.1:8850", "", "cross-site", "" }).status == 403);
    CHECK(checkAccess(rules, { "GET", "127.0.0.1:8850", "", "same-site", "" }).status == 403);
    // The address typed into a browser by the user.
    CHECK(checkAccess(rules, { "GET", "127.0.0.1:8850", "", "none", "" }).status == 0);
}

TEST_CASE("access: a listed page is let in, and only that one")
{
    AccessRules rules;
    rules.allowedOrigins = { "http://localhost:5199" };
    CHECK(checkAccess(rules, page("http://localhost:5199")).status == 0);
    CHECK(checkAccess(rules, page("http://localhost:5199")).cors);
    CHECK(checkAccess(rules, page("http://localhost:51990")).status == 403);
    CHECK(checkAccess(rules, page("https://localhost:5199")).status == 403);
    CHECK(!checkAccess(rules, page("https://example.com")).cors);
}

TEST_CASE("access: a name that points here is not this PC")
{
    const AccessRules rules;
    for (const char* host :
         { "example.com:8850", "127.0.0.1.example.com", "localhost.example.com", "192.168.1.5" })
        CHECK(checkAccess(rules, program(host)).status == 403);
}

TEST_CASE("access: with a key, everyone needs it")
{
    AccessRules rules;
    rules.apiKey = "secret";
    rules.allowedOrigins = { "http://localhost:5199" };
    auto r = program("mypc:8850"); // reached by its name on the network
    CHECK(checkAccess(rules, r).status == 401);
    for (const char* wrong : { "secre", "secrets", "Secret", "secretsecret" }) {
        r.key = wrong;
        CHECK(checkAccess(rules, r).status == 401);
    }
    r.key = "secret";
    CHECK(checkAccess(rules, r).status == 0);

    auto p = page("https://example.com");
    p.key = "secret"; // also with the key, a page must be listed
    CHECK(checkAccess(rules, p).status == 403);
    // The browser's question before the request never carries the key.
    p = page("http://localhost:5199");
    CHECK(checkAccess(rules, p).status == 401);
    p.method = "OPTIONS";
    CHECK(checkAccess(rules, p).status == 0);
}

TEST_CASE("access: a reason never carries the sender's odd bytes")
{
    const auto v = checkAccess({}, page("http://\xFF\n" + std::string(500, 'x')));
    CHECK(v.status == 403);
    CHECK(v.reason.size() < 200);
    for (unsigned char c : v.reason) CHECK(c >= 0x20 && c <= 0x7E);
}

TEST_CASE("access: addresses only this PC can reach")
{
    for (const char* a : { "127.0.0.1", "127.1.2.3", "localhost", "::1" }) CHECK(isLoopbackAddress(a));
    for (const char* a : { "0.0.0.0", "192.168.1.5", "::", "", "127.0.0.1.example.com" })
        CHECK(!isLoopbackAddress(a));
}

TEST_CASE("access: an address of another PC cannot be listened on")
{
    for (const char* a : { "127.0.0.1", "0.0.0.0" }) CHECK(canListenOn(a));
    CHECK(!canListenOn("203.0.113.7")); // reserved for examples, so nobody has it
}
