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

#pragma once

#include <windows.h>
#include <mmreg.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <functiondiscoverykeys_devpkey.h>
#include <wrl/client.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <memory>
#include <filesystem>
#include <optional>
#include <string>
#include <vector>

#include "process_utils.hpp"

namespace anniaudio::core {

// A filesystem path from a UTF-8 string (config paths, scene names, JSON
// values). Replaces std::filesystem::u8path, which C++20 deprecates.
inline std::filesystem::path utf8Path(const std::string& s)
{
    return std::filesystem::path(std::u8string(s.begin(), s.end()));
}

using Microsoft::WRL::ComPtr;

struct EndpointInfo {
    std::string id;         // WASAPI device ID (e.g. \\{...}.#{...})
    std::string name;       // Friendly name (e.g. "AnniAudio Cable 1")
    bool isRender;          // true = render (playback), false = capture (recording)
    bool isAnniAudio;       // true if name contains "AnniAudio" or matches a cable config name
    bool isDefault;         // true if this is the Windows default for its direction
    int formFactor = -1;    // PKEY_AudioEndpoint_FormFactor: 1 speakers, 3 headphones, 9 display, ...
    std::string enumerator; // the driver's bus: BTHENUM, BTHHFENUM, USB, HDAUDIO, ROOT (virtual), ...
};

// A running audio application session. Process loopback capture can target
// the process ID; render/capture sessions for the same process are deduplicated.
struct ApplicationInfo {
    uint32_t processId = 0;
    std::string name;        // executable name (e.g. "chrome.exe")
    std::string displayName; // session display name (may be empty)
    std::string windowTitle; // main window title, as an identification helper (may be empty)
    std::string endpoint;    // friendly name of the device the session lives on
    bool isInput = false;    // true = capture, false = render
    bool isActive = false;   // true if the reported session is currently playing
    bool isMuted = false;
    float volume = 1.0f;
    bool isSystem = false; // true if process id is 0 (system sounds session)
};

// Windows' list of audio devices; with --test-devices the test devices instead.
// Everything in the engine gets its devices from here.
HRESULT createDeviceEnumerator(ComPtr<IMMDeviceEnumerator>& enumerator);

// Enumerate all active endpoints (render + capture) into EndpointInfo structs.
// Caller must have called CoInitializeEx on the current thread.
std::vector<EndpointInfo> enumEndpoints(IMMDeviceEnumerator* enumerator);

// Enumerate active audio sessions across all active endpoints and return one
// ApplicationInfo per distinct process ID. Caller must have COM initialized.
// `processes`: a recent list, if there is one (it finds the window of an app that
// plays from a child process; making the list is a third of the work here).
std::vector<ApplicationInfo> enumAudioSessions(IMMDeviceEnumerator* enumerator,
                                               const std::vector<ProcessEntry>* processes = nullptr);
// The same for one endpoint, without window titles: a fraction of the work, for
// what the engine asks every 2 s.
std::vector<ApplicationInfo> enumSessionsOn(IMMDeviceEnumerator* enumerator, const EndpointInfo& endpoint);
// Windows' own per-app volume (0..1) and/or mute, as the volume mixer sets it:
// every playback session of the process, on every output. A system-wide
// setting of that app (Windows keeps it). Returns the sessions changed.
int setApplicationLevel(IMMDeviceEnumerator* enumerator, uint32_t pid, std::optional<float> volume,
                        std::optional<bool> muted, std::string* error = nullptr);

// Local definitions for KS audio format subtypes; avoids linking against
// ksuser/ksguid for the standard KSDATAFORMAT_SUBTYPE_* GUIDs.
extern const GUID KSCONST_SUBTYPE_IEEE_FLOAT;
extern const GUID KSCONST_SUBTYPE_PCM;

struct WfxDeleter {
    void operator()(WAVEFORMATEX* p) { CoTaskMemFree(p); }
};
using WfxPtr = std::unique_ptr<WAVEFORMATEX, WfxDeleter>;

std::string wideToUtf8(const wchar_t* w);
std::wstring utf8ToWide(const std::string& s);
std::string friendlyName(IMMDevice* dev);
bool nameContains(const std::string& hay, const std::string& needle);

bool isFloatWfx(const WAVEFORMATEX* wfx);
bool isPcm16Wfx(const WAVEFORMATEX* wfx);
WfxPtr makeFloatFormat(const WAVEFORMATEX* mix);
WfxPtr tryForceFloat(IAudioClient* client, const WAVEFORMATEX* mix);

// Short shared-mode periods (IAudioClient3): the period to ask for, in frames,
// from what the device offers (GetSharedModeEnginePeriod). About
// kShortPeriodFrames, a multiple of `fundamental`, within [min, max]; 0 when
// the device has nothing shorter than its default period.
constexpr uint32_t kShortPeriodFrames = 144; // 3 ms at 48 kHz
uint32_t chooseShortPeriod(uint32_t defaultFrames, uint32_t fundamental, uint32_t minFrames,
                           uint32_t maxFrames);

// Initialize `client` for a shared stream with a short period on `fmt` (which
// must be the device's mix format: Windows does no conversion in this mode).
// Returns the period in frames, 0 when the device or format does not allow it
// (the client is then unusable: activate a new one).
uint32_t initShortPeriod(IAudioClient* client, const WAVEFORMATEX* fmt, DWORD flags);

ComPtr<IMMDevice> findDevice(IMMDeviceEnumerator* enumerator, EDataFlow flow, const std::string& hint);
// Makes the endpoint (by WASAPI device ID) the Windows default for every role
// (console, multimedia, communications). A system-wide change.
bool setDefaultEndpoint(const std::string& deviceId, std::string* error = nullptr);
ComPtr<IMMDevice> findAnyDevice(IMMDeviceEnumerator* enumerator, const std::string& hint,
                                EDataFlow* foundFlow);

// Initialize COM as multi-threaded on the current thread once. Safe to call
// from any worker thread; does nothing after the first call.
void EnsureComInitializedOnThisThread();

// Activates an IAudioClient for process-loopback capture of `pid`.
// Waits up to `timeoutMs` for the asynchronous activation to complete.
ComPtr<IAudioClient> activateProcessLoopbackClient(uint32_t pid, DWORD timeoutMs = 10000);

// Fill `wfex` with the float 48 kHz stereo format used for process loopback.
bool initProcessLoopbackFormat(WAVEFORMATEXTENSIBLE& wfex);

// The answer of IAudioClient::GetBufferSize, or 10 ms if it failed or cannot be
// true (we ask for 0.2 s at most). Memory is reserved for this many frames.
uint32_t checkedBufferFrames(HRESULT hr, uint32_t frames, uint32_t sampleRate);

// Locate a SOFA HRTF dataset. If userPath is non-empty and the file exists, it
// is used; otherwise falls back to the bundled MIT KEMAR SOFA. The fallback
// searches from the repo root to paths relative to the executable so tests and
// installed builds both work.
std::string resolveHrtfPath(const std::string& userPath = std::string{});

// Format conversion: src (float) -> dst (float), handling sample-rate
// mismatch and channel-count mismatch via linear interpolation. Returns the
// frames written. The state carries over from one packet to the next, so a
// stream sounds the same however it is cut into packets.
struct ConvertState {
    static constexpr uint32_t kMaxChannels = 2;
    double position = 0.0;                  // of the next output frame, in source frames of the next packet
    std::array<float, kMaxChannels> last{}; // the last source frame of the packet before
};
uint32_t convertBuffer(const float* src, uint32_t srcFrames, uint32_t srcCh, float* dst,
                       uint32_t dstMaxFrames, uint32_t dstCh, double srcToDstRatio, ConvertState& state);

void pcm16ToFloat(const BYTE* src, size_t sampleCount, float* dst);

// ---------------------------------------------------------------------------
// Multi-reader ring buffer (float samples)
// ---------------------------------------------------------------------------
// One producer writes; each consumer keeps its own absolute read cursor.
// Slow consumers skip ahead when the producer laps the buffer, so fast
// consumers are not held back. All operations are lock-free but not wait-free;
// consumers read from a snapshot of m_head and may see a slightly stale head.
// The highest level seen over roughly the last second, for meters and checks
// that sample now and then. One writer (an audio thread), any readers.
class PeakHold {
public:
    void update(float peak)
    {
        const int64_t now = nowMs();
        const int64_t since = since_.load(std::memory_order_relaxed);
        if (now - since >= kWindowMs || peak >= held_.load(std::memory_order_relaxed)) {
            held_.store(peak, std::memory_order_relaxed);
            since_.store(now, std::memory_order_relaxed);
        }
        last_.store(now, std::memory_order_relaxed);
    }
    // 0 once nothing has been written for a while (a stopped stream).
    float get() const
    {
        if (nowMs() - last_.load(std::memory_order_relaxed) > 2 * kWindowMs) return 0.0f;
        return held_.load(std::memory_order_relaxed);
    }
    void reset()
    {
        held_.store(0.0f);
        since_.store(0);
        last_.store(0);
    }

private:
    static constexpr int64_t kWindowMs = 1000;
    static int64_t nowMs()
    {
        return std::chrono::duration_cast<std::chrono::milliseconds>(
                   std::chrono::steady_clock::now().time_since_epoch())
            .count();
    }
    std::atomic<float> held_{ 0.0f };
    std::atomic<int64_t> since_{ 0 };
    std::atomic<int64_t> last_{ 0 };
};

// A device that went away the normal way: unplugged, switched off, a
// Bluetooth profile change, or the Windows audio service restarting. Logged
// at info, not as an error (until 0.13.7 every unplug logged an error); the
// maintenance pass reopens the device when it is back. Other failures are
// errors.
inline bool deviceWentAway(HRESULT hr)
{
    return hr == AUDCLNT_E_DEVICE_INVALIDATED || hr == AUDCLNT_E_SERVICE_NOT_RUNNING;
}

// The QueryPerformanceCounter clock in 100 ns units: the clock WASAPI uses for
// its timestamps (u64QPCPosition, IAudioClock::GetPosition).
inline int64_t qpcNow100ns()
{
    static const int64_t freq = [] {
        LARGE_INTEGER f;
        QueryPerformanceFrequency(&f);
        return f.QuadPart;
    }();
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return static_cast<int64_t>((static_cast<long double>(c.QuadPart) * 10000000.0L) / freq);
}

// When the samples of a ring were recorded. The capture thread publishes an
// anchor after every packet: the ring's write index and the moment (QPC,
// 100 ns) the sample at that index was recorded, from WASAPI's own packet
// timestamp. Any thread can then turn a ring index into a recording time.
// Lock-free (a sequence lock), one writer.
class SampleClock {
public:
    explicit SampleClock(uint32_t samplesPerSecond = 96000) : samplesPerSec_(samplesPerSecond) {}

