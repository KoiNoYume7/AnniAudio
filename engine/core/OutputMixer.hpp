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
    void clearGroupBuses();

    void setMasterVolume(float v); // linear
    void setMasterMuted(bool muted);
    float masterVolume() const;
    bool masterMuted() const;

    float masterPeak() const;
    float masterRms() const;

    const std::string& outputName() const;

private:
    class Impl;
    std::unique_ptr<Impl> p;
};

} // namespace anniaudio::core
