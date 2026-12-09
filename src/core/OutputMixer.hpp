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
