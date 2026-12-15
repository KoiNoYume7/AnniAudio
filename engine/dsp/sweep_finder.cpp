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

#include "sweep_finder.hpp"

#include <algorithm>
#include <cmath>
#include <complex>

#include "kiss_fftr.h" // pulls in KissFFT's own kiss_fft.h (RNNoise has another)

namespace anniaudio::dsp {

namespace {

constexpr double kPi = 3.14159265358979323846;

size_t nextPow2(size_t n)
{
    size_t p = 1;
    while (p < n) p <<= 1;
    return p;
}

// In-place complex FFT of a power-of-two length (inverse unscaled).
void fft(std::vector<kiss_fft_cpx>& data, bool inverse)
{
    kiss_fft_cfg cfg = kiss_fft_alloc(static_cast<int>(data.size()), inverse ? 1 : 0, nullptr, nullptr);
    if (!cfg) return;
    std::vector<kiss_fft_cpx> out(data.size());
    kiss_fft(cfg, data.data(), out.data());
    kiss_fft_free(cfg);
    data.swap(out);
}

} // namespace

std::vector<float> makeSweep(uint32_t rate)
{
    const double seconds = 0.120;
    const double f0 = 400.0;
    const double f1 = 7000.0;
    const double fade = 0.005;
    const auto n = static_cast<size_t>(seconds * rate);
    std::vector<float> s(n);
    for (size_t i = 0; i < n; ++i) {
        const double t = static_cast<double>(i) / rate;
        const double phase = 2.0 * kPi * (f0 * t + (f1 - f0) * t * t / (2.0 * seconds));
        double g = 1.0;
        if (t < fade) g = 0.5 - 0.5 * std::cos(kPi * t / fade);
        if (seconds - t < fade) g = 0.5 - 0.5 * std::cos(kPi * (seconds - t) / fade);
        s[i] = static_cast<float>(g * std::sin(phase));
    }
    return s;
}

SweepFinder::SweepFinder(std::vector<float> sweep) : sweep_(std::move(sweep)) {}

void SweepFinder::analyse(const float* recording, size_t n)
{
    env_.clear();
    const size_t m = sweep_.size();
    if (n < m || m == 0) return;
    const size_t size = nextPow2(n + m);

    std::vector<kiss_fft_cpx> rec(size, kiss_fft_cpx{ 0.0f, 0.0f });
    std::vector<kiss_fft_cpx> ref(size, kiss_fft_cpx{ 0.0f, 0.0f });
    for (size_t i = 0; i < n; ++i) rec[i].r = recording[i];
    for (size_t i = 0; i < m; ++i) ref[i].r = sweep_[i];
    fft(rec, false);
    fft(ref, false);

    // Cross-correlation spectrum, one-sided (analytic): its inverse is the
    // correlation plus j times its Hilbert transform, so |.| is the envelope.
    for (size_t k = 0; k < size; ++k) {
        const std::complex<double> a(rec[k].r, rec[k].i);
        const std::complex<double> b(ref[k].r, -ref[k].i);
        std::complex<double> c = a * b;
        if (k == 0 || k == size / 2) {
            // DC and Nyquist stay single
        } else if (k < size / 2) {
            c *= 2.0;
        } else {
            c = 0.0;
        }
        rec[k].r = static_cast<float>(c.real());
        rec[k].i = static_cast<float>(c.imag());
    }
    fft(rec, true);

    const size_t lags = n - m + 1;
    env_.resize(lags);
    for (size_t i = 0; i < lags; ++i) env_[i] = std::hypot(rec[i].r, rec[i].i);
}

SweepFinder::Hit SweepFinder::find(size_t from, size_t to) const
{
    Hit hit;
    to = std::min(to, env_.size());
    if (from + 8 >= to) return hit;

    size_t best = from;
    for (size_t i = from; i < to; ++i)
        if (env_[i] > env_[best]) best = i;
    const float peak = env_[best];
    if (peak <= 0.0f) return hit;

    std::vector<float> sorted(env_.begin() + static_cast<std::ptrdiff_t>(from),
                              env_.begin() + static_cast<std::ptrdiff_t>(to));
    auto mid = sorted.begin() + static_cast<std::ptrdiff_t>(sorted.size() / 2);
    std::nth_element(sorted.begin(), mid, sorted.end());
    const double floor = std::max(static_cast<double>(*mid), 1e-12);
    hit.snr = peak / floor;
    if (hit.snr < kMinSnr) return hit;

    // The direct sound: the first rise to half the strongest peak, then up to
    // its local maximum.
    size_t i = from;
    while (i < best && env_[i] < 0.5f * peak) ++i;
    while (i + 1 < to && env_[i + 1] >= env_[i]) ++i;

    double at = static_cast<double>(i);
    if (i > from && i + 1 < to) {
        const double a = env_[i - 1];
        const double b = env_[i];
        const double c = env_[i + 1];
        const double den = a - 2.0 * b + c;
        if (den < 0.0) at += 0.5 * (a - c) / den;
    }
    hit.found = true;
    hit.at = at;
    return hit;
}

} // namespace anniaudio::dsp
