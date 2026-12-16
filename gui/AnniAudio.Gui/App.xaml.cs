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

    private async Task WriteDiagnosticsAsync(Options options, string file)
    {
        using var api = new MixerApi(options.Port, options.ApiKey);
        await File.WriteAllTextAsync(file, await Diagnostics.BuildAsync(api));
        Exit();
    }
}
