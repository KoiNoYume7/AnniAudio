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

#include "log.hpp"

#include <condition_variable>
#include <cstdarg>
#include <cstdio>
#include <ctime>
#include <deque>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <thread>

#include <windows.h>

namespace anniaudio::log {

namespace {

struct State {
    std::mutex mtx;
    std::condition_variable newEntry;  // waitForNew() listeners
    std::condition_variable pendingCv; // writer thread

    std::deque<Entry> ring;    // last kRingCapacity entries
    std::deque<Entry> pending; // not yet written to console/file
    uint64_t seq = 0;

    Level consoleLevel = Level::Info;
    std::string filePath;
    size_t maxBytes = 0;
    int keep = 0;

    std::thread writer;
    bool writerRunning = false;
    bool quit = false;
};

State& st()
{
    static State s;
    return s;
}

std::string formatLine(const Entry& e)
{
    std::time_t secs = static_cast<std::time_t>(e.timeMs / 1000);
    std::tm tm{};
    localtime_s(&tm, &secs);
    char ts[32];
    std::snprintf(ts, sizeof(ts), "%04d-%02d-%02d %02d:%02d:%02d.%03d", tm.tm_year + 1900, tm.tm_mon + 1,
                  tm.tm_mday, tm.tm_hour, tm.tm_min, tm.tm_sec, static_cast<int>(e.timeMs % 1000));
    std::string line;
    line.reserve(e.message.size() + 48);
    line += ts;
    line += ' ';
    char lvl[8];
    std::snprintf(lvl, sizeof(lvl), "%-5s", levelName(e.level));
    line += lvl;
    line += " [";
    line += e.component;
    line += "] ";
    line += e.message;
    return line;
}

void rotateIfNeeded(State& s, std::ofstream& file)
{
    namespace fs = std::filesystem;
    if (s.filePath.empty() || s.maxBytes == 0 || !file.is_open()) return;
    if (static_cast<size_t>(file.tellp()) < s.maxBytes) return;

    file.close();
    std::error_code ec;
    fs::path base(s.filePath);
    auto numbered = [&](int n) {
        fs::path p = base;
        p.replace_extension(std::to_string(n) + base.extension().string());
        return p;
    };
    fs::remove(numbered(s.keep), ec);
    for (int n = s.keep - 1; n >= 1; --n) fs::rename(numbered(n), numbered(n + 1), ec);
    fs::rename(base, numbered(1), ec);
    file.open(base, std::ios::app | std::ios::binary);
}

void writerLoop()
{
    State& s = st();
    std::ofstream file;
    if (!s.filePath.empty()) {
        std::error_code ec;
        std::filesystem::create_directories(std::filesystem::path(s.filePath).parent_path(), ec);
        file.open(s.filePath, std::ios::app | std::ios::binary);
    }

    std::unique_lock<std::mutex> lk(s.mtx);
    for (;;) {
        s.pendingCv.wait(lk, [&] { return s.quit || !s.pending.empty(); });
        std::deque<Entry> batch;
        batch.swap(s.pending);
        Level consoleLevel = s.consoleLevel;
        bool quitting = s.quit;
        lk.unlock();

        for (const auto& e : batch) {
            std::string line = formatLine(e);
            if (e.level >= consoleLevel) std::fprintf(stderr, "%s\n", line.c_str());
            if (file.is_open()) {
                file << line << "\r\n";
            }
        }
        if (file.is_open()) {
            file.flush();
            rotateIfNeeded(s, file);
        }
        std::fflush(stderr);

        lk.lock();
        if (quitting && s.pending.empty()) break;
    }
}

} // namespace

const char* levelName(Level level)
{
    switch (level) {
    case Level::Debug:
        return "debug";
    case Level::Info:
        return "info";
    case Level::Warn:
        return "warn";
    case Level::Error:
        return "error";
    }
    return "info";
}

bool parseLevel(const std::string& s, Level& out)
{
    if (s == "debug") {
        out = Level::Debug;
        return true;
    }
    if (s == "info") {
        out = Level::Info;
        return true;
    }
    if (s == "warn" || s == "warning") {
        out = Level::Warn;
        return true;
    }
    if (s == "error") {
        out = Level::Error;
        return true;
    }
    return false;
}

void init(const std::string& filePath, Level consoleLevel, size_t maxBytes, int keep)
{
    State& s = st();
    std::lock_guard<std::mutex> lk(s.mtx);
    if (s.writerRunning) return;
    s.filePath = filePath;
    s.consoleLevel = consoleLevel;
    s.maxBytes = maxBytes;
    s.keep = keep < 1 ? 1 : keep;
    s.quit = false;
    s.writerRunning = true;
    s.writer = std::thread([] {
        nameThisThread(L"log writer");
        writerLoop();
    });
}

void shutdown()
{
    State& s = st();
    {
        std::lock_guard<std::mutex> lk(s.mtx);
        if (!s.writerRunning) return;
        s.quit = true;
        s.pendingCv.notify_all();
    }
    if (s.writer.joinable()) s.writer.join();
    std::lock_guard<std::mutex> lk(s.mtx);
    s.writerRunning = false;
}

void setConsoleLevel(Level level)
{
    State& s = st();
    std::lock_guard<std::mutex> lk(s.mtx);
    s.consoleLevel = level;
}

void write(Level level, const char* component, const char* fmt, ...)
{
    char stackBuf[1024];
    std::string message;
    va_list args;
    va_start(args, fmt);
    va_list copy;
    va_copy(copy, args);
    int n = std::vsnprintf(stackBuf, sizeof(stackBuf), fmt, args);
    va_end(args);
    if (n < 0) {
        message = fmt;
    } else if (static_cast<size_t>(n) < sizeof(stackBuf)) {
        message.assign(stackBuf, static_cast<size_t>(n));
    } else {
        message.resize(static_cast<size_t>(n) + 1);
        std::vsnprintf(message.data(), message.size(), fmt, copy);
        message.resize(static_cast<size_t>(n));
    }
    va_end(copy);
    while (!message.empty() && (message.back() == '\n' || message.back() == '\r')) message.pop_back();

    Entry e;
    e.timeMs = std::chrono::duration_cast<std::chrono::milliseconds>(
                   std::chrono::system_clock::now().time_since_epoch())
                   .count();
    e.level = level;
    e.component = component ? component : "";
    e.message = std::move(message);

    State& s = st();
    std::unique_lock<std::mutex> lk(s.mtx);
    e.seq = ++s.seq;
    s.ring.push_back(e);
    if (s.ring.size() > kRingCapacity) s.ring.pop_front();
    if (s.writerRunning) {
        s.pending.push_back(std::move(e));
        s.pendingCv.notify_one();
    } else if (level >= s.consoleLevel) {
        std::string line = formatLine(e);
        std::fprintf(stderr, "%s\n", line.c_str());
    }
    s.newEntry.notify_all();
}

std::vector<Entry> since(uint64_t afterSeq, size_t maxCount)
{
    State& s = st();
    std::lock_guard<std::mutex> lk(s.mtx);
    std::vector<Entry> out;
    // The ring is ordered by seq; find the first entry newer than afterSeq.
    size_t first = s.ring.size();
    for (size_t i = 0; i < s.ring.size(); ++i) {
        if (s.ring[i].seq > afterSeq) {
            first = i;
            break;
        }
    }
    size_t count = s.ring.size() - first;
    if (count > maxCount) first += count - maxCount;
    out.assign(s.ring.begin() + static_cast<std::ptrdiff_t>(first), s.ring.end());
    return out;
}

bool waitForNew(uint64_t afterSeq, std::chrono::milliseconds timeout)
{
    State& s = st();
    std::unique_lock<std::mutex> lk(s.mtx);
    return s.newEntry.wait_for(lk, timeout, [&] { return s.seq > afterSeq; });
}

uint64_t lastSeq()
{
    State& s = st();
    std::lock_guard<std::mutex> lk(s.mtx);
    return s.seq;
}

void nameThisThread(const wchar_t* name)
{
    SetThreadDescription(GetCurrentThread(), name);
    // Room for the crash report to start when this thread runs out of stack.
    ULONG spare = 32 * 1024;
    SetThreadStackGuarantee(&spare);
}

} // namespace anniaudio::log
