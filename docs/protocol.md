# 8BT MKII MIDI and catalog reference

VERIFIED means tested on this model within the stated conditions. OBSERVED traffic may have incomplete semantics. REFERENCE describes a different model. HYPOTHESIS requires investigation. SHARED_SCHEMA applies a reviewed representative mapping to a compatible model. Only explicitly allowed contexts and domains permit changes.

## Snapshots

Wire bytes below are hexadecimal. Prefix each SysEx body with `F0 43 58 70` and end with `F7`. Indices ii are 00–06. USB LIVE uses `0C 00`, stored uses `0B 02 ii`. Replies are `0C 02 ii` or `0B 02 ii` plus 128 seven-bit bytes. LIVE includes unsaved edits. Program Change `C0 ii` selects a slot. Recheck the active index and read back before assuming success.

Bluetooth exposes MIDI after transport framing. Each part repeats the reply header including index followed by 30, 31 or 32 and respectively 50, 50 or 28 decimal bytes. Require complete ordered frames of matching kind and index. Reject malformed, missing or conflicting replies. Never merge across sessions.

## CC mapping and models

CCs and offsets here are decimal. `B0 cc value` controls one field. Each head uses the CC and zero-based offset in the first column. Bit 6 indicates bypass and bits 0–5 carry model ID. Preserve the other bits when toggling. Gate accepts same-ID only. The 18 unnamed entries are read-only. Only the 98 names below can participate in named selection.

| CC / offset | Block | ID and model |
|---|---|---|
| 5 / 5 | gate | 1 Noise Gate |
| 2 / 2 | efx | 1 Distortion+, 2 RC Boost, 3 AC Boost, 4 Dist One, 5 T Screamer, 6 Blues Drv, 7 Morning Drv, 8 Eat Dist, 9 Red Dirt, 10 Crunch, 11 Muff Fuzz, 12 Katana, 13 ST Singer, 14 Rose Comp, 15 K Comp, 16 Touch Wah, 17 Tremolo, 18 U-Vibe, 19 PH 100 |
| 3 / 3 | amp | 1 Jazz Clean, 2 Deluxe Rvb, 3 Bass Mate, 4 Tweedy, 6 Hiwire, 7 Cali Crunch, 9 Class A30, 10 Plexi 100, 11 Plexi 45, 12 Brit 800, 13 1987 X 50, 14 Slo 100, 15 Fireman HBE, 16 Dual Rect, 17 Die VH4, 20 Mr. Z38, 21 Super Rvb, 26 AGL, 27 MLD, 28 Optima Air, 29 Stageman |
| 9 / 9 | ir | 1 JZ120, 2 DR112, 3 TR212, 4 HIWIRE412, 5 CALI 112, 6 A112, 7 GB412, 8 M1960AX, 9 M1960AV, 10 M1960TV, 11 SLO412, 12 FIREMAN 412, 13 RECT 412, 14 DIE412, 15 MATCH212, 16 UBER412, 17 BS410, 18 A212, 19 M1960AHW, 20 M1936, 21 BUDDA112, 22 Z212, 23 SUPERVERB410, 24 VIBROKING310, 25 AGL_DB810, 26 AMP_SV212, 27 AMP_SV410, 28 AMP_SV810, 29 BASSGUY410, 30 EDEN410, 31 MKB410, 32 G-HBIRD, 33 G-J15, 34 M-D45, 35 CT-Bogna-T75, 36 CT- BritJH-G12M |
| 6 / 6 | mod | 1 CE-1, 2 CE-2, 3 ST Chorus, 4 Vibrato, 5 Flanger, 6 Phase 90, 7 Phase 100, 8 S.C.F., 9 U-Vibe, 10 Tremolo, 11 SCH-1 |
| 7 / 7 | delay | 1 Analog, 2 Digital, 3 Mod Delay, 4 Tape Echo, 5 Phi Delay |
| 8 / 8 | reverb | 1 Room, 2 Hall, 3 Plate, 4 Spring, 5 Damp |

The [CC and offset matrix](../tests/fixtures/parameters.csv) lists the 340 contexts (74 VERIFIED and 266 SHARED_SCHEMA) and Patch Level. Bluetooth coverage of the matrix is synthetic with representative hardware checks only. For example, AMP Gain is CC 23 at offset 27. Patch Level belongs to the preset at offset 84, CC 73, raw 0–100. Its tooltip calibration describes display values only.

Use [editor catalog](../src/nux/editor_catalog.json) for exact ranges, boolean 0/1 and named enum codes. Reject unlabelled values. Read [semantic catalog](../src/nux/semantic_catalog.json) for positions, 244 compatibility fallbacks and 42 observed pair events. Observed initial values alone do not grant write permission. Selection requires fresh preset and head checks, followed by full raw confirmation. Never silently normalize unknown bytes.

Evidence IDs identify model menu, followup, controls, scalar trials, mapping checks and choice observations. The [compact table](../tools/observations.tsv) preserves ordered initialization events with hexadecimal CC and decimal values. Table rows explain provenance. Runtime uses package resources only.

## Protected Save frames

The serialized worker consumes the exact issued plan, checks the session, revision and active slot and rereads the complete bank and LIVE comparison. A changed USB plan requires a matching published copy. After final backup verification the worker drains pending MIDI input, checks the path and context and sends without another bank read. Demo follows the USB authorization path in memory. Bluetooth retains its own transport checks and reservation.

USB `0B 01 ii` plus LIVE bytes 0–126 expects `0B 03 ii` plus seven zero bytes. Bluetooth `75 01 30 ii` expects `75 03 30 ii` plus six zero bytes. One matching `B0 7F ii` is optional during the Bluetooth response window. This OBSERVED CC127 has unknown semantics. It neither confirms Save nor identifies payload offset 127. Reject conflicts. Require independent readback and [Save guards](presets.md).

## Drum and tuner

Drum `19 00` returns `19 02` then playback, rhythm, volume, bass, middle, treble, tempo high and low. BPM = 128 × high + low. Tempo SET `19 01` preserves the first six validated bytes and encodes 60–200 BPM. Confirm by new read. Smart Tap begins `7E 02 19 02`. Decimal CC77 selects playback 0/1, CC78 a [reviewed rhythm](../tests/fixtures/rhythms.tsv), CC79 volume and CC104–106 EQ (0–100).

Native telemetry uses incoming decimal CC112 activity, CC113 chromatic class from A=0, CC114 opaque and CC115 estimated deviation (raw 0–100 minus 50). Deviation expires after 1.5 s. Do not fabricate a missing class. The observed behavior does not establish absolute tuning calibration.

## Read-only Save review

Each pass sends LIVE, seven individually addressed stored requests in order and LIVE again. Two passes must agree across all 896 stored bytes and all four LIVE snapshots. Extra events, stale or malformed replies, address changes and interrupted reads invalidate the observation. The dedicated connection permits only these eight request encodings with output autoreset disabled. No CC, Program Change, tuner, drum, activation or Save request is authorized. Acceptance repeats the pair on a fresh connection. Neither a Bluetooth peer hint nor matching data establishes cross-transport identity or historical delivery. Read-only verification on both physical transports produced `ORIGINAL_BANK_MATCH` for synthetic pending operations. The hold persisted across editor restarts. This covers the review path without interrupting a real write.
