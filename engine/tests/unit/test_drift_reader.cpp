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

#include "UnitTest.hpp"

#include <algorithm>
#include <cmath>
#include <vector>

#include "DriftReader.hpp"
#include "audio_utils.hpp"

using namespace anniaudio::core;

namespace {

constexpr double kPi = 3.14159265358979323846;
constexpr double kRate = 48000.0;

// A capture clock writing packets into a ring and a render clock reading
// blocks from it, simulated in software. The producer writes a sine (cosine
// on the right channel) at its own clock, `ppm` away from the consumer's.
struct Sim {
    MultiReaderRingBuffer ring;
    DriftReader reader;
    DriftReader::Bounds bounds{ 10, 40 }; // a low-latency output
    double producerRate;
    uint32_t packet;
    uint32_t block;
    double freq = 997.0;
    double amp = 0.5;

    uint64_t produced = 0; // producer frames written
    uint64_t blocks = 0;   // consumer blocks read (or skipped)
    std::vector<float> pkt;
    std::vector<float> out;

    // Measurements over the frames read after `warmup` seconds.
    double warmup = 1.0;
    double maxStep = 0.0;
    double sumSq = 0.0;
    uint64_t measured = 0;
    uint64_t silentBlocks = 0;
    float lastL = 0.0f;
    bool haveLast = false;
    // Correction averaged after `settled` seconds, and its spread.
    double settled = 1e9;
    double ppmSum = 0.0;
    double ppmMin = 1e9;
    double ppmMax = -1e9;
    uint64_t ppmCount = 0;
    double meanPpm() const { return ppmCount ? ppmSum / static_cast<double>(ppmCount) : 0.0; }

    Sim(double ppm, uint32_t packetFrames, uint32_t blockFrames)
        : producerRate(kRate * (1.0 + ppm * 1e-6)),
          packet(packetFrames),
          block(blockFrames)
    {
        ring.init(static_cast<size_t>(kRate) * 2 * 4);
        reader.reset(ring);
        pkt.resize(static_cast<size_t>(packet) * 2);
        out.resize(static_cast<size_t>(block) * 2);
    }

    double now() const { return static_cast<double>(blocks * block) / kRate; }

    void produceUntil(double t, double lateBy = 0.0)
    {
        while (static_cast<double>(produced + packet) / producerRate + lateBy <= t) {
            for (uint32_t i = 0; i < packet; ++i) {
                const double ph = 2.0 * kPi * freq * static_cast<double>(produced + i) / kRate;
                pkt[i * 2] = static_cast<float>(amp * std::sin(ph));
                pkt[i * 2 + 1] = static_cast<float>(amp * std::cos(ph));
            }
            ring.write(pkt.data(), pkt.size());
            produced += packet;
        }
    }

    void consume()
    {
        const uint32_t got = reader.read(ring, out.data(), block, bounds);
        ++blocks;
        if (got == 0) {
            ++silentBlocks;
            haveLast = false;
            return;
        }
        if (now() >= settled) {
            const double p = reader.correctionPpm();
            ppmSum += p;
            ppmMin = std::min(ppmMin, p);
            ppmMax = std::max(ppmMax, p);
            ++ppmCount;
        }
        if (now() < warmup) return;
        for (uint32_t k = 0; k < block; ++k) {
            const float l = out[k * 2];
            const float r = out[k * 2 + 1];
            if (haveLast) maxStep = std::max(maxStep, static_cast<double>(std::fabs(l - lastL)));
            lastL = l;
            haveLast = true;
            sumSq += static_cast<double>(l) * l + static_cast<double>(r) * r;
            measured += 2;
        }
    }

    // Run for `seconds`; the producer is silent between pauseFrom and pauseTo.
    void run(double seconds, double pauseFrom = -1.0, double pauseTo = -1.0)
    {
        const double end = now() + seconds;
        while (now() < end) {
            const double t = now();
            if (t >= pauseFrom && t < pauseTo) {
                // A stopped loopback capture writes nothing; its clock moves on.
                produced = static_cast<uint64_t>(t * producerRate);
            } else {
                produceUntil(t);
            }
            consume();
        }
    }

    double rms() const { return measured ? std::sqrt(sumSq / static_cast<double>(measured)) : 0.0; }
    // Largest sample-to-sample step a clean sine of this frequency can have.
    double stepLimit() const { return amp * 2.0 * kPi * freq / kRate * 1.05 + 0.002; }
};

bool cleanSine(const Sim& s)
{
    const double want = s.amp; // RMS over both channels of sin + cos is amp / sqrt(2) each
    const double got = s.rms() * std::sqrt(2.0);
    return s.maxStep <= s.stepLimit() && std::fabs(20.0 * std::log10(got / want)) < 0.1;
}

} // namespace

TEST_CASE("drift reader: equal clocks play cleanly at the target")
{
    Sim s(0.0, 480, 480);
    s.run(40.0);
    CHECK(s.reader.underruns() == 0);
    CHECK(s.reader.resyncs() == 0);
    CHECK(std::fabs(s.reader.correctionPpm()) < 20.0);
    CHECK(std::fabs(s.reader.fillMs() - 10.0) < 2.0);
    CHECK(cleanSine(s));
    CHECK(s.silentBlocks <= 3); // only while priming
}

