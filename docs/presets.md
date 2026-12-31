# Preset Manager and Protected Save

Read all seven stored slots before comparing with LIVE. Activate changes the current slot and can lose edits. Export a complete bank to a new path and keep it private. Import and Restore preview compare local documents without sending data. Review unknown byte differences too. Use `nux bank extract --help`, `nux bank preview --help` and `nux diff --help` offline.

## Saving the active slot

Check the session, active slot, live changes and backup destination. Protected Save writes only to the active slot. Before every write, it creates and verifies a backup of the entire bank. The confirmation dialog is on by default. Clearing **Confirm before saving preset** skips only the dialog. The backup and all safety checks remain mandatory. This also applies when you choose the backup file manually.

The plan binds fresh LIVE and bank data to the active session and slot. Rechecking the baseline precedes transmission. Plans are single-use. Offset 127 must remain unchanged. There is no arbitrary destination, Save As, rollback or retry.

For USB and Demo, the worker requires a new backup bound to the exact preview. After rereading the bank and comparing LIVE with the addressed slot, it syncs the file and its containing directory. It checks the file identity, exact bytes and all seven stored snapshots again before sending. Bluetooth uses the same content checks plus its own persistent reservation. See [wire details](protocol.md).

Choose a mounted, writable destination with space for a complete bank. Publication uses a temporary file, file sync and a hard link that cannot replace an existing destination. If publication, reopening or required synchronization fails, Save stops. Check the selected location and any file left there before preparing a new Save. There is no automatic fallback directory. For automatic backups, the default root can be created on first use. A custom root must already exist. The editor can create its immediate `demo` or `real` subfolder. If the drive is unavailable, reconnect it or choose another location. Unsaved edits remain in LIVE. Keep external storage connected. Verification cannot prevent subsequent replacement, removal, media failure or power loss. A backup supports investigation and manual recovery planning. It does not restore the device.

- `no_changes` requires no backup or write.
- `failed_before_send` means no write was attempted. Correct the cause and prepare a new preview.
- `partial_unknown` means a write may have occurred. Follow the instructions below.
- `confirmed` requires the expected response and an independent matching read of all 128 bytes at the addressed slot. Bluetooth also checks all six other slots. The subsequent USB bank refresh is separate. Readback does not establish retention after power loss.

Physical coverage is limited to one amplifier. USB evidence covers slots 1 and 6. The current Bluetooth reply parser is confirmed on slot 1. Slot 2 has independent Bluetooth Save readback after an uncertain result. Repeated saves on the same transport and Bluetooth slots 3–7 have offline coverage only.

For slot 1, the entire bank matched the expected data over the other transport after each Save. All 896 bytes of the final bank matched after power cycling. Retention of the intermediate edit across power loss remains untested. Other devices and firmware versions may differ.

## Uncertain result

On `partial_unknown` assume the write may have taken effect. Keep the backup and avoid further changes until you have checked the bank. Never retry blindly. For USB Save, read and compare independently. USB Save has no persistent recovery record.

## Interrupted Bluetooth Save

A reservation survives an interruption even if transmission never started. A missing response does not establish failure. Both Bluetooth and USB preset saves stay disabled across current instances sharing your home. Close older versions and other editors. Do not remove state files. Startup pauses automatic connection. Choose **Review…** or **Later**. Reopen the review in Preset Manager.

Outside verification you can connect manually, read banks, compare, export, select presets, edit LIVE, use Drum Machine, Tempo Trainer or Tuner, and run Demo independently. Switching presets can discard edits and further changes can complicate the comparison.

