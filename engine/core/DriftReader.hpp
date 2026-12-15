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

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

#include "audio_utils.hpp"

namespace anniaudio::core {

// Reads one 48 kHz stereo source ring at an output's pace.
//
// A capture device and a render device run on separate clocks that differ by
// up to a few hundred parts per million. Read at exactly the render rate, a
// source then slowly runs dry (gaps) or piles up (growing delay, then a jump).
// DriftReader instead consumes the source slightly faster or slower than the
// output: a PI controller keeps the smoothed amount of waiting audio at a
// target (the integral term learns the clock difference, so the delay settles
// exactly on the target instead of beside it), and a 32-tap windowed-sinc fractional resampler plays it at
// the corrected rate (within +-2000 ppm, far below what anyone can hear). The filter is flat to 18 kHz and
// -0.13 dB at 20 kHz at every fractional position, so the treble does not waver as the position moves; it
// delays the audio by 15.5 frames (0.3 ms).
//
// When the source runs dry (a loopback capture sends nothing while silent,
// or a packet came late) the reader outputs silence and waits until the
// target is buffered again instead of playing scraps; a late packet (rather
// than a source that stopped) raises the target a little so it does not
// happen again. After a long stall (sleep/resume) it skips ahead.
//
// Not thread-safe: one reader belongs to one GroupBus source and is only
// called from the output's render thread. Allocation-free after the first
// read of the largest block size.
class DriftReader {
public:
    static constexpr uint32_t kRate = 48000;
    static constexpr uint32_t kChannels = 2;
    static constexpr uint32_t kTaps = 32;     // resampler filter length (frames)
    static constexpr uint32_t kPhases = 256;  // fractional positions in the filter table
    static constexpr double kMaxPpm = 2000.0; // largest rate correction
    // Controller gains. Proportional: per ms away from the target; integral:
    // per ms-second. Critically damped (Ki = Kp^2 / 4000); a disturbance
    // settles in about half a minute, and the measurement ripple left after
    // smoothing moves the pitch by a fraction of a cent.
    static constexpr double kPpmPerMs = 300.0;
    static constexpr double kPpmPerMsSec = 22.5;
    static constexpr double kSmoothingSec = 0.5;
    // A late packet raises the target by this much, up to half of maxLag.
    static constexpr uint32_t kBoostMs = 5;
    // Priming that takes longer than this was a stopped source, not a late
    // packet, and does not raise the target.
    static constexpr uint32_t kStopMs = 60;

    struct Bounds {
        uint32_t targetMs = 20;  // audio kept waiting, on average
        uint32_t maxLagMs = 100; // more than this waiting: skip ahead
    };

    // Start at the ring's current write position; the reader primes from there.
    void reset(const MultiReaderRingBuffer& ring);

    // Write `frames` stereo frames to `dst` (overwritten). Returns how many of
    // them came from the source; 0 means silence (priming or ran dry).
    uint32_t read(MultiReaderRingBuffer& ring, float* dst, uint32_t frames, const Bounds& bounds);

    // Source frames consumed per output frame (1.0 = no correction).
    double ratio() const { return ratio_; }
    double correctionPpm() const { return (ratio_ - 1.0) * 1e6; }
    // Smoothed audio waiting beyond what the last read needed, in ms.
    double fillMs() const { return fill_ / (kRate / 1000.0); }
    // Current target including any boost from late packets, in ms.
    double targetMs() const { return targetMs_; }
    bool priming() const { return priming_; }
    // The source position (ring frame index, fractional) played at the first
    // frame of the last block read, including the filter's delay.
    double blockStartFrame() const { return blockStart_; }
    uint64_t underruns() const { return underruns_; }
    uint64_t resyncs() const { return resyncs_; }

private:
    using Kernel = std::array<float, kTaps>;
    static const std::vector<Kernel>& kernels(); // kPhases + 1 rows

    size_t cursor_ = 0; // ring sample index of the first filter tap
    double frac_ = 0.0; // fractional position past cursor_, in frames
    double ratio_ = 1.0;
    double fill_ = 0.0; // smoothed, frames
    double integralPpm_ = 0.0;
    double blockStart_ = 0.0;
    bool fillValid_ = false;
    bool priming_ = true;
    bool started_ = false;      // has played since the last reset
    bool boostChecked_ = false; // this priming already raised the target
    uint64_t primingFrames_ = 0;
    uint32_t boostFrames_ = 0;
    double targetMs_ = 0.0;
    uint64_t underruns_ = 0;
    uint64_t resyncs_ = 0;
    std::vector<float> window_;
};

} // namespace anniaudio::core
