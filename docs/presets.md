# Preset Manager and Protected Save

Read all seven stored slots before comparing with LIVE. Activate changes the current slot and can lose edits. Export a complete bank to a new path and keep it private. Import and Restore preview compare local documents without sending data. Review unknown byte differences too. Use `nux bank extract --help`, `nux bank preview --help` and `nux diff --help` offline.

## Saving the active slot

Check the session, active slot, live changes and backup destination. Protected Save writes only to the active slot. Before every write, it creates and verifies a backup of the entire bank. The confirmation dialog is on by default. Clearing **Confirm before saving preset** skips only the dialog. The backup and all safety checks remain mandatory. This also applies when you choose the backup file manually.

The plan binds fresh LIVE and bank data to the active session and slot. Rechecking the baseline precedes transmission. Plans are single-use. Offset 127 must remain unchanged. There is no arbitrary destination, Save As, rollback or retry.

USB sends 127 bytes and checks stored readback. Backup verification takes place in the GUI workflow. The Bluetooth worker additionally checks a VerifiedCopy, creates a persistent reservation, checks the indexed reply, reads the stored slot independently and checks the bank including all six other slots. See [wire details](protocol.md).

USB physical evidence includes slot 6. Bluetooth slots 1 and 2 were independently confirmed after initial uncertain results. The revised parser, repeat operations and slots 3–7 have offline coverage only.

## Uncertain result

On `partial_unknown` assume the write may have taken effect. Stop editing. Keep the pre-write file and `~/.local/state/nux-controller/bluetooth-save.pending` intact. Verify device identity. In a fresh read-only session compare the addressed stored slot against intended LIVE and the whole bank against the backup. Preserve discrepancies for manual investigation. Do not infer failure from disconnect, clear a reservation by hand or resend. Automatic resolution is unavailable.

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
