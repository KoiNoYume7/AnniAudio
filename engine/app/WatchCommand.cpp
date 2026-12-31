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

// `anniaudio-engine watch`: the watchdog. It runs the mixer as its child and
// keeps it running: a crash (any exit but a clean stop) or a hang (no answer on
// /api/health for 15 s) restarts it, after 1 s, doubling up to 60 s while it
// keeps failing within a minute. While the engine is down (5 s, or at once on a
// clean stop) it moves the Windows defaults that only work with the engine
// (a cable the mixer records or plays into) to a real device, and takes them
// back once the engine answers again — only if the default is still the device
// it chose (see default_fallback.hpp). A clean stop (POST /api/shutdown,
// Ctrl+C, the console closing) ends the watchdog too.

#include "AppPaths.hpp"
#include "Commands.hpp"
#include "audio_utils.hpp"
#include "default_fallback.hpp"
#include "crash_report.hpp"
#include "log.hpp"
#include "safe_file.hpp"
#include "test_devices.hpp"

#include <windows.h>

#include <httplib/httplib.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace anniaudio::app {
namespace {

using namespace anniaudio::core;
using Clock = std::chrono::steady_clock;

constexpr auto kDownBeforeFallback = std::chrono::seconds(5);
constexpr auto kHangTimeout = std::chrono::seconds(15);
constexpr auto kStartTimeout = std::chrono::seconds(60);
constexpr auto kStableRun = std::chrono::seconds(60);
constexpr int kMaxRestartDelaySec = 60;

HANDLE g_stop = nullptr;

BOOL WINAPI watchCtrlHandler(DWORD type)
{
    switch (type) {
    case CTRL_C_EVENT:
    case CTRL_BREAK_EVENT:
    case CTRL_CLOSE_EVENT:
    case CTRL_LOGOFF_EVENT:
    case CTRL_SHUTDOWN_EVENT:
        if (g_stop) SetEvent(g_stop);
        // Windows ends the process when this returns for close/logoff/shutdown:
        // give the main thread time to stop the engine and fall back.
        if (type != CTRL_C_EVENT && type != CTRL_BREAK_EVENT) Sleep(5000);
        return TRUE;
    default:
        return FALSE;
    }
}

// One argument for a Windows command line (CommandLineToArgvW rules).
std::wstring quoteArg(const std::wstring& a)
{
    if (!a.empty() && a.find_first_of(L" \t\"") == std::wstring::npos) return a;
    std::wstring out = L"\"";
    size_t slashes = 0;
    for (wchar_t c : a) {
        if (c == L'\\') {
            ++slashes;
        } else if (c == L'"') {
            out.append(slashes + 1, L'\\'); // double the ones before it, escape it
            slashes = 0;
        } else {
            slashes = 0;
        }
        out.push_back(c);
    }
    out.append(slashes, L'\\');
    out.push_back(L'"');
    return out;
}

struct Health {
    bool answered = false; // any HTTP answer: the engine is alive
    uint32_t pid = 0;
    std::optional<std::vector<FallbackStep>> plan;
};

class Watchdog {
public:
    explicit Watchdog(const WatchOptions& opt) : opt_(opt)
    {
        key_ = readKey();
        recordPath_ = dataDir() / "state" / ("default-takeover-" + std::to_string(opt.port) + ".json");
    }

