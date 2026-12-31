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

#include "UnitTest.hpp"

#include "safe_file.hpp"

#include <windows.h>

#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>

using namespace anniaudio::core;
namespace fs = std::filesystem;

namespace {

struct Folder {
    // With an umlaut, as in many user names.
    fs::path path =
        fs::temp_directory_path() / (L"anniaudio-s\u00e4fe-" + std::to_wstring(GetCurrentProcessId()));
    Folder() { fs::create_directories(path); }
    ~Folder()
    {
        std::error_code ec;
        fs::remove_all(path, ec);
    }
};

std::string read(const fs::path& p)
{
    std::ifstream f(p, std::ios::binary);
    return { std::istreambuf_iterator<char>(f), {} };
}

} // namespace

TEST_CASE("safe file: the new text replaces the old one and nothing is left over")
{
    Folder dir;
    const fs::path file = dir.path / "main.json";
    CHECK(writeFileSafely(file, "old"));
    const std::string big(3'000'000, 'x'); // more than one write
    CHECK(writeFileSafely(file, big));
    CHECK(read(file) == big);
    CHECK(writeFileSafely(file, "")); // shorter than before
    CHECK(read(file).empty());
    CHECK(std::distance(fs::directory_iterator(dir.path), {}) == 1);
}

TEST_CASE("safe file: a copy is kept only when asked for")
{
    Folder dir;
    const fs::path file = dir.path / "main.json";
    const fs::path backup = dir.path / "main.json.bak";
    CHECK(writeFileSafely(file, "one"));
    CHECK(!fs::exists(backup));
    SafeWriteOptions keep;
    keep.keepBackup = true;
    CHECK(writeFileSafely(file, "two", nullptr, keep));
    CHECK(read(backup) == "two");
}

TEST_CASE("safe file: when the file cannot be replaced the old one stays and the reason is told")
{
    Folder dir;
    const fs::path file = dir.path / "main.json";
    CHECK(writeFileSafely(file, "old"));
    std::string why;
    {
        // Another program has it open and lets nobody replace it.
        HANDLE held =
            CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
        CHECK(held != INVALID_HANDLE_VALUE);
        CHECK(!writeFileSafely(file, "new", &why));
        CloseHandle(held);
    }
    CHECK(why.find("main.json") != std::string::npos);
    CHECK(read(file) == "old");
    CHECK(!fs::exists(dir.path / "main.json.tmp"));
    CHECK(!writeFileSafely(dir.path / "no such folder" / "main.json", "new", &why));
}
