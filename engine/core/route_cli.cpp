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

#include "AudioMixerMatrix.hpp"
#include "MixerControlServer.hpp"
#include "audio_utils.hpp"
#include "global_hotkeys.hpp"
#include "midi_input.hpp"
#include "log.hpp"

#include <windows.h>
#include <mmdeviceapi.h>
#include <audiopolicy.h>
#include <propidl.h>
#include <functiondiscoverykeys_devpkey.h>

#include <wrl/client.h>
using Microsoft::WRL::ComPtr;
using namespace anniaudio::core;

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <optional>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <nlohmann/json.hpp>

// Undocumented IPolicyConfig used by Windows to switch default endpoints.
// Method order must match the COM vtable.
struct DeviceShareMode { LONG sharedMode; UINT32 dummy[2]; };
MIDL_INTERFACE("f8679f50-850a-41cf-9c72-430f290290c8")
IPolicyConfig : public IUnknown {
public:
    virtual HRESULT STDMETHODCALLTYPE GetMixFormat(LPCWSTR, WAVEFORMATEX**) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetDeviceFormat(LPCWSTR, INT, WAVEFORMATEX**) = 0;
    virtual HRESULT STDMETHODCALLTYPE ResetDeviceFormat(LPCWSTR) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetDeviceFormat(LPCWSTR, WAVEFORMATEX*, WAVEFORMATEX*) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetProcessingPeriod(LPCWSTR, INT, PINT64, PINT64) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetProcessingPeriod(LPCWSTR, PINT64) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetShareMode(LPCWSTR, struct DeviceShareMode*) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetShareMode(LPCWSTR, struct DeviceShareMode*) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetPropertyValue(LPCWSTR, const PROPERTYKEY&, PROPVARIANT*) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetPropertyValue(LPCWSTR, const PROPERTYKEY&, PROPVARIANT) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetDefaultEndpoint(LPCWSTR, ERole) = 0;
};
static const CLSID CLSID_PolicyConfigClient = {
    0x870af99c, 0x171d, 0x4f9e,
    {0xaf, 0x0d, 0xe6, 0x3d, 0xf4, 0x0c, 0x2b, 0xc9}
};

static void printUsage(const char* prog)
{
    std::printf("AnniAudio Routing CLI\n");
    std::printf("Usage:\n");
    std::printf("  %s list                             List all audio endpoints, marking AnniAudio cables\n", prog);
    std::printf("  %s mixer <config.json> [--port <n>] [--api-key <key>] [--log-file <p>] [--log-level <l>] [--headless]  Multi-source mixer with per-group volume/mute (control API on bindAddress:controlPort)\n", prog);
    std::printf("  %s midi [list|<device-hint>]        List MIDI inputs or monitor messages\n", prog);
    std::printf("  %s default <render_device>           Set default playback device to the matching endpoint\n", prog);
    std::printf("\nMixer commands while running: v <group> <0-200>, m <group>, o <output>, +/=, -, ?, q.\n");
    std::printf("\nExamples:\n");
    std::printf("  %s list\n", prog);
    std::printf("  %s mixer config/mixers/default.json\n", prog);
    std::printf("  %s mixer config/mixers/loupedeck.json\n", prog);
    std::printf("  %s midi list\n", prog);
    std::printf("  %s midi Loupedeck\n", prog);
    std::printf("  %s default \"Speakers\"\n", prog);
}

static int cmdList()
{
    EnsureComInitializedOnThisThread();

    ComPtr<IMMDeviceEnumerator> enumerator;
    HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr,
                                  CLSCTX_ALL, IID_PPV_ARGS(&enumerator));
    if (FAILED(hr) || !enumerator) {
        std::fprintf(stderr, "[list] Failed to create device enumerator: 0x%08X\n", (unsigned)hr);
        return 1;
    }

    auto endpoints = enumEndpoints(enumerator.Get());

    std::printf("\n%-4s %-8s %-12s %-30s  %s\n", "#", "Flow", "Type", "Name", "Device ID (truncated)");
    std::printf("--------------------------------------------------------------------------------\n");

    int idx = 0;
    for (const auto& ep : endpoints) {
        const char* flow = ep.isRender ? "RENDER" : "CAPTURE";
        const char* type = ep.isAnniAudio ? "[CABLE]" : "[sys]";
        const char* def  = ep.isDefault ? " (default)" : "";
        std::printf("%-4d %-8s %-12s %-30s%s\n  %s\n\n",
                    idx++, flow, type,
                    (ep.name + def).c_str(),
                    "", // spacer
                    ep.id.c_str());
    }
    std::printf("Found %d endpoint(s)\n", idx);
    return 0;
}

