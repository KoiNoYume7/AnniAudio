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

// AppPaths: where the user's files are.

#include "UnitTest.hpp"

#include "AppPaths.hpp"

#include <windows.h>

#include <filesystem>

namespace fs = std::filesystem;
using namespace anniaudio::app;

TEST_CASE("paths: environment overrides win")
{
    const fs::path base = "C:/somewhere";
    SetEnvironmentVariableW(L"ANNIAUDIO_CONFIG_DIR", (base / "cfg").wstring().c_str());
    SetEnvironmentVariableW(L"ANNIAUDIO_DATA_DIR", (base / "data").wstring().c_str());
    CHECK(defaultMixerConfig() == base / "cfg" / "mixers" / "main.json");
    CHECK(defaultLogFile() == base / "data" / "logs" / "mixer.log");
    SetEnvironmentVariableW(L"ANNIAUDIO_CONFIG_DIR", nullptr);
    SetEnvironmentVariableW(L"ANNIAUDIO_DATA_DIR", nullptr);
    CHECK(configDir().filename() == "AnniAudio");
    CHECK(dataDir().filename() == "AnniAudio");
}

TEST_CASE("paths: example configs autosave to the user's main.json")
{
    CHECK(autosavePathFor("C:/repo/config/mixers/default.json") == defaultMixerConfig());
    CHECK(autosavePathFor("C:/repo/config/mixers/main.json") == fs::path("C:/repo/config/mixers/main.json"));
    CHECK(autosavePathFor("C:/tmp/sandbox/default.json") == fs::path("C:/tmp/sandbox/default.json"));
}
