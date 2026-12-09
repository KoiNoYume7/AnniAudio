<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Third-party notices

AnniAudio is licensed under the GNU GPL version 3 or later (see `LICENSE`).
It includes the following third-party work, each under its own licence. Their
files keep their original notices and are not covered by AnniAudio's copyright.

| Component | Location | Licence | Copyright |
|---|---|---|---|
| cpp-httplib | `engine/third_party/httplib` | MIT | Yuji Hirose |
| JSON for Modern C++ | `engine/third_party/nlohmann` | MIT | Niels Lohmann |
| KISS FFT | `engine/third_party/kissfft` | BSD-3-Clause | Mark Borgerding |
| libmysofa | `engine/third_party/libmysofa` | BSD-3-Clause | Symonics GmbH, Christian Hoene |
| miniz | `engine/third_party/miniz` | MIT | Rich Geldreich, RAD Game Tools, Valve Software |
| RNNoise (git submodule) | `engine/third_party/rnnoise` | BSD-3-Clause | Jean-Marc Valin, Mozilla, Amazon |
| sysvad audio sample | `driver/` (derived work) | MS-PL (see `driver/LICENSE`) | Microsoft |
| MIT KEMAR HRTF | `assets/hrtf/mit_kemar.sofa` | see note | MIT Media Lab (Bill Gardner, Keith Martin) |

All of these licences are compatible with distributing AnniAudio under the GPL,
except the MS-PL: the driver is therefore a separate program under the MS-PL,
not part of the GPL-licensed mixer.

**Note on the HRTF dataset.** The SOFA file's own metadata says "No license
provided, ask the author for permission". The MIT KEMAR measurements are
published freely for research and are widely redistributed, but this should be
clarified, or the file replaced by a dataset with an explicit licence, before
AnniAudio is distributed to other people.
