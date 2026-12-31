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

// anniaudio-engine: entry point and command-line parsing.

#include "Commands.hpp"

#include <windows.h>

#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <string>

using namespace anniaudio::app;

namespace {

// "anniaudio-engine.exe", not the full path it was started from.
std::string programName(const char* argv0)
{
    return std::filesystem::path(argv0).filename().string();
}

void printUsage(const char* argv0)
{
    const std::string name = programName(argv0);
    const char* prog = name.c_str();
    std::printf("AnniAudio engine %s\n", ANNI_VERSION_STR);
    std::printf("Usage:\n");
    std::printf("  %s list                            List all audio endpoints, marking AnniAudio cables\n",
                prog);
    std::printf(
        "  %s mixer [config.json] [options]   Run the mixer and its control API (see 'mixer --help')\n",
        prog);
    std::printf("  %s watch [config.json] [options]   Run the mixer and restart it if it fails (see 'watch "
                "--help')\n",
                prog);
    std::printf("  %s midi [list|<device-hint>]       List MIDI inputs or monitor messages\n", prog);
    std::printf("  %s default <render_device>         Set default playback device to the matching endpoint\n",
                prog);
    std::printf("\nMixer commands while running: v <group> <0-200>, m <group>, o <output>, +/=, -, ?, q.\n");
    std::printf("\nExamples:\n");
    std::printf("  %s list\n", prog);
    std::printf("  %s mixer\n", prog);
    std::printf("  %s mixer my-test.json --port 8851 --headless\n", prog);
    std::printf("  %s midi list\n", prog);
    std::printf("  %s midi Loupedeck\n", prog);
    std::printf("  %s default \"Speakers\"\n", prog);
    std::printf("\nOptions: --version, --help\n");
}

} // namespace

int main(int argc, char* argv[])
{
    // Console output is UTF-8 (device names contain characters like (R) and umlauts).
    SetConsoleOutputCP(CP_UTF8);

    if (argc < 2) {
        printUsage(argv[0]);
        return 1;
    }

    std::string cmd = argv[1];
    for (auto& c : cmd) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));

    if (cmd == "--version" || cmd == "-v" || cmd == "version") {
        std::printf("AnniAudio engine %s\n", ANNI_VERSION_STR);
        return 0;
    } else if (cmd == "--help" || cmd == "-h" || cmd == "help") {
        printUsage(argv[0]);
        return 0;
    } else if (cmd == "list") {
        return runList();
    } else if (cmd == "mixer") {
        MixerOptions opt;
        for (int i = 2; i < argc; ++i) {
            std::string a = argv[i];
            std::string al;
            al.reserve(a.size());
            for (char ch : a) al.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(ch))));
            auto needValue = [&](const char* what) -> const char* {
                if (i + 1 >= argc) {
                    std::fprintf(stderr, "Expected %s after %s\n", what, a.c_str());
                    return nullptr;
                }
                return argv[++i];
            };
            if (al == "--port" || al == "-p") {
                const char* v = needValue("a port number");
                if (!v) return 1;
                int p = std::atoi(v);
                if (p < 0 || p > 65535) {
                    std::fprintf(stderr, "Port must be 0-65535\n");
                    return 1;
                }
                opt.port = static_cast<uint16_t>(p);
            } else if (al == "--api-key") {
                const char* v = needValue("an API key");
                if (!v) return 1;
                opt.apiKey = v;
            } else if (al == "--log-file") {
                const char* v = needValue("a path");
                if (!v) return 1;
                opt.logFile = v;
            } else if (al == "--log-level") {
                const char* v = needValue("a level");
                if (!v) return 1;
                if (!anniaudio::log::parseLevel(v, opt.consoleLevel)) {
                    std::fprintf(stderr, "Log level must be debug, info, warn or error\n");
                    return 1;
                }
            } else if (al == "--help" || al == "-h") {
                printMixerUsage();
                return 0;
            } else if (al == "--headless") {
                opt.headless = true;
            } else if (al == "--no-windows-volume") {
                opt.windowsVolume = false;
            } else if (al == "--no-default-changes") {
                opt.defaultChanges = false;
            } else if (al == "--test-hooks") {
                opt.testHooks = true;
            } else if (al == "--test-devices") {
                opt.testDevices = opt.testHooks = true;
            } else if (!al.empty() && al[0] == '-') {
                std::fprintf(stderr, "Unknown option: %s\n", a.c_str());
                printMixerUsage();
                return 1;
            } else {
                if (!opt.configPath.empty()) {
                    printMixerUsage();
                    return 1;
                }
                opt.configPath = a;
            }
        }
        return runMixer(opt);
    } else if (cmd == "watch") {
        WatchOptions opt;
        bool headless = false;
        for (int i = 2; i < argc; ++i) {
            std::string a = argv[i];
            std::string al;
            for (char ch : a) al.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(ch))));
            const bool hasValue = i + 1 < argc;
            if (al == "--help" || al == "-h") {
                printWatchUsage();
                return 0;
            } else if (al == "--no-fallback") {
                opt.fallback = false;
            } else if (al == "--watch-log") {
                if (!hasValue) {
                    std::fprintf(stderr, "Expected a path after %s\n", a.c_str());
                    return 1;
                }
                opt.logFile = argv[++i];
            } else if ((al == "--port" || al == "-p" || al == "--api-key" || al == "--log-level") &&
                       hasValue) {
                const std::string v = argv[++i];
                if (al == "--api-key") {
                    opt.apiKey = v;
                } else if (al == "--log-level") {
                    if (!anniaudio::log::parseLevel(v, opt.consoleLevel)) {
                        std::fprintf(stderr, "Log level must be debug, info, warn or error\n");
                        return 1;
                    }
                } else {
                    const int p = std::atoi(v.c_str());
                    if (p <= 0 || p > 65535) {
                        std::fprintf(stderr, "Port must be 1-65535\n");
                        return 1;
                    }
                    opt.port = static_cast<uint16_t>(p);
                }
                opt.mixerArgs.push_back(a);
                opt.mixerArgs.push_back(v);
            } else {
                if (al == "--headless") headless = true;
                if (al == "--test-devices") opt.testDevices = true;
                opt.mixerArgs.push_back(a);
                if (al == "--log-file" && hasValue) {
                    opt.mixerArgs.push_back(argv[++i]);
                } else if (!al.empty() && al[0] != '-' && opt.configPath.empty()) {
                    opt.configPath = a;
                }
            }
        }
        if (!headless) opt.mixerArgs.push_back("--headless");
        return runWatch(opt);
    } else if (cmd == "midi") {
        std::string arg = (argc >= 3) ? argv[2] : "list";
        return runMidi(arg);
    } else if (cmd == "default") {
        if (argc < 3) {
            std::fprintf(stderr, "Usage: default <render_device_name>\n");
            return 1;
        }
        return runDefault(argv[2]);
    } else {
        std::fprintf(stderr, "Unknown command: %s\n", argv[1]);
        printUsage(argv[0]);
        return 1;
    }
}
