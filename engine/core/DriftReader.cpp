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

#include "DriftReader.hpp"

#include <algorithm>
#include <cmath>

#include <emmintrin.h>

namespace anniaudio::core {

namespace {

constexpr double kPi = 3.14159265358979323846;

// Modified Bessel function of the first kind, order 0 (for the Kaiser window).
double besselI0(double x)
{
    double sum = 1.0;
    double term = 1.0;
    for (int k = 1; k < 64; ++k) {
        term *= (x / 2.0) / k;
        const double t2 = term * term;
        sum += t2;
        if (t2 < 1e-14 * sum) break;
    }
    return sum;
}

} // namespace

const std::vector<DriftReader::Kernel>& DriftReader::kernels()
{
    // Windowed sinc, one row per fractional position f in [0, 1]. Tap j sits
    // at x = j - (kTaps/2 - 1) - f source frames from the output instant, so
    // row kPhases equals row 0 shifted by one tap and rows interpolate
    // smoothly. Each row is normalised to unity gain at DC.
    static const std::vector<Kernel> table = [] {
        constexpr double kBeta = 7.0;    // Kaiser window
        constexpr double kCutoff = 0.47; // cycles per sample: 22.6 kHz at 48 kHz
        constexpr double kHalf = kTaps / 2.0;
        const double i0Beta = besselI0(kBeta);
        std::vector<Kernel> t(kPhases + 1);
        for (uint32_t p = 0; p <= kPhases; ++p) {
            const double f = static_cast<double>(p) / kPhases;
            double sum = 0.0;
            std::array<double, kTaps> row{};
            for (uint32_t j = 0; j < kTaps; ++j) {
                const double x = static_cast<double>(j) - (kHalf - 1.0) - f;
                const double sinc = x == 0.0 ? 2.0 * kCutoff : std::sin(2.0 * kPi * kCutoff * x) / (kPi * x);
                const double u = x / kHalf;
                const double w = std::fabs(u) < 1.0 ? besselI0(kBeta * std::sqrt(1.0 - u * u)) / i0Beta : 0.0;
                row[j] = sinc * w;
                sum += row[j];
            }
            for (uint32_t j = 0; j < kTaps; ++j) t[p][j] = static_cast<float>(row[j] / sum);
        }
        return t;
    }();
    return table;
}

void DriftReader::reset(const MultiReaderRingBuffer& ring)
{
    cursor_ = ring.head();
    frac_ = 0.0;
    ratio_ = 1.0;
    fill_ = 0.0;
    integralPpm_ = 0.0;
    fillValid_ = false;
    priming_ = true;
    started_ = false;
    boostChecked_ = false;
    primingFrames_ = 0;
    boostFrames_ = 0;
}

uint32_t DriftReader::read(MultiReaderRingBuffer& ring, float* dst, uint32_t frames, const Bounds& bounds)
{
    std::fill_n(dst, static_cast<size_t>(frames) * kChannels, 0.0f);
    if (frames == 0) return 0;

    constexpr double perMs = kRate / 1000.0;
    const double maxLag = bounds.maxLagMs * perMs;
    // Late packets may raise the target up to half of maxLag.
    const double boostRoom = std::max(0.0, maxLag / 2.0 - bounds.targetMs * perMs);
    boostFrames_ = static_cast<uint32_t>(std::min<double>(boostFrames_, boostRoom));
    double target = bounds.targetMs * perMs + boostFrames_;
    targetMs_ = target / perMs;

    // Frames this block reads: output k sits at frac_ + k * ratio_ and its
    // filter covers kTaps frames from there.
    const auto needFor = [&]() {
        return static_cast<size_t>(std::floor(frac_ + (frames - 1) * ratio_)) + kTaps;
    };
    size_t need = needFor();

    const size_t head = ring.head();
    size_t availSamples = head - cursor_;
    const bool lapped = availSamples > ring.capacity();
    size_t avail = availSamples / kChannels;

    if (lapped || static_cast<double>(avail) > static_cast<double>(need) + maxLag) {
        // A long stall (sleep/resume, a hung device): skip the backlog and
        // keep only the target waiting.
        const size_t keep = (need + static_cast<size_t>(target)) * kChannels;
        cursor_ = head - std::min(keep, head);
        frac_ = 0.0;
        fillValid_ = false;
        priming_ = false;
        started_ = true;
        ++resyncs_;
        need = needFor();
        avail = (head - cursor_) / kChannels;
    }

    if (priming_) {
        primingFrames_ += frames;
        if (static_cast<double>(avail) < static_cast<double>(need) + target) return 0;
        // A short wait means a packet came late, not that the source stopped:
        // keep a little more in hand from now on.
        if (started_ && !boostChecked_ && primingFrames_ <= kStopMs * perMs) {
            boostChecked_ = true;
            boostFrames_ = static_cast<uint32_t>(std::min(boostFrames_ + kBoostMs * perMs, boostRoom));
            target = bounds.targetMs * perMs + boostFrames_;
            targetMs_ = target / perMs;
            if (static_cast<double>(avail) < static_cast<double>(need) + target) return 0;
        }
        priming_ = false;
        started_ = true;
        fillValid_ = false;
    } else if (avail < need) {
        ++underruns_;
        priming_ = true;
        boostChecked_ = false;
        primingFrames_ = frames;
        return 0;
    }

    // Resample: output k = sum over the window from floor(pos), with the
    // filter row for the fractional part (interpolated between table rows).
    if (window_.size() < need * kChannels) window_.resize(need * kChannels);
    ring.peek(window_.data(), need * kChannels, cursor_);
    const auto& table = kernels();
    static_assert(kChannels == 2 && kTaps % 4 == 0);
    // Output k sits at tap kTaps/2 - 1 + fraction of its window.
    blockStart_ = static_cast<double>(cursor_ / kChannels) + frac_ + (kTaps / 2 - 1);
    double pos = frac_;
    for (uint32_t k = 0; k < frames; ++k) {
        const auto i = static_cast<size_t>(pos);
        const double pf = (pos - static_cast<double>(i)) * kPhases;
        const auto ph = static_cast<size_t>(pf);
        const __m128 a = _mm_set1_ps(static_cast<float>(pf - static_cast<double>(ph)));
        const Kernel& k0 = table[ph];
        const Kernel& k1 = table[std::min<size_t>(ph + 1, kPhases)];
        const float* s = window_.data() + i * kChannels;
        // Four taps at a time (SSE2, which every x64 processor has): this loop
        // is most of what mixing costs. Each half holds left, right, left, right.
        __m128 first = _mm_setzero_ps();
        __m128 second = _mm_setzero_ps();
        for (uint32_t j = 0; j < kTaps; j += 4) {
            const __m128 c0 = _mm_loadu_ps(&k0[j]);
            const __m128 c = _mm_add_ps(c0, _mm_mul_ps(a, _mm_sub_ps(_mm_loadu_ps(&k1[j]), c0)));
            first = _mm_add_ps(first, _mm_mul_ps(_mm_loadu_ps(s + j * 2), _mm_unpacklo_ps(c, c)));
            second = _mm_add_ps(second, _mm_mul_ps(_mm_loadu_ps(s + j * 2 + 4), _mm_unpackhi_ps(c, c)));
        }
        const __m128 sum = _mm_add_ps(first, second);
        _mm_storel_pi(reinterpret_cast<__m64*>(dst + k * 2), _mm_add_ps(sum, _mm_movehl_ps(sum, sum)));
        pos += ratio_;
    }
    const auto advance = static_cast<size_t>(pos);
    frac_ = pos - static_cast<double>(advance);
    cursor_ += advance * kChannels;

    // Control: steer the smoothed spare audio toward the target.
    const double spare = static_cast<double>(avail) - static_cast<double>(need);
    if (!fillValid_) {
        fill_ = spare;
        fillValid_ = true;
    } else {
        const double alpha = 1.0 - std::exp(-static_cast<double>(frames) / (kSmoothingSec * kRate));
        fill_ += alpha * (spare - fill_);
    }
    const double errMs = (fill_ - target) / perMs;
    const double dt = static_cast<double>(frames) / kRate;
    integralPpm_ = std::clamp(integralPpm_ + kPpmPerMsSec * errMs * dt, -kMaxPpm, kMaxPpm);
    const double ppm = std::clamp(kPpmPerMs * errMs + integralPpm_, -kMaxPpm, kMaxPpm);
    ratio_ = 1.0 + ppm * 1e-6;
    return frames;
}

} // namespace anniaudio::core
