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

#include "crash_report.hpp"
#include "log.hpp"

#include <windows.h>

#include <dbghelp.h>

#include <algorithm>
#include <atomic>
#include <csignal>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <fstream>
#include <new>
#include <stdexcept>
#include <thread>
#include <vector>

// The runtime's note of the exception that led to std::terminate().
extern "C" {
void** __cdecl __current_exception(void);
void** __cdecl __current_exception_context(void);
}

namespace anniaudio::core::crash {
namespace {

namespace fs = std::filesystem;

constexpr size_t kKeep = 10;             // reports of each program
constexpr DWORD kWriteTimeoutMs = 20000; // a report that takes longer is given up
constexpr DWORD kCppException = 0xE06D7363;
constexpr DWORD kStoppedItself = 0x40000015; // STATUS_FATAL_APP_EXIT
constexpr int kMaxFrames = 64;

// Everything the report needs is ready before the crash: a crashed process can
// have a damaged heap, so the first lines are written without asking for memory.
struct State {
    wchar_t start[MAX_PATH * 2] = {}; // <folder>\<program>-
    char title[128] = {};             // AnniAudio 0.13.14 mixer
    HANDLE wake = nullptr;
    HANDLE done = nullptr;
    DWORD writer = 0;
    std::atomic<bool> taken{ false };
    // Of the crash:
    DWORD thread = 0;
    EXCEPTION_POINTERS* info = nullptr;
    const char* why = nullptr; // set when the program stopped itself
};

State& st()
{
    static State s;
    return s;
}

std::optional<Report>& previousReport()
{
    static std::optional<Report> r;
    return r;
}

// ---- What happened -------------------------------------------------------

// How the compiler describes a thrown object (x64: offsets from the module).
struct ThrownType {
    uint32_t properties;
    int32_t type; // the TypeDescriptor
    int32_t memberOffset;
};
struct TypeDescriptor {
    const void* vftable;
    void* spare;
    char name[1];
};

// The text of a C++ exception, when it is a std::exception. No C++ objects in
// here: __try does not allow them.
void cppExceptionText(const EXCEPTION_RECORD& r, char* out, size_t size)
{
    out[0] = 0;
    if (r.NumberParameters < 4 || !r.ExceptionInformation[1] || !r.ExceptionInformation[2]) return;
    __try {
        const auto base = reinterpret_cast<const char*>(r.ExceptionInformation[3]);
        const auto* object = reinterpret_cast<const char*>(r.ExceptionInformation[1]);
        const auto* info = reinterpret_cast<const int32_t*>(r.ExceptionInformation[2]);
        const auto* types = reinterpret_cast<const int32_t*>(base + info[3]);
        for (int32_t i = 0; i < types[0]; ++i) {
            const auto* t = reinterpret_cast<const ThrownType*>(base + types[1 + i]);
            const auto* d = reinterpret_cast<const TypeDescriptor*>(base + t->type);
            if (std::strcmp(d->name, ".?AVexception@std@@") != 0) continue;
            const auto* e = reinterpret_cast<const std::exception*>(object + t->memberOffset);
            strncpy_s(out, size, e->what(), _TRUNCATE);
            return;
        }
#pragma warning(suppress : 6320) // whatever is wrong with the data: a report without the text
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        out[0] = 0;
    }
}

void describe(char* out, size_t size)
{
    const State& s = st();
    const EXCEPTION_RECORD& r = *s.info->ExceptionRecord;
    char text[256] = {};
    switch (r.ExceptionCode) {
    case EXCEPTION_ACCESS_VIOLATION:
    case EXCEPTION_IN_PAGE_ERROR: {
        const ULONG_PTR kind = r.NumberParameters >= 2 ? r.ExceptionInformation[0] : 0;
        std::snprintf(
            out, size, "access violation: %s address 0x%llX",
            kind == 8   ? "ran code at"
            : kind == 1 ? "wrote to"
                        : "read from",
            static_cast<unsigned long long>(r.NumberParameters >= 2 ? r.ExceptionInformation[1] : 0));
        return;
    }
    case EXCEPTION_STACK_OVERFLOW:
        std::snprintf(out, size, "stack overflow");
        return;
    case EXCEPTION_INT_DIVIDE_BY_ZERO:
        std::snprintf(out, size, "whole number divided by zero");
        return;
    case EXCEPTION_ILLEGAL_INSTRUCTION:
        std::snprintf(out, size, "illegal instruction");
        return;
    case kCppException:
        cppExceptionText(r, text, sizeof(text));
        std::snprintf(out, size, "C++ exception nobody caught%s%s", text[0] ? ": " : "", text);
        return;
    default:
        if (s.why) {
            std::snprintf(out, size, "%s", s.why);
        } else {
            std::snprintf(out, size, "exception 0x%08lX", r.ExceptionCode);
        }
    }
}

// ---- Writing it ----------------------------------------------------------

void put(HANDLE f, const char* fmt, ...)
{
    char line[1024];
    va_list args;
    va_start(args, fmt);
    const int n = std::vsnprintf(line, sizeof(line), fmt, args);
    va_end(args);
    if (n <= 0) return;
    DWORD written = 0;
    WriteFile(f, line, static_cast<DWORD>(std::min<int>(n, sizeof(line) - 1)), &written, nullptr);
}

const char* fileNameOf(const char* path)
{
    const char* slash = std::strrchr(path, '\\');
    return slash ? slash + 1 : path;
}

void putFrame(HANDLE f, int index, DWORD64 address)
{
    const HANDLE process = GetCurrentProcess();
    // A return address is after the call: one byte back is still in its line.
    const DWORD64 at = index > 0 ? address - 1 : address;
    char module[MAX_PATH] = "?";
    HMODULE m = nullptr;
    if (GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                               GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<LPCWSTR>(at), &m))
        GetModuleFileNameA(m, module, sizeof(module));

