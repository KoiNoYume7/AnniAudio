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

    // Touch button command that mutes/unmutes a virtual cable (group) and
    // shows the current state on the button. One parameter per group.
    // Handy for one-tap toggles like the Soundboard group.
    public class GroupMuteCommand : PluginDynamicCommand
    {
        private readonly Dictionary<String, String> _registered = new Dictionary<String, String>();

        private AnniAudioMixerPlugin MixerPlugin => (AnniAudioMixerPlugin)this.Plugin;

        public GroupMuteCommand()
            : base()
        {
        }

        protected override Boolean OnLoad()
        {
            this.MixerPlugin.Mixer.StateChanged += this.OnMixerChanged;
            this.MixerPlugin.Mixer.ConnectionChanged += this.OnMixerChanged;
            this.SyncParameters();
            return true;
        }

        protected override Boolean OnUnload()
        {
            this.MixerPlugin.Mixer.StateChanged -= this.OnMixerChanged;
            this.MixerPlugin.Mixer.ConnectionChanged -= this.OnMixerChanged;
            return true;
        }

        private void OnMixerChanged(Object sender, EventArgs e)
        {
            this.SyncParameters();
            this.ActionImageChanged(); // refresh every button
        }

        private void SyncParameters()
        {
            var groups = this.MixerPlugin.Mixer.Groups;
            var live = groups.ToDictionary(g => g.Id.ToString(), g => g.Name);

            foreach (var stale in this._registered.Keys.Where(p =>
                         !live.TryGetValue(p, out var name) || name != this._registered[p]).ToList())
            {
                this.RemoveParameter(stale);
                this._registered.Remove(stale);
            }
            foreach (var kv in live)
            {
                if (!this._registered.ContainsKey(kv.Key))
                {
                    this.AddParameter(kv.Key, $"Mute {kv.Value}", "Virtual Cables");
                    this._registered[kv.Key] = kv.Value;
                }
            }
        }

        protected override void RunCommand(String actionParameter)
        {
            if (String.IsNullOrEmpty(actionParameter))
            {
                return;
            }
            this.MixerPlugin.Mixer.ToggleGroupMute(actionParameter);
            this.ActionImageChanged(actionParameter);
        }

        protected override String GetCommandDisplayName(String actionParameter, PluginImageSize imageSize)
        {
            var g = this.MixerPlugin.Mixer.FindGroup(actionParameter);
            if (g == null)
            {
                return this.MixerPlugin.Mixer.Connected ? "?" : "mixer\noffline";
            }
            return $"{g.Name}\n{(g.Muted ? "MUTED" : $"{Math.Round(g.Volume)}%")}";
        }
    }
}
