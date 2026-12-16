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
#include <memory>
#include <string>
#include <thread>
#include <vector>

#include "audio_utils.hpp"

namespace anniaudio::core {

// Configuration for a single InputProcessor. Mirrors the user-visible
// InputConfig in AudioMixerMatrix but lives in this header to avoid a circular
// include between InputProcessor and the matrix.
struct InputProcessorConfig {
    std::string name;
    std::string type = "device"; // "device" or "application"
    std::string source;          // endpoint name; for applications an exe name or a process id
    bool denoise = false;
    std::string eqPreset;
    bool spatial = false;
    float azimuth = 0.0f;
    float elevation = 0.0f;
    std::string hrtfPath; // "" -> bundled MIT KEMAR SOFA
    float volume = 1.0f;  // linear gain after the DSP (0..2)
    bool muted = false;
};

// Captures one input (device or application loopback), runs the capture-side DSP
// chain (RNNoise, EQ, optional HRTF spatialization), and writes the processed
// interleaved stereo result to a ring buffer at a fixed 48 kHz processing rate.
//
// Designed for the per-input DSP refactor: one InputProcessor per input,
// consumed by one or more GroupBus instances.
class InputProcessor {
public:
    static constexpr uint32_t kProcessingRate = 48000;
    static constexpr uint32_t kProcessingChannels = 2;

    InputProcessor();
    ~InputProcessor();

    // Open the capture endpoint and prepare DSP. Must not be called while running.
    bool init(const InputProcessorConfig& cfg);

    // Start the capture thread.
    bool start();

    // Stop the capture thread and release resources.
    void stop();

    bool running() const;

    // Interleaved stereo ring at 48 kHz. Single producer (this thread); multiple
    // consumers read via readOrSilence() with their own cursor.
    MultiReaderRingBuffer& outputRing();

    // Live direction change, glitch-free. No-op if spatial is not enabled.
    void setDirection(float azimuthDeg, float elevationDeg);
    // Live volume (linear, 0..2) and mute, ramped over one packet (no clicks).
    void setLevel(float volume, bool muted);

    // Peak and RMS level from the last processed packet (linear, same scale as
    // the matrix meters).
    float peak() const;
    float rms() const;

    // How old the newest captured audio is when it reaches the mixer, from
    // WASAPI's packet timestamps (ms, smoothed; 0 before the first packet or
    // when the device gives no timestamps). The capture side of the latency.
    float captureMs() const;
    // The capture period: how often packets arrive (ms). Short (about 3) for a
    // recording device that offers it, unless noise suppression is on.
    float periodMs() const;
    // When each sample of outputRing() was recorded.
    const SampleClock& sampleClock() const;

    // True once the capture endpoint disappeared (unplugged, disabled, process
    // exited). The capture thread has stopped; re-create the processor to retry.
    bool deviceLost() const;

    // Human-readable reason the last init()/start() failed, empty on success.
    std::string lastError() const;

    // True when the last init() failed because the capture device is not
    // connected (unplugged or disabled): a normal state, not an error.
    bool deviceMissing() const;

    // The process captured by an application input (the app's root process
    // for an exe-name source); 0 for device inputs or before init().
    uint32_t capturedPid() const;

    // Runtime toggles and source changes are not live; they require stop/init/start.
    // The owning matrix should recreate the InputProcessor when those change.

private:
    class Impl;
    std::unique_ptr<Impl> p;
};

} // namespace anniaudio::core
