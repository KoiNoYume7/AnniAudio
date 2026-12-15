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

#include <atomic>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "InputProcessor.hpp"

namespace anniaudio::core {

// One group bus for a specific (group, output) pair. It reads from the 48 kHz
// stereo rings of all InputProcessors feeding the group, mixes them, applies the
// group gain/mute, and sums into the output's buffer. It performs channel
// conversion (e.g. stereo to mono) but not resampling; OutputMixer renders at a
// fixed 48 kHz and relies on WASAPI's AUTOCONVERTPCM flag for final device format
// conversion.
//
// This class is not a thread; it is driven from the OutputMixer render callback.
class GroupBus {
public:
    GroupBus();
    ~GroupBus();

    void addInput(InputProcessor& input);
    // Blocks until any mix() in progress has finished; afterwards the bus no
    // longer touches `input`, so it may be destroyed.
    void removeInput(InputProcessor& input);
    void clearInputs();

    void setGain(float gain); // linear
    void setMuted(bool muted);
    float gain() const;
    bool muted() const;

    // Peak and RMS level from the last mix() call (linear).
    float peak() const;
    float rms() const;

    // Fill `dst` (interleaved `channels` x `frames`) with the mixed group signal.
    // `rate` is the destination sample rate. The first call sizes internal scratch
    // buffers; after that it is allocation-free.
    void mix(float* dst, uint32_t frames, uint32_t rate, uint32_t channels);

    // Current inputs feeding this bus.
    std::vector<InputProcessor*> inputProcessors() const;

    // How often a source's read cursor was pulled forward because it had
    // fallen too far behind (sleep/resume, clock drift). Diagnostics only.
    uint64_t resyncCount() const { return resyncs_.load(); }

    // Latency bounds for each source, in milliseconds of audio.
    static constexpr uint32_t kMaxLagMs = 100; // resync when more is waiting
    static constexpr uint32_t kKeepLagMs = 20; // ...down to this much
    // Tighter bounds for a low-latency output (a mic cable): a source may
    // trail by less before the cursor skips ahead.
    static constexpr uint32_t kLowLatencyMaxLagMs = 40;
    static constexpr uint32_t kLowLatencyKeepLagMs = 10;
    void setLagBounds(uint32_t maxLagMs, uint32_t keepLagMs);

private:
    struct Source {
        InputProcessor* input = nullptr;
        size_t readCursor = 0;
        std::vector<float> srcBuf;
    };

    std::vector<std::shared_ptr<Source>> sources_;
    mutable std::mutex sourceMutex_;

    std::atomic<float> gain_{ 1.0f };
    std::atomic<bool> muted_{ false };
    std::atomic<float> peak_{ 0.0f };
    std::atomic<float> rms_{ 0.0f };
    std::atomic<uint64_t> resyncs_{ 0 };
    std::atomic<uint32_t> maxLagMs_{ kMaxLagMs };
    std::atomic<uint32_t> keepLagMs_{ kKeepLagMs };
};

} // namespace anniaudio::core