    alignas(SYMBOL_INFO) char buffer[sizeof(SYMBOL_INFO) + 512] = {};
    auto* symbol = reinterpret_cast<SYMBOL_INFO*>(buffer);
    symbol->SizeOfStruct = sizeof(SYMBOL_INFO);
    symbol->MaxNameLen = 511;
    DWORD64 offset = 0;
    char where[600];
    if (SymFromAddr(process, at, &offset, symbol)) {
        std::snprintf(where, sizeof(where), "%s", symbol->Name);
    } else {
        // Without the .pdb: enough to look it up with the one of this version.
        std::snprintf(where, sizeof(where), "+0x%llX",
                      static_cast<unsigned long long>(address - reinterpret_cast<DWORD64>(m)));
    }
    IMAGEHLP_LINE64 line{};
    line.SizeOfStruct = sizeof(line);
    DWORD column = 0;
    if (SymGetLineFromAddr64(process, at, &column, &line)) {
        put(f, "  %2d  %s  %s  (%s:%lu)\r\n", index, fileNameOf(module), where, fileNameOf(line.FileName),
            line.LineNumber);
    } else {
        put(f, "  %2d  %s  %s\r\n", index, fileNameOf(module), where);
    }
}

void putStack(HANDLE f)
{
    const State& s = st();
    const HANDLE process = GetCurrentProcess();
    // Only the .pdb next to the program: no servers, no environment variables.
    wchar_t folder[MAX_PATH * 2] = {};
    GetModuleFileNameW(nullptr, folder, static_cast<DWORD>(std::size(folder) - 1));
    if (wchar_t* slash = std::wcsrchr(folder, L'\\')) *slash = 0;
    SymSetOptions(SYMOPT_LOAD_LINES | SYMOPT_UNDNAME | SYMOPT_DEFERRED_LOADS | SYMOPT_FAIL_CRITICAL_ERRORS);
    SymInitializeW(process, folder, TRUE);

    const HANDLE thread = OpenThread(THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION, FALSE, s.thread);
    CONTEXT context = *s.info->ContextRecord; // StackWalk64 changes it
    if (!thread) {
        put(f, "  (the thread could not be opened)\r\n");
        return;
    }
    STACKFRAME64 frame{};
    frame.AddrPC.Offset = context.Rip;
    frame.AddrFrame.Offset = context.Rbp;
    frame.AddrStack.Offset = context.Rsp;
    frame.AddrPC.Mode = frame.AddrFrame.Mode = frame.AddrStack.Mode = AddrModeFlat;
    for (int i = 0; i < kMaxFrames; ++i) {
        if (!StackWalk64(IMAGE_FILE_MACHINE_AMD64, process, thread, &frame, &context, nullptr,
                         SymFunctionTableAccess64, SymGetModuleBase64, nullptr) ||
            frame.AddrPC.Offset == 0)
            break;
        putFrame(f, i, frame.AddrPC.Offset);
    }
    CloseHandle(thread);
}

void putThreadName(HANDLE f)
{
    const HANDLE thread = OpenThread(THREAD_QUERY_LIMITED_INFORMATION, FALSE, st().thread);
    PWSTR name = nullptr;
    if (thread && SUCCEEDED(GetThreadDescription(thread, &name)) && name) {
        put(f, "thread:  %lu %ls\r\n", st().thread, name);
        LocalFree(name);
    } else {
        put(f, "thread:  %lu\r\n", st().thread);
    }
    if (thread) CloseHandle(thread);
}

HANDLE createNew(const wchar_t* base, const wchar_t* extension)
{
    wchar_t path[MAX_PATH * 2 + 64];
    swprintf_s(path, L"%ls%ls", base, extension);
    return CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL,
                       nullptr);
}