1. Keep the backup drive mounted. If necessary use **Locate backup…** to select a moved backup. Only the exact original file qualifies. Old records support reference comparisons only. After reconnecting storage use **Reload records**.
2. Isolate the intended physical amplifier. Check unsaved LIVE edits before disconnecting the editor. Stop reconnect attempts and disconnect other sessions. For Bluetooth select the peer in Connection Settings first. For USB connect one matching endpoint.
3. Choose Bluetooth or USB and **Read amplifier**. Two full reads must agree with stable LIVE throughout. The active slot may differ from the interrupted target. Cancel or choose **Read again** if necessary. No preset is activated, written or restored.
4. Select a row to compare **Original**, **Intended** and **Current**. Only the target differs between the original and intended banks. A match describes the present bank. It cannot prove what happened earlier. The diagnostic report omits file paths, peer addresses and preset bytes.
5. Identify the physical amplifier yourself. A compatible Bluetooth hint does not prove identity. USB and changed Bluetooth addresses rely on your manual identification. If this is a different amplifier, select it as different and investigate before proceeding.
6. With verified evidence, archive a match or explicitly **Accept current state…** for differences you have reviewed. Choose a private folder and approve another pair of reads. Any change to the bank prevents acceptance. **Keep on hold** is the safe default.

If verification is impossible, review the available material and use **Close without verification…** only if you accept that the stored settings may be wrong or unknown. This requires two confirmations and a private archive. You may explicitly choose another available drive. No option changes the historical outcome, repeats a Save or restores a backup. After successful closure connect manually and prepare a fresh Save with a new backup.

The small `bluetooth-save.pending` and `bluetooth-save.hold` records under `~/.local/state/nux-controller` locate the original bank and its hidden sibling `.save-<operation>.live`. Keep them intact. A fully confirmed ordinary Save removes its temporary LIVE file when possible and keeps the backup. Private `save-review-*.json` archives contain available original records, settings, differences and your decision. Only verified backups, exact relocated copies and valid legacy reference banks are included. Legacy references are marked as reference only. A rejected selection does not discard a verified original. Rejected backup and LIVE files remain untouched. The review records rejection metadata without copying those files into the archive. Keep them private on the backup drive or another folder you explicitly choose. They are retained until you manage them yourself. If archiving fails, restore storage access and reload the review. The application cannot identify a substituted drive or guarantee that an existing mount directory still represents the intended storage.

## Local state

QSettings uses organization `NUX Controller` and application `Mighty 8BT MKII` for connection preferences, backup settings and geometry. The default backup root is `Mighty Controller/preset-backups` under Qt GenericDataLocation, normally `~/.local/share`. Check any custom directory before changing machines.

Profiles live under `$XDG_CONFIG_HOME/nux-controller/{real|demo}/<profile_id>.json`, defaulting to `~/.config` for an absent or relative configuration root. Schema 1 stores settings, scoped model memory, user defaults and AMP/IR pairs. Keep real and Demo files separate. Session-only memory expires. Back up these files with the app closed.

## Local preset files

A single JSON snapshot uses integer `schema_version: 1`, `kind` of `live` or
`stored`, `preset_index` from 0 to 6, and a `payload` of exactly 128 integers
from 0 to 127. Payload bytes are authoritative. Labels and decoded fields are
computed from the current catalog when opening a file. The single-snapshot
reader also accepts the existing text captures containing one framed SysEx
snapshot. A bare payload from `--raw` lacks the frame type and slot.

A new full bank has `schema_version: 1`, `kind: "preset_bank"`,
`status: "complete"`, `timestamp`, and a `presets` array with one stored
snapshot per slot. Optional `device` metadata records input/output port names
and the backend for reference. The reader also accepts the original backup
envelope with `schema_version`, `timestamp`, `device`, and `presets`.
Slot indices determine ordering. Re-export preserves the document timestamp,
port metadata and all payload bytes, including unmapped offsets.

`files.export_bank(worker_result, path)` requires a complete sequential bank
read with seven individually read slots and matching snapshot indices.
Partial or stale reads stay in memory. An imported bank describes historical
observations. Bank and snapshot exports publish a new file only after its
contents have been written successfully. Existing destinations are preserved.

Bluetooth Preset Manager export repeats the protected read after choosing
the destination. The initial and final LIVE must match the displayed LIVE,
even when modified. The document contains only stored slots, with no device
address. The GUI reopens the published file with `load_bank` and compares
the complete document. A verification failure leaves the file untrusted.
