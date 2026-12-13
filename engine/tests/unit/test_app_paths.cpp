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

// AppPaths: data locations and the one-time migration from the repository.

#include "UnitTest.hpp"

#include "AppPaths.hpp"

#include <windows.h>

#include <filesystem>
#include <fstream>
#include <string>

namespace fs = std::filesystem;
using namespace anniaudio::app;

namespace {

struct TempDir {
    fs::path path;
    TempDir()
    {
        path = fs::temp_directory_path() / ("anniaudio-unit-" + std::to_string(GetCurrentProcessId()) + "-" +
                                            std::to_string(GetTickCount64()));
        fs::create_directories(path);
    }
    ~TempDir()
    {
        std::error_code ec;
        fs::remove_all(path, ec);
    }
};

void writeFile(const fs::path& p, const std::string& text)
{
    fs::create_directories(p.parent_path());
    std::ofstream(p) << text;
}

std::string readFile(const fs::path& p)
{
    std::ifstream f(p);
    return std::string(std::istreambuf_iterator<char>(f), {});
}

} // namespace

TEST_CASE("paths: environment overrides win")
{
    TempDir t;
    SetEnvironmentVariableW(L"ANNIAUDIO_CONFIG_DIR", (t.path / "cfg").wstring().c_str());
    SetEnvironmentVariableW(L"ANNIAUDIO_DATA_DIR", (t.path / "data").wstring().c_str());
    CHECK(defaultMixerConfig() == t.path / "cfg" / "mixers" / "main.json");
    CHECK(defaultLogFile() == t.path / "data" / "logs" / "mixer.log");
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

TEST_CASE("migration: copies main.json, hotkeys and scenes, keeps originals")
{
    TempDir t;
    const auto legacy = t.path / "repo" / "config";
    const auto target = t.path / "appdata";
    writeFile(legacy / "mixers" / "main.json", R"({"groups":[]})");
    writeFile(legacy / "mixers" / "default.json", "{}");
    writeFile(legacy / "hotkeys.json", "[]");
    writeFile(legacy / "scenes" / "night.json", "{}");
    writeFile(legacy / "scenes" / "notes.txt", "x");

    auto r = migrateLegacyConfig(legacy, target);
    CHECK(r.migrated);
    CHECK(r.error.empty());
    CHECK(r.copied.size() == 3);
    CHECK(readFile(target / "mixers" / "main.json") == R"({"groups":[]})");
    CHECK(fs::exists(target / "hotkeys.json"));
    CHECK(fs::exists(target / "scenes" / "night.json"));
    CHECK(!fs::exists(target / "scenes" / "notes.txt"));
    CHECK(!fs::exists(target / "mixers" / "default.json"));
    CHECK(fs::exists(legacy / "mixers" / "main.json"));
}

TEST_CASE("migration: never overwrites an existing config")
{
    TempDir t;
    const auto legacy = t.path / "repo" / "config";
    const auto target = t.path / "appdata";
    writeFile(legacy / "mixers" / "main.json", "old");
    writeFile(target / "mixers" / "main.json", "new");

    auto r = migrateLegacyConfig(legacy, target);
    CHECK(!r.migrated);
    CHECK(readFile(target / "mixers" / "main.json") == "new");
}

TEST_CASE("migration: nothing to do without a legacy config")
{
    TempDir t;
    CHECK(!migrateLegacyConfig({}, t.path).migrated);
    CHECK(!migrateLegacyConfig(t.path / "missing", t.path / "target").migrated);
    CHECK(!fs::exists(t.path / "target"));
}
