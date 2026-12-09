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

#include "InputProcessor.hpp"
#include "GroupBus.hpp"
#include "OutputMixer.hpp"
#include "audio_utils.hpp"

#include <chrono>
#include <cstdio>
#include <memory>
#include <thread>

using namespace anniaudio::core;

int main(int argc, char** argv)
{
    EnsureComInitializedOnThisThread();

    // Read the output hint from command line; default to an unused VAC cable.
    std::string outputName = (argc > 1) ? argv[1] : "Ext (Virtual Audio Cable)";
    std::string inputName  = "Music (Virtual Audio Cable)";

    InputProcessorConfig inCfg;
    inCfg.name   = "music";
    inCfg.type   = "device";
    inCfg.source = inputName;

    InputProcessor input;
    if (!input.init(inCfg)) {
        std::fprintf(stderr, "[test_new_pipeline] InputProcessor init failed\n");
        return 1;
    }
    if (!input.start()) {
        std::fprintf(stderr, "[test_new_pipeline] InputProcessor start failed\n");
        return 1;
    }

    auto group = std::make_shared<GroupBus>();
    group->addInput(input);
    group->setGain(0.25f);

    OutputMixer output;
    if (!output.init(outputName)) {
        std::fprintf(stderr, "[test_new_pipeline] OutputMixer init ('%s') failed\n", outputName.c_str());
        input.stop();
        return 1;
    }
    output.addGroupBus(group);
    if (!output.start()) {
        std::fprintf(stderr, "[test_new_pipeline] OutputMixer start failed\n");
        input.stop();
        return 1;
    }

    std::fprintf(stderr, "[test_new_pipeline] Running: %s -> GroupBus -> %s for 3 seconds...\n",
                 inputName.c_str(), output.outputName().c_str());
    for (int i = 0; i < 6; ++i) {
        std::this_thread::sleep_for(std::chrono::milliseconds(500));
        std::fprintf(stderr, "[test_new_pipeline] input running=%d output running=%d master=%.2f\n",
                     (int)input.running(), (int)output.running(), output.masterVolume());
    }

    output.stop();
    input.stop();
    std::fprintf(stderr, "[test_new_pipeline] stopped\n");
    return 0;
}
