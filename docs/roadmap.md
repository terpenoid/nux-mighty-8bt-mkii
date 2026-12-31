# Roadmap

Phase 3.11 remains **IN PROGRESS**.

Mighty Controller is a personal project. Practical features, safe operation and preserving user data on the owner's tested setup come first. The owner plans to share the source publicly without guaranteeing support across other environments.

The first public release is under a feature freeze. New features remain in the backlog. The owner selected package version `0.2.0` and the future tag `v0.2.0`. The repository remains private pending approval.

- 3.11.1 Project Audit & Product Separation — **COMPLETE**
- 3.11.2 Local Archival & Recovery Verification — **COMPLETE**
- 3.11.3 Clean Product Migration & Repository Preparation — **COMPLETE**. The owner accepted the editor in Demo mode. Local production cutover and offline regression passed.
- 3.11.4 Linux Installation & Packaging Validation — **COMPLETE**
- 3.11.5 KDE Desktop Integration — **COMPLETE**. The offline regression suite passed all 1,901 tests. The owner accepted desktop integration on KDE Plasma Wayland.
- 3.11.6 Licensing, Provenance & Attribution — **COMPLETE**. The owner accepted MIT licensing, attribution and the provenance review for the current product.
- 3.11.6.1 Original Demo Preset Bank — **COMPLETE**. All 1,914 offline tests passed. The owner verified all seven examples, editing with sliders and knobs, bank reading, comparison, simulated Save and reset on restart.
- 3.11.7 Protected Save Hardening — **COMPLETE**. All 1,954 offline tests passed.
- 3.11.8 Bluetooth Save Recovery & Cross-Transport Protection — **COMPLETE**
- 3.11.9 Physical Device Acceptance — **COMPLETE**. One amplifier passed bank and LIVE checks, read-only recovery review, representative controls, Protected Save on both transports, cross-transport verification and final bank retention after power cycling.
- 3.11.10 Linux Installation Review & Polish — **COMPLETE**. All 2,017 offline tests passed.
  - 3.11.10.1 Environment Audit & Clean Installation Planning — **COMPLETE**
  - 3.11.10.2 Installation Polish & Scope Consolidation — **COMPLETE**. The owner narrowed acceptance to the tested setup, installation guidance and diagnostics.
- 3.11.11 Public Presentation and Documentation — **COMPLETE**. Both READMEs cover the editor, Demo, setup, limitations and preset safety. The screenshots show the production interface with Demo data and synthetic inputs for Audio and Combo Tuner.
- 3.11.12 Release Candidate & Final Review — **COMPLETE**. The owner accepted 0.2.0 and the source-only release scope. Installation and upgrade from 0.1.0 passed, as did all 2,017 offline tests. Release notes are ready.
- 3.11.13 Public GitHub Publication — **NEXT**. With final owner approval, make the existing repository public, tag the approved commit and publish a GitHub Release. Preserve main, origin and the complete Git history.

The first publication is source-only, with GitHub Download ZIP and `install.sh`. No PyPI upload, wheel or sdist distribution, AppImage, DEB or CI/CD is planned. Retain sdist owner metadata and the `nux.icons` setuptools warning for future packaging work. The isolated `Drum context changed` shutdown message remains for review.

In Demo mode the owner verified automatic and manual backups, both confirmation settings, cancellation, comparison before and after Save, retention of unsaved edits after a backup failure and restoration of the example bank on restart.

