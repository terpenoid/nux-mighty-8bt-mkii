# Installation and development

Use the [source quick start](../README.md) on Linux. Qt needs a working desktop platform plugin and its system libraries. Install `.[gui,test]` in a virtual environment for full coverage. For CLI only, omit extras. A built wheel accepts the same extras. The package requires Python ≥3.10, Mido 1.x and python-rtmidi 1.x. PySide6 Essentials brings matching Shiboken. Qt Addons are unnecessary.

A binary python-rtmidi wheel may be unavailable on Python 3.14. Prefer a supported interpreter with wheels or build against the distribution's ALSA development libraries. On Ubuntu with matching CPython 3.14 and architecture, another option is to extract the trusted distribution python3-rtmidi package with `dpkg-deb -x` into an empty staging directory. Copy only its rtmidi package and corresponding dist-info from usr/lib/python3/dist-packages into the new environment's site-packages. Verify `python -c 'import rtmidi'` and `python -m pip check`. Never mix Python ABIs.

USB MIDI requires ALSA sequencer access. Bluetooth also needs BlueZ MIDI, system D-Bus and dbus-python and PyGObject importable from `/usr/bin/python3`. Check with `/usr/bin/python3 -I -c 'import dbus, gi'`. USB audio uses `arecord` from alsa-utils.

## Architecture

protocol and models decode bytes without Qt or backend dependencies. blocks joins the editor schemas to context observations. planner and executor compute and verify transitions. Device owns serialized I/O and readback. USB uses Mido. Bluetooth separates connection management, IPC, transport and segmented response assembly. Demo uses in-memory state.

desktop coordinates the views. gui_session owns the worker queue. Policy and preset coordinators consume confirmed revisions. A connection change invalidates stale work. active_save and the Bluetooth reservation guard protect persistent state. Audio capture and MIDI telemetry have separate lifetimes. Stop workers before discarding their resources.

## Offline checks

From the source root with a fresh environment, run the following in a subshell. Keep the temporary root private. No real device access is needed.

```sh
(
  set -eu
  root=$(mktemp -d)
  export HOME="$root" XDG_CONFIG_HOME="$root/config" XDG_DATA_HOME="$root/data"
  export XDG_STATE_HOME="$root/state" XDG_CACHE_HOME="$root/cache" QT_QPA_PLATFORM=offscreen
  .venv/bin/python -m pip install -e '.[gui,test]'
  .venv/bin/python tools/semantic_catalog.py
  .venv/bin/python -m pytest -ra
  .venv/bin/python -m pip wheel --no-deps -w dist .
)
```

The catalog tool validates the packaged data. Use `--emit` to review a regenerated semantic catalog before changing it. Tests combine fixed protocol vectors, synthetic bank and audio data, fake clocks, Demo and Qt workers. Synthetic checks cannot extend physical evidence. Verify the wheel from outside the checkout in a second environment with an isolated home, CLI help, offline model listing and offscreen Demo startup and shutdown.
