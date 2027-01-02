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

// The mixer subcommand: load the config, run the matrix, the control API and
// global hotkeys until Ctrl+C, console close, POST /api/shutdown or 'q'.

#include "Commands.hpp"
#include "AppPaths.hpp"

#include "ApiAccess.hpp"
#include "AudioMixerMatrix.hpp"
#include "MixerControlServer.hpp"
#include "config_port.hpp"
#include "test_devices.hpp"
#include "audio_utils.hpp"
#include "global_hotkeys.hpp"
#include "crash_report.hpp"
#include "log.hpp"
#include "safe_file.hpp"

#include <windows.h>

#include <cctype>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <nlohmann/json.hpp>

using namespace anniaudio::core;

namespace anniaudio::app {

namespace {

// Interactive commands (v/m) address groups by their 1-based position in the
// most recent listing, for convenience at a terminal. That position is
// resolved to the group's real GroupId right here, at the moment the command
// is typed -- it is not held onto, so it can't go stale like a GUI holding a
// raw index across multiple actions would.
void printMixerHelp(AudioMixerMatrix& matrix)
{
    auto state = matrix.snapshot();
    std::printf("\n[mixer] Controls:\n");
    std::printf("  v <group> <0-200>   set group volume\n");
    std::printf("  m <group>           toggle group mute\n");
    std::printf("  o <output>          select output for master +/-\n");
    std::printf("  + / -               master volume +/- 5%% on selected output\n");
    std::printf("  ?                   print this help\n");
    std::printf("  q                   quit\n\n");

    std::printf("[mixer] Outputs:\n");
    int oidx = 1;
    for (const auto& out : state.outputs) {
        std::printf("  [%d] %-20s (master %.0f%%)\n", oidx++, out.name.c_str(), out.master);
    }

    std::printf("\n[mixer] Groups:\n");
    for (size_t i = 0; i < state.groups.size(); ++i) {
        const auto& g = state.groups[i];
        std::printf("  [%zu] %-20s  %3.0f%%  %s\n", i + 1, g.name.c_str(), g.volume, g.muted ? "MUTED" : "");
        std::printf("      inputs:  ");
        for (auto iid : g.inputIds) {
            for (const auto& in : state.inputs) {
                if (in.id == iid) {
                    std::printf("%s ", in.name.c_str());
                    break;
                }
            }
        }
        std::printf("\n      outputs: ");
        for (const auto& on : g.outputIds) std::printf("%s ", on.c_str());
        std::printf("\n");
    }
}

// Set by Ctrl+C / console close / POST /api/shutdown / 'q'; main thread waits on it.
HANDLE g_shutdownEvent = nullptr;

BOOL WINAPI consoleCtrlHandler(DWORD type)
{
    switch (type) {
    case CTRL_C_EVENT:
    case CTRL_BREAK_EVENT:
    case CTRL_CLOSE_EVENT:
    case CTRL_LOGOFF_EVENT:
    case CTRL_SHUTDOWN_EVENT:
        if (g_shutdownEvent) SetEvent(g_shutdownEvent);
        // For close/logoff/shutdown Windows kills the process when this returns,
        // so give the main thread a moment to flush autosave and release devices.
        if (type != CTRL_C_EVENT && type != CTRL_BREAK_EVENT) Sleep(3000);
        return TRUE;
    default:
        return FALSE;
    }
}

void runHotkeyAction(AudioMixerMatrix& matrix, const HotkeyConfig& cfg)
{
    auto snap = matrix.snapshot();
    if (cfg.action == "toggle_group_mute" || cfg.action == "mute_group") {
        for (const auto& g : snap.groups) {
            if (g.name == cfg.group) {
                matrix.setGroupMuted(g.id, !g.muted);
                return;
            }
        }
    } else if (cfg.action == "nudge_group_volume") {
        for (const auto& g : snap.groups) {
            if (g.name == cfg.group) {
                matrix.setGroupVolume(g.id, g.volume + cfg.delta);
                return;
            }
        }
    } else if (cfg.action == "toggle_output_mute" || cfg.action == "mute_output") {
        for (const auto& o : snap.outputs) {
            if (o.name == cfg.output) {
                matrix.setOutputMuted(o.name, !o.muted);
                return;
            }
        }
    } else if (cfg.action == "nudge_output_volume") {
        for (const auto& o : snap.outputs) {
            if (o.name == cfg.output) {
                matrix.setOutputMasterVolume(o.name, o.master + cfg.delta);
                return;
            }
        }
    } else if (cfg.action == "nudge_input_azimuth") {
        for (const auto& in : snap.inputs) {
            if (in.name == cfg.input) {
                // Round and round stays within -180..180, as the API wants it.
                matrix.setInputDirection(in.id, std::remainder(in.azimuth + cfg.delta, 360.0f), in.elevation);
                return;
            }
        }
    } else if (cfg.action == "set_input_direction") {
        for (const auto& in : snap.inputs) {
            if (in.name == cfg.input) {
                matrix.setInputDirection(in.id, static_cast<float>(cfg.delta), in.elevation);
                return;
            }
        }
    }
    ANNI_LOGW("hotkeys", "action '%s' matched nothing (group '%s', output '%s', input '%s')",
              cfg.action.c_str(), cfg.group.c_str(), cfg.output.c_str(), cfg.input.c_str());
}

// Interactive console commands. Returns false when the user asked to quit.
bool handleConsoleCommand(AudioMixerMatrix& matrix, const std::string& line, std::string& selectedOutput)
{
    size_t pos = line.find_first_not_of(" \t\r\n");
    if (pos == std::string::npos) return true;
    std::string a = line.substr(pos);
    char cmdChar = static_cast<char>(std::tolower(static_cast<unsigned char>(a[0])));

    if (cmdChar == 'q') return false;
    if (cmdChar == '?') {
        printMixerHelp(matrix);
        return true;
    }

    if (cmdChar == 'o') {
        auto snap = matrix.snapshot();
        std::stringstream ss(a.substr(1));
        int idx = 0;
        ss >> idx;
        if (idx < 1 || idx > static_cast<int>(snap.outputs.size())) {
            std::printf("[mixer] Output index must be between 1 and %zu\n", snap.outputs.size());
        } else {
            selectedOutput = snap.outputs[idx - 1].name;
            std::printf("[mixer] Selected output: %s\n", selectedOutput.c_str());
        }
        return true;
    }

    if (cmdChar == '+' || cmdChar == '=' || cmdChar == '-') {
        if (selectedOutput.empty()) {
            std::printf("[mixer] No output selected (use 'o <n>')\n");
            return true;
        }
        float step = (cmdChar == '-') ? -5.0f : 5.0f;
        matrix.setOutputMasterVolume(selectedOutput, matrix.outputMasterVolume(selectedOutput) + step);
        std::printf("[mixer] %s master: %.0f%%\n", selectedOutput.c_str(),
                    matrix.outputMasterVolume(selectedOutput));
        return true;
    }

    if (cmdChar == 'm' || cmdChar == 'v') {
        auto snap = matrix.snapshot();
        std::stringstream ss(a.substr(1));
        int idx = 0;
        ss >> idx;
        if (idx < 1 || static_cast<size_t>(idx) > snap.groups.size()) {
            std::printf("[mixer] Group index must be between 1 and %zu\n", snap.groups.size());
            return true;
        }
        const auto& target = snap.groups[idx - 1];
        if (cmdChar == 'm') {
            bool mute = !target.muted;
            matrix.setGroupMuted(target.id, mute);
            std::printf("[mixer] [%d] %s\n", idx, mute ? "MUTED" : "unmuted");
        } else {
            int volInt = 0;
            ss >> volInt;
            matrix.setGroupVolume(target.id, static_cast<float>(volInt));
            std::printf("[mixer] [%d] volume %.0f%%\n", idx, matrix.snapshot().groups[idx - 1].volume);
        }
        return true;
    }

    std::printf("[mixer] Unknown command: %s (try ?)\n", a.c_str());
    return true;
}

// The user's main.json, created empty on the first run. Returns "" (after
// logging) if that does not work.
std::string prepareDefaultConfig()
{
    const auto target = defaultMixerConfig();
    std::error_code ec;
    if (!std::filesystem::exists(target, ec)) {
        std::filesystem::create_directories(target.parent_path(), ec);
        const nlohmann::json empty{ { "controlPort", 8850 },
                                    { "inputs", nlohmann::json::array() },
                                    { "groups", nlohmann::json::array() },
                                    { "outputs", nlohmann::json::array() } };
        std::string why;
        if (!writeFileSafely(target, empty.dump(2) + "\n", &why)) {
            ANNI_LOGE("mixer", "%s", why.c_str());
            return {};
        }
        ANNI_LOGI("mixer", "created an empty mixer config at '%s'", target.string().c_str());
    }
    return target.string();
}

// Reads a config file as a JSON object; false with the reason when it cannot.
bool readConfigJson(const std::filesystem::path& path, nlohmann::json& j, std::string& why)
{
    std::ifstream f(path, std::ios::binary);
    if (!f) {
        why = "it cannot be opened";
        return false;
    }
    try {
        f >> j;
    } catch (const std::exception& e) {
        why = e.what();
        return false;
    }
    if (!j.is_object()) {
        why = "it is not a JSON object";
        return false;
    }
    return true;
}

// The engine's own config (the file it autosaves to) that is not readable
// JSON is kept as <file>.unreadable.json and replaced by the last good copy
// the autosave kept (<file>.bak), else by an empty mixer, so the engine still
// starts: refusing it stopped the engine at every start, under the watchdog
// again and again, with no audio and no API to see why. Returns false only
// when the file cannot be kept (then it is left alone and the engine stops).
bool recoverConfig(const std::filesystem::path& file, nlohmann::json& j, const std::string& why,
                   std::string& problem)
{
    namespace fs = std::filesystem;
    std::error_code ec;
    fs::path kept = file;
    kept += ".unreadable.json";
    fs::path backup = file;
    backup += ".bak";
    if (!fs::copy_file(file, kept, fs::copy_options::overwrite_existing, ec)) {
        ANNI_LOGE("mixer", "config '%s' cannot be read (%s) and cannot be kept aside (%s)",
                  file.string().c_str(), why.c_str(), ec.message().c_str());
        return false;
    }
    std::string backupWhy;
    std::string from = "the last good copy '" + backup.string() + "'";
    if (!readConfigJson(backup, j, backupWhy)) {
        j = nlohmann::json{ { "inputs", nlohmann::json::array() },
                            { "groups", nlohmann::json::array() },
                            { "outputs", nlohmann::json::array() } };
        from = "an empty mixer (no good copy: " + backupWhy + ")";
    }
    std::string writeWhy;
    if (!writeFileSafely(file, j.dump(2) + "\n", &writeWhy)) {
        ANNI_LOGE("mixer", "config '%s' cannot be read (%s) and cannot be replaced (%s)",
                  file.string().c_str(), why.c_str(), writeWhy.c_str());
        return false;
    }
    problem = "the config could not be read (" + why + "); it was kept as '" + kept.string() +
              "' and the mixer started from " + from;
    ANNI_LOGE("mixer", "%s", problem.c_str());
    return true;
}

} // namespace

int runMixer(const MixerOptions& opt)
{
    const std::string logPath = opt.logFile.value_or(defaultLogFile().string());
    if (!logPath.empty()) {
        std::error_code ec;
        std::filesystem::create_directories(std::filesystem::path(logPath).parent_path(), ec);
    }
    anniaudio::log::init(logPath, opt.consoleLevel);
    struct LogGuard {
        ~LogGuard() { anniaudio::log::shutdown(); }
    } logGuard;

    crash::install(crashDir(), "mixer", ANNI_VERSION_STR);
    if (const auto last = crash::previous())
        ANNI_LOGI("mixer", "the newest crash report is '%s' (%s)", last->file.string().c_str(),
                  last->what.c_str());

    const std::string configPath = opt.configPath.empty() ? prepareDefaultConfig() : opt.configPath;
    if (configPath.empty()) return 1;

    ANNI_LOGI("mixer", "AnniAudio %s starting (pid %lu, config '%s')", ANNI_VERSION_STR,
              GetCurrentProcessId(), configPath.c_str());
    if (!logPath.empty()) ANNI_LOGI("mixer", "logging to '%s'", logPath.c_str());

    const std::string autosavePath = autosavePathFor(utf8Path(configPath)).string();
    nlohmann::json j;
    std::string configProblem;
    {
        std::string why;
        std::error_code ec;
        if (!std::filesystem::is_regular_file(utf8Path(configPath), ec)) {
            ANNI_LOGE("mixer", "cannot open config '%s'", configPath.c_str());
            return 1;
        }
        if (!readConfigJson(utf8Path(configPath), j, why)) {
            // An example config is only read, never written: nothing to recover into.
            if (autosavePath != configPath) {
                ANNI_LOGE("mixer", "config '%s' is not valid JSON: %s", configPath.c_str(), why.c_str());
                return 1;
            }
            if (!recoverConfig(utf8Path(configPath), j, why, configProblem)) return 1;
        }
    }

    uint16_t controlPort = 8850;
    std::string bindAddress = "127.0.0.1";
    std::string apiKey;
    std::vector<std::string> allowedOrigins;
    // Each on its own: a field of the wrong type is skipped (load() warns) and
    // must not take the API key after it along.
    auto read = [&j](const char* key, auto& value) {
        try {
            value = j.value(key, value);
        } catch (const std::exception&) {
        }
    };
    try {
        controlPort = configPort(j, controlPort);
    } catch (const std::exception&) {
    }
    read("bindAddress", bindAddress);
    read("apiKey", apiKey);
    read("allowedOrigins", allowedOrigins);
    if (opt.port) controlPort = *opt.port;
    if (bindAddress.empty()) bindAddress = "127.0.0.1";
    if (opt.apiKey) apiKey = *opt.apiKey;
    std::string addressProblem;
    if (apiKey.empty() && !api::isLoopbackAddress(bindAddress)) {
        // Everyone on the network could use it. This PC keeps its API, so the
        // sound and the TUI go on as usual.
        addressProblem = "bindAddress " + bindAddress +
                         " opens the control API to the network but no apiKey is set: it listens on this PC "
                         "only until there is one";
        ANNI_LOGE("mixer", "%s", addressProblem.c_str());
        bindAddress = "127.0.0.1";
    } else if (controlPort != 0 && !api::canListenOn(bindAddress)) {
        // It used to end as "port in use", and the watchdog tried again without end.
        addressProblem = "bindAddress " + bindAddress +
                         " is not an address of this PC, or its network is not connected: the control API "
                         "listens on this PC only until the engine is started again";
        ANNI_LOGE("mixer", "%s", addressProblem.c_str());
        bindAddress = "127.0.0.1";
    }

    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE) {
        ANNI_LOGE("mixer", "CoInitializeEx failed 0x%08X", (unsigned)hr);
        return 1;
    }

