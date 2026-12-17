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

using AnniAudio.Client;
using AnniAudio.Gui.Shell;
using Microsoft.UI.Xaml;

namespace AnniAudio.Gui;

public partial class App : Application
{
    private MainWindow? _window;
    private SingleInstance? _instance;

    public App() => InitializeComponent();

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        var options = Options.Parse(Environment.GetCommandLineArgs().Skip(1).ToList());
        if (options.Diagnostics is { } file)
        {
            _ = WriteDiagnosticsAsync(options, file);
            return;
        }
        if (options.SimulateKeys is { } keys)
        {
            _ = SimulateKeysAsync(options, keys);
            return;
        }
        if (options.OverlayScreenshot is { } shot)
        {
            _ = OverlayScreenshotAsync(options, shot);
            return;
        }
        if (options.Tray)
        {
            // Already running for this port: that one shows its window instead
            // (a second background start leaves it alone).
            var request = options.Quit ? SingleInstance.Request.Quit
                : options.Background ? SingleInstance.Request.None
                : SingleInstance.Request.Show;
            _instance = SingleInstance.Claim(options.Port, request,
                () => _window?.DispatcherQueue.TryEnqueue(() => _window.ShowFromTray()),
                () => _window?.DispatcherQueue.TryEnqueue(() => _window.Quit()));
            if (_instance is null)
            {
                Exit();
                return;
            }
        }
        _window = new MainWindow(options);
        _window.Closed += (_, _) => _instance?.Dispose();
        if (!options.Background) _window.Show();
    }

    // --simulate-keys: the keys go through the same controller as real ones,
    // without the keyboard hook; settings changes are saved as usual.
    private async Task SimulateKeysAsync(Options options, string keys)
    {
        var settings = GuiSettings.Load();
        using var api = new MixerApi(options.Port, options.ApiKey);
        await using var keysController = new VolumeKeysController(api, settings.VolumeKeys);
        keysController.SettingsChanged += s => (settings with { VolumeKeys = s }).Save();
        foreach (var name in keys.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            var ctrl = name.StartsWith("ctrl+", StringComparison.OrdinalIgnoreCase);
            var key = (ctrl ? name[5..] : name).ToLowerInvariant() switch
            {
                "up" => VolumeKey.Up,
                "down" => VolumeKey.Down,
                "mute" => VolumeKey.Mute,
                _ => throw new ArgumentException($"unknown key '{name}' (up, down, mute, with ctrl+)"),
            };
            await keysController.PressAsync(new KeyPress(key, ctrl), options.FocusedExe);
        }
        Exit();
    }

    private async Task OverlayScreenshotAsync(Options options, string path)
    {
        var state = options.StateFile is { } f ? MixerState.Parse(await File.ReadAllTextAsync(f)) : new MixerState();
        var accent = Resources.TryGetValue("SystemAccentColor", out var a) && a is Windows.UI.Color c
            ? c
            : Windows.UI.Color.FromArgb(0xff, 0x00, 0x67, 0xc0);
        var overlay = new OverlayWindow(accent, forScreenshot: true);
        if (options.Theme is "light" or "dark")
            ((FrameworkElement)overlay.Surface).RequestedTheme = options.Theme == "light" ? ElementTheme.Light : ElementTheme.Dark;
        var feedback = state.Groups.FirstOrDefault() is { } g
            ? new KeyFeedback(g.Name, g.Volume, g.Muted, g.Color, false, true)
            : new KeyFeedback("Windows", 0, false, "", true, true);
        overlay.Show(feedback, offScreen: true);
        await Task.Delay(600);
        await Screenshot.SavePngAsync(overlay.Surface, path);
        overlay.Close();
        Exit();
    }

    private async Task WriteDiagnosticsAsync(Options options, string file)
    {
        using var api = new MixerApi(options.Port, options.ApiKey);
        await File.WriteAllTextAsync(file, await Diagnostics.BuildAsync(api));
        Exit();
    }
}
