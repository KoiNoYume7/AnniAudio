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

#include "AudioMixerMatrixImpl.hpp"
#include "sweep_finder.hpp"

namespace anniaudio::core {

namespace {

std::string defaultCaptureName()
{
    EnsureComInitializedOnThisThread();
    ComPtr<IMMDeviceEnumerator> en;
    if (FAILED(createDeviceEnumerator(en))) return {};
    auto dev = findDevice(en.Get(), eCapture, "");
    return dev ? friendlyName(dev.Get()) : std::string();
}

int64_t unixNow()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch())
        .count();
}

} // namespace

SoundTestResult AudioMixerMatrix::runSoundTest(const std::string& outputName, const std::string& input,
                                               float level)
{
    constexpr uint32_t kRate = InputProcessor::kProcessingRate;
    constexpr uint32_t kCh = InputProcessor::kProcessingChannels;
    constexpr size_t kSpacing = kRate * 8 / 10; // between repeats, 0.8 s
    constexpr double kMaxAfterS = 2.0;          // the longest delay looked for
    constexpr double kMaxSpreadMs = 2.0;        // repeats must agree this well

    SoundTestResult r;
    r.output = outputName;
    r.input = input.empty() ? defaultCaptureName() : input;
    if (r.input.empty()) {
        r.error = "no recording device to listen with";
        return r;
    }
    if (m_impl->soundTestRunning.exchange(true)) {
        r.error = "another sound test is running";
        return r;
    }
    struct Done {
        AudioMixerMatrix* m;
        bool startedHere = false;
        ~Done()
        {
            std::lock_guard<std::recursive_mutex> lk(m->m_impl->mtx);
            if (startedHere) {
                bool hasBus = false;
                for (const auto& bkv : m->m_impl->groupBuses)
                    if (bkv.first.second == m->m_impl->soundTestOutput) hasBus = true;
                auto* o = m->m_impl->findOutputMixer(m->m_impl->soundTestOutput);
                if (o && !hasBus && o->running()) o->stop();
            }
            m->m_impl->soundTestOutput.clear();
            m->m_impl->soundTestRunning.store(false);
        }
    } done{ this };

    // The output: playing (started for the test if no group feeds it) and not muted.
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto* o = m_impl->findOutputMixer(outputName);
        if (!o) {
            r.error = m_impl->pendingOutputs.count(outputName) ? "the output is offline" : "output not found";
            return r;
        }
        if (o->masterMuted()) {
            r.error = "the output is muted";
            return r;
        }
        m_impl->soundTestOutput = outputName;
        if (!o->running()) {
            if (!o->start()) {
                r.error = "could not start the output";
                return r;
            }
            done.startedHere = true;
        }
    }

    // The mic, raw: no noise suppression (it would remove the sweep).
    InputProcessor mic;
    InputProcessorConfig mc;
    mc.name = "sound test";
    mc.type = "device";
    mc.source = r.input;
    if (!mic.init(mc) || !mic.start()) {
        r.error = "could not open '" + r.input + "': " + mic.lastError();
        return r;
    }
    const auto& ring = mic.outputRing();
    const auto& clock = mic.sampleClock();
    const auto deadline = [](double s) {
        return std::chrono::steady_clock::now() + std::chrono::milliseconds(static_cast<int>(s * 1000));
    };
    // Let the mic settle (some ramp up their gain), and wait for timestamps.
    int64_t t = 0;
    for (auto until = deadline(1.0); std::chrono::steady_clock::now() < until;) {
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        if (clock.timeOf(ring.head(), t) &&
            std::chrono::steady_clock::now() > until - std::chrono::milliseconds(700))
            break;
    }
    if (!clock.timeOf(ring.head(), t)) {
        r.error = "'" + r.input + "' gives no audio or no timestamps";
        return r;
    }

    // Record from here; play the sweeps.
    const size_t startIdx = ring.head() - ring.head() % kCh;
    const std::vector<float> sweep = dsp::makeSweep(kRate);
    std::vector<float> signal((kSoundTestRepeats - 1) * kSpacing + sweep.size(), 0.0f);
    const float gain = std::clamp(level, 0.0f, 1.0f);
    for (int k = 0; k < kSoundTestRepeats; ++k)
        for (size_t i = 0; i < sweep.size(); ++i) signal[k * kSpacing + i] = gain * sweep[i];
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        auto* o = m_impl->findOutputMixer(outputName);
        if (!o || !o->playTestSignal(signal)) {
            r.error = "the output went away";
            return r;
        }
        r.pathMs = o->pathMs();
    }
    ANNI_LOGI("mixer", "sound test: '%s' -> '%s' at %.0f %%", outputName.c_str(), r.input.c_str(),
              gain * 100.0f);

    std::vector<float> rec;
    std::vector<float> tmp;
    size_t copied = startIdx;
    OutputMixer::TestSignalTiming timing;
    for (auto until = deadline(8.0); std::chrono::steady_clock::now() < until;) {
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        const size_t head = ring.head() - ring.head() % kCh;
        if (head - copied > ring.capacity()) {
            r.error = "the recording fell behind";
            return r;
        }
        tmp.resize(head - copied);
        ring.peek(tmp.data(), tmp.size(), copied);
        for (size_t i = 0; i + 1 < tmp.size(); i += kCh) rec.push_back(0.5f * (tmp[i] + tmp[i + 1]));
        copied = head;
        {
            std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
            auto* o = m_impl->findOutputMixer(outputName);
            if (!o || !o->running()) {
                r.error = "the output stopped during the test";
                return r;
            }
            timing = o->testSignalTiming();
            r.queueMs = o->bufferedMs();
        }
        const double lastPlay =
            static_cast<double>(timing.playAt) +
            static_cast<double>((kSoundTestRepeats - 1) * kSpacing + sweep.size()) * 1e7 / kRate;
        if (timing.done && timing.playAt != 0 &&
            static_cast<double>(qpcNow100ns()) > lastPlay + kMaxAfterS * 1e7)
            break;
    }
    mic.stop();
    if (!timing.done) {
        r.error = "the output did not play the test sound";
        return r;
    }
    if (timing.playAt == 0) {
        r.error = "the output does not report its play position";
        return r;
    }
    r.queueMs = static_cast<float>(timing.playAt - timing.writtenAt) / 10000.0f;

    // Find each repeat where it can be: from just before Windows plays it.
    int64_t recStart = 0;
    clock.timeOf(startIdx, recStart);
    dsp::SweepFinder finder(sweep);
    finder.analyse(rec.data(), rec.size());
    std::vector<double> after;
    double weakest = 0.0;
    for (int k = 0; k < kSoundTestRepeats; ++k) {
        const double playK =
            static_cast<double>(timing.playAt) + static_cast<double>(k * kSpacing) * 1e7 / kRate;
        const double idx = (playK - static_cast<double>(recStart)) * kRate / 1e7;
        const auto from = static_cast<size_t>(std::max(0.0, idx - 0.05 * kRate));
        const auto to = static_cast<size_t>(std::max(0.0, idx + kMaxAfterS * kRate));
        const auto hit = finder.find(from, to);
        if (!hit.found) continue;
        const auto whole = static_cast<size_t>(hit.at);
        int64_t heardAt = 0;
        if (!clock.timeOf(startIdx + whole * kCh, heardAt)) continue;
        const double heard =
            static_cast<double>(heardAt) + (hit.at - static_cast<double>(whole)) * 1e7 / kRate;
        after.push_back((heard - playK) / 10000.0);
        weakest = after.size() == 1 ? hit.snr : std::min(weakest, hit.snr);
    }
    r.heard = static_cast<int>(after.size());
    r.snr = static_cast<float>(weakest);
    if (after.empty()) {
        // Even a quiet room is far above this: nothing at all reaches the mic.
        const float loudest = std::accumulate(rec.begin(), rec.end(), 0.0f,
                                              [](float a, float b) { return std::max(a, std::fabs(b)); });
        if (loudest < 1e-5f) {
            r.error = "'" + r.input +
                      "' records only silence: is it muted (a key, a switch on the mic), or blocked in "
                      "Windows' privacy settings?";
            return r;
        }
        r.error = "the mic did not hear the test sound: turn the volume up or bring the mic closer";
        return r;
    }
    std::sort(after.begin(), after.end());
    r.spreadMs = static_cast<float>(after.back() - after.front());
    r.afterWindowsMs = static_cast<float>(after[after.size() / 2]);
    if (after.size() < 2 || r.spreadMs > kMaxSpreadMs) {
        r.error = after.size() < 2 ? "heard only one of the test sounds: too quiet or too noisy"
                                   : "the repeats disagree: too much echo or noise; try with the mic closer";
        return r;
    }
    if (r.afterWindowsMs < -20.0f) {
        r.error = "the mic's timestamps are off (it heard the sound before it was played)";
        return r;
    }
    r.ok = true;
    r.at = unixNow();
    ANNI_LOGI("mixer",
              "sound test: '%s' -> '%s': %.1f ms after Windows (queue %.1f ms, spread %.2f ms, %d/%d heard)",
              outputName.c_str(), r.input.c_str(), r.afterWindowsMs, r.queueMs, r.spreadMs, r.heard,
              kSoundTestRepeats);
    {
        std::lock_guard<std::recursive_mutex> lk(m_impl->mtx);
        m_impl->soundTests[outputName] = r;
    }
    return r;
}

} // namespace anniaudio::core
