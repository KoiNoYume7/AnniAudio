<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0003: The GUI is WinUI 3 with C# on .NET 10

- **Date:** 2026-12-16
- **Status:** decided
- **Kind:** choice (no spike)

## Question

AnniAudio needs a GUI for people who will never open the TUI: simple mode in
0.12, then a tray icon, a volume overlay and a setup wizard (0.13), an
installer and updater (0.15), and full mixer parity with the TUI before 1.0
(0.14). Which technology?

## Options

| Option | For | Against |
|---|---|---|
| **WinUI 3 / C#** | Native Windows 11 look (Fluent, Mica, accent, light/dark) for free; .NET 10 like the Loupedeck plugin, so the API client is shared; tray and overlays well supported | Windows only (so is AnniAudio); a large runtime to ship |
| Tauri 2 (web UI + Rust) | Easiest for custom animated meters; small installer; tray and updater built in | Web toolchain plus Rust; a Windows 11 feel has to be styled by hand |
| WPF / C# | Mature (EarTrumpet uses it); same shared client | Older look that needs extra libraries to feel like Windows 11 |
| Qt 6 / QML (C++) | Same language as the engine; fluid custom UIs | Large framework, its own look, nothing shared with the plugin |

## Decision

WinUI 3 with C# on .NET 10, chosen by the project owner. The product goal is a
consumer Windows 11 mixer, so looking like part of Windows matters more than
cross-platform reach, and sharing one C# client with the Loupedeck plugin
keeps the clients consistent.

How it is set up (0.12.0):

- Unpackaged, with the Windows App SDK self-contained: no runtime install, an
  ordinary installer later (0.15).
- Only the Windows App SDK parts the app uses (`Microsoft.WindowsAppSDK.WinUI`
  and `.Foundation`, 2.7), not the meta-package with its AI, ML and search
  parts.
- The GUI is an API client like every other: REST for writes, the WebSocket for
  live state. No special IPC.

## Consequences

- Building the GUI needs the .NET 10 SDK and the Windows App SDK packages from
  NuGet; CI installs .NET 10 with `actions/setup-dotnet`.
- The C# client lives in `gui/AnniAudio.Client` and the Loupedeck plugin
  references it; API changes are made there once.
- UI strings live in `.resw` resources from the start, so translations (after
  1.0) need no code changes.