static int cmdDefault(const std::string& hint)
{
    CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);

    ComPtr<IMMDeviceEnumerator> enumerator;
    HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr,
                                  CLSCTX_ALL, IID_PPV_ARGS(&enumerator));
    if (FAILED(hr) || !enumerator) {
        std::fprintf(stderr, "[default] Failed to create device enumerator: 0x%08X\n", (unsigned)hr);
        CoUninitialize();
        return 2;
    }

    auto endpoints = enumEndpoints(enumerator.Get());
    const EndpointInfo* target = nullptr;
    for (const auto& ep : endpoints) {
        if (!ep.isRender) continue;
        if (ep.name.empty() || hint.empty()) continue;
        auto it = std::search(ep.name.begin(), ep.name.end(), hint.begin(), hint.end(),
            [](char a, char b) { return std::tolower((unsigned char)a) == std::tolower((unsigned char)b); });
        if (it != ep.name.end()) { target = &ep; break; }
    }

    if (!target) {
        std::fprintf(stderr, "[default] No render endpoint matches \"%s\"\n", hint.c_str());
        CoUninitialize();
        return 2;
    }

    ComPtr<IPolicyConfig> pc;
    hr = CoCreateInstance(CLSID_PolicyConfigClient, nullptr, CLSCTX_ALL,
                          IID_PPV_ARGS(&pc));
    if (FAILED(hr) || !pc) {
        std::fprintf(stderr, "[default] Failed to create IPolicyConfig: 0x%08X\n", (unsigned)hr);
        CoUninitialize();
        return 3;
    }

    std::wstring id = utf8ToWide(target->id);
    hr = pc->SetDefaultEndpoint(id.c_str(), eConsole);
    if (SUCCEEDED(hr)) hr = pc->SetDefaultEndpoint(id.c_str(), eMultimedia);
    if (SUCCEEDED(hr)) hr = pc->SetDefaultEndpoint(id.c_str(), eCommunications);

    if (FAILED(hr)) {
        std::fprintf(stderr, "[default] SetDefaultEndpoint failed: 0x%08X\n", (unsigned)hr);
        CoUninitialize();
        return 3;
    }

    std::printf("[default] Default playback set to: %s\n", target->name.c_str());
    pc.Reset();          // release COM object before tearing down the apartment
    CoUninitialize();
    return 0;
}

static int cmdMidi(const std::string& arg)
{
    if (arg == "list" || arg.empty()) {
        std::printf("MIDI input devices:\n");
        auto devs = anniaudio::midi::MidiInput::listDevices();
        for (size_t i = 0; i < devs.size(); ++i) {
            std::printf("  %zu: %s\n", i, devs[i].c_str());
        }
        if (arg == "list") return 0;
    }

    std::string hint = arg.empty() ? "Loupedeck" : arg;
    std::printf("[midi] Listening on first device matching '%s'. Press q + Enter to stop.\n", hint.c_str());

    anniaudio::midi::MidiInput midi;
    bool opened = midi.open(hint, [](const anniaudio::midi::MidiMessage& msg) {
        std::printf("[midi] status=0x%02X data1=%3u data2=%3u\n", msg.status, msg.data1, msg.data2);
    });
    if (!opened) return 1;

    std::string line;
    while (std::getline(std::cin, line)) {
        size_t pos = line.find_first_not_of(" \t\r\n");
        if (pos != std::string::npos && std::tolower(static_cast<unsigned char>(line[pos])) == 'q') break;
    }
    return 0;
}