    int run()
    {
        loadRecord();
        Clock::time_point nextSpawn = Clock::now();
        int delaySec = 1;
        for (;;) {
            if (WaitForSingleObject(g_stop, 500) == WAIT_OBJECT_0) return stop("stop requested");
            const auto now = Clock::now();

            if (!child_) {
                const Health h = health();
                if (h.answered && h.pid && adopt(h.pid)) continue;
                if (h.answered) {
                    if (!foreignWarned_)
                        ANNI_LOGW("watchdog",
                                  "port %u answers but not as an engine this watchdog can follow; waiting",
                                  static_cast<unsigned>(opt_.port));
                    foreignWarned_ = true;
                } else if (now >= nextSpawn) {
                    if (!spawn()) {
                        nextSpawn = now + std::chrono::seconds(delaySec);
                        delaySec = std::min(delaySec * 2, kMaxRestartDelaySec);
                    }
                }
                maybeFallBack(now);
                continue;
            }

            if (WaitForSingleObject(child_, 0) == WAIT_OBJECT_0) {
                DWORD code = 1;
                GetExitCodeProcess(child_, &code);
                const auto ran = now - spawnedAt_;
                closeChild();
                if (code == 0) return stop("the engine stopped cleanly");
                if (code == static_cast<DWORD>(kExitPortInUse) && !portWarned_) {
                    ANNI_LOGE("watchdog",
                              "the engine stopped: port %u is taken by another program; trying again with "
                              "growing pauses",
                              static_cast<unsigned>(opt_.port));
                    portWarned_ = true;
                }
                ANNI_LOGW(
                    "watchdog",
                    "the engine (pid %lu) ended with code 0x%08lX after %lld s; restarting in %d s", pid_,
                    code,
                    static_cast<long long>(std::chrono::duration_cast<std::chrono::seconds>(ran).count()),
                    ran >= kStableRun ? 1 : delaySec);
                if (const auto report = crash::find(crashDir(), "mixer", pid_))
                    ANNI_LOGW("watchdog", "it crashed: %s; the report is '%s'", report->what.c_str(),
                              report->file.string().c_str());
                if (ran >= kStableRun) delaySec = 1;
                nextSpawn = now + std::chrono::seconds(delaySec);
                delaySec = std::min(delaySec * 2, kMaxRestartDelaySec);
                if (!downSince_) downSince_ = now;
                continue;
            }

            const Health h = health();
            if (h.answered) {
                lastAnswer_ = now;
                downSince_.reset();
                if (!up_) {
                    up_ = true;
                    ANNI_LOGI("watchdog", "the engine (pid %lu) is up", pid_);
                }
                // Just after a take-back the engine's plan (every 2 s) still
                // says nothing to do: keep the steps taken back until it catches up.
                if (h.plan && (!h.plan->empty() || now - tookBackAt_ > std::chrono::seconds(5)))
                    plan_ = *h.plan;
                takeBack();
                continue;
            }
            if (!downSince_) downSince_ = now;
            const bool hung = up_ ? now - lastAnswer_ >= kHangTimeout : now - spawnedAt_ >= kStartTimeout;
            if (hung) {
                ANNI_LOGW("watchdog", "the engine (pid %lu) has not answered for %lld s; restarting it", pid_,
                          static_cast<long long>(std::chrono::duration_cast<std::chrono::seconds>(
                                                     now - (up_ ? lastAnswer_ : spawnedAt_))
                                                     .count()));
                TerminateProcess(child_, 0xDEAD);
                WaitForSingleObject(child_, 5000);
                // The next round sees the exit and restarts it.
            }
            maybeFallBack(now);
        }
    }

private:
    WatchOptions opt_;
    std::filesystem::path recordPath_;
    std::string key_; // the engine's API key, empty when it has none
    bool toldNoKey_ = false;
    HANDLE child_ = nullptr;
    DWORD pid_ = 0;
    bool up_ = false;
    bool foreignWarned_ = false;
    bool portWarned_ = false; // kExitPortInUse logged once
    Clock::time_point tookBackAt_{};
    Clock::time_point spawnedAt_{};
    Clock::time_point lastAnswer_{};
    std::optional<Clock::time_point> downSince_;
    std::vector<FallbackStep> plan_; // the engine's, from its last answer
    std::vector<FallbackStep> done_; // what the fallback changed (kept on disk)

    httplib::Headers headers() const
    {
        httplib::Headers h;
        if (!key_.empty()) h.emplace("X-API-Key", key_);
        return h;
    }

    // The key the engine asks for: --api-key, else the one in the config it
    // reads. Without it the watchdog sees that the engine is alive but not which
    // defaults to move while it is down.
    std::string readKey() const
    {
        if (opt_.apiKey) return *opt_.apiKey;
        try {
            std::ifstream f(
                utf8Path(opt_.configPath.empty() ? defaultMixerConfig().string() : opt_.configPath));
            return nlohmann::json::parse(f).value("apiKey", std::string{});
        } catch (const std::exception&) {
            return {}; // no config yet, or an unreadable one: the engine says so
        }
    }

    Health health()
    {
        Health h;
        httplib::Client c("127.0.0.1", opt_.port);
        c.set_connection_timeout(0, 500000);
        c.set_read_timeout(2, 0);
        auto r = c.Get("/api/health", headers());
        if (r && r->status == 401) {
            const std::string key = readKey();
            if (key != key_) {
                key_ = key;
                r = c.Get("/api/health", headers());
            }
            if (r && r->status == 401 && !std::exchange(toldNoKey_, true))
                ANNI_LOGW("watchdog", "the engine asks for an API key that is neither in its config nor in "
                                      "--api-key: it cannot be stopped cleanly from here, and the default "
                                      "devices stay as they are while it is down");
        }
        if (!r) return h;
        h.answered = true;
        if (r->status != 200) return h;
        try {
            const auto j = nlohmann::json::parse(r->body);
            h.pid = j.value("pid", 0u);
            if (j.contains("defaultFallback")) h.plan = fallbackFromJson(j["defaultFallback"]);
        } catch (const std::exception&) {
        }
        return h;
    }

