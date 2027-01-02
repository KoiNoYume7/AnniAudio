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
#include <thread>
#include <vector>

#include "GroupBus.hpp"
#include "audio_utils.hpp"

namespace anniaudio::core {

// WASAPI render endpoint. Sums the output of one or more GroupBuses, applies
// master volume/mute, and writes to the audio device.
class OutputMixer {
public:
    OutputMixer();
    ~OutputMixer();

    // Open the render endpoint. Must not be called while running.
    bool init(const std::string& outputHint);

    // Start the render thread.
    bool start();

    // Stop rendering. The device stays open, so start() can resume later; the
    // endpoint is released by init() or the destructor.
    void stop();

    // True while the render thread is running and the device is healthy.
    bool running() const;

    // True once the endpoint disappeared (unplugged/disabled). Re-init to retry.
    bool isOpen() const; // false before init(), and after one that failed
    bool deviceLost() const;

    // Human-readable reason the last init()/start() failed, empty on success.
    std::string lastError() const;

    // True when the last init() failed because the device is not connected
    // (unplugged or disabled): a normal state, not an error.
    bool deviceMissing() const;

    // Group buses feeding this output. Can be changed while running; the list is
    // snapshotted on each render pass.
    void addGroupBus(std::shared_ptr<GroupBus> bus);
    void removeGroupBus(const GroupBus* bus);
    // Whether this output mixes `bus`, and how many buses it mixes: the
    // matrix checks it after a rebuild (an output replaced by a new object
    // starts with none).
    bool hasGroupBus(const GroupBus* bus) const;
    size_t groupBusCount() const;

    // Tests only (--test-hooks): the render thread acts as if the device had
    // disappeared, as on a real unplug or driver reset; on an output that is
    // not playing, its next start fails as on a device gone before it started.
    void injectDeviceLoss();
    // Tests only: the next init() fails with this reason, as a device that is
    // connected but cannot be opened does.
    void failNextInit(const std::string& reason);
    // Tests only: every output waits this long before each mix, so that a change of
    // the routes lands in the middle of one, and reports a bus that was taken off
    // but still has inputs.
    static void slowMixForTests(uint32_t ms);

    // The output's level and mute. While the output follows the Windows volume
    // (see setWindowsVolumeLinked) these read and set the device's Windows
    // volume (0..1) and mute; otherwise they are the engine's own gain, applied
    // before the audio reaches Windows.
    void setMasterVolume(float v); // linear
    void setMasterMuted(bool muted);
    float masterVolume() const;
    bool masterMuted() const;

    // Set the engine's own gain and mute without touching Windows, for
    // restoring saved levels. Used while the output does not follow Windows.
    void setSoftwareLevels(float v, bool muted);

    // Follow the device's Windows volume and mute: the level controls change
    // Windows' setting and Windows' changes (volume flyout, headset buttons)
    // show up here. The engine's own gain is then fixed at unity. Switching it
    // off resets the engine gain to unity and unmutes, so the loudness does
    // not jump: Windows keeps its level.
    void setWindowsVolumeLinked(bool linked);
    // True while the output follows Windows (requested and the device has a
    // Windows volume control).
    bool windowsVolumeLinked() const;

    // How much audio the output keeps queued at the device, in milliseconds:
    // 10..200, never less than two device periods. 0 is automatic, the lowest
    // that works: a device that offers short periods (and keeps time with
    // them) runs with them, about 3 ms, and queues its whole small buffer of
    // about two periods; any other starts at kAutoStartPeriods periods (20 ms
    // with Windows' usual 10 ms) and adds one period after each glitch, up to
    // kAutoMaxLatencyMs. Whether a device gets short periods is decided by
    // init(): switching between 0 and a set value needs an init().
    // Below kLowLatencyBelowMs each source also keeps less audio waiting (see
    // GroupBus::setLagBounds). Can be changed while running.
    static constexpr uint32_t kAutoStartPeriods = 2;
    static constexpr uint32_t kAutoMaxLatencyMs = 50;
    static constexpr uint32_t kLowLatencyBelowMs = 100;
    void setLatencyMs(uint32_t ms);
    uint32_t latencyMs() const; // the setting; 0 = automatic
    // Measured: audio queued at the device after each write, smoothed (ms).
    float bufferedMs() const;
    // Measured: audio waiting at the sources feeding this output (the
    // average over playing sources, ms), and the largest clock correction
    // among them (ppm). See DriftReader.
    float sourceMs() const;
    float driftPpm() const;
    // Measured: from the moment a source's audio was recorded to the moment
    // this device plays it, as far as Windows can tell (capture packet
    // timestamps and the device's play position), the slowest source, ms;
    // 0 = unknown. Anything after the device driver (a Bluetooth link, the
    // speaker itself) and before the capture timestamp is not included.
    float pathMs() const;
    // The device period in use (ms) and whether it is a short one (see
    // setLatencyMs).
    float periodMs() const;
    bool shortPeriod() const;
    // Short periods misbehaved on this device (its clock ran off by more than
    // kMaxShortPeriodPpm, or it kept glitching): reopen it with short periods
    // not allowed. shortPeriodProblem() says what happened.
    static constexpr double kMaxShortPeriodPpm = 1000.0;
    bool shortPeriodFailed() const;
    std::string shortPeriodProblem() const;
    void setShortPeriodAllowed(bool allowed); // takes effect at the next init()
    // Counted since the stream started: the device ran dry (an audible gap)
    // and a source feeding it ran dry (waited for, a gap in that source).
    uint64_t glitches() const;
    uint64_t underruns() const;

    // Sound test: plays `signal` (mono, 48 kHz) once on every channel, on top
    // of the mix and regardless of the master volume (the device's Windows
    // volume still applies). False while another one is playing.
    bool playTestSignal(std::vector<float> signal);
    struct TestSignalTiming {
        bool done = false;     // the whole signal is written
        int64_t writtenAt = 0; // when its first frame was written (QPC, 100 ns)
        int64_t playAt = 0;    // when Windows plays that frame (QPC, 100 ns; 0 = unknown)
    };
    TestSignalTiming testSignalTiming() const;

    float masterPeak() const;
    float masterRms() const;
    // The highest master peak over about the last second.
    float heldPeak() const;

    const std::string& outputName() const;

private:
    class Impl;
    std::unique_ptr<Impl> p;
};

} // namespace anniaudio::core