    void publish(uint64_t index, int64_t time100ns)
    {
        seq_.fetch_add(1, std::memory_order_acq_rel);
        index_.store(index, std::memory_order_relaxed);
        time_.store(time100ns, std::memory_order_relaxed);
        seq_.fetch_add(1, std::memory_order_release);
    }

    // The recording time of ring sample `index`; false before the first anchor.
    bool timeOf(uint64_t index, int64_t& time100ns) const
    {
        uint64_t anchor = 0;
        int64_t at = 0;
        for (;;) {
            const uint64_t s1 = seq_.load(std::memory_order_acquire);
            if (s1 & 1) continue;
            anchor = index_.load(std::memory_order_relaxed);
            at = time_.load(std::memory_order_relaxed);
            std::atomic_thread_fence(std::memory_order_acquire);
            if (seq_.load(std::memory_order_relaxed) == s1) break;
        }
        if (at == 0) return false;
        const auto delta = static_cast<long double>(static_cast<int64_t>(index - anchor));
        time100ns = at + static_cast<int64_t>(delta * 10000000.0L / samplesPerSec_);
        return true;
    }

private:
    const uint32_t samplesPerSec_; // interleaved samples per second
    std::atomic<uint64_t> seq_{ 0 };
    std::atomic<uint64_t> index_{ 0 };
    std::atomic<int64_t> time_{ 0 };
};

class MultiReaderRingBuffer {
public:
    void init(size_t capacity)
    {
        m_buf.assign(capacity, 0.0f);
        m_cap = capacity;
        m_head.store(0);
    }

