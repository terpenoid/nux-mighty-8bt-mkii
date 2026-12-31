# Playing with Mighty Controller

[Quick start](../README.md#quick-start) · [Presets and Save](presets.md) · [Drum Machine](#drum-machine) · [Tempo Trainer](#planning-a-run) · [Tuners](#tuners) · [CLI](#diagnostics)

## Connect and recover

Explore the editor in Demo without connecting a device. Its seven original examples run silently in memory. Simulated Save changes the bank for this session. Local backup files and saved profile settings can persist. Restart Demo to restore the examples. The bank is for interface practice, not a factory backup or a set of patches for hardware.

In hardware mode open Connection Settings. Use USB MIDI with matching input and output, or power the radio and select the intended Bluetooth MIDI peer. Enable auto-connect only for a known setup. Start with a low listening level. Connecting reads state without sending control changes. Wait for a confirmed snapshot before editing.

If USB is missing, check the data cable, ALSA sequencer permissions and competing MIDI clients. For Bluetooth check the BlueZ MIDI service, system D-Bus, system Python bindings and ALSA sequencer client availability. Rediscover a peer whose address changed. Bluetooth MIDI carries control data only. Audio streaming is outside this connection.

After loss, controls may remain unavailable until a fresh session reads LIVE. Check the selected peer before reconnecting. Recovery does not replay writes. After interrupted Save follow [the uncertainty procedure](presets.md). From the project folder use `./run.sh --reset-window-geometry` to recover an off-screen rack or drum window.

| Feature | USB | Bluetooth MIDI | Demo |
|---|---|---|---|
| Connection Settings | Default MIDI transport | Explicit peer, rediscover if address changes | No hardware selection |
| Auto-connect | Supported | Verified with saved peer | Starts in memory |
| Recovery | Fresh session | Verified idle loss, stale controls blocked, no replay | No radio recovery |
| Guitar Editor | Supported | Verified LIVE and edits | Simulated |
| Parameter Editing | Reviewed catalog | 340 mappings offline, representative edits verified | Simulated |
| Block Enable/Bypass | Seven blocks | Both directions verified on all seven | Simulated |
| Model Switching | 98 names, Gate same ID | 98 offline, six model lists exercised, Gate same ID | Simulated |
| Direct/Interactive | Supported | Both exercised | Simulated |
| User Defaults | Local profile | Slo 100 exercised | Local demo profile |
| Parameter Memory | Profile and session | Representative recall verified | Local demo profile |
| AMP/IR pairing | Supported | TR212 recall exercised | Simulated |
| Preset selection | Slots 1–7 | All seven verified | Slots 1–7 |
| Preset Manager | Supported | Read, activate, export | Local bank |
| Compare | Active slot | Clean and modified verified | Simulated |
| Full Backup | Seven stored presets | 896 bytes matched USB | Local export |
| [Protected Save](presets.md#saving-the-active-slot) | Active only, limited physical coverage on slots 1 and 6 | Active only with USB disconnected, current parser confirmed on slot 1, independent slot 2 readback, limited coverage | Memory only |
| Guided Bluetooth Save recovery | Read-only review, manual identity check | Read-only review with peer hint | No physical verification |
| Drum Machine | Supported | Stopped edits and playback verified | Simulated |
| Tempo Trainer | Supported | Linear and Step verified | Simulated |
| Native Tuner | USB MIDI verified | Verified without USB | No native detector |
| Audio Tuner | USB PCM verified | Requires separate USB PCM, simultaneous calibration verified | No capture |
| Combo Tuner | USB MIDI + USB PCM verified | Bluetooth MIDI + USB PCM verified | Unavailable |

## Guitar editor

Select a numbered preset and wait for the confirmed slot indicator. The **Unsaved changes** indicator shows that LIVE differs from the stored preset. Enable or bypass a block, choose a named model, then use sliders or knobs. Physical changes can trigger refresh. Wait for it before editing the same field.

Direct applies a planned transition immediately. Interactive lets you review it first. Choose whether to remember settings, preserve compatible values or load model defaults. Parameter Memory can be per preset, global per model or session-only. Set User Defaults for preferred starting values. AMP/IR pairing can recall cabinets and their three values. Check automatic IR changes separately. An incompatible scalar may be corrected with a reviewed fallback during an explicit GUI switch. A partial change calls for a fresh read before continuing.

## Tuners

Play a single clean note. Native uses incoming MIDI. It works on Bluetooth without a USB cable. Sparse messages can show deviation without a note. No octave, string number or reference frequency is inferred. Audio estimates pitch from the left channel of stereo 48 kHz S32_LE USB capture. Check `arecord`, capture permissions, USB input and competing audio clients if unavailable. Combo presents independent results. One input may go stale while the other still updates.

## Diagnostics

After installation, try these offline commands in the project folder.

```sh
.venv-app/bin/nux --help
.venv-app/bin/nux model list amp
.venv-app/bin/nux parameter list amp --model Hiwire
.venv-app/bin/nux drum list
```

Use `.venv-app/bin/nux` wherever the documentation says `nux` unless you activated an environment. `nux analyze usbmon --help` describes local text capture decoding. `nux research` is an advanced **USB hardware read** session. Use state, baseline, diff and watch to observe changes, stop to end watching and quit to exit. Its save command stores a local file only.

The product CLI rejects `--experimental`. Use named operations shown by `nux --help`. Block enable/disable and model selection create unique JSONL journals in `$XDG_STATE_HOME/nux-controller/logs/` (absolute root only, otherwise `~/.local/state/nux-controller/logs/`). Use `--log FILE` on commands offering it to choose a new private file. Ensure the directory is writable. Existing files are protected. Failure to open a required journal prevents the write. Keep diagnostic data private.

## Drum Machine

Check playback and volume before starting. Choose a rhythm, set volume and three EQ controls, and adjust BPM or tap the tempo. The trainer never changes volume. Demo rehearses silently. An unconfirmed change ends training. Check actual playback before continuing.

## Planning a run

Choose different start and end values from 60 to 200 whole BPM. A lower end
slows the pattern down. Enter times as MM:SS from 00:01 to 99:59.
The default is Linear, 60 to 120 BPM in 02:00, a five-second delay and
**Keep final tempo**. Step defaults to 5 BPM every 00:30. A visual delay of
3, 5 or 10 seconds is optional. Cancel during countdown sends no command.

Let D be the absolute BPM difference and t the monotonic elapsed seconds,
clamped to the planned duration. Add the following change to the start
when accelerating and subtract it when slowing down.

- Linear completes floor(t × D / duration) whole BPM. With the defaults,
  20 seconds gives 70 BPM and 120 seconds gives 120 BPM.
- Step completes floor(t / interval) increments of the chosen size. Cap
  the total change at D. Duration is ceil(D / size) × interval. For example,
  73 to 60 by 5 visits 73, 68, 63 and 60.

After the countdown, a guarded tempo operation reads fresh state even
when the initial BPM already matches. Once confirmed, playback starts only
if stopped. The practice clock starts when playback is confirmed ready.
**Pause** freezes elapsed time while the beat continues. **Resume** excludes
paused time. **End Training** leaves tempo and playback alone. Collapsing
the panel keeps the run active and shows remaining time and percentage.

## Timing and completion

The 50 ms display timer samples elapsed time. Late ticks skip obsolete
targets. There is one outstanding trainer action. A newer target can
replace a queued tempo job before the worker starts it. An active send
finishes its independent readback. The main BPM and current training BPM
use confirmed state during automatic changes. A 100% time display can
precede the final confirmation. Busy hardware, manual edits and the
one-second wait after confirmation of each automatic SET can extend the
finish time. A matching no-op needs no cooldown.

- **Keep final tempo** leaves playback running at the confirmed end BPM.
- **Stop playback** sends Stop only after end BPM confirmation.
- **Repeat** waits for confirmation at both ends and starts the next cycle
  on confirmation of the initial BPM. There is no new countdown or Play.

This is elapsed-time practice. No beat, bar or pattern-phase alignment is
claimed.

## Interrupting practice

Typing a BPM, pressing − or +, the first GUI TAP, physical Smart Tap and
physical Stop end the run. The main STOP also requests playback stop.
Volume, EQ and rhythm remain editable. Each new SET preserves the fresh
playback, rhythm, volume and EQ bytes. A physical volume change while idle
between operations allows a settled refresh. Conflicts during a transaction
can invalidate the run. Avoid simultaneous physical and app edits because
the device provides no atomic compare-and-set.

End, close and disconnect discard unsent work. A command already sent
can still take effect. There is no compensating write, automatic retry
or automatic resume. After an uncertain result check playback on the amp,
stop physically if necessary and refresh or reconnect before starting
again. Valid settings and expansion preference are local to QSettings.
Active runs are never restored.
