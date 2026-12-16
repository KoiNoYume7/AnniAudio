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
//
// Additional permission under GNU GPL version 3 section 7: if you modify
// this program, or any covered work, by linking or combining it with the
// Logi Plugin Service API (PluginApi.dll), the licensor grants you
// additional permission to convey the resulting work.

namespace Loupedeck.AnniAudioMixerPlugin
{
    using System;
    using System.Collections.Generic;
    using System.Linq;
    using System.Threading;
    using System.Threading.Tasks;

    using AnniAudio.Client;

    public sealed class MixerGroup
    {
        public UInt32 Id { get; init; }
        public String Name { get; init; }
        public Double Volume { get; set; }
        public Boolean Muted { get; set; }
    }

    public sealed class MixerOutput
    {
        public String Name { get; init; }
        public Double Master { get; set; }
        public Boolean Muted { get; set; }
        // Master is the device's Windows volume, which ends at 100 %.
        public Boolean FollowsWindows { get; init; }
    }

    public sealed class MixerInput
    {
        public UInt32 Id { get; init; }
        public String Name { get; init; }
        public Boolean Spatial { get; set; }
        public Double Azimuth { get; set; }
        public Double Elevation { get; set; }
    }

    // Client for the mixer control API served by `anniaudio-engine mixer` on localhost
    // (see docs/MIXER-CONTROL-API.md in the AnniAudio repository). The requests
    // go through the shared AnniAudio.Client library (gui/AnniAudio.Client).
    //
    // A poll thread keeps a snapshot of groups/outputs fresh and raises
    // StateChanged when anything relevant to the device display changes.
    // Volume/mute writes are coalesced per target by a send thread, so a fast
    // dial turn produces a handful of PATCHes instead of hundreds. Values
    // written locally are held for a short period against poll overwrites,
    // which keeps the dial display from snapping back to a stale server value.
    public sealed class MixerClient : IDisposable
    {
        private const Int32 PollIntervalMs = 1000;
        private const Int32 SendIntervalMs = 50;
        private const Int32 HoldMs = 1500;

        private readonly MixerApi _api;

        private readonly Object _lock = new Object();
        private List<MixerInput> _inputs = new List<MixerInput>();
        private List<MixerGroup> _groups = new List<MixerGroup>();
        private List<MixerOutput> _outputs = new List<MixerOutput>();
        private List<String> _scenes = new List<String>();
        private readonly Dictionary<String, Func<Task>> _pendingSends = new Dictionary<String, Func<Task>>();
        private readonly Dictionary<String, DateTime> _holdUntil = new Dictionary<String, DateTime>();

        private Thread _pollThread;
        private Thread _sendThread;
        private volatile Boolean _running;

        public Boolean Connected { get; private set; }

        public event EventHandler StateChanged;
        public event EventHandler ConnectionChanged;

        public MixerClient(Int32 port) => this._api = new MixerApi(port);

        public void Start()
        {
            this._running = true;
            this._pollThread = new Thread(this.PollLoop) { IsBackground = true, Name = "AnniAudioMixerPoll" };
            this._pollThread.Start();
            this._sendThread = new Thread(this.SendLoop) { IsBackground = true, Name = "AnniAudioMixerSend" };
            this._sendThread.Start();
        }

        public void Dispose()
        {
            this._running = false;

            // Give the background workers a chance to exit before disposing the
            // API client they use. A missed send or poll is harmless; touching a
            // disposed client is not.
            this._pollThread?.Join(1500);
            this._sendThread?.Join(500);

            this._api.Dispose();
        }

        public MixerInput[] Inputs
        {
            get { lock (this._lock) { return this._inputs.ToArray(); } }
        }

        public MixerGroup[] Groups
        {
            get { lock (this._lock) { return this._groups.ToArray(); } }
        }

        public MixerOutput[] Outputs
        {
            get { lock (this._lock) { return this._outputs.ToArray(); } }
        }

        public String[] Scenes
        {
            get { lock (this._lock) { return this._scenes.ToArray(); } }
        }

        public void ApplyScene(String name)
        {
            lock (this._lock)
            {
                this._pendingSends[$"scene{name}"] = () => this._api.ApplySceneAsync(name);
            }
        }

