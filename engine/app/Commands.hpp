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

// The engine's subcommands (anniaudio-engine <command>).

#pragma once

#include "log.hpp"

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace anniaudio::app {

int runList();                           // list audio endpoints
int runDefault(const std::string& hint); // set the default playback device
int runMidi(const std::string& arg);     // list MIDI inputs or monitor one

struct MixerOptions {
    std::string configPath; // empty: the user's main.json
    std::optional<uint16_t> port;
    std::optional<std::string> apiKey;
    std::optional<std::string> logFile; // "" disables the file
    anniaudio::log::Level consoleLevel = anniaudio::log::Level::Info;
    bool headless = false;      // no interactive stdin commands
    bool windowsVolume = true;  // outputs follow their Windows volume (--no-windows-volume)
    bool testHooks = false;     // POST /api/test/* for the tests (--test-hooks)
    bool testDevices = false;   // devices that exist only in this process (--test-devices)
    bool defaultChanges = true; // may change Windows default devices (--no-default-changes)
};

// runMixer's exit code when the control port is taken (another engine runs):
// it stopped before opening any device.
constexpr int kExitPortInUse = 3;

int runMixer(const MixerOptions& opt);
void printMixerUsage();

// The watchdog (WatchCommand.cpp): runs `mixer <mixerArgs>` and keeps it running.
struct WatchOptions {
    std::vector<std::string> mixerArgs; // passed on, --headless included
    uint16_t port = 8850;               // where the engine answers (--port)
    std::optional<std::string> apiKey;  // --api-key, for its health checks
    std::optional<std::string> logFile; // the watchdog's own log; "" disables the file
    anniaudio::log::Level consoleLevel = anniaudio::log::Level::Info;
    bool fallback = true;     // move cable defaults to a real device while the engine is down
    std::string configPath;   // the engine's config: its API key is in there; empty = main.json
    bool testDevices = false; // --test-devices, for the watchdog's own look at the devices
};

int runWatch(const WatchOptions& opt);
void printWatchUsage();

} // namespace anniaudio::app
