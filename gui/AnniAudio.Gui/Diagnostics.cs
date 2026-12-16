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

using System.Globalization;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using AnniAudio.Client;

namespace AnniAudio.Gui;

// The "Copy diagnostics" report: what a tester sends when something went
// wrong. Versions, the mixer's health, state, devices and recent log, and the
// ends of the log files. Built only on request, kept on this PC (no
// telemetry); it names devices and apps, and the user decides who gets it.
public static class Diagnostics
{
    private const int ApiLogLines = 400;
    private const int FileLogLines = 200;

    public static string DataDir =>
        Environment.GetEnvironmentVariable("ANNIAUDIO_DATA_DIR") is { Length: > 0 } d
            ? d
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AnniAudio");

    public static async Task<string> BuildAsync(MixerApi api, CancellationToken ct = default)
    {
        var sb = new StringBuilder();
        sb.AppendLine("# AnniAudio diagnostics");
        sb.AppendLine();
        sb.AppendLine($"- Created: {DateTimeOffset.Now.ToString("yyyy-MM-dd HH:mm:ss zzz", CultureInfo.InvariantCulture)}");
        sb.AppendLine($"- GUI: {Version}");
        sb.AppendLine($"- Windows: {RuntimeInformation.OSDescription} ({RuntimeInformation.OSArchitecture})");
        sb.AppendLine($"- .NET: {RuntimeInformation.FrameworkDescription}");
        sb.AppendLine($"- Mixer port: {api.Port}");

        var health = await Section(sb, "Mixer health", api, "/api/health", ct);
        if (health)
        {
            await Section(sb, "Mixer state", api, "/api/state", ct);
            await Section(sb, "Audio devices", api, "/api/endpoints", ct);
            await Section(sb, "Apps playing audio", api, "/api/applications", ct);
            await Section(sb, "Scenes", api, "/api/scenes", ct);
            await ApiLog(sb, api, ct);
        }

        var logs = Path.Combine(DataDir, "logs");
        FileTail(sb, "Watchdog log (file)", Path.Combine(logs, "watchdog.log"));
        if (!health) FileTail(sb, "Mixer log (file)", Path.Combine(logs, "mixer.log"));
        return sb.ToString();
    }

    // Saves the report next to the logs; returns the file.
    public static string Save(string report)
    {
        var dir = Path.Combine(DataDir, "diagnostics");
        Directory.CreateDirectory(dir);
        var file = Path.Combine(dir,
            $"anniaudio-diagnostics-{DateTime.Now.ToString("yyyyMMdd-HHmmss", CultureInfo.InvariantCulture)}.md");
        File.WriteAllText(file, report);
        return file;
    }

    public static string Version =>
        Assembly.GetExecutingAssembly().GetCustomAttribute<AssemblyInformationalVersionAttribute>()
            ?.InformationalVersion.Split('+')[0] ?? "?";

    private static async Task<bool> Section(StringBuilder sb, string title, MixerApi api, string path,
        CancellationToken ct)
    {
        sb.AppendLine();
        sb.AppendLine($"## {title} (`GET {path}`)");
        sb.AppendLine();
        try
        {
            var text = await api.GetRawAsync(path, ct);
            string pretty;
            try
            {
                pretty = JsonNode.Parse(text)?.ToJsonString(new JsonSerializerOptions { WriteIndented = true }) ?? text;
            }
            catch (JsonException)
            {
                pretty = text;
            }
            sb.AppendLine("```json");
            sb.AppendLine(pretty);
            sb.AppendLine("```");
            return true;
        }
        catch (MixerException e)
        {
            sb.AppendLine($"Not available: {e.Message}");
            return false;
        }
    }

    private static async Task ApiLog(StringBuilder sb, MixerApi api, CancellationToken ct)
    {
        sb.AppendLine();
        sb.AppendLine($"## Mixer log (last {ApiLogLines} entries)");
        sb.AppendLine();
        try
        {
            var j = JsonNode.Parse(await api.GetRawAsync($"/api/logs?limit={ApiLogLines}", ct));
            sb.AppendLine("```text");
            foreach (var e in j?["entries"]?.AsArray() ?? [])
            {
                if (e is null) continue;
                var time = DateTimeOffset.FromUnixTimeMilliseconds(e["time"]?.GetValue<long>() ?? 0).ToLocalTime();
                sb.AppendLine(string.Create(CultureInfo.InvariantCulture,
                    $"{time:yyyy-MM-dd HH:mm:ss.fff} {e["level"],-5} [{e["component"]}] {e["message"]}"));
            }
            sb.AppendLine("```");
        }
        catch (Exception e) when (e is MixerException or JsonException)
        {
            sb.AppendLine($"Not available: {e.Message}");
        }
    }

    private static void FileTail(StringBuilder sb, string title, string path)
    {
        sb.AppendLine();
        sb.AppendLine($"## {title}: last {FileLogLines} lines");
        sb.AppendLine();
        try
        {
            // Shared read: the mixer and the watchdog keep writing.
            using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            using var reader = new StreamReader(stream);
            var lines = new Queue<string>();
            while (reader.ReadLine() is { } line)
            {
                lines.Enqueue(line);
                if (lines.Count > FileLogLines) lines.Dequeue();
            }
            sb.AppendLine($"`{path}`");
            sb.AppendLine();
            sb.AppendLine("```text");
            foreach (var l in lines) sb.AppendLine(l);
            sb.AppendLine("```");
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            sb.AppendLine($"Not available: {e.Message}");
        }
    }
}
