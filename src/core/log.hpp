#pragma once

// Minimal structured logger for the mixer.
//
// Every entry has a sequence number, a timestamp, a level, a component tag
// ("input", "output", "mixer-api", ...) and a message. Entries go to:
//   - an in-memory ring (last kRingCapacity entries), served by GET /api/logs
//     so clients such as the dev TUI can tail the log live;
//   - the console (stderr), at or above the console level;
//   - an optional rotating log file (see init()).
//
// write() only formats the message and appends it to the ring under a short
// lock; console and file I/O happen on a background writer thread once init()
// has been called. Without init() (tests, tools) entries are printed to stderr
// synchronously. Do not call from the real-time audio callbacks.

#include <chrono>
#include <cstdint>
#include <string>
#include <vector>

namespace anniaudio::log {

enum class Level : int { Debug = 0, Info = 1, Warn = 2, Error = 3 };

struct Entry {
    uint64_t    seq = 0;       // strictly increasing, starts at 1
    int64_t     timeMs = 0;    // unix epoch milliseconds
    Level       level = Level::Info;
    std::string component;
    std::string message;
};

constexpr size_t kRingCapacity = 4000;

// Start the background writer. filePath may be empty (console only). The file
// rotates to <name>.1.log ... <name>.<keep>.log once it exceeds maxBytes.
void init(const std::string& filePath, Level consoleLevel = Level::Info,
          size_t maxBytes = 5 * 1024 * 1024, int keep = 3);

// Flush pending entries and stop the writer thread. Safe to call twice.
void shutdown();

void setConsoleLevel(Level level);

// printf-style. component must be a short tag without brackets.
void write(Level level, const char* component, const char* fmt, ...);

// Entries with seq > afterSeq, oldest first, at most maxCount (the newest ones
// if more are available). Entries that already fell out of the ring are gone.
std::vector<Entry> since(uint64_t afterSeq, size_t maxCount = kRingCapacity);

// Block until an entry with seq > afterSeq exists or the timeout expires.
// Returns true if new entries are available.
bool waitForNew(uint64_t afterSeq, std::chrono::milliseconds timeout);

uint64_t lastSeq();

const char* levelName(Level level);              // "debug", "info", "warn", "error"
bool parseLevel(const std::string& s, Level& out); // inverse of levelName

} // namespace anniaudio::log

#define ANNI_LOGD(comp, ...) ::anniaudio::log::write(::anniaudio::log::Level::Debug, comp, __VA_ARGS__)
#define ANNI_LOGI(comp, ...) ::anniaudio::log::write(::anniaudio::log::Level::Info,  comp, __VA_ARGS__)
#define ANNI_LOGW(comp, ...) ::anniaudio::log::write(::anniaudio::log::Level::Warn,  comp, __VA_ARGS__)
#define ANNI_LOGE(comp, ...) ::anniaudio::log::write(::anniaudio::log::Level::Error, comp, __VA_ARGS__)
