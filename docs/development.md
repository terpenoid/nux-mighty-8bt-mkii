# Linux installation and development

## Local installation

Follow the [quick start](../README.md) from a writable Git checkout or extracted ZIP folder on a filesystem that permits execution. Use Bash, GNU coreutils and flock (util-linux). Keep the checkout at a fixed path. After extraction run `chmod +x install.sh run.sh desktop.sh` there. A filesystem mounted with `noexec` still prevents launch. Git is needed only for the clone workflow. Close the application before updates. Run `./install.sh --help` for options or `./install.sh --check --python /usr/bin/python3` for a read-only check of Python, venv, bundled pip and ALSA. This does not contact PyPI, probe devices or verify the display server.

Use `./install.sh --python /path/to/python3` to select another available interpreter. Use a standard CPython with venv and ensurepip. On Ubuntu install python3-venv or its matching versioned package. The installer builds a fresh non-editable copy with the gui extra, checks imports, ALSA backend availability, package data, CLI help and dependencies. It never installs OS packages. Use `./run.sh --help`, `./run.sh --demo` or `.venv-app/bin/nux --help`. Normal launch with `./run.sh` uses the existing connection preferences.

### Dependency and Python compatibility

| Area | Requirements |
|---|---|
| Base and CLI | Python >=3.10, Mido 1.x, python-rtmidi 1.x and libasound.so.2 on Linux. See pyproject.toml for exact bounds. |
| GUI | PySide6-Essentials and matching Shiboken6. Qt Addons are unnecessary. Use a working Wayland or X11 plugin. |
| USB MIDI | ALSA sequencer access for the current user and a USB data cable. |
| Bluetooth MIDI | BlueZ MIDI, system D-Bus, ALSA MIDI and system Python bindings. On Ubuntu use bluez, python3-dbus and python3-gi. Check imports with `/usr/bin/python3 -I -c 'import dbus, gi'`. |
| Audio and Combo tuner | USB PCM access and arecord from alsa-utils. Native tuning uses MIDI. |
| Tests | test extra (pytest) plus gui for full coverage. |
| Build | setuptools.build_meta with setuptools >=77.0.1 for SPDX license metadata and license files. pip handles isolated build dependencies. Source builds of RtMidi also need native tools. |

On Ubuntu 24.04 and later the base packages include `python3`, `python3-venv` and `libasound2t64`. With a compatible RtMidi wheel the native build tools below are optional. The default Python 3.14 on Ubuntu 26.04 needs them for RtMidi 1.5.8. A successful `--check` does not guarantee wheel availability or a working Qt display.

