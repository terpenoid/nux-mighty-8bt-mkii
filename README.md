# Mighty Controller

[Українською](README.uk.md)

An independent Linux editor and controller for the **NUX Mighty 8BT MKII**. This is a community project with no official NUX affiliation.

## Quick start

On Linux, use Bash, Git, util-linux, Python 3.10+ with venv, ALSA and a graphical desktop. You need repository access while the project is private. On Ubuntu/Kubuntu with Python 3.14, prepare the build tools once if missing.

```sh
sudo apt install git python3-venv python3-dev build-essential pkg-config libasound2-dev
```

```sh
git clone https://github.com/terpenoid/nux-mighty-8bt-mkii.git
cd nux-mighty-8bt-mkii
./install.sh
./run.sh --demo
```

The installer downloads dependencies and creates a local environment. No activation is needed. Run `./install.sh --check` for basic diagnostics. See [installation notes](docs/development.md) for Qt libraries, Python selection and troubleshooting.

Demo provides seven original example configurations for exploring the Mighty Controller interface. The in-memory bank is not a factory backup. Demo requires no device and generates or captures no audio.

Close the editor, run `git pull --ff-only`, then rerun `./install.sh`. Updates retain one previous managed installation and restore the working copy on ordinary failure. Use `./install.sh --verbose` for details. Preview backups with `./install.sh --cleanup --dry-run` and confirm removal with `./install.sh --cleanup`. To uninstall, clean up backups and remove the local `.venv-app`. Settings and preset backups stay separate. See [recovery instructions](docs/development.md#updates-and-recovery) after an interruption.

USB MIDI needs ALSA sequencer permissions.

## Optional desktop launcher

After installation run `./desktop.sh --install` to register the F1b-C launcher. Repeat the command in the same mode to upgrade a previous registration. Find **Mighty Controller** in the application menu. Right-click it and choose **Launch Demo Mode** for offline use. Normal launch uses your connection preferences.

KDE receives an icon refresh request when the registration changes. If the icon is still missing, run `./desktop.sh --refresh-icons` in Plasma. Use `./desktop.sh --status` to check the launcher and `./desktop.sh --remove` before moving or uninstalling the checkout. Developers can use `./desktop.sh --install --dev` with an editable environment. See [desktop integration](docs/development.md#desktop-integration) for switching modes and troubleshooting.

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
