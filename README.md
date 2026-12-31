# Mighty Controller

[Українською](README.uk.md)

An independent Linux editor and controller for the **NUX Mighty 8BT MKII**. This personal project has no official affiliation with NUX.

## Quick start

The owner uses Ubuntu 26.04.1 x86-64, KDE Plasma on Wayland and Python 3.14.4. The package requires Python 3.10 or later. Installation and amplifier operation were tested on this setup. Other configurations may work. The Python minimum does not imply testing every version.

Use a graphical Linux desktop, Bash, util-linux, Python with venv, the ALSA runtime and internet access for dependencies. Choose a permanent, writable folder on a filesystem that allows execution. On Ubuntu 26.04 with the default Python, install any missing prerequisites, including tools to build RtMidi from source.

```sh
sudo apt install python3-venv libasound2t64 build-essential pkg-config python3-dev libasound2-dev
```

With a compatible RtMidi wheel you can skip the last four packages. See [system requirements and troubleshooting](docs/development.md#dependency-and-python-compatibility). Run `./install.sh --check` in the project folder for basic diagnostics.

Choose one method below. Access to the current private repository requires permission.

**Git** — Install Git if needed. Replace `REPOSITORY_URL` with the HTTPS URL from **Code** in the repository you have access to.

```sh
git clone REPOSITORY_URL nux-mighty-8bt-mkii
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

The installer creates `.venv-app`. No activation is needed. Demo has seven original examples in memory and requires no amplifier, Bluetooth or audio tools. It generates and captures no audio. Close Demo and run `./run.sh` for normal use. USB MIDI needs ALSA sequencer access.

## Optional desktop launcher

Run `./desktop.sh --install` and look for **Mighty Controller** in the application menu. Right-click and select **Launch Demo Mode** for offline use. Normal launch uses your connection preferences. Keep the project at the registered path and any external drive mounted.

Check `./desktop.sh --status`. If Plasma still shows an old or missing icon, run `./desktop.sh --refresh-icons`. See [desktop integration](docs/development.md#desktop-integration).

## Update or uninstall

Close the editor first.

- **Git** — Run `git pull --ff-only`, then `./install.sh`. Check `./run.sh --demo`. Repeat `./desktop.sh --install` to update an existing launcher.
- **ZIP** — Install and test the new ZIP in a separate folder. Keep the old copy until the new one works. Both use the same personal settings. Leave each `.venv-app` in place. If registered, run `./desktop.sh --remove` in the old folder and `./desktop.sh --install` in the new one.
- **Remove** — Remove the launcher first with `./desktop.sh --remove` if registered. Follow the [uninstall steps](docs/development.md#uninstall) for retained installations, `.venv-app` and optional settings reset. Preserve profiles, preset backups and pending Save records.

See [updates and recovery](docs/development.md#updates-and-recovery) after an interrupted installation.

## Playing and editing

- Run `./run.sh` for hardware. Choose USB MIDI or a Bluetooth MIDI peer in Connection Settings. Bluetooth needs BlueZ, system Python with D-Bus and PyGObject, and ALSA MIDI. Audio and Combo tuning also need USB PCM and `arecord`.
- Select one of seven presets, use sliders or knobs to edit the live sound and compare against stored settings. Explore 98 named models, Parameter Memory, User Defaults and AMP/IR pairing.
- Open Drum Machine for 67 rhythms and Tempo Trainer. Choose Native, Audio or Combo tuning according to the available inputs.
- Try `.venv-app/bin/nux --help` and `.venv-app/bin/nux model list amp` offline.

## Preset safety

Switching slots can discard live edits. Export a complete bank in Preset Manager first.

Protected Save writes only to the active slot. Before every write, it creates and verifies a backup of the entire bank. The worker rechecks the backup before sending. Keep the backup drive mounted until Save finishes. For automatic backups, Demo and real Save can create their own subfolders inside an existing custom folder. If the folder is unavailable, saving stops and your LIVE edits remain. Only the default backup root is created automatically. The confirmation dialog is on by default. Clearing **Confirm before saving preset** skips only the dialog. The backup and all safety checks remain mandatory.

If the result is uncertain, stop and check stored data independently. Never retry blindly. Import and Restore preview stay local. Save As and device restore are unavailable. USB and Bluetooth [Protected Save](docs/presets.md#saving-the-active-slot) require a verified bank backup before writing and stored readback for confirmation. Physical coverage is limited to one amplifier.

An interrupted Bluetooth Save puts both Bluetooth and USB preset saving on hold. Choose **Review…** now or later in **Preset Manager**. You can still read, compare, export and edit. Editing or selecting presets can change LIVE. Demo, Drum Machine, Tempo Trainer and Tuner remain available.

Disconnect the editor before the [read-only review](docs/presets.md#interrupted-bluetooth-save). Choose Bluetooth or USB, read twice and select a row to compare the backup, intended settings and current presets. USB identification is manual. Archive a match, accept a different current state or leave the hold in place. Closing without verification releases the hold without establishing what was stored. Keep the backup and its hidden LIVE file together. Choose a private archive folder, preferably on the same drive. Recovery never writes or restores presets.

## License and attribution

The project's original code, documentation and application icons are available under the [MIT License](LICENSE). Copyright (c) 2026 Kostiantyn Pryliepskyi.

Third-party software retains its own licenses. Device and model names identify compatible hardware and controls. Trademarks belong to their respective owners. The project claims no rights in third-party material, including any such content in device data.

## Acknowledgements

Thanks to the contributors to [Mightier Amp](https://github.com/tuntorius/mightier_amp) and [nux-lite-ctl](https://github.com/ARSHIYASHAFIZADE/nux-lite-ctl) for useful public technical references. Mighty Controller was developed independently. Neither project is bundled with the application.

[Usage and troubleshooting](docs/guide.md) · [Presets and Save](docs/presets.md) · [Protocol and models](docs/protocol.md) · [Development and testing](docs/development.md) · [Roadmap](docs/roadmap.md) · [Changes](CHANGELOG.md)
