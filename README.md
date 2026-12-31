# <img src="src/nux/icons/F1b-C.png" alt="" width="44"> Mighty Controller

**[Українською](README.uk.md)** · [Quick start](#quick-start) · [User guide](docs/guide.md) · [Preset safety](#before-you-save)

An unofficial open-source Linux editor and controller for the **NUX Mighty 8BT MKII** guitar amplifier, with USB MIDI and Bluetooth MIDI support.

[![Guitar Editor in Demo mode with preset 6, Class A30, a built-in cabinet and rotary controls](docs/images/guitar-editor.png)](docs/images/guitar-editor.png)

[View the same preset with sliders](docs/images/guitar-editor-sliders.png)

## Highlights

- **USB & Bluetooth MIDI** — Control your amp from Linux by cable or wirelessly.
- **Full-chain editor** — See all seven blocks at once, switch models, bypass effects and adjust Patch Level.
- **Flexible controls** — Choose knobs or sliders and recall settings with Parameter Memory.
- **Preset management** — Compare live edits with saved settings and export a full backup.
- **Drum Machine** — Choose from 67 rhythms, adjust tempo, volume and EQ, or tap in your own tempo.
- **Tempo Trainer** — Increase or decrease the tempo automatically in a linear ramp or in steps.
- **Advanced tuner** — Track pitch over time and compare the amp’s readings with USB audio in Combo mode.
- **Offline Demo** — Edit seven example presets and try a simulated Save without an amp.

**[Try Demo](#quick-start)** — Choose preset 6 and select **Editor → Appearance Settings… → Knobs** for the layout above. Demo is silent. It neither captures nor processes guitar audio.

## Drum Machine & Tempo Trainer

Choose from 67 rhythms and adjust tempo, volume and three-band EQ. Expand Tempo Trainer for Linear or Step practice with an optional countdown and repeat.

<a href="docs/images/drum-machine.png"><img src="docs/images/drum-machine.png" alt="Drum Machine" width="49%" align="top"></a> <a href="docs/images/tempo-trainer.png"><img src="docs/images/tempo-trainer.png" alt="Tempo Trainer" width="49%" align="top"></a>

## Tuner

**Native** reads the amp’s tuning data over MIDI. **Audio** estimates pitch from USB audio. **Combo** shows both readings and plots their pitch histories together. Audio and Combo require USB audio capture and `arecord` from `alsa-utils`, even with Bluetooth MIDI control.

Both tuner screenshots use synthetic test signals. The other screenshots show Demo.

<a href="docs/images/audio-tuner.png"><img src="docs/images/audio-tuner.png" alt="Audio Tuner" width="45%" align="top"></a> <a href="docs/images/combo-tuner.png"><img src="docs/images/combo-tuner.png" alt="Combo Tuner" width="53%" align="top"></a>

## Preset management

Preset Manager reads all seven slots. Compare live settings (LIVE) with the stored preset and export the bank for backup. Protected Save writes to the active slot only. [Guided recovery](docs/presets.md#interrupted-bluetooth-save) helps you check the bank after an interrupted Bluetooth Save.

[![Preset 3 with changes to Gain, Bass and Treble compared with the stored values](docs/images/preset-compare.png)](docs/images/preset-compare.png)

### Additional tools

[Interactive model switching](docs/images/model-switching.png) · [Protected Save preview](docs/images/protected-save.png) · [User Defaults and cabinet pairing](docs/guide.md#guitar-editor) · [Command line](docs/guide.md#diagnostics)

## Quick start

Installation and amp control were tested on Ubuntu 26.04.1 x86-64 with KDE Plasma on Wayland and Python 3.14.4. The package requires Python 3.10 or later. Other setups may work, but not every version has been tested.

Use a graphical Linux desktop, Bash, util-linux, Python with venv, the ALSA runtime and internet access for dependencies. Choose a permanent, writable folder on a filesystem that allows execution. On Ubuntu 26.04 with the default Python, install any missing prerequisites, including tools to build RtMidi from source.

```sh
sudo apt install python3-venv libasound2t64 build-essential pkg-config python3-dev libasound2-dev
```

With a compatible RtMidi wheel you can skip the last four packages. See [system requirements and troubleshooting](docs/development.md#dependency-and-python-compatibility). Run `./install.sh --check` in the project folder for basic diagnostics.

Choose Git or ZIP.

**Git** — Install Git if needed.

```sh
git clone https://github.com/terpenoid/nux-mighty-8bt-mkii.git
cd nux-mighty-8bt-mkii
./install.sh
./run.sh --demo
```

**ZIP** — On GitHub choose **Code → Download ZIP**. Extract the archive to its permanent location and open a terminal in the folder containing `install.sh`. No Git installation is needed. Restore the script permissions and start Demo.

```sh
chmod +x install.sh run.sh desktop.sh
./install.sh
./run.sh --demo
```

The installer creates `.venv-app`. No activation is needed. Demo starts with seven original examples. Simulated Save changes the in-memory bank until you restart Demo. Exported files, local backups, preferences and saved Demo profiles can persist. The examples are not a factory backup.

## Optional desktop launcher

Run `./desktop.sh --install` and look for **Mighty Controller** in the application menu. Right-click and select **Launch Demo Mode** for offline use. Normal launch uses your connection preferences. Keep the project at the registered path and any external drive mounted.

Check `./desktop.sh --status`. If Plasma still shows an old or missing icon, run `./desktop.sh --refresh-icons`. See [desktop integration](docs/development.md#desktop-integration).

## Connect your amp

Close Demo, turn down the listening volume and run `./run.sh`. Open **Editor → Connection Settings…**.

- **USB MIDI** — Connect a USB data cable and check that your account can access the ALSA sequencer.
- **Bluetooth MIDI** — Use **Find devices**, then select your amp. Linux needs BlueZ MIDI, ALSA MIDI and system Python with D-Bus and PyGObject. Bluetooth here carries control messages only. It does not stream audio.

Choose **Connect** and wait for the preset to load. Use **Disconnect** to end the session. Automatic connection at startup and reconnection after a loss are optional. After reconnecting, check LIVE before resuming edits.

## Update or uninstall

Close the editor first.

- **Git** — Run `git pull --ff-only`, then `./install.sh`. Check `./run.sh --demo`. Repeat `./desktop.sh --install` to update an existing launcher.
- **ZIP** — Install and test the new ZIP in a separate folder. Keep the old copy until the new one works. Both use the same personal settings. Leave each `.venv-app` in place. If registered, run `./desktop.sh --remove` in the old folder and `./desktop.sh --install` in the new one.
- **Remove** — Remove the launcher first with `./desktop.sh --remove` if registered. Follow the [uninstall steps](docs/development.md#uninstall) for retained installations, `.venv-app` and optional settings reset. Preserve profiles, preset backups and pending Save records.

See [updates and recovery](docs/development.md#updates-and-recovery) after an interrupted installation.

## Before you save

**Switching presets can discard live edits.** In Preset Manager, use **Export full backup…** first. Protected Save overwrites only the active slot. It verifies a fresh full-bank backup before writing and reads the stored result back. Keep the backup drive mounted. Confirmation is on by default. Turning it off still requires the backup.

If the result is uncertain, stop and check the stored bank independently. **Never retry blindly.** An interrupted Bluetooth Save puts both USB and Bluetooth saves on hold. Keep the backup and hidden LIVE file together. Disconnect the editor and use **Review…** in Preset Manager for [guided recovery](docs/presets.md#interrupted-bluetooth-save). It reads and compares the bank without restoring it. USB identification is manual.

## Known limitations

- Only one Mighty 8BT MKII has been tested. Other models, firmware, platforms and Bluetooth setups may differ. Connections and technical support are not guaranteed.
- [Physical Save coverage](docs/presets.md#saving-the-active-slot) is limited. Disconnect USB for Bluetooth Save. File import and restore preview stay local. There is no device restore, Save As, factory reset or custom IR upload.

When reporting a problem publicly, include the app and Linux versions and steps to reproduce it in Demo if possible. Keep personal paths, device identifiers, raw logs, backups, recovery records and sensitive vulnerability details private.

## Documentation

- **Using the app** — [Connection and editing](docs/guide.md) · [Presets, Save and recovery](docs/presets.md) · [Drums](docs/guide.md#drum-machine) · [Tempo Trainer](docs/guide.md#planning-a-run) · [Tuners](docs/guide.md#tuners) · [Command line](docs/guide.md#diagnostics)
- **Technical reference** — [Installation and development](docs/development.md) · [MIDI and models](docs/protocol.md) · [Roadmap](docs/roadmap.md) · [Changes](CHANGELOG.md)

## Disclaimer

Mighty Controller is an independent project. The author does not represent NUX. This is not an official NUX product. Names and trademarks identify compatible equipment. The MIT license provides the software without warranty.

## License and attribution

The project's original code, documentation and application icons are available under the [MIT License](LICENSE). Copyright (c) 2026 Kostiantyn Pryliepskyi.

Third-party software retains its own licenses. Device and model names identify compatible hardware and controls. Trademarks belong to their respective owners. The project claims no rights in third-party material, including any such content in device data.

## Acknowledgements

Thanks to the contributors to [Mightier Amp](https://github.com/tuntorius/mightier_amp) and [nux-lite-ctl](https://github.com/ARSHIYASHAFIZADE/nux-lite-ctl) for useful public technical references. Mighty Controller was developed independently. Neither project is bundled with the application.