// Interactive commands (v/m) address groups by their 1-based position in the
// most recent listing, for convenience at a terminal. That position is
// resolved to the group's real GroupId right here, at the moment the command
// is typed -- it is not held onto, so it can't go stale like a GUI holding a
// raw index across multiple actions would.
static void printMixerHelp(AudioMixerMatrix& matrix)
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
                if (in.id == iid) { std::printf("%s ", in.name.c_str()); break; }
            }
        }
        std::printf("\n      outputs: ");
        for (const auto& on : g.outputIds) std::printf("%s ", on.c_str());
        std::printf("\n");
    }
}

static std::string autosavePathFor(const std::string& configPath)
{
    std::filesystem::path p(configPath);
    std::string fname = p.filename().string();

    // Committed example configs are read-only templates; runtime state should
    // be written to a user config so the examples stay untouched.
    if (fname == "default.json" || fname == "loupedeck.json" || fname == "test_matrix.json") {
        auto mainPath = p.parent_path() / "main.json";
        ANNI_LOGI("mixer", "loaded example config %s; autosaving to %s",
                  configPath.c_str(), mainPath.string().c_str());
        return mainPath.string();
    }
    return configPath;
}

// <root>/logs/mixer.log for a config at <root>/config/mixers/<name>.json.
static std::string defaultLogPathFor(const std::string& configPath)
{
    std::filesystem::path p(configPath);
    auto root = p.parent_path().parent_path().parent_path();
    return (root / "logs" / "mixer.log").string();
}

struct MixerOptions {
    std::string configPath;
    std::optional<uint16_t> port;
    std::optional<std::string> apiKey;
    std::optional<std::string> logFile;          // "" disables the file
    anniaudio::log::Level consoleLevel = anniaudio::log::Level::Info;
    bool headless = false;                        // no interactive stdin commands
};

// Set by Ctrl+C / console close / POST /api/shutdown / 'q'; main thread waits on it.
static HANDLE g_shutdownEvent = nullptr;

static BOOL WINAPI consoleCtrlHandler(DWORD type)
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