TEST_CASE("drift reader: left stays left and right stays right, at their level")
{
    MultiReaderRingBuffer ring;
    ring.init(48000 * 2);
    DriftReader reader;
    reader.reset(ring);
    std::vector<float> in(4800 * 2);
    for (size_t f = 0; f < in.size() / 2; ++f) {
        in[f * 2] = 0.25f;
        in[f * 2 + 1] = -0.5f;
    }
    ring.write(in.data(), in.size());
    std::vector<float> out(480 * 2);
    CHECK(reader.read(ring, out.data(), 480, { 10, 40 }) == 480);
    float worst = 0.0f;
    for (size_t f = 0; f < 480; ++f)
        worst = std::max({ worst, std::fabs(out[f * 2] - 0.25f), std::fabs(out[f * 2 + 1] + 0.5f) });
    CHECK(worst < 1e-5f);
}

TEST_CASE("drift reader: follows a capture clock 500 ppm fast")
{
    Sim s(500.0, 480, 512);
    s.settled = 60.0;
    s.run(90.0);
    CHECK(s.reader.underruns() == 0);
    CHECK(s.reader.resyncs() == 0);
    CHECK(std::fabs(s.meanPpm() - 500.0) < 10.0);
    CHECK(s.ppmMax - s.ppmMin < 300.0);               // ripple: well under a cent
    CHECK(std::fabs(s.reader.fillMs() - 10.0) < 2.0); // settles on the target
    CHECK(cleanSine(s));
}

TEST_CASE("drift reader: follows a capture clock 500 ppm slow")
{
    Sim s(-500.0, 441, 480);
    s.settled = 60.0;
    s.run(90.0);
    CHECK(s.reader.underruns() == 0);
    CHECK(s.reader.resyncs() == 0);
    CHECK(std::fabs(s.meanPpm() + 500.0) < 10.0);
    CHECK(s.ppmMax - s.ppmMin < 300.0);
    CHECK(std::fabs(s.reader.fillMs() - 10.0) < 2.0);
    CHECK(cleanSine(s));
}

TEST_CASE("drift reader: treble stays level while the position moves")
{
    Sim s(300.0, 480, 480);
    s.freq = 15000.0;
    s.run(20.0);
    CHECK(s.reader.underruns() == 0);
    CHECK(cleanSine(s));
}

TEST_CASE("drift reader: a source that stops waits silently and resumes")
{
    Sim s(0.0, 480, 480);
    s.run(3.0);
    const uint64_t silentBefore = s.silentBlocks;
    s.run(42.0, 3.0, 5.0); // stopped from 3 s to 5 s, then 40 s to settle
    CHECK(s.reader.underruns() == 1);
    CHECK(s.reader.resyncs() == 0);
    CHECK(s.silentBlocks - silentBefore >= 190); // about 2 s of 10 ms blocks
    CHECK(!s.reader.priming());
    CHECK(s.reader.targetMs() == 10.0); // a stop is not a late packet
    CHECK(std::fabs(s.reader.fillMs() - 10.0) < 3.0);
}

TEST_CASE("drift reader: a late packet raises the target once")
{
    Sim s(0.0, 480, 480);
    s.run(3.0);
    // Hold every packet back by 25 ms for a moment: the ring runs dry once.
    const double until = s.now() + 0.1;
    while (s.now() < until) {
        s.produceUntil(s.now(), 0.025);
        s.consume();
    }
    s.run(40.0);
    CHECK(s.reader.underruns() == 1);
    CHECK(s.reader.targetMs() == 10.0 + DriftReader::kBoostMs);
    CHECK(std::fabs(s.reader.fillMs() - s.reader.targetMs()) < 3.0);
}

TEST_CASE("drift reader: skips ahead after a long stall")
{
    Sim s(0.0, 480, 480);
    s.run(2.0);
    // The render thread stalls for a second (sleep/resume); capture goes on.
    s.blocks += static_cast<uint64_t>(kRate / s.block);
    s.produceUntil(s.now());
    s.run(40.0);
    CHECK(s.reader.resyncs() == 1);
    CHECK(s.reader.underruns() == 0);
    CHECK(std::fabs(s.reader.fillMs() - 10.0) < 3.0);
}

TEST_CASE("drift reader: silence until primed, then the block is full")
{
    MultiReaderRingBuffer ring;
    ring.init(48000 * 2);
    DriftReader r;
    r.reset(ring);
    std::vector<float> data(480 * 2, 0.25f);
    std::vector<float> out(480 * 2, 1.0f);
    const DriftReader::Bounds b{ 10, 40 };
    ring.write(data.data(), data.size()); // 10 ms: not enough yet
    CHECK(r.read(ring, out.data(), 480, b) == 0);
    CHECK(std::all_of(out.begin(), out.end(), [](float v) { return v == 0.0f; }));
    ring.write(data.data(), data.size());
    ring.write(data.data(), data.size()); // 30 ms waiting
    CHECK(r.read(ring, out.data(), 480, b) == 480);
    CHECK(r.ratio() > 0.99 && r.ratio() < 1.01);
}
