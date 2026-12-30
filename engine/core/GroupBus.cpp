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

#include "GroupBus.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>

#include "audio_utils.hpp"

namespace anniaudio::core {

GroupBus::GroupBus() = default;
GroupBus::~GroupBus() = default;

void GroupBus::addInput(InputProcessor& input)
{
    std::lock_guard<std::mutex> lk(sourceMutex_);
    for (const auto& s : sources_) {
        if (s->input == &input) return;
    }
    auto s = std::make_shared<Source>();
    s->input = &input;
    s->reader.reset(input.outputRing());
    sources_.push_back(s);
}

void GroupBus::removeInput(InputProcessor& input)
{
    std::lock_guard<std::mutex> lk(sourceMutex_);
    sources_.erase(std::remove_if(sources_.begin(), sources_.end(),
                                  [&input](const std::shared_ptr<Source>& s) { return s->input == &input; }),
                   sources_.end());
}

void GroupBus::clearInputs()
{
    std::lock_guard<std::mutex> lk(sourceMutex_);
    sources_.clear();
}

void GroupBus::setGain(float gain)
{
    gain_.store(gain);
}

void GroupBus::setMuted(bool muted)
{
    muted_.store(muted);
}

float GroupBus::gain() const
{
    return gain_.load();
}

bool GroupBus::muted() const
{
    return muted_.load();
}

float GroupBus::peak() const
{
    return peak_.load();
}

float GroupBus::rms() const
{
    return rms_.load();
}

DriftReader::Bounds GroupBus::boundsFor(const InputProcessor& input, DriftReader::Bounds bounds)
{
    // A source that delivers small packets needs less waiting: about one
    // packet plus 2 ms for scheduling. Only at low latency; never above the
    // bus's own target.
    if (bounds.targetMs <= kLowLatencyKeepLagMs) {
        const auto perPacket = static_cast<uint32_t>(std::ceil(input.periodMs())) + 2;
        bounds.targetMs = std::clamp(perPacket, std::min(kMinKeepLagMs, bounds.targetMs), bounds.targetMs);
    }
    return bounds;
}

void GroupBus::setLagBounds(uint32_t maxLagMs, uint32_t keepLagMs)
{
    maxLagMs_.store(maxLagMs);
    keepLagMs_.store(keepLagMs);
}

void GroupBus::mix(float* dst, uint32_t frames, uint32_t rate, uint32_t channels, int64_t playAt)
{
    pathMs_.store(0.0f);
    const size_t totalSamples = static_cast<size_t>(frames) * channels;
    if (totalSamples == 0) return;

    std::fill_n(dst, totalSamples, 0.0f);

    if (muted_.load()) {
        // A muted group's meters read silence (they used to keep the last
        // level, frozen, for as long as the group stayed muted).
        peak_.store(0.0f);
        rms_.store(0.0f);
        return;
    }

    // Hold the source lock for the whole mix. removeInput()/clearInputs() take
    // the same lock, so once they return no mix can still be reading from the
    // removed InputProcessor and the matrix may destroy it safely. Contention
    // only happens during (rare) structural changes.
    std::lock_guard<std::mutex> lk(sourceMutex_);
    auto& local = sources_;

    constexpr uint32_t srcCh = InputProcessor::kProcessingChannels;
    static_assert(srcCh == 2, "the mixing below reads stereo sources");
    static_assert(InputProcessor::kProcessingRate == DriftReader::kRate);
    static_assert(InputProcessor::kProcessingChannels == DriftReader::kChannels);
    const size_t needSamples = static_cast<size_t>(frames) * srcCh;
    const DriftReader::Bounds bounds{ keepLagMs_.load(), maxLagMs_.load() };

    double fillSum = 0.0;
    double worstPpm = 0.0;
    double worstPath = 0.0;
    uint32_t playing = 0;
    for (auto& s : local) {
        if (!s || !s->input) continue;
        auto& ring = s->input->outputRing();
        if (s->srcBuf.size() < needSamples) s->srcBuf.resize(needSamples);

        const uint32_t gotFrames =
            s->reader.read(ring, s->srcBuf.data(), frames, boundsFor(*s->input, bounds));
        if (const uint64_t n = s->reader.resyncs(); n != s->resyncsSeen) {
            resyncs_.fetch_add(n - s->resyncsSeen, std::memory_order_relaxed);
            s->resyncsSeen = n;
        }
        if (const uint64_t n = s->reader.underruns(); n != s->underrunsSeen) {
            underruns_.fetch_add(n - s->underrunsSeen, std::memory_order_relaxed);
            s->underrunsSeen = n;
        }
        if (gotFrames == 0) continue;
        int64_t recordedAt = 0;
        if (playAt != 0 && s->input->sampleClock().timeOf(
                               static_cast<uint64_t>(s->reader.blockStartFrame() * srcCh), recordedAt)) {
            worstPath = std::max(worstPath, static_cast<double>(playAt - recordedAt) / 10000.0);
        }
        fillSum += s->reader.fillMs();
        if (std::fabs(s->reader.correctionPpm()) > std::fabs(worstPpm)) worstPpm = s->reader.correctionPpm();
        ++playing;

        const float* src = s->srcBuf.data();
        if (channels == 2) {
            for (uint32_t f = 0; f < gotFrames; ++f) {
                dst[f * 2 + 0] += src[f * 2 + 0];
                dst[f * 2 + 1] += src[f * 2 + 1];
            }
        } else if (channels == 1) {
            for (uint32_t f = 0; f < gotFrames; ++f) {
                dst[f] += (src[f * 2 + 0] + src[f * 2 + 1]) * 0.5f;
            }
        } else {
            for (uint32_t f = 0; f < gotFrames; ++f) {
                for (uint32_t c = 0; c < channels; ++c) {
                    float v = (c < srcCh) ? src[f * srcCh + c] : 0.0f;
                    dst[f * channels + c] += v;
                }
            }
        }
    }

    float g = gain_.load();
    if (g != 1.0f) {
        for (size_t i = 0; i < totalSamples; ++i) dst[i] *= g;
    }

    // Update peak/rms meters.
    float maxAbs = 0.0f;
    float sumSq = 0.0f;
    for (size_t i = 0; i < totalSamples; ++i) {
        float a = std::fabs(dst[i]);
        if (a > maxAbs) maxAbs = a;
        sumSq += dst[i] * dst[i];
    }
    fillMs_.store(playing ? static_cast<float>(fillSum / playing) : 0.0f);
    driftPpm_.store(static_cast<float>(worstPpm));
    pathMs_.store(static_cast<float>(worstPath));
    peak_.store(maxAbs);
    rms_.store(totalSamples > 0 ? std::sqrt(sumSq / static_cast<float>(totalSamples)) : 0.0f);

    (void)rate; // OutputMixer is fixed at 48 kHz; rate is ignored.
}

std::vector<InputProcessor*> GroupBus::inputProcessors() const
{
    std::lock_guard<std::mutex> lk(sourceMutex_);
    std::vector<InputProcessor*> out;
    out.reserve(sources_.size());
    for (const auto& s : sources_) {
        if (s && s->input) out.push_back(s->input);
    }
    return out;
}

} // namespace anniaudio::core
