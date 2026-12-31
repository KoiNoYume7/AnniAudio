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

// Where the engine keeps the user's data. Nothing is written next to the code:
//
//   config  %APPDATA%\AnniAudio          mixers\main.json, scenes\, hotkeys.json
//   data    %LOCALAPPDATA%\AnniAudio     logs\mixer.log, state\, crashes\
//
// ANNIAUDIO_CONFIG_DIR and ANNIAUDIO_DATA_DIR override both (tests, portable
// setups). Versions before 0.4.0 kept the config inside the repository
// (config\mixers\main.json); migrateLegacyConfig() copies it over once.

#pragma once

#include <filesystem>
#include <string>
#include <vector>

namespace anniaudio::app {

namespace fs = std::filesystem;

fs::path configDir();
fs::path dataDir();

fs::path defaultMixerConfig(); // <config>\mixers\main.json
fs::path defaultLogFile();     // <data>\logs\mixer.log
fs::path crashDir();           // <data>\crashes

// The mixer config an explicit path resolves to when it names one of the
// read-only example configs shipped in the repository: those are templates,
// so changes are autosaved to the user's main.json instead.
fs::path autosavePathFor(const fs::path& configPath);

struct MigrationResult {
    bool migrated = false;
    fs::path from;                   // legacy config directory that was copied
    std::vector<std::string> copied; // relative paths copied
    std::string error;               // non-empty if something failed
};

// If <configDir>\mixers\main.json does not exist yet, copy the pre-0.4.0
// repository config (mixers\main.json, scenes\, hotkeys.json) from
// legacyConfigDir. The originals are left untouched. Does nothing when the new
// config already exists or there is nothing to migrate.
MigrationResult migrateLegacyConfig(const fs::path& legacyConfigDir, const fs::path& newConfigDir);

// The repository's config\ directory when the engine runs from a build tree
// (<repo>\build\bin\<Config>\anniaudio-engine.exe) or ANNI_ROOT is set; empty
// otherwise (an installed engine has no legacy config).
fs::path legacyRepoConfigDir();

// The repository's starter app rules (config\app-rules.json) in a build tree
// or under ANNI_ROOT; empty when there is none (an installed engine).
fs::path appRulesTemplate();

} // namespace anniaudio::app
