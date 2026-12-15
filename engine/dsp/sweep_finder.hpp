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

#include <cstddef>
#include <cstdint>
#include <vector>

// ── Acoustic latency test signal and detector ──
//
// The test plays a short sweep through an output and records it with a mic.
// SweepFinder locates the sweep in the recording by cross-correlation (FFT),
// using the envelope of the correlation so the speaker's and mic's phase
// response does not shift the peak by a carrier period. In a room the direct
// sound arrives first and the echoes later, so the earliest strong peak wins,
// not the strongest. Accurate to a fraction of a sample with a clear signal.

namespace anniaudio::dsp {

// A linear sweep, 400 Hz to 7 kHz in 120 ms, with 5 ms fades: the band every
// small speaker and laptop mic reproduces.
std::vector<float> makeSweep(uint32_t rate);

class SweepFinder {
public:
    explicit SweepFinder(std::vector<float> sweep);

    // Correlate a whole mono recording once; find() then searches it.
    void analyse(const float* recording, size_t n);

    struct Hit {
        bool found = false;
        double at = 0.0;  // recording sample where the sweep starts (fractional)
        double snr = 0.0; // peak over the median of the window
    };
    // The earliest strong sweep starting in [from, to). Not found when the
    // peak does not stand out from the noise (snr below kMinSnr).
    Hit find(size_t from, size_t to) const;

    static constexpr double kMinSnr = 12.0;

private:
    std::vector<float> sweep_;
    std::vector<float> env_; // correlation envelope per start position
};

} // namespace anniaudio::dsp
