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

// Control API request validation.

#include "UnitTest.hpp"

#include "ApiJson.hpp"
#include "config_port.hpp"

#include <windows.h>

#include <filesystem>
#include <fstream>
#include <string>

using namespace anniaudio::core::api;
using anniaudio::core::configPort;

TEST_CASE("api: scene names are restricted to a safe alphabet")
{
    CHECK(isSafeSceneName("Night mode"));
    CHECK(isSafeSceneName("game_2-loud"));
    CHECK(!isSafeSceneName(""));
    CHECK(!isSafeSceneName("../evil"));
    CHECK(!isSafeSceneName("a/b"));
    CHECK(!isSafeSceneName("c:\\x"));
}

// Windows Server 2022 (GitHub's machines) and Windows 10 cannot make these files.
TEST_CASE("api: a scene or preset name is refused exactly when Windows cannot store it")
{
    // Which names are devices depends on the Windows version, so try them out.
    namespace fs = std::filesystem;
    const auto dir = fs::temp_directory_path() / ("anniaudio-names-" + std::to_string(GetCurrentProcessId()));
    for (const char* name : { "CON", "con", "Prn", "Aux", "nul", "COM1", "lpt9", "CONOUT$", "Concert",
                              "COM10", "my con", "null" }) {
        fs::create_directories(dir);
        const std::string file = std::string(name) + ".json";
        std::ofstream(dir / file) << "{}";
        const bool stored = fs::directory_iterator(dir) != fs::directory_iterator();
        CHECK(isSafePresetPath(name) == stored);
        CHECK(isSafePresetPath(file) == stored);
        CHECK(isSafePresetPath("tour/" + file) == stored);
        if (file[file.size() - 6] != '$') CHECK(isSafeSceneName(name) == stored);
        std::error_code ec;
        fs::remove_all(dir, ec);
    }
    // A device on every Windows, also as a folder in a path.
    CHECK(!isSafePresetPath("NUL/friday"));
}

TEST_CASE("api: application sources are a process id or a bare exe name")
{
    CHECK(isValidApplicationSource("1234"));
    CHECK(isValidApplicationSource("spotify.exe"));
    CHECK(isValidApplicationSource("Ready Or Not.EXE"));
    CHECK(!isValidApplicationSource(""));
    CHECK(!isValidApplicationSource("spotify"));
    CHECK(!isValidApplicationSource(".exe"));
    CHECK(!isValidApplicationSource("C:\\Games\\game.exe"));
    CHECK(!isValidApplicationSource("dir/game.exe"));
}

TEST_CASE("api: preset paths stay relative, inside the working directory")
{
    CHECK(isSafePresetPath("config/presets/stream.json"));
    CHECK(!isSafePresetPath("../outside.json"));
    CHECK(!isSafePresetPath("C:/Windows/evil.json"));
    CHECK(isSafePresetPath("f\xC3\xBCr sp\xC3\xA4ter"));
    CHECK(!isSafePresetPath("name:hidden part"));
    CHECK(!isSafePresetPath("what?"));
    CHECK(!isSafePresetPath(std::string("a\0b", 3)));
    CHECK(!isSafePresetPath(std::string(201, 'x')));
}

TEST_CASE("api: route ids parse or answer 400")
{
    httplib::Response res;
    uint32_t id = 0;
    CHECK(parseRouteId("42", id, "group id", res));
    CHECK(id == 42);
    CHECK(!parseRouteId("42x", id, "group id", res));
    CHECK(res.status == 400);
    uint8_t tiny = 0;
    httplib::Response res2;
    CHECK(!parseRouteId("300", tiny, "id", res2));
    CHECK(res2.status == 400);
}

TEST_CASE("api: field type checks name the offending field")
{
    httplib::Response res;
    CHECK(checkString(nlohmann::json{ { "name", "Mic" } }, "name", res));
    CHECK(checkString(nlohmann::json::object(), "name", res)); // absent is fine
    CHECK(!checkString(nlohmann::json{ { "name", 5 } }, "name", res));
    CHECK(res.status == 400);
    CHECK(res.body.find("name") != std::string::npos);

    httplib::Response res2;
    CHECK(checkPercent(nlohmann::json{ { "volume", 150 } }, "volume", 200.0f, res2));
    CHECK(!checkPercent(nlohmann::json{ { "volume", 250 } }, "volume", 200.0f, res2));
    CHECK(!checkPercent(nlohmann::json{ { "volume", -1 } }, "volume", 200.0f, res2));
}

TEST_CASE("config: a port outside 0 to 65535 is refused, not cut to fit")
{
    using nlohmann::json;
    CHECK(configPort(json::object(), 8850) == 8850);
    CHECK(configPort(json{ { "controlPort", 0 } }, 8850) == 0); // the API switched off on purpose
    CHECK(configPort(json{ { "controlPort", 65535 } }, 8850) == 65535);
    for (const json& wrong : { json(65536), json(-1), json(18446744073709551615ull), json(8850.5), json(true),
                               json("8850"), json(nullptr) }) {
        bool refused = false;
        try {
            configPort(json{ { "controlPort", wrong } }, 8850);
        } catch (const std::exception&) {
            refused = true;
        }
        CHECK(refused);
    }
}
