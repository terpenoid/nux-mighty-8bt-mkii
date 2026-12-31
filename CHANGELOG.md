# Changes

## 0.2.0 (Unreleased)

This first public release brings together the Linux desktop editor and tools developed and tested during private use.

### Connection and editing

- Connect to the NUX Mighty 8BT MKII over USB MIDI or Bluetooth MIDI.
- Edit the full signal chain with knobs or sliders. Switch amplifier, cabinet and effect models interactively, pair cabinets with amps and adjust Patch Level.
- Recall settings with Parameter Memory and User Defaults.

### Presets and safety

- Read seven slots, compare LIVE and stored settings, export backups and preview files in Preset Manager.
- [Protected Save](docs/presets.md#saving-the-active-slot) verifies a full backup before overwriting the active slot and checks the stored result. Physical coverage is limited to one amplifier. Repeated writes per transport and Bluetooth slots 3–7 remain unverified.
- Guided Recovery offers read-only comparison after an uncertain Bluetooth Save. Testing used synthetic pending operations. It does not restore presets.

### Practice and offline use

- Play 67 rhythms with Drum Machine and automate tempo changes with Tempo Trainer.
- Tune with Native, Audio or Combo mode and compare pitch histories in Combo.
- Explore seven original Demo presets offline and simulate Save in memory. Restart Demo to reset the bank.

### Getting started

- Follow the English or Ukrainian README to install with `install.sh`, start with `run.sh` and optionally register a desktop launcher with `desktop.sh`.
- Use the CLI for diagnostics and offline listings. Automatic CLI journals now use XDG state. The former `--experimental` option has been removed.

## 0.1.0 (2026-11-27)

First local Linux Basic Effect Editor release with USB MIDI, live readback, model-specific controls, CLI and desktop editor.