void writeReport()
{
    const State& s = st();
    SYSTEMTIME now;
    GetLocalTime(&now);
    wchar_t base[MAX_PATH * 2 + 48];
    swprintf_s(base, L"%ls%04u%02u%02u-%02u%02u%02u-%lu", s.start, now.wYear, now.wMonth, now.wDay, now.wHour,
               now.wMinute, now.wSecond, GetCurrentProcessId());

    // The most useful and least risky part first; each part is on the disk
    // before the next one starts.
    const HANDLE text = createNew(base, L".txt");
    if (text != INVALID_HANDLE_VALUE) {
        char what[512];
        describe(what, sizeof(what));
        put(text, "%s\r\n\r\n%s, pid %lu\r\n", what, s.title, GetCurrentProcessId());
        put(text, "time:    %04u-%02u-%02u %02u:%02u:%02u\r\n", now.wYear, now.wMonth, now.wDay, now.wHour,
            now.wMinute, now.wSecond);
        put(text, "code:    0x%08lX at 0x%p\r\n", s.info->ExceptionRecord->ExceptionCode,
            s.info->ExceptionRecord->ExceptionAddress);
        FlushFileBuffers(text);
        putThreadName(text);
        put(text, "\r\nWhere, the last call first:\r\n");
        putStack(text);
        FlushFileBuffers(text);
        CloseHandle(text);
    }
    const HANDLE dump = createNew(base, L".dmp");
    if (dump != INVALID_HANDLE_VALUE) {
        MINIDUMP_EXCEPTION_INFORMATION e{ s.thread, s.info, FALSE };
        MiniDumpWriteDump(GetCurrentProcess(), GetCurrentProcessId(), dump,
                          static_cast<MINIDUMP_TYPE>(MiniDumpWithThreadInfo | MiniDumpWithUnloadedModules |
                                                     MiniDumpWithIndirectlyReferencedMemory),
                          &e, nullptr, nullptr);
        FlushFileBuffers(dump);
        CloseHandle(dump);
    }
}

// ---- Noticing it ---------------------------------------------------------

// Runs on the thread that crashed, maybe on its last bit of stack: hand over
// and wait. Does not return.
void handOver(EXCEPTION_POINTERS* info, const char* why, DWORD exitCode)
{
    State& s = st();
    const DWORD self = GetCurrentThreadId();
    if (self != s.writer) { // the writer itself crashed: keep what it has written
        if (!s.taken.exchange(true)) {
            s.thread = self;
            s.info = info;
            s.why = why;
            SetEvent(s.wake);
        }
        WaitForSingleObject(s.done, kWriteTimeoutMs);
    }
    TerminateProcess(GetCurrentProcess(), exitCode);
}

LONG WINAPI onException(EXCEPTION_POINTERS* info)
{
    handOver(info, nullptr, info->ExceptionRecord->ExceptionCode);
    return EXCEPTION_CONTINUE_SEARCH;
}

// The program ended itself (std::terminate, abort, a check of the C++ runtime).
void onStop(const char* why)
{
    // A C++ exception that ran into a noexcept function or the end of a thread:
    // report where it was thrown, not where it ended.
    auto* thrown = static_cast<EXCEPTION_RECORD*>(*__current_exception());
    auto* from = static_cast<CONTEXT*>(*__current_exception_context());
    EXCEPTION_RECORD here{};
    CONTEXT context;
    EXCEPTION_POINTERS info{ thrown, from };
    if (!thrown || !from) {
        RtlCaptureContext(&context);
        here.ExceptionCode = kStoppedItself;
        here.ExceptionAddress = reinterpret_cast<void*>(context.Rip);
        info = { &here, &context };
    }
    handOver(&info, why, kStoppedItself);
}

void onAbort(int)
{
    // The C runtime has just forgotten this handler. Without it a second thread that
    // aborts would end the program at once, in the middle of the first one's report.
    std::signal(SIGABRT, onAbort);
    onStop("the program stopped itself (abort)");
}

void onPureCall()
{
    onStop("a function of a half destroyed object was called (pure virtual call)");
}

