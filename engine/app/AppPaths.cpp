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

#include "AppPaths.hpp"

#include <windows.h>

#include <system_error>

namespace anniaudio::app {

namespace {

constexpr const wchar_t* kAppName = L"AnniAudio";

fs::path envPath(const wchar_t* name)
{
    wchar_t buf[MAX_PATH * 2];
    DWORD n = GetEnvironmentVariableW(name, buf, static_cast<DWORD>(std::size(buf)));
    if (n == 0 || n >= std::size(buf)) return {};
    return fs::path(buf);
}

fs::path knownBase(const wchar_t* envName, const wchar_t* fallbackSub)
{
    fs::path base = envPath(envName);
    if (!base.empty()) return base;
    fs::path home = envPath(L"USERPROFILE");
    return home.empty() ? fs::current_path() : home / fallbackSub;
}

} // namespace

fs::path configDir()
{
    fs::path over = envPath(L"ANNIAUDIO_CONFIG_DIR");
    if (!over.empty()) return over;
    return knownBase(L"APPDATA", L"AppData\\Roaming") / kAppName;
}

fs::path dataDir()
{
    fs::path over = envPath(L"ANNIAUDIO_DATA_DIR");
    if (!over.empty()) return over;
    return knownBase(L"LOCALAPPDATA", L"AppData\\Local") / kAppName;
}

fs::path defaultMixerConfig()
{
    return configDir() / "mixers" / "main.json";
}
fs::path defaultLogFile()
{
    return dataDir() / "logs" / "mixer.log";
}

fs::path crashDir()
{
    return dataDir() / "crashes";
}

fs::path autosavePathFor(const fs::path& configPath)
{
    const auto name = configPath.filename().string();
    const bool inRepoConfig = configPath.parent_path().filename() == "mixers" &&
                              configPath.parent_path().parent_path().filename() == "config";
    if (name == "default.json" && inRepoConfig) return defaultMixerConfig();
    return configPath;
}

fs::path appRulesTemplate()
{
    std::error_code ec;
    fs::path root = envPath(L"ANNI_ROOT");
    if (root.empty()) {
        wchar_t exe[MAX_PATH * 2];
        DWORD n = GetModuleFileNameW(nullptr, exe, static_cast<DWORD>(std::size(exe)));
        if (n == 0 || n >= std::size(exe)) return {};
        root = fs::path(exe).parent_path().parent_path().parent_path().parent_path();
    }
    fs::path rules = root / "config" / "app-rules.json";
    if (fs::exists(rules, ec) && fs::exists(root / "VERSION", ec)) return rules;
    return {};
}

} // namespace anniaudio::app
