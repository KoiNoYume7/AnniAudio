<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio Loupedeck / Logi Actions Plugin

A C# plugin for the Logi Actions SDK (Loupedeck Live / Razer Stream Controller)
that controls the AnniAudio mixer entirely through its local REST + SSE control
API.

## What it does

The plugin is a pure API client — it never touches audio directly. Its requests
go through the shared C# client in `gui/AnniAudio.Client` (also used by the GUI). It mirrors live
mixer state in real time and updates automatically when groups/outputs/scenes are
added, removed, or renamed.

### Actions

- **Cable Volume** dial (one per group): turn to adjust group volume, press to toggle mute.
- **Output Master** dial (one per output): turn to adjust output master volume, press to toggle mute.
- **Input Azimuth** dial (one per spatialized input): turn to adjust HRTF azimuth (left/right positioning), press to toggle spatialization on/off.
- **Mute** touch button (one per group): one-tap mute toggle with live state.
- **Scene** touch button (one per saved scene): one-tap scene recall.

## Build

```powershell
dotnet build integrations/loupedeck/src/AnniAudioMixerPlugin.csproj -c Release
```

The post-build step links the output into the Logi Plugin Service and hot-reloads
it; add `-p:LinkPlugin=false` to build without touching the service. It needs
`PluginApi.dll` from `C:\Program Files\Logi\LogiPluginService\` and the
**.NET 10 SDK**: the service now runs on .NET 10, and its
`PluginApi.dll` can no longer be referenced from a .NET 8 plugin (error CS1705).

CI has no Logi Plugin Service. It builds the plugin against `stub/`, a stand-in with
only the parts of the interface the plugin uses. When the plugin uses something new,
add it there too.

## Verify load

Check `%LOCALAPPDATA%\Logi\LogiPluginService\Logs\plugin_logs\AnniAudioMixer.log`.

## Mixer must be running

The plugin talks to `http://127.0.0.1:8850`. Start the mixer first with
`.\start-mixer.bat`. If the mixer is not running, actions report an error status.