static void runHotkeyAction(AudioMixerMatrix& matrix, const HotkeyConfig& cfg)
{
    auto snap = matrix.snapshot();
    if (cfg.action == "toggle_group_mute" || cfg.action == "mute_group") {
        for (const auto& g : snap.groups) {
            if (g.name == cfg.group) { matrix.setGroupMuted(g.id, !g.muted); return; }
        }
    } else if (cfg.action == "nudge_group_volume") {
        for (const auto& g : snap.groups) {
            if (g.name == cfg.group) { matrix.setGroupVolume(g.id, g.volume + cfg.delta); return; }
        }
    } else if (cfg.action == "toggle_output_mute" || cfg.action == "mute_output") {
        for (const auto& o : snap.outputs) {
            if (o.name == cfg.output) { matrix.setOutputMuted(o.name, !o.muted); return; }
        }
    } else if (cfg.action == "nudge_output_volume") {
        for (const auto& o : snap.outputs) {
            if (o.name == cfg.output) { matrix.setOutputMasterVolume(o.name, o.master + cfg.delta); return; }
        }
    } else if (cfg.action == "nudge_input_azimuth") {
        for (const auto& in : snap.inputs) {
            if (in.name == cfg.input) { matrix.setInputDirection(in.id, in.azimuth + cfg.delta, in.elevation); return; }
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
static bool handleConsoleCommand(AudioMixerMatrix& matrix, const std::string& line, std::string& selectedOutput)
{
    size_t pos = line.find_first_not_of(" \t\r\n");
    if (pos == std::string::npos) return true;
    std::string a = line.substr(pos);
    char cmdChar = static_cast<char>(std::tolower(static_cast<unsigned char>(a[0])));

    if (cmdChar == 'q') return false;
    if (cmdChar == '?') { printMixerHelp(matrix); return true; }

    if (cmdChar == 'o') {
        auto snap = matrix.snapshot();
        std::stringstream ss(a.substr(1));
        int idx = 0; ss >> idx;
        if (idx < 1 || idx > static_cast<int>(snap.outputs.size())) {
            std::printf("[mixer] Output index must be between 1 and %zu\n", snap.outputs.size());
        } else {
            selectedOutput = snap.outputs[idx - 1].name;
            std::printf("[mixer] Selected output: %s\n", selectedOutput.c_str());
        }
        return true;
    }

    if (cmdChar == '+' || cmdChar == '=' || cmdChar == '-') {
        if (selectedOutput.empty()) { std::printf("[mixer] No output selected (use 'o <n>')\n"); return true; }
        float step = (cmdChar == '-') ? -5.0f : 5.0f;
        matrix.setOutputMasterVolume(selectedOutput, matrix.outputMasterVolume(selectedOutput) + step);
        std::printf("[mixer] %s master: %.0f%%\n", selectedOutput.c_str(), matrix.outputMasterVolume(selectedOutput));
        return true;
    }

    if (cmdChar == 'm' || cmdChar == 'v') {
        auto snap = matrix.snapshot();
        std::stringstream ss(a.substr(1));
        int idx = 0; ss >> idx;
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
            int volInt = 0; ss >> volInt;
            matrix.setGroupVolume(target.id, static_cast<float>(volInt));
            std::printf("[mixer] [%d] volume %.0f%%\n", idx, matrix.snapshot().groups[idx - 1].volume);
        }
        return true;
    }

    std::printf("[mixer] Unknown command: %s (try ?)\n", a.c_str());
    return true;
}

static int cmdMixer(const MixerOptions& opt)
{
    const std::string logPath = opt.logFile.value_or(defaultLogPathFor(opt.configPath));
    anniaudio::log::init(logPath, opt.consoleLevel);
    struct LogGuard { ~LogGuard() { anniaudio::log::shutdown(); } } logGuard;

    ANNI_LOGI("mixer", "AnniAudio %s starting (pid %lu, config '%s')",
              ANNI_VERSION_STR, GetCurrentProcessId(), opt.configPath.c_str());
    if (!logPath.empty()) ANNI_LOGI("mixer", "logging to '%s'", logPath.c_str());

    nlohmann::json j;
    try {
        std::ifstream f(std::filesystem::u8path(opt.configPath));
        if (!f) { ANNI_LOGE("mixer", "cannot open config '%s'", opt.configPath.c_str()); return 1; }
        f >> j;
    } catch (const std::exception& e) {
        ANNI_LOGE("mixer", "config '%s' is not valid JSON: %s", opt.configPath.c_str(), e.what());
        return 1;
    }

    uint16_t controlPort = opt.port.value_or(static_cast<uint16_t>(j.value("controlPort", 8850)));

    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE) {
        ANNI_LOGE("mixer", "CoInitializeEx failed 0x%08X", (unsigned)hr);
        return 1;
    }

    g_shutdownEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    SetConsoleCtrlHandler(consoleCtrlHandler, TRUE);

    std::string autosavePath = autosavePathFor(opt.configPath);
    int exitCode = 0;
    {
        AudioMixerMatrix matrix;

        if (!matrix.load(opt.configPath)) {
            ANNI_LOGE("mixer", "failed to load config '%s'", opt.configPath.c_str());
            CoUninitialize();
            return 1;
        }
        // Set after load() so loading never triggers a write of the file it read.
        matrix.setAutosavePath(autosavePath);
        matrix.setControlPort(controlPort);

        std::string bindAddress = "127.0.0.1";
        std::string apiKey;
        {
            auto snap = matrix.snapshot();
            if (!snap.bindAddress.empty()) bindAddress = snap.bindAddress;
            apiKey = snap.apiKey;
            for (const auto& in : snap.inputs) {
                if (in.status == "error") ANNI_LOGW("mixer", "input '%s' unavailable: %s", in.name.c_str(), in.error.c_str());
            }
            ANNI_LOGI("mixer", "loaded %zu input(s), %zu group(s), %zu output(s)",
                      snap.inputs.size(), snap.groups.size(), snap.outputs.size());
        }
        if (opt.apiKey) apiKey = *opt.apiKey;

        std::unique_ptr<MixerControlServer> controlServer;
        if (controlPort != 0) {
            controlServer = std::make_unique<MixerControlServer>(matrix);
            controlServer->setAutosavePath(autosavePath);
            controlServer->setServerInfo(ANNI_VERSION_STR, logPath);
            controlServer->setShutdownHandler([] { if (g_shutdownEvent) SetEvent(g_shutdownEvent); });
            if (!controlServer->start(controlPort, bindAddress, apiKey)) {
                ANNI_LOGE("mixer", "control API could not bind %s:%u; continuing without it",
                          bindAddress.c_str(), controlPort);
                controlServer.reset();
            } else {
                ANNI_LOGI("mixer", "control API listening on http://%s:%u", bindAddress.c_str(), controlPort);
                if (bindAddress != "127.0.0.1" && apiKey.empty()) {
                    ANNI_LOGW("mixer", "API is bound to %s with no API key; set apiKey in the config or use --api-key",
                              bindAddress.c_str());
                }
            }
        }

        // Optional global hotkeys: config/hotkeys.json next to the mixer config.
        std::unique_ptr<GlobalHotkeys> hotkeys;
        {
            std::filesystem::path p(opt.configPath);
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
    return exitCode;
}

static void printMixerUsage()
{
    std::fprintf(stderr,
        "Usage: mixer <config.json> [options]\n"
        "  --port, -p <n>        control API port (overrides controlPort in the config)\n"
        "  --api-key <key>       require X-API-Key on every request\n"
        "  --log-file <path>     log file (default <root>/logs/mixer.log; \"\" disables)\n"
        "  --log-level <level>   console level: debug, info, warn, error (default info)\n"
        "  --headless            ignore stdin; stop via Ctrl+C or POST /api/shutdown\n");
}

int main(int argc, char* argv[])
{
    // Console output is UTF-8 (device names contain characters like (R) and umlauts).
    SetConsoleOutputCP(CP_UTF8);

    if (argc < 2) { printUsage(argv[0]); return 1; }

    std::string cmd = argv[1];
    for (auto& c : cmd) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));

    if (cmd == "list") {
        return cmdList();
    }
    else if (cmd == "mixer") {
        MixerOptions opt;
        for (int i = 2; i < argc; ++i) {
            std::string a = argv[i];
            std::string al;
            al.reserve(a.size());
            for (char ch : a) al.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(ch))));
            auto needValue = [&](const char* what) -> const char* {
                if (i + 1 >= argc) { std::fprintf(stderr, "Expected %s after %s\n", what, a.c_str()); return nullptr; }
                return argv[++i];
            };
            if (al == "--port" || al == "-p") {
                const char* v = needValue("a port number");
                if (!v) return 1;
                int p = std::atoi(v);
                if (p < 0 || p > 65535) { std::fprintf(stderr, "Port must be 0-65535\n"); return 1; }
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
            } else if (al == "--headless") {
                opt.headless = true;
            } else if (!al.empty() && al[0] == '-') {
                std::fprintf(stderr, "Unknown option: %s\n", a.c_str());
                printMixerUsage();
                return 1;
            } else {
                if (!opt.configPath.empty()) { printMixerUsage(); return 1; }
                opt.configPath = a;
            }
        }
        if (opt.configPath.empty()) { printMixerUsage(); return 1; }
        return cmdMixer(opt);
    }
    else if (cmd == "midi") {
        std::string arg = (argc >= 3) ? argv[2] : "list";
        return cmdMidi(arg);
    }
    else if (cmd == "default") {
        if (argc < 3) { std::fprintf(stderr, "Usage: default <render_device_name>\n"); return 1; }
        return cmdDefault(argv[2]);
    }
    else {
        std::fprintf(stderr, "Unknown command: %s\n", argv[1]);
        printUsage(argv[0]);
        return 1;
    }
}