void onInvalidParameter(const wchar_t*, const wchar_t*, const wchar_t*, unsigned int, uintptr_t)
{
    onStop("a function of the C runtime was called with an invalid parameter");
}

// ---- Finding them again --------------------------------------------------

// The .txt reports of a program, oldest first (the time is in the name).
std::vector<fs::path> reports(const fs::path& folder, const std::string& program)
{
    std::vector<fs::path> found;
    std::error_code ec;
    for (fs::directory_iterator it(folder, ec), end; !ec && it != end; it.increment(ec)) {
        const fs::path& p = it->path();
        if (p.extension() == L".txt" && p.filename().wstring().starts_with(fs::path(program + "-").wstring()))
            found.push_back(p);
    }
    std::sort(found.begin(), found.end());
    return found;
}

Report readReport(const fs::path& file)
{
    Report r;
    r.file = file;
    std::ifstream f(file);
    std::getline(f, r.what);
    while (!r.what.empty() && r.what.back() == '\r') r.what.pop_back();
    std::error_code ec;
    const auto t = fs::last_write_time(file, ec);
    if (!ec)
        r.at = std::chrono::duration_cast<std::chrono::seconds>(
                   std::chrono::clock_cast<std::chrono::system_clock>(t).time_since_epoch())
                   .count();
    return r;
}

} // namespace

void install(const fs::path& folder, const std::string& program, const std::string& version)
{
    State& s = st();
    if (s.wake) return;
    std::error_code ec;
    fs::create_directories(folder, ec);
    auto old = reports(folder, program);
    if (!old.empty()) previousReport() = readReport(old.back());
    for (size_t i = 0; i + kKeep < old.size(); ++i) {
        fs::remove(old[i], ec);
        fs::remove(old[i].replace_extension(L".dmp"), ec);
    }

    const std::wstring start = (folder / (program + "-")).wstring();
    if (start.size() >= std::size(s.start)) {
        ANNI_LOGW("crash", "no crash reports: the path '%s' is too long", folder.string().c_str());
        return;
    }
    wcscpy_s(s.start, start.c_str());
    std::snprintf(s.title, sizeof(s.title), "AnniAudio %s %s", version.c_str(), program.c_str());
    s.wake = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    s.done = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    static std::atomic<bool> ready{ false }; // the thread may use it after we go on
    // A thread of its own writes the report: the crashed one may have no stack left.
    std::thread([] {
        log::nameThisThread(L"crash reports");
        State& state = st();
        state.writer = GetCurrentThreadId();
        ready.store(true);
        ready.notify_one();
        WaitForSingleObject(state.wake, INFINITE);
        writeReport();
        SetEvent(state.done);
    }).detach();
    ready.wait(false);

    SetUnhandledExceptionFilter(onException);
    std::signal(SIGABRT, onAbort);
    _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
    _set_purecall_handler(onPureCall);
    _set_invalid_parameter_handler(onInvalidParameter);
}

std::optional<Report> previous()
{
    return previousReport();
}

std::optional<Report> find(const fs::path& folder, const std::string& program, uint32_t pid)
{
    const std::wstring end = L"-" + std::to_wstring(pid) + L".txt";
    auto all = reports(folder, program);
    for (auto it = all.rbegin(); it != all.rend(); ++it)
        if (it->filename().wstring().ends_with(end)) return readReport(*it);
    return std::nullopt;
}

// ---- Test hook -----------------------------------------------------------

namespace {

#pragma warning(push)
#pragma warning(disable : 4717) // recursive on all paths: that is the point
#pragma optimize("", off)
int overflowTheStack(int depth)
{
    volatile char some[4096] = {};
    some[depth % 4096] = 1;
    return overflowTheStack(depth + 1) + some[0];
}
#pragma optimize("", on)
#pragma warning(pop)

__declspec(noinline) void writeToNowhere()
{
    int* volatile nowhere = reinterpret_cast<int*>(static_cast<uintptr_t>(16));
    *nowhere = 1;
}

} // namespace

bool crashNow(const std::string& how)
{
    if (how == "access") {
        writeToNowhere();
    } else if (how == "throw") {
        throw std::runtime_error("thrown by a test hook");
    } else if (how == "abort") {
        std::abort();
    } else if (how == "abort-twice") { // the second while the first is being reported
        std::thread([] {
            std::this_thread::sleep_for(std::chrono::milliseconds(30));
            std::abort();
        }).detach();
        std::abort();
    } else if (how == "overflow") {
        overflowTheStack(0);
    }
    return false;
}

} // namespace anniaudio::core::crash
