# Changes

## Unreleased

- [Protected Save](docs/presets.md#saving-the-active-slot) has limited physical coverage on one amplifier. Slot 1 passed cross-transport verification in both directions and final bank retention after power cycling. Repeated writes per transport and Bluetooth slots 3–7 remain unverified on hardware.
- Guided recovery supports read-only review over USB and Bluetooth. Physical coverage uses synthetic pending operations.

- USB Protected Save and Demo now recheck the exact backup and single-use preview in the worker immediately before writing.
- Replaced the Demo bank with seven original, reproducible examples for exploring the editor offline. The owner verified editing, comparison, simulated Save and reset on restart.
- Added the MIT license, author and project links to the distribution metadata. The installer now includes the license in local builds.
- Added adaptive application icons and optional Linux desktop integration with a Demo action and automatic KDE icon refresh.
- Added model switching policies, Parameter Memory, User Defaults and AMP/IR pairing.
- Added Preset Manager, comparison, backup, file preview and protected active-slot Save.
- Added Audio, Native and Combo tuners, Drum Machine and Tempo Trainer.
- Added Linux Bluetooth MIDI, connection recovery, updated preset navigation, sliders and knobs.
- Separated offline diagnostics and product tests from operator tools. Removed `--experimental` and moved automatic CLI journals to XDG state.

## 0.1.0 (2026-11-27)

First local Linux Basic Effect Editor release with USB MIDI, live readback, model-specific controls, CLI and desktop editor.