    void postShutdown() const
    {
        httplib::Client c("127.0.0.1", opt_.port);
        c.set_connection_timeout(0, 500000);
        c.set_read_timeout(2, 0);
        c.Post("/api/shutdown", headers(), "", "application/json");
    }

    bool spawn()
    {
        wchar_t exe[MAX_PATH * 4];
        const DWORD n = GetModuleFileNameW(nullptr, exe, static_cast<DWORD>(std::size(exe)));
        if (n == 0 || n >= std::size(exe)) {
            ANNI_LOGE("watchdog", "cannot find its own executable");
            return false;
        }
        std::wstring cmd = quoteArg(exe) + L" mixer";
        for (const auto& a : opt_.mixerArgs) cmd += L" " + quoteArg(utf8ToWide(a));
        STARTUPINFOW si{};
        si.cb = sizeof(si);
        PROCESS_INFORMATION pi{};
        // Started without a console (the TUI, a detached launch), the engine
        // would get a console window of its own: keep it windowless too.
        // With a console (start-mixer.bat, the hidden logon task) it shares it.
        const DWORD flags = GetConsoleWindow() ? 0 : CREATE_NO_WINDOW;
        if (!CreateProcessW(exe, cmd.data(), nullptr, nullptr, FALSE, flags, nullptr, nullptr, &si, &pi)) {
            ANNI_LOGE("watchdog", "cannot start the engine (error %lu)", GetLastError());
            return false;
        }
        CloseHandle(pi.hThread);
        child_ = pi.hProcess;
        pid_ = pi.dwProcessId;
        up_ = false;
        spawnedAt_ = Clock::now();
        ANNI_LOGI("watchdog", "started the engine (pid %lu)", pid_);
        return true;
    }

