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

using System.Runtime.InteropServices.WindowsRuntime;
using System.Text.Json;
using AnniAudio.Gui.ViewModels;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Graphics.Imaging;
using Windows.Storage.Streams;

namespace AnniAudio.Gui;

// --screenshot: the window's content as a PNG, plus a JSON file next to it
// listing the rows shown (what tests check).
public static class Screenshot
{
    public static async Task SaveAsync(MainWindow window, UIElement root, string path)
    {
        await Task.Delay(400); // let layout and the first meters settle
        await SavePngAsync(root, path);

        var vm = window.ViewModel;
        var shown = new
        {
            connection = vm.Connection.ToString().ToLowerInvariant(),
            status = vm.ConnectionText,
            groups = vm.Groups.Select(Row),
            outputs = vm.Outputs.Select(Row),
            scenes = vm.Scenes,
            problems = vm.Problems.Length > 0 ? vm.Problems.Split('\n') : [],
        };
        await File.WriteAllTextAsync(Path.ChangeExtension(path, ".json"),
            JsonSerializer.Serialize(shown, new JsonSerializerOptions { WriteIndented = true }));
    }

    public static async Task SavePngAsync(UIElement root, string path)
    {
        var bitmap = new RenderTargetBitmap();
        await bitmap.RenderAsync(root);
        var pixels = await bitmap.GetPixelsAsync();
        using var stream = new InMemoryRandomAccessStream();
        var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId, stream);
        var dpi = root.XamlRoot.RasterizationScale * 96;
        encoder.SetPixelData(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied,
            (uint)bitmap.PixelWidth, (uint)bitmap.PixelHeight, dpi, dpi, pixels.ToArray());
        await encoder.FlushAsync();
        var bytes = new byte[stream.Size];
        stream.Seek(0);
        await stream.ReadAsync(bytes.AsBuffer(), (uint)bytes.Length, InputStreamOptions.None);
        await File.WriteAllBytesAsync(path, bytes);
    }

    private static object Row(ChannelViewModel r) => new
    {
        name = r.Name,
        subtitle = r.Subtitle,
        volume = r.Volume,
        maxVolume = r.MaxVolume,
        muted = r.Muted,
        meter = Math.Round(r.Meter, 3),
    };
}
