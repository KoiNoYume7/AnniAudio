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

using System.Net.WebSockets;
using System.Text;

namespace AnniAudio.Client;

// The live state over the WebSocket (/api/ws): a full snapshot on every change
// and at least every 200 ms while levels move. Reconnects by itself (1 s, up to
// 5 s apart) for as long as it runs. Events come on a background thread.
public sealed class StateStream : IAsyncDisposable
{
    private readonly int _port;
    private readonly string? _apiKey;
    private readonly CancellationTokenSource _stop = new();
    private Task? _loop;

    public StateStream(int port = MixerApi.DefaultPort, string? apiKey = null)
    {
        _port = port;
        _apiKey = apiKey;
    }

    public event Action<MixerState>? StateReceived;
    public event Action<bool>? ConnectionChanged; // true: connected

    public bool Connected { get; private set; }

    public void Start() => _loop ??= Task.Run(() => RunAsync(_stop.Token));

    public async ValueTask DisposeAsync()
    {
        _stop.Cancel();
        if (_loop is not null)
        {
            try
            {
                await _loop;
            }
            catch (OperationCanceledException)
            {
            }
        }
        _stop.Dispose();
    }

    private void SetConnected(bool value)
    {
        if (Connected == value) return;
        Connected = value;
        ConnectionChanged?.Invoke(value);
    }

    private async Task RunAsync(CancellationToken ct)
    {
        var delay = TimeSpan.FromSeconds(1);
        var buffer = new byte[64 * 1024];
        while (!ct.IsCancellationRequested)
        {
            using var ws = new ClientWebSocket();
            if (!string.IsNullOrEmpty(_apiKey)) ws.Options.SetRequestHeader("X-API-Key", _apiKey);
            try
            {
                await ws.ConnectAsync(new Uri($"ws://127.0.0.1:{_port}/api/ws"), ct);
                SetConnected(true);
                delay = TimeSpan.FromSeconds(1);
                var message = new MemoryStream();
                while (ws.State == WebSocketState.Open && !ct.IsCancellationRequested)
                {
                    var r = await ws.ReceiveAsync(buffer, ct);
                    if (r.MessageType == WebSocketMessageType.Close) break;
                    message.Write(buffer, 0, r.Count);
                    if (!r.EndOfMessage) continue;
                    var text = Encoding.UTF8.GetString(message.GetBuffer(), 0, (int)message.Length);
                    message.SetLength(0);
                    MixerState state;
                    try
                    {
                        state = MixerState.Parse(text);
                    }
                    catch (System.Text.Json.JsonException)
                    {
                        continue; // one bad frame: wait for the next
                    }
                    StateReceived?.Invoke(state);
                }
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                break;
            }
            catch (Exception e) when (e is WebSocketException or HttpRequestException or IOException)
            {
                // Not running, or went away: try again below.
            }
            SetConnected(false);
            try
            {
                await Task.Delay(delay, ct);
            }
            catch (OperationCanceledException)
            {
                break;
            }
            delay = TimeSpan.FromSeconds(Math.Min(5, delay.TotalSeconds * 2));
        }
        SetConnected(false);
    }
}
