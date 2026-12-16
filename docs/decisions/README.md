<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Decision records

Each file here records one decision: the question, what we tried, what
we found and what we decided because of it. They are short and they don't
change once written. If a later decision replaces one, the new record says so
and the old one gets a "Replaced by" line.

Write one after a spike (a short, time-boxed experiment that answers one
question), or after any choice whose reason would otherwise only live in
someone's memory. The spike's code stays out of the repository; the record
says enough to repeat it.

Name them `NNNN-short-title.md`, numbered in order.

| # | Decision | Date |
|---|---|---|
| [0001](0001-cable-free-capture.md) | Muting an app in Windows also mutes its capture, so single-cable mode still needs a cable | 2026-12-16 |
| [0002](0002-no-apo-capture.md) | No capture through an APO: too fragile; the own driver provides the cable | 2026-12-16 |
| [0003](0003-gui-technology.md) | The GUI is WinUI 3 with C# on .NET 10 | 2026-12-16 |