Demo needs no device, Bluetooth stack or audio tools. For a missing Qt library, check [Qt Linux dependencies](https://doc.qt.io/qt-6/linux-requirements.html). On Ubuntu a missing XCB cursor library can be installed with `sudo apt install libxcb-cursor0`. Check OpenGL, EGL and xkbcommon libraries too. An offscreen test does not verify a desktop session.

The primary setup is the owner's Ubuntu 26.04.1 x86-64 desktop with Plasma Wayland and CPython 3.14.4. The declared minimum of Python 3.10 describes package eligibility. The table separates dependency metadata from results on that host. Clean guest installations and other platforms remain unverified. Wheel availability and Python limits vary by dependency release.

| Python | PyPI compatibility | Installation and offline runtime |
|---|---|---|
| <3.10 | Outside the project requirement | Unsupported |
| 3.10–3.11 | RtMidi 1.5.8 wheels, compatible Qt wheels | Unverified |
| 3.12 | RtMidi 1.5.8 wheel, compatible Qt wheels | 3.12.8 preflight, Mido and offscreen Qt widget only |
| 3.13 | RtMidi source, compatible Qt wheels | 3.13.9 preflight, Mido and offscreen Qt widget only |
| 3.14 | RtMidi source, Qt 6.12.1 supports this Python, 6.10.0 excludes it | Tested on Ubuntu 26.04 x86-64 with Python 3.14.4 |
| 3.15 | Qt 6.12.1 metadata allows it, RtMidi source build unverified | Unverified |
| Later | Recheck all dependencies | Unverified |

[RtMidi 1.5.8](https://pypi.org/project/python-rtmidi/1.5.8/) provides manylinux_2_28 wheels through CPython 3.12 on x86-64. [Qt Essentials](https://pypi.org/project/PySide6-Essentials/6.12.1/) and Shiboken 6.12.1 use manylinux_2_34 on x86-64. Older glibc, other architectures and free-threaded builds need separate checks.

### If installation fails

- Check connectivity to PyPI and the first pip error. pip normally prefers a compatible wheel for the selected version. Without one, it builds RtMidi from source using Meson and Cython. On Ubuntu/Kubuntu run `sudo apt install build-essential pkg-config python3-dev libasound2-dev` manually for the default Python. Match Python headers to your interpreter. Check `pkg-config --modversion alsa`. JACK is optional.
- If you cannot install headers, try an existing Python with wheels, for example `./install.sh --python /usr/bin/python3.12`. Do not copy distro extensions across ABIs or enable system site packages. If neither route works, ask the system administrator for the matching development packages.

### Updates and recovery

Close the editor and back up personal settings before switching versions. Keep personal files outside the project folder.

- **Git** — Run `git pull --ff-only` and then `./install.sh`. Check `./run.sh --demo` and repeat `./desktop.sh --install` if registered. Installer recovery restores the environment only. The Git checkout stays at the new revision.
- **ZIP** — Extract into a separate permanent folder to avoid stale files. Restore script permissions, install there and test Demo. Both copies use the same external settings and profiles. Keep the old folder intact until the update works. The launcher uses an absolute path. If registered, close both copies, run `./desktop.sh --remove` in the old folder, then `./desktop.sh --install` and `./desktop.sh --status` in the new folder. Never transfer `.venv-app` between folders.

Each run of `./install.sh` rebuilds the application at its final path even when the version stays the same. Use `./install.sh --verbose` for pip details or combine it with `--check` and `--python PATH`. No persistent installer log is required.

A first install needs one environment. A successful update retains the previous working environment in a printed `.venv-app-save.*/previous` directory. Allow temporary space for three environments plus build files during updates. The installer holds a checkout lock and removes older verified backups only after the new installation passes its checks. Keep personal files outside these environments.

An ordinary error, Ctrl+C or SIGTERM during installation normally restores the old environment and discards the incomplete attempt. Check the reported stage and recovery message before retrying. A power loss or forced kill may leave an interrupted transaction. Recovery is not crash-proof.

1. Stop the editor and ensure all installation processes have exited. Inspect the reported directory and its `previous` subdirectory. Keep any older backups intact.
2. If the active environment is incomplete, move it aside to a new unused path. Verify the saved environment's `.mighty-controller` names this exact checkout and check its `pyvenv.cfg` and launchers.
3. Only if the original `.venv-app` path is free, move the verified `previous` directory back to that exact path. Never run a moved environment elsewhere. Use this same procedure for an intentional rollback.
4. Move the interrupted save directory outside the checkout for inspection. If no installation existed before, retry a fresh install. Otherwise check `./run.sh --help` and `./run.sh --demo`. When ownership or completeness is unclear, preserve all copies for manual review.

## Uninstall

Close the editor and wait for any installation to finish. If installation was interrupted, follow [updates and recovery](#updates-and-recovery) first.

1. **Launcher only.** If registered, run `./desktop.sh --status`, optionally preview with `./desktop.sh --remove --dry-run`, then run `./desktop.sh --remove` from the registered folder. This removes the owned menu entry and icon. Do this before deleting or moving that folder.
2. **Application.** Preview eligible previous installations and empty transaction markers with `./install.sh --cleanup --dry-run`. Run `./install.sh --cleanup` and type `yes` only after reviewing the list. This leaves the active environment alone. Inspect unrecognized or modified `.venv-app-save.*` directories separately. Remove only the local `.venv-app` you recognize. Leave the developer `.venv` alone. Before discarding the project folder, check for personal files, hidden files, exports, logs and custom backup locations inside it.
3. **Optional preferences reset.** External data survives removal of the project folder. With the app closed, back up the [local state](presets.md#local-state). To reset connection, backup and window preferences, move aside only the QSettings file `$XDG_CONFIG_HOME/NUX Controller/Mighty 8BT MKII.conf` (configuration defaults to `~/.config`). Keep the separate `nux-controller/{real,demo}/<profile_id>.json` files there unless you explicitly choose to reset a backed-up profile. They hold persistent Parameter Memory, User Defaults and AMP/IR pairs. The Demo bank itself resets on restart.

Keep preset backups under `Mighty Controller/preset-backups/{real,demo}` in the Qt data directory (usually `~/.local/share`), manual and custom backups, hidden `.save-*.live` files and private `save-review-*.json` archives. Preserve `~/.local/state/nux-controller/`, including `bluetooth-save.pending`, `bluetooth-save.hold` and `bluetooth-save.generation`. Never delete reservations to clear a Save hold. Defer settings resets during an unresolved Save and keep the original paths accessible for [review](presets.md#interrupted-bluetooth-save).

## Developer installation

Keep development separate from the end-user installation. From the source root run

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[gui,test]'
.venv/bin/nux-gui --demo
```

For CLI only, install `.` without extras in a fresh environment. For packaging, install `build` in a separate build venv and run `python -m build` to build the sdist and a wheel from it. Compare with `python -m build --wheel` from the checkout. Install each archive in a separate environment and append `[gui]` to its quoted path for desktop support.

The installer stages the root `LICENSE` with the build inputs. Check that the sdist includes it at the project root and that each wheel contains the same text in `.dist-info/licenses/LICENSE`. Expect `License-Expression: MIT` and `License-File: LICENSE` in the distribution metadata. The project packages declare dependencies for pip to install separately. Review library licenses, plugins and notices again before distributing a bundle.

## Desktop integration

Registration is optional and per user. The installer never edits the menu. Use a checkout with Bash, flock and Python 3.10+ on PATH. From the checkout run

```sh
./desktop.sh --install --dry-run
./desktop.sh --install
./desktop.sh --status
./desktop.sh --remove --dry-run
./desktop.sh --remove
```

The default launcher runs this checkout's `run.sh` and requires a working `.venv-app`. For an editable installation use `./desktop.sh --install --dev`. This runs the absolute `.venv/bin/nux-gui` directly. Python edits take effect on restart. To change an existing registration explicitly add `--switch` to the desired install command. Both modes share one entry. Repeating the same registration leaves unchanged files alone.

Search for **Mighty Controller** in the application menu. Normal launch preserves auto-connect preferences. Use **Launch Demo Mode** from the context menu for offline operation. Pin the launcher manually in Plasma if desired. Removing the entry does not unpin it or erase environments, preferences or backups.

The default F1b-C artwork has a dark rounded backing. The desktop entry references the absolute path of the installed hicolor SVG so menu loaders can open it directly. Theme lookups by application ID remain possible. For a transparent alternative, pass `--palette amber-dark`, `amber-light`, `mono-dark` or `mono-light`. The suffix describes the background. Use `--palette C` to return to the default.

Repeat the install command in the same mode to migrate an original theme-name registration, for example `./desktop.sh --install --dev`. Preview with `--dry-run`. Migration checks the exact legacy entry and original SVG. The new format includes a version and artwork SHA-256. A failed entry replacement restores the prior icon. Each file is replaced atomically. A forced shutdown can still leave an inconsistent pair. If validation fails, preserve both files and inspect them before making changes.

The Qt application supplies transparent F1b in the startup window palette for 16, 22 and 24 logical pixels and F1b-C at 32, 48, 64, 128 and 256. These are rasterized from SVG at 1× and 2× with packaged PNG fallbacks. Qt chooses the nearest representation for other requests. A compositor may reuse one image for decorations and the switcher or prefer the desktop entry. Validate the actual results in your session.

The shared ID is `io.github.terpenoid.MightyController`. Qt sets the desktop file name for Wayland and the application name for the XCB class. The display name stays Mighty Controller. The explicit QSettings organization and application remain unchanged. Offscreen tests verify Qt properties and window icons. On Plasma Wayland the owner verified launch, auxiliary window grouping, window icons, Alt+Tab, the taskbar, pinning and the Demo action in developer mode. A separate entry confirmed automatic updates in the application menu, Kickoff and KRunner through installation, icon changes and removal. X11 remains unverified.

### Files and troubleshooting

The utility writes only `applications/<ID>.desktop` and `icons/hicolor/scalable/apps/<ID>.svg` under an absolute XDG_DATA_HOME (default `~/.local/share`). Status and dry runs check files without starting the target interpreter or sending signals. Installation also verifies imports. Removal checks the generated entry, checkout and icon before deleting. If a file was edited, belongs to another checkout or uses a symlink, inspect it manually. Keep foreign files intact. Menu and icon caches may need time to refresh.

On KDE, a successful change to either file, including removal, triggers a best-effort request to refresh icons. An unchanged registration sends nothing. If the menu, Kickoff or KRunner still shows an old or missing icon, run `./desktop.sh --refresh-icons` from the registered checkout in a Plasma terminal. This checks ownership and requests a refresh without rewriting either file or switching modes.

The helper detects KDE via `XDG_CURRENT_DESKTOP` or `KDE_FULL_SESSION`. It needs `DBUS_SESSION_BUS_ADDRESS` and `dbus-send` to broadcast [KIconLoader icon changes](https://github.com/KDE/kiconthemes/blob/master/src/kiconloader.cpp) for Desktop (0) and Small (3). Each command has a two-second timeout. A skipped or failed notification leaves the file operation intact. Sending a signal does not confirm that Plasma has redrawn an icon.

Keep the external drive mounted at the registered path. A missing mount or executable prevents launch. Remount the drive before checking status. If necessary rerun the appropriate installer or recreate the editable environment. Remove integration before moving the project. After a move, rebuild environments at the new location and register again. If the old checkout is gone, restore it at its original path to remove its entry, or inspect and move aside only the two known files manually. Avoid control characters and equals signs in checkout paths. Literal percent signs use an env prefix for GIO compatibility without a shell.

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
  unset KDE_FULL_SESSION XDG_CURRENT_DESKTOP DBUS_SESSION_BUS_ADDRESS
  export TMPDIR="$root" XDG_RUNTIME_DIR="$root"
  .venv/bin/python tools/semantic_catalog.py
  .venv/bin/python -m pytest -ra
  .venv/bin/python -m pip wheel --no-deps -w dist .
)
```

The catalog tool validates the packaged data. Use `--emit` to review a regenerated semantic catalog before changing it. Tests combine fixed protocol vectors, synthetic bank and audio data, fake clocks, Demo and Qt workers. Synthetic checks cannot extend physical evidence. Verify the wheel from outside the checkout in a second environment with an isolated home, CLI help, offline model listing and offscreen Demo startup and shutdown.

## Demo bank

Run `python tools/demo_bank.py --check` from the source root. The default action
also checks the resource in the source tree. After editing the named controls,
regenerate the resource and review the diff.

```sh
python tools/demo_bank.py --emit > src/nux/demo_bank.json.new &&
    mv src/nux/demo_bank.json.new src/nux/demo_bank.json
python tools/demo_bank.py --check
```

Slot order is Crystal Clean, Blues Drive, Classic Rock, Heavy Rhythm, Metal Lead,
Ambient Space and Bass Groove. These names describe the examples in the generator
only. The runtime reads a static list of seven hex strings. No device, backup
or build-time generation is needed.

Each slot starts as 128 zero bytes. The editor catalog supplies the named model
IDs, block offsets and control domains. Bit 6 bypasses a block. The generator
accepts only AMP/IR pairs observed in the semantic catalog. This restriction
applies only to example design. Patch Level uses offset 84. Inactive fields,
unknown bytes and the final byte at 127 stay zero as simulation padding.
Save transmits offsets 0–126 and checks that the tail is unchanged. These choices
establish neither hardware defaults nor the sound of the examples.

## Protected Save tests

Use only fake endpoints or Demo. Run `python -m pytest tests/test_usb_save_backup.py tests/test_active_save.py tests/test_gui_active_save.py tests/test_gui_protected_save.py tests/test_bluetooth_protected_save.py` in the isolated test environment above. Verify the actual outgoing packets, including zero Save packets on preflight failure.

A queued submission whose Future is successfully cancelled consumes its matching preview when dequeued and performs no I/O. A full queue rejects submission before acceptance. Once running, Future cancellation is refused. Session stop and revision checks still guard the send boundary. A stop after the final check can race transmission. Treat a failed attempt as uncertain. No retry or rollback is scheduled.

A backup is synchronized and checked against the same file descriptor snapshot. The pathname is checked again after pending input. This narrows replacement races but cannot lock external writers or make filesystem checks atomic with MIDI transmission. The containing directory sync does not guarantee durability of newly created ancestor directories. Ordinary manual Export retains its existing publication behavior.

## Interrupted Save invariants

Use an isolated home for all tests. Run `python -m pytest tests/test_recovery.py tests/test_gui_save_recovery.py` for synthetic evidence, MIDI output, interruption, coordination and dialog coverage. The exhaustive comparison includes 1,344 target and non-target combinations.

The stable advisory Save lock serializes final real writes through readback, review reads and archival. A separate shared editor lock excludes dedicated verification. These protect cooperating current instances with the same home on a filesystem supporting flock. Older versions, unrelated software, malicious local changes and physical edits are outside this boundary. A generation change invalidates outstanding previews after release. Demo takes neither lock.

Before Bluetooth transmission, sync the backup and publish two exclusive version 1 locator records and a separate 128-byte LIVE file. The records bind a random operation ID, UTC time, transport, pending state, one-based target, backup location, file digests and a per-operation Bluetooth address/type digest. The checksum detects accidental changes. It provides no authentication. Either locator blocks Save. Legacy and damaged records require explicit unverified closure. Restore access to unreadable state files before review.

Archive a private versioned JSON document using exclusive creation, sync and byte-for-byte readback. Validate the complete bank and its operation digest before retaining bytes. Legacy references require a valid bank. A LIVE sidecar requires a matching digest and 128 seven-bit bytes. Keep digests of rejected inputs for revalidation without retaining their contents. Its digest covers the sorted JSON data object with Python default separators. Invalidate old previews before retiring the reviewed records. A crash may leave a partial archive, an extra completed archive or a remaining hold. Inspect again without replaying a decision. A missing record alone is never evidence of delivery. Durability requires working file and directory sync and stable mount points. Keep backup storage available and check its identity independently.