    size_t capacity() const { return m_cap; }

    size_t write(const float* src, size_t n)
    {
        size_t head = m_head.load();
        for (size_t i = 0; i < n; ++i) {
            m_buf[(head + i) % m_cap] = src[i];
        }
        m_head.store(head + n);
        return n;
    }

    // Absolute write index; consumers can use this to initialize their read
    // cursor at the current head (skipping any data already in the buffer).
    size_t head() const { return m_head.load(); }

    // Number of samples available to read from `tail`.
    size_t available(size_t tail) const { return m_head.load() - tail; }

    // Copy `n` samples from absolute index `from` without moving any cursor.
    // The caller makes sure they have been written and not yet overwritten
    // (from + n <= head(), head() - from <= capacity()).
    void peek(float* dst, size_t n, size_t from) const
    {
        size_t at = from % m_cap;
        for (size_t i = 0; i < n; ++i) {
            dst[i] = m_buf[at];
            if (++at == m_cap) at = 0;
        }
    }

    // Read up to `n` samples into `dst`, advancing `tail`. Missing samples are
    // zero-filled. Returns the number of non-silent samples read.
    size_t readOrSilence(float* dst, size_t n, size_t& tail)
    {
        size_t head = m_head.load();
        if (head - tail > m_cap) {
            // Producer has lapped this consumer; skip the overwritten samples.
            tail = head - m_cap;
        }
        size_t got = std::min(n, head - tail);
        for (size_t i = 0; i < got; ++i) {
            dst[i] = m_buf[(tail + i) % m_cap];
        }
        for (size_t i = got; i < n; ++i) dst[i] = 0.0f;
        tail += got;
        return got;
    }

    // readOrSilence() for a real-time consumer that must not fall behind:
    // when more than `maxLag` samples are waiting (after a stall such as
    // system sleep, or after clock drift between capture and render devices
    // has accumulated), the cursor jumps forward so only `keepLag` samples
    // remain. Without this, any backlog smaller than the buffer capacity
    // persists forever as extra latency. Returns the samples read; sets
    // `resynced` when the cursor jumped.
    size_t readBounded(float* dst, size_t n, size_t& tail, size_t maxLag, size_t keepLag, bool& resynced)
    {
        resynced = false;
        const size_t head = m_head.load();
        if (head - tail > maxLag && keepLag < maxLag) {
            tail = head - keepLag;
            resynced = true;
        }
        return readOrSilence(dst, n, tail);
    }

private:
    std::vector<float> m_buf;
    std::atomic<size_t> m_head{ 0 };
    size_t m_cap{ 0 };
};

} // namespace anniaudio::core