- R01 — **ACCEPTED** for the technical candidate. The current Demo bank is original. The owner chose to retain the earlier device records in the first three commits. Publishing that history requires separate authorization in 3.11.13.
- SAVE-01 — **ACCEPTED**. The USB worker requires a verified full-bank backup for every changed plan.
- SAVE-02 — **ACCEPTED**. Cancelling the dialog leaves the backup and submits nothing. A new preview supersedes the previous plan. The worker consumes a submitted plan even if revalidation fails.
- R02 — **ACCEPTED** for active-slot Save with a verified backup bound to a single-use plan (SAVE-01 and SAVE-02).
- R03 — **ACCEPTED** for read-only review and cross-transport blocking. Both links verified the original-bank match and retained hold using isolated synthetic operations. Interrupted physical writes, historical delivery and automatic device identity remain outside this evidence.
- R04 — **LIMITED**. [Physical Save coverage](presets.md#saving-the-active-slot) remains limited. Repeated writes per transport and Bluetooth slots 3–7 need separate authorization for hardware checks.
- R05 — **ACCEPTED** limitation. The owner removed broader compatibility checks from first-release criteria. Installation, local ZIP export and offline runtime were verified on Ubuntu 26.04.1 x86-64 with Python 3.14.4. Desktop acceptance used Plasma Wayland. Python 3.12.8 and 3.13.9 had only preflight, Mido and offscreen Qt checks. Clean VMs and GitHub ZIP extraction remain untested.
- R06 — **DEFERRED**. Local sdist headers can include account metadata. Distribute only source via GitHub, never the local build artifacts.
- R07 — **ACCEPTED**. Release from the approved main commit using the version tag and GitHub Release notes. Retain dependency ranges and a private validation manifest.
- R08 — **ACCEPTED**. Both READMEs cover access, limited support, safe reporting and Save precautions. No dedicated private support channel is promised.
- R09 — **RESOLVED**. The release sequence uses one repository. The completed Drum Machine keeps its historical number. Looper remains unassigned.

## Phase map

| Phase | Direction | Status or reference |
|---|---|---|
| 3.2 | Model Switching Policy | Desktop policy |
| 3.3 | Preset Management | Preset Manager and Save |
| 3.4 | Tuner | Tuner evidence and limitations |
| 3.5 | Drum Machine | **COMPLETE** · 3.5.0–3.5.7 results, closed in 3.5.8 |
| Unassigned | Looper | **PLANNED** · independent research and UI |
| 3.6 | Global Audio Settings | Future scope includes microphone, Bluetooth audio, USB Audio and routing |
| 3.7 | IR Frequency Response | Determine the source of the response and how IR controls affect it |
| 3.8 | Live Spectrum Analyzer | Assess an independent audio measurement path |
| 3.9 | UX & Visual Polish | **COMPLETE** · Closure and desktop backlog |
| 3.10 | Bluetooth Discovery & Transport Research | **COMPLETE** · Linux MIDI acceptance · Linux discovery evidence |
| 3.11 | Release Preparation & GitHub Integration | **IN PROGRESS** · Next priority |
| 4.0 | Performance Mode | Future direction |
| 5.0 | Hardware Foot Controller | Future direction |

## Phase 3.11 Release Preparation and GitHub Integration

Only publication remains in Phase 3.11. Broader hardware coverage and packaging improvements remain optional. Keep the owner’s daily workflow on the development checkout.

- **KDE integration.** Developer and end-user launchers share a stable
  application ID and a Launch Demo Mode action. Small window icons use F1b.
  Larger sizes and the desktop entry use F1b-C by default. The owner verified
  window icons, Alt+Tab, the taskbar, pinning and the Demo action in developer
  mode on Plasma Wayland. A separate entry confirmed automatic icon refresh
  in the application menu, Kickoff and KRunner on installation, palette
  changes and removal. X11 remains unverified.
- **Repository and distribution.** Before publication, audit tracked files
  and Git history for private data. Check third-party provenance, licenses
  and redistribution rights. Keep private evidence outside the product. The initial private GitHub backup was verified by cloning.
  Review distribution separately before sharing with other users.

Repository creation, private or public visibility, licensing decisions,
pushing to a remote and creating a release tag each require separate
owner approval during Phase 3.11. The future feature directions
have no assigned phase numbers or agreed order.

## Looper

Start by establishing the native protocol and what state the amp can report.
Investigate record, playback, overdub, undo and clear individually. For each
action determine how to confirm the resulting state and detect conflicts.
Establish storage limits and persistence across connections and power cycles.
All of these capabilities are unconfirmed.

Explore an independent `LooperState` and a separate non-modal window.
Interaction with Drum Machine is optional and depends on evidence that the
two functions can coexist. Drum commands confer no Looper permissions.

## Bluetooth backlog

- Investigate unsolicited MIDI events during USB connection (low priority, non-blocking).
- **Future Save protection.** Consider persistent USB recovery and extended USB post-Save bank verification. Investigate reliable cross-transport device identity and optional filesystem UUID binding.
- **Recovery tools.** Consider an advanced Recovery Manager and recovery archive management if operational needs justify them.
- **Connection reliability.** Retain the unexplained BlueZ connection
  aborts and the two initial parameter-session failures
  for investigation. Distinguish discovery, connection, MIDI readiness,
  initial LIVE timeout and cleanup in available logs. Keep the
  verified idle recovery separate
  from loss during active tuning, which has offline coverage only.
- **Deferred research.** Android traffic capture and analysis still require
  usable evidence. Protocol reconstruction remains partial (3.10.4).
  New protocol experiments require separate approval.

## Desktop backlog

Optional follow-up after Phase 3.9 closure

- Review visual consistency across all windows, text at playing distance,
  contrast, non-color cues and assistive technology support.
- Walk every workflow using only the keyboard, including Tab order, focus
  visibility and return from dialogs and between non-modal windows.
- Check real monitors at different DPI, intermediate and higher scales,
  larger fonts and moves between mixed-scale displays in KDE.
- Revisit manager activation if operator feedback shows confusion with
  editor navigation or accidental loss of unsaved edits.

## Delay research

Editor EQ and tempo evidence and the
physical checks
show that Drum Tempo can change while guitar payload offsets 86–87 stay
unchanged. The meaning of the guitar bytes remains unknown.

- Determine the semantics of SysEx `7E 02 03 02`. Only the
  drum context
  `7E 02 19 02` has the confirmed Smart Tap interpretation.
- Test the hypothesis that offsets 86–87 encode guitar or preset-specific tempo.
- Investigate whether a DRUM S-TAP long press interacts with DLY.
- Characterize the physical Delay Time and Repeat controls.
- Establish Delay Time units and the resolution available for precise adjustment.
- Assess possible tempo synchronization only if those findings support it.

## Tempo Trainer — Interrupted Training Session Recovery

Backlog only. Explore a client-side checkpoint containing the training
configuration, last confirmed BPM, elapsed and remaining time and current
step. Show **Interrupted** on connection loss. After reconnecting, read
the actual Drum Machine state and check compatibility with the checkpoint.
Offer **Resume training**, **Restart** or **Discard**. Require an explicit
choice and a newly authorized workflow for the current Session. Never
resume automatically or replay previous MIDI commands.

Design questions include rhythm or BPM changes while offline, amplifier
power cycles, changed Drum Machine state, interruption duration, Linear
and Step modes, repeated interruptions and how to handle the start and
completion of training.

## Optional Trainer extensions

The completed first version uses elapsed time. Future
options include pyramid progression, interval training, custom sequences and
saved training profiles. Beat/bar-aware progression would require a reliable
timing source and evidence of pattern alignment.

## Future feature directions

These proposals leave the existing roadmap and backlog priorities unchanged.

### Preset Restore & Library

Extend Preset Manager with a local library,
import and export, names, descriptions, categories, tags and other
metadata. Let users preview and compare presets before choosing a target.

Research restoring a single preset from a saved file, moving a preset
between slots and Save As. Determine support separately for USB and
Bluetooth. A future write workflow must require a verified backup,
explicit target confirmation and independent readback. Physical Restore
and Save As remain unimplemented and unverified. Keep resolution of an
uncertain Bluetooth Save read-only on the device.

### Factory Preset Reset

**Owner-reported UI observation.** The owner found a factory preset reset
control in the official NUX desktop application. The protocol and scope
are unknown.

Determine whether the operation affects one preset or the entire bank,
where factory defaults come from and how it differs from a full device
factory reset. Investigate preview, explicit confirmation and USB and
Bluetooth compatibility. Require a verified backup before any future
reset. This research proposal authorizes no reset.

### Active Preset Selection

**Owner-reported UI observation.** The official desktop application lets
the owner choose which slots participate in the amplifier's physical
button cycle. For example, the button could cycle through three of seven
slots. Skipping a slot does not establish that its settings are erased.

Investigate how to read and change the set over USB and Bluetooth. A
bitmask is one hypothesis. The wire format is unknown. Determine the
minimum number of included slots, what happens when the current slot is
excluded, which Program Change events physical switching produces and
whether the selection survives a power cycle. Explore integration with
Preset Manager and Performance Mode.

### Tone Assistant

Help players, especially beginners, describe a desired sound by character,
genre, artist or song. Explain what each model does, how its controls
affect the sound and why a suggested change might help. Recommend effects,
amp and IR combinations and a signal chain. Include common setup examples
and troubleshooting for unwanted sounds such as harsh highs or muddy bass.

Use the proposed effects, amplifier and cabinet reference database
to support explanations. Provider choice and the need for online services
remain open.

### AI Preset Generator

Explore turning a Tone Assistant recommendation into
a declarative preset recipe. An initial workflow could use an ordinary
chat with ChatGPT, Codex or another compatible tool and local file import
without a direct API integration.

1. Generate a current model catalog and structured capability description
   from the application's NUX Mighty 8BT MKII data. Include model-specific
   parameters, ranges, named choices and write restrictions.
2. Combine the player's natural-language request with a guitar tone
   expert prompt and the capability description. Ask for an explanation
   and a structured settings file with the proposed models and values.
3. Import the recipe into Preset Manager. Validate every model and
   parameter against the current catalog and show a human-readable
   preview of changes. Reject unsupported settings before application.
4. Let the user explicitly audition the changes in LIVE. Production
   codecs construct valid device state and the editor verifies readback.
   The external tool needs no device access. Recipes exclude raw MIDI,
   SysEx and unknown payload bytes.
5. Keep flash persistence a separate explicit user action through
   Protected Save for the
   confirmed active slot.

## Other ideas

These options have no assigned phase or approved architecture.

- A possible Android client.
- A reference database for effects, amplifiers and cabinets.

## Optional compatibility backlog

Future work may include clean Ubuntu 24.04 and Kubuntu 26.04 installations, additional Python versions, Linux distributions and CPU architectures, other desktop environments and X11, low-resolution layouts, HiDPI and fractional scaling. AppImage tooling, regular AppImage builds, `.deb` packaging and the macOS and Windows work below remain optional. None is required for the first publication.

## Engineering backlog

**Explicit Save plan revocation on cancellation** (low priority). GUI Cancel submits nothing. The worker retains the issued plan until the next preview replaces it. Consider revoking the cancelled plan explicitly while preserving the verified backup.

After release, separate desktop window coordination from presentation, split Session scheduling from command handlers, isolate Bluetooth IPC from transactions, clarify GUI policy and preset coordination and strengthen catalog schema typing. Preserve serialization and lifecycle tests throughout.
Include accessibility, keyboard navigation and mixed-DPI in desktop review. Track Bluetooth connection reliability separately from physical verification of the accepted Save recovery workflow.

## Internationalization & Localization (i18n/l10n) — BACKLOG

Design for any number of languages. Explore Qt translation resources and QTranslator, translatable UI strings, diagnostics and user messages, English as the base, system locale detection, manual choice, fallback, plural forms and locale-aware formatting. Define a community translation workflow. Ukrainian could be an early addition.

## Cross-platform Support — macOS & Windows — BACKLOG

Linux remains the sole supported platform. Assess Python core portability, independent codecs, USB MIDI backends, Bluetooth MIDI APIs, USB Audio capture, device discovery, settings and state paths, desktop integration, packaging, installation and multi-OS automated tests. Preserve all device safety guarantees.
