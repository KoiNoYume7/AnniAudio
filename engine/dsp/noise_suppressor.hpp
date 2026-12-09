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

#include <cstdint>
#include <vector>

#include "rnnoise.h"

// ── Real-time RNNoise wrapper ──
//
// Processes interleaved float audio one RNNoise frame (480 samples, 10 ms @ 48 kHz)
// at a time, per channel. Designed to run on the engine's audio thread after
// prepare(). If the incoming buffer size is not a multiple of the frame size, only
// complete frames are processed and the tail is left unprocessed.

namespace anniaudio::dsp {

class NoiseSuppressor {
public:
    NoiseSuppressor() = default;
    ~NoiseSuppressor();

    NoiseSuppressor(const NoiseSuppressor&) = delete;
    NoiseSuppressor& operator=(const NoiseSuppressor&) = delete;

    // Allocate a DenoiseState per channel. Real-time safe after this returns.
    void prepare(uint32_t channels);

    // Process interleaved float samples in-place.
    void process(float* interleaved, uint32_t frames, uint32_t channels);

    bool prepared() const noexcept { return prepared_; }
    int  frameSize() const noexcept { return frameSize_; }

private:
    void cleanup();

    int frameSize_ = 0;
    uint32_t channels_ = 0;
    bool prepared_ = false;
    std::vector<DenoiseState*> states_;
    std::vector<float> tmpIn_;
    std::vector<float> tmpOut_;
};

} // namespace anniaudio::dsp