    g_shutdownEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    SetConsoleCtrlHandler(consoleCtrlHandler, TRUE);

    if (autosavePath != configPath) {
        ANNI_LOGI("mixer", "'%s' is an example config; autosaving to '%s'", configPath.c_str(),
                  autosavePath.c_str());
        // On a first run the folder is not there yet, and every save would fail.
        std::error_code ec;
        std::filesystem::create_directories(utf8Path(autosavePath).parent_path(), ec);
    }
    {
        if (opt.testDevices) {
            testdevices::enable();
            ANNI_LOGW("mixer", "using test devices only, no real ones (--test-devices)");
        }
        AudioMixerMatrix matrix;
        // Before load(), so a sandbox never touches a device's Windows volume.
        matrix.setWindowsVolumeEnabled(opt.windowsVolume);
        if (!opt.windowsVolume) ANNI_LOGI("mixer", "outputs keep their own volume (--no-windows-volume)");
        matrix.setTestHooksEnabled(opt.testHooks);
        matrix.setDefaultChangesAllowed(opt.defaultChanges);
        if (!opt.defaultChanges)
            ANNI_LOGI("mixer", "Windows default devices are left alone (--no-default-changes)");
        if (opt.testHooks) ANNI_LOGW("mixer", "test hooks are on (--test-hooks): for tests only");

        // The port first, before any device opens: when another engine (or
        // another program) has it, this one stops here instead of playing a
        // second time with no API to reach it.
        std::unique_ptr<MixerControlServer> controlServer;
        if (controlPort != 0) {
            controlServer = std::make_unique<MixerControlServer>(matrix);
            controlServer->setAutosavePath(autosavePath);
            controlServer->setAllowedOrigins(allowedOrigins);
            controlServer->setServerInfo(ANNI_VERSION_STR, logPath);
            controlServer->setShutdownHandler([] {
                if (g_shutdownEvent) SetEvent(g_shutdownEvent);
            });
            if (!controlServer->bind(controlPort, bindAddress, apiKey)) {
                ANNI_LOGE("mixer",
                          "port %u on %s is in use (is AnniAudio already running?); stopping without "
                          "opening any device",
                          controlPort, bindAddress.c_str());
                controlServer.reset();
                CoUninitialize();
                return kExitPortInUse;
            }
        }

        if (!matrix.load(configPath)) {
            ANNI_LOGE("mixer", "failed to load config '%s'", configPath.c_str());
            controlServer.reset();
            CoUninitialize();
            return 1;
        }
        if (!configProblem.empty()) matrix.reportProblem(configProblem);
        if (!addressProblem.empty()) matrix.reportProblem(addressProblem);
        // Set after load() so loading never triggers a write of the file it read.
        matrix.setAutosavePath(autosavePath);
        matrix.setAppRulesPaths((configDir() / "app-rules.json").string(), appRulesTemplate().string());
        matrix.setControlPort(controlPort);

        {
            auto snap = matrix.snapshot();
            for (const auto& in : snap.inputs) {
                if (in.status == "error")
                    ANNI_LOGW("mixer", "input '%s' unavailable: %s", in.name.c_str(), in.error.c_str());
            }
            ANNI_LOGI("mixer", "loaded %zu input(s), %zu group(s), %zu output(s)", snap.inputs.size(),
                      snap.groups.size(), snap.outputs.size());
        }

        if (controlServer) {
            controlServer->serve();
            ANNI_LOGI("mixer", "control API listening on http://%s:%u", bindAddress.c_str(), controlPort);
        }

        // Optional global hotkeys: hotkeys.json in the config root, next to
        // the mixers\ directory that holds the mixer config.
        std::unique_ptr<GlobalHotkeys> hotkeys;
        {
            std::filesystem::path p = utf8Path(autosavePath);
            auto hotkeyPath = (p.parent_path().parent_path() / "hotkeys.json").string();
            hotkeys = std::make_unique<GlobalHotkeys>();
            if (hotkeys->load(hotkeyPath) &&
                hotkeys->start([&matrix](const HotkeyConfig& cfg) { runHotkeyAction(matrix, cfg); })) {
                ANNI_LOGI("mixer", "global hotkeys loaded from %s", hotkeyPath.c_str());
            } else {
                hotkeys.reset();
            }
        }

        // Interactive commands on stdin. When stdin closes (piped, detached,
        // started by a tool) the mixer keeps running; it stops on Ctrl+C,
        // console close, POST /api/shutdown or 'q'.
        if (!opt.headless) {
            std::printf("[mixer] Running. Commands: v <group> <vol>, m <group>, o <out>, +/=, -, ?, q\n");
            printMixerHelp(matrix);
            std::thread([&matrix] {
                auto state = matrix.snapshot();
                std::string selectedOutput = state.outputs.empty() ? "" : state.outputs[0].name;
                std::string line;
                while (std::getline(std::cin, line)) {
                    if (!handleConsoleCommand(matrix, line, selectedOutput)) {
                        SetEvent(g_shutdownEvent);
                        return;
                    }
                }
                ANNI_LOGI("mixer", "stdin closed; running headless until Ctrl+C or POST /api/shutdown");
            }).detach();
        } else {
            ANNI_LOGI("mixer", "running headless; stop with Ctrl+C or POST /api/shutdown");
        }

        WaitForSingleObject(g_shutdownEvent, INFINITE);

        ANNI_LOGI("mixer", "stopping");
        if (controlServer) controlServer->stop();
        if (hotkeys) hotkeys->stop();
        matrix.flushAutosave();
        matrix.stop();
    } // matrix destroyed here, releasing all devices
    CoUninitialize();
    ANNI_LOGI("mixer", "stopped");
    return 0;
}

void printMixerUsage()
{
    std::fputs("Usage: mixer [config.json] [options]\n"
               "  config.json           default: %APPDATA%\\AnniAudio\\mixers\\main.json\n"
               "  --port, -p <n>        control API port (overrides controlPort in the config)\n"
               "  --api-key <key>       require X-API-Key on every request\n"
               "  --log-file <path>     log file (default %LOCALAPPDATA%\\AnniAudio\\logs\\mixer.log; \"\" "
               "disables)\n"
               "  --log-level <level>   console level: debug, info, warn, error (default info)\n"
               "  --headless            ignore stdin; stop via Ctrl+C or POST /api/shutdown\n"
               "  --no-windows-volume   outputs keep their own volume instead of following the\n"
               "                        device's Windows volume (test and sandbox mixers)\n"
               "  --no-default-changes  never change the Windows default devices (test and\n"
               "                        sandbox mixers)\n"
               "  --test-hooks          enable POST /api/test/* (fault injection for the tests)\n"
               "  --test-devices        use test devices instead of real ones; includes --test-hooks\n",
               stderr);
}

} // namespace anniaudio::app
