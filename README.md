# Mighty Controller

[Українською](README.uk.md)

An independent Linux editor and controller for the **NUX Mighty 8BT MKII**. This is a community project with no official NUX affiliation.

## Quick start

From the source directory on Linux, use Python 3.10+ with venv and pip. The GUI uses PySide6 Essentials. Mido and python-rtmidi require the ALSA runtime for MIDI. For Python 3.14, check [installation notes](docs/development.md) if pip cannot find a compatible RtMidi wheel.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[gui]'
.venv/bin/nux-gui --demo
```

Demo uses an example preset bank in memory, without connecting to an amp. It simulates controls and silent drums. It cannot capture sound or guarantee factory presets.

## Playing and editing

- Run `.venv/bin/nux-gui` for hardware. Choose USB MIDI or a Bluetooth MIDI peer in Connection Settings. Bluetooth needs BlueZ, system Python with D-Bus and PyGObject, and ALSA MIDI. Audio and Combo tuning also need USB PCM and `arecord`.
- Select one of seven presets, use sliders or knobs to edit the live sound and compare against stored settings. Explore 98 named models, Parameter Memory, User Defaults and AMP/IR pairing.
- Open Drum Machine for 67 rhythms and Tempo Trainer. Choose Native, Audio or Combo tuning according to the available inputs.
- Try `.venv/bin/nux --help` and `.venv/bin/nux model list amp` offline.

## Preset safety

Switching slots can discard live edits. Export a complete bank in Preset Manager first.

Protected Save writes only to the active slot. Before every write, it creates and verifies a backup of the entire bank. The confirmation dialog is on by default. Clearing **Confirm before saving preset** skips only the dialog. The backup and all safety checks remain mandatory.

If the result is uncertain, stop and check stored data independently. Never retry blindly. Import and Restore preview stay local. Save As and device restore are unavailable. Bluetooth Save has limited physical coverage.

[Usage and troubleshooting](docs/guide.md) · [Presets and Save](docs/presets.md) · [Protocol and models](docs/protocol.md) · [Development and testing](docs/development.md) · [Roadmap](docs/roadmap.md) · [Changes](CHANGELOG.md)