        public MixerInput FindInput(String idStr)
        {
            lock (this._lock)
            {
                return this._inputs.FirstOrDefault(i => i.Id.ToString() == idStr);
            }
        }

        public MixerGroup FindGroup(String idStr)
        {
            lock (this._lock)
            {
                return this._groups.FirstOrDefault(g => g.Id.ToString() == idStr);
            }
        }

        public MixerOutput FindOutput(String name)
        {
            lock (this._lock)
            {
                return this._outputs.FirstOrDefault(o => o.Name == name);
            }
        }

        public void NudgeGroupVolume(String idStr, Int32 diffPercent)
        {
            lock (this._lock)
            {
                var g = this._groups.FirstOrDefault(x => x.Id.ToString() == idStr);
                if (g == null)
                {
                    return;
                }
                g.Volume = Math.Clamp(g.Volume + diffPercent, 0, 200);
                this._holdUntil[$"gvol{idStr}"] = DateTime.UtcNow.AddMilliseconds(HoldMs);
                var volume = Math.Round(g.Volume);
                this._pendingSends[$"gvol{idStr}"] = () => this._api.SetGroupAsync(g.Id, volume: volume);
            }
        }

        public void ToggleGroupMute(String idStr)
        {
            lock (this._lock)
            {
                var g = this._groups.FirstOrDefault(x => x.Id.ToString() == idStr);
                if (g == null)
                {
                    return;
                }
                g.Muted = !g.Muted;
                this._holdUntil[$"gmute{idStr}"] = DateTime.UtcNow.AddMilliseconds(HoldMs);
                var muted = g.Muted;
                this._pendingSends[$"gmute{idStr}"] = () => this._api.SetGroupAsync(g.Id, muted: muted);
            }
        }

        public void NudgeInputAzimuth(String idStr, Int32 deltaDegrees)
        {
            lock (this._lock)
            {
                var input = this._inputs.FirstOrDefault(x => x.Id.ToString() == idStr);
                if (input == null || !input.Spatial)
                {
                    return;
                }
                input.Azimuth = Math.Clamp(input.Azimuth + deltaDegrees, -180.0, 180.0);
                this._holdUntil[$"iaz{idStr}"] = DateTime.UtcNow.AddMilliseconds(HoldMs);
                var (azimuth, elevation) = (input.Azimuth, input.Elevation);
                this._pendingSends[$"iaz{idStr}"] = () => this._api.SetDirectionAsync(input.Id, azimuth, elevation);
            }
        }

        public void ToggleOutputMute(String name)
        {
            lock (this._lock)
            {
                var o = this._outputs.FirstOrDefault(x => x.Name == name);
                if (o == null)
                {
                    return;
                }
                o.Muted = !o.Muted;
                this._holdUntil[$"omute{name}"] = DateTime.UtcNow.AddMilliseconds(HoldMs);
                var muted = o.Muted;
                this._pendingSends[$"omute{name}"] = () => this._api.SetOutputAsync(name, muted: muted);
            }
        }

        public void NudgeOutputVolume(String name, Int32 diffPercent)
        {
            lock (this._lock)
            {
                var o = this._outputs.FirstOrDefault(x => x.Name == name);
                if (o == null)
                {
                    return;
                }
                o.Master = Math.Clamp(o.Master + diffPercent, 0, o.FollowsWindows ? 100 : 200);
                this._holdUntil[$"ovol{name}"] = DateTime.UtcNow.AddMilliseconds(HoldMs);
                var volume = Math.Round(o.Master);
                this._pendingSends[$"ovol{name}"] = () => this._api.SetOutputAsync(name, volume: volume);
            }
        }

        private void SendLoop()
        {
            while (this._running)
            {
                // Only the latest value per target is pending (writes overwrite).
                KeyValuePair<String, Func<Task>>[] batch;
                lock (this._lock)
                {
                    batch = this._pendingSends.ToArray();
                    this._pendingSends.Clear();
                }
                foreach (var kv in batch)
                {
                    try
                    {
                        kv.Value().GetAwaiter().GetResult();
                    }
                    catch
                    {
                        // Connection loss is reported by the poll loop; a lost
                        // write will be corrected by the next poll snapshot.
                    }
                }
                Thread.Sleep(SendIntervalMs);
            }
        }

