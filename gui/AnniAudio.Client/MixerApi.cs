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

using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace AnniAudio.Client;

public sealed class MixerException(string message, int status = 0) : Exception(message)
{
    public int Status { get; } = status; // HTTP status; 0 = no answer
}

// The control API's calls, one HTTP request each. Thread-safe.
public sealed class MixerApi : IDisposable
{
    public const int DefaultPort = 8850;

    private readonly HttpClient _http;

    public MixerApi(int port = DefaultPort, string? apiKey = null)
    {
        Port = port;
        _http = new HttpClient { BaseAddress = new Uri($"http://127.0.0.1:{port}"), Timeout = TimeSpan.FromSeconds(5) };
        if (!string.IsNullOrEmpty(apiKey)) _http.DefaultRequestHeaders.Add("X-API-Key", apiKey);
    }

    public int Port { get; }

    public void Dispose() => _http.Dispose();

    // Any GET, as the mixer's text (for diagnostics and tools).
    public Task<string> GetRawAsync(string path, CancellationToken ct = default) =>
        SendRawAsync(HttpMethod.Get, path, null, ct);

    public async Task<MixerHealth> HealthAsync(CancellationToken ct = default) =>
        (await SendAsync<MixerHealth>(HttpMethod.Get, "/api/health", null, ct))!;

    public async Task<MixerState> StateAsync(CancellationToken ct = default) =>
        MixerState.Parse(await SendRawAsync(HttpMethod.Get, "/api/state", null, ct));

    public async Task<IReadOnlyList<string>> ScenesAsync(CancellationToken ct = default)
    {
        var j = JsonNode.Parse(await SendRawAsync(HttpMethod.Get, "/api/scenes", null, ct));
        var names = new List<string>();
        foreach (var s in j?["scenes"]?.AsArray() ?? [])
            if (s?["name"]?.GetValue<string>() is { } n) names.Add(n);
        names.Sort(StringComparer.CurrentCultureIgnoreCase);
        return names;
    }

    public Task ApplySceneAsync(string name, CancellationToken ct = default) =>
        SendRawAsync(HttpMethod.Post, "/api/scenes/apply", new { name }, ct);

    public Task SetGroupAsync(uint id, double? volume = null, bool? muted = null, CancellationToken ct = default) =>
        SendRawAsync(HttpMethod.Patch, $"/api/groups/{id}", Fields(("volume", volume), ("muted", muted)), ct);

    public Task SetOutputAsync(string name, double? volume = null, bool? muted = null, CancellationToken ct = default)
    {
        var body = Fields(("volume", volume), ("muted", muted));
        body["name"] = name;
        return SendRawAsync(HttpMethod.Post, "/api/outputs/master", body, ct);
    }

    public Task SetInputAsync(uint id, double? volume = null, bool? muted = null, CancellationToken ct = default) =>
        SendRawAsync(HttpMethod.Post, $"/api/inputs/{id}/level", Fields(("volume", volume), ("muted", muted)), ct);

    public Task SetDirectionAsync(uint id, double azimuth, double elevation, CancellationToken ct = default) =>
        SendRawAsync(HttpMethod.Post, $"/api/inputs/{id}/direction", new { azimuth, elevation }, ct);

    private static Dictionary<string, object> Fields(params (string Key, object? Value)[] fields)
    {
        var d = new Dictionary<string, object>();
        foreach (var (k, v) in fields)
            if (v is not null) d[k] = v;
        return d;
    }

    private async Task<T?> SendAsync<T>(HttpMethod method, string path, object? body, CancellationToken ct) =>
        JsonSerializer.Deserialize<T>(await SendRawAsync(method, path, body, ct), MixerState.Json);

    private async Task<string> SendRawAsync(HttpMethod method, string path, object? body, CancellationToken ct)
    {
        using var req = new HttpRequestMessage(method, path);
        if (body is not null) req.Content = JsonContent.Create(body, options: MixerState.Json);
        HttpResponseMessage res;
        try
        {
            res = await _http.SendAsync(req, ct);
        }
        catch (HttpRequestException e)
        {
            throw new MixerException($"the mixer is not answering on port {Port}: {e.Message}");
        }
        catch (TaskCanceledException) when (!ct.IsCancellationRequested)
        {
            throw new MixerException($"the mixer did not answer in time on port {Port}");
        }
        using (res)
        {
            var text = await res.Content.ReadAsStringAsync(ct);
            if (res.IsSuccessStatusCode) return text;
            string message = text;
            try
            {
                message = JsonNode.Parse(text)?["error"]?.GetValue<string>() ?? text;
            }
            catch (JsonException)
            {
            }
            throw new MixerException(message, (int)res.StatusCode);
        }
    }
}