    bool adopt(uint32_t pid)
    {
        HANDLE p =
            OpenProcess(SYNCHRONIZE | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
        if (!p) return false;
        child_ = p;
        pid_ = pid;
        up_ = false;
        spawnedAt_ = Clock::now() - kStableRun; // running already: a later crash restarts at once
        ANNI_LOGI("watchdog", "following the engine that is already running (pid %lu)", pid_);
        return true;
    }

    void closeChild()
    {
        if (child_) CloseHandle(child_);
        child_ = nullptr;
        up_ = false;
    }

    int stop(const char* why)
    {
        ANNI_LOGI("watchdog", "%s; stopping", why);
        // First, while there is time (the console closing gives about 5 s):
        // the engine stops either way.
        fallBack();
        if (child_) {
            postShutdown();
            if (WaitForSingleObject(child_, 8000) != WAIT_OBJECT_0) {
                ANNI_LOGW("watchdog", "the engine (pid %lu) did not stop within 8 s; ending it", pid_);
                TerminateProcess(child_, 1);
                WaitForSingleObject(child_, 3000);
            }
            closeChild();
        }
        ANNI_LOGI("watchdog", "stopped");
        return 0;
    }

    void maybeFallBack(Clock::time_point now)
    {
        if (downSince_ && now - *downSince_ >= kDownBeforeFallback && done_.empty()) fallBack();
    }

    static const char* what(const FallbackStep& s) { return s.capture ? "recording device" : "output"; }

    std::vector<EndpointInfo> endpoints() const
    {
        ComPtr<IMMDeviceEnumerator> en;
        if (FAILED(createDeviceEnumerator(en))) return {};
        return enumEndpoints(en.Get());
    }

    void fallBack()
    {
        if (!opt_.fallback || plan_.empty()) return;
        bool changed = false;
        for (const auto& s : stepsToFallBack(plan_, endpoints())) {
            std::string why;
            if (!setDefaultEndpoint(s.real.id, &why)) {
                ANNI_LOGW("watchdog", "cannot make '%s' the default %s: %s", s.real.name.c_str(), what(s),
                          why.c_str());
                continue;
            }
            ANNI_LOGI("watchdog", "the engine is down: Windows default %s '%s' -> '%s' until it is back",
                      what(s), s.cable.name.c_str(), s.real.name.c_str());
            std::erase_if(done_, [&](const FallbackStep& d) { return d.capture == s.capture; });
            done_.push_back(s);
            changed = true;
        }
        if (changed) saveRecord();
    }

    void takeBack()
    {
        if (!opt_.fallback || done_.empty()) return;
        const auto eps = endpoints();
        const auto back = stepsToTakeBack(done_, eps);
        std::vector<FallbackStep> keep;
        for (const auto& s : done_) {
            const bool ready = std::any_of(back.begin(), back.end(),
                                           [&](const FallbackStep& b) { return b.capture == s.capture; });
            if (ready) {
                std::string why;
                if (setDefaultEndpoint(s.cable.id, &why)) {
                    ANNI_LOGI("watchdog", "the engine is back: Windows default %s '%s' -> '%s'", what(s),
                              s.real.name.c_str(), s.cable.name.c_str());
                    std::erase_if(plan_, [&](const FallbackStep& p) { return p.capture == s.capture; });
                    plan_.push_back(s); // still the plan until the engine says otherwise
                    tookBackAt_ = Clock::now();
                } else {
                    ANNI_LOGW("watchdog", "cannot make '%s' the default %s again: %s", s.cable.name.c_str(),
                              what(s), why.c_str());
                }
                continue;
            }
            std::string now;
            for (const auto& e : eps)
                if (e.isRender != s.capture && e.isDefault) now = e.id;
            if (now == s.real.id) {
                keep.push_back(s); // the cable is not there yet; try again
            } else if (now == s.cable.id) {
                // The engine keeps its cable the default by itself (default_keeper.hpp).
                ANNI_LOGI("watchdog", "the engine is back: '%s' is the default %s again already",
                          s.cable.name.c_str(), what(s));
            } else {
                ANNI_LOGI("watchdog", "the default %s was changed while the engine was down; leaving it",
                          what(s));
            }
        }
        done_ = keep;
        saveRecord();
    }

    void loadRecord()
    {
        std::ifstream f(recordPath_);
        if (!f) return;
        try {
            nlohmann::json j;
            f >> j;
            done_ = fallbackFromJson(j);
        } catch (const std::exception&) {
            done_.clear();
        }
        if (!done_.empty())
            ANNI_LOGI(
                "watchdog",
                "%zu Windows default(s) moved by the last run; taking them back once the engine answers",
                done_.size());
    }

    void saveRecord() const
    {
        std::error_code ec;
        if (done_.empty()) {
            std::filesystem::remove(recordPath_, ec);
            return;
        }
        std::filesystem::create_directories(recordPath_.parent_path(), ec);
        std::string why;
        if (!writeFileSafely(recordPath_, fallbackJson(done_).dump(2), &why))
            ANNI_LOGW("watchdog", "%s", why.c_str());
    }
};

} // namespace

int runWatch(const WatchOptions& opt)
{
    std::filesystem::path logPath = opt.logFile.value_or((dataDir() / "logs" / "watchdog.log").string());
    if (!logPath.empty()) {
        std::error_code ec;
        std::filesystem::create_directories(logPath.parent_path(), ec);
    }
    anniaudio::log::init(logPath.string(), opt.consoleLevel);
    struct LogGuard {
        ~LogGuard() { anniaudio::log::shutdown(); }
    } logGuard;

    crash::install(crashDir(), "watchdog", ANNI_VERSION_STR);
    if (opt.testDevices) testdevices::enable();

    // One watchdog per port.
    const std::wstring mutexName = L"Local\\AnniAudioWatchdog-" + std::to_wstring(opt.port);
    HANDLE mutex = CreateMutexW(nullptr, TRUE, mutexName.c_str());
    if (mutex && GetLastError() == ERROR_ALREADY_EXISTS) {
        ANNI_LOGI("watchdog", "port %u is already watched; nothing to do", static_cast<unsigned>(opt.port));
        CloseHandle(mutex);
        return 0;
    }

    const HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE) {
        ANNI_LOGE("watchdog", "CoInitializeEx failed 0x%08X", static_cast<unsigned>(hr));
        return 1;
    }
    g_stop = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    SetConsoleCtrlHandler(watchCtrlHandler, TRUE);
    ANNI_LOGI("watchdog", "AnniAudio %s watchdog for port %u (pid %lu)%s", ANNI_VERSION_STR,
              static_cast<unsigned>(opt.port), GetCurrentProcessId(),
              opt.fallback ? "" : "; Windows defaults are left alone");

    const int code = Watchdog(opt).run();
    CoUninitialize();
    if (mutex) CloseHandle(mutex);
    return code;
}

void printWatchUsage()
{
    std::fputs("Usage: watch [config.json] [mixer options] [--no-fallback]\n"
               "  Runs the mixer and restarts it if it crashes or stops answering.\n"
               "  While it is down, a cable that is the Windows default (and that only\n"
               "  works with the mixer) is replaced by a real device, and taken back after.\n"
               "  The mixer options are passed on (see 'mixer --help'); it always runs --headless.\n"
               "  --no-fallback          leave the Windows defaults alone\n"
               "  --watch-log <path>     the watchdog's own log (default: <data>\\logs\\watchdog.log)\n"
               "  Stop it with POST /api/shutdown, Ctrl+C or stop-mixer.bat.\n",
               stdout);
}

} // namespace anniaudio::app