        private void PollLoop()
        {
            var lastSignature = "";
            var pollCount = 0;
            while (this._running)
            {
                var ok = false;
                var changed = false;
                try
                {
                    var state = this._api.StateAsync().GetAwaiter().GetResult();
                    changed = this.ApplyState(state, ref lastSignature);
                    ok = true;
                    // Scenes change rarely (file adds/removes); refresh every ~10s.
                    if (pollCount++ % 10 == 0)
                    {
                        changed |= this.RefreshScenes();
                    }
                }
                catch
                {
                    // Mixer not running or mid-restart.
                }

                if (ok != this.Connected)
                {
                    this.Connected = ok;
                    this.ConnectionChanged?.Invoke(this, EventArgs.Empty);
                }
                if (changed)
                {
                    this.StateChanged?.Invoke(this, EventArgs.Empty);
                }
                Thread.Sleep(PollIntervalMs);
            }
        }

        private Boolean RefreshScenes()
        {
            var scenes = this._api.ScenesAsync().GetAwaiter().GetResult().ToList();
            lock (this._lock)
            {
                if (scenes.SequenceEqual(this._scenes))
                {
                    return false;
                }
                this._scenes = scenes;
            }
            return true;
        }

        private Boolean ApplyState(MixerState state, ref String lastSignature)
        {
            var inputs = state.Inputs.Select(i => new MixerInput
            {
                Id = i.Id,
                Name = i.Name,
                Spatial = i.Spatial,
                Azimuth = i.Azimuth,
                Elevation = i.Elevation,
            }).ToList();

            var groups = state.Groups.Select(g => new MixerGroup
            {
                Id = g.Id,
                Name = g.Name,
                Volume = g.Volume,
                Muted = g.Muted,
            }).ToList();

            var outputs = state.Outputs.Select(o => new MixerOutput
            {
                Name = o.Name,
                Master = o.Master,
                Muted = o.Muted,
                FollowsWindows = o.WindowsVolumeActive,
            }).ToList();

            lock (this._lock)
            {
                // Keep recently written values over (possibly stale) polled ones.
                var now = DateTime.UtcNow;
                foreach (var input in inputs)
                {
                    var old = this._inputs.FirstOrDefault(x => x.Id == input.Id);
                    if (old == null)
                    {
                        continue;
                    }
                    if (this._holdUntil.TryGetValue($"iaz{input.Id}", out var ta) && now < ta)
                    {
                        input.Azimuth = old.Azimuth;
                        input.Elevation = old.Elevation;
                    }
                }
                foreach (var g in groups)
                {
                    var old = this._groups.FirstOrDefault(x => x.Id == g.Id);
                    if (old == null)
                    {
                        continue;
                    }
                    if (this._holdUntil.TryGetValue($"gvol{g.Id}", out var tv) && now < tv)
                    {
                        g.Volume = old.Volume;
                    }
                    if (this._holdUntil.TryGetValue($"gmute{g.Id}", out var tm) && now < tm)
                    {
                        g.Muted = old.Muted;
                    }
                }
                foreach (var o in outputs)
                {
                    var old = this._outputs.FirstOrDefault(x => x.Name == o.Name);
                    if (old == null)
                    {
                        continue;
                    }
                    if (this._holdUntil.TryGetValue($"ovol{o.Name}", out var tv) && now < tv)
                    {
                        o.Master = old.Master;
                    }
                    if (this._holdUntil.TryGetValue($"omute{o.Name}", out var tm) && now < tm)
                    {
                        o.Muted = old.Muted;
                    }
                }

                this._inputs = inputs;
                this._groups = groups;
                this._outputs = outputs;
            }

            // Only report a change when something the device displays changed;
            // meter levels in the state json are deliberately not part of this.
            var signature = String.Join("|",
                inputs.Select(i => $"{i.Id}:{i.Name}:{i.Spatial}:{Math.Round(i.Azimuth)}")
                      .Concat(groups.Select(g => $"{g.Id}:{g.Name}:{Math.Round(g.Volume)}:{g.Muted}"))
                      .Concat(outputs.Select(o => $"{o.Name}:{Math.Round(o.Master)}:{o.Muted}")));
            if (signature == lastSignature)
            {
                return false;
            }
            lastSignature = signature;
            return true;
        }
    }
}
