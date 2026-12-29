# Development rules

Keep protocol codecs and models independent of MIDI backends, CLI and Qt. Route operations through Device under its lock. Use one Session worker, serialize commands through confirmed readback and reject stale revisions. Connecting, rendering and refreshing must never send control writes.

Keep unknown models, enum codes and unreviewed fields read-only. Check live preset, model, head, values and domain before each write. Preserve unrelated bits. Gate stays same-ID only. Keep the active-slot, one-use plan, verified backup, offset 127 and pending reservation guards. Never infer success from CC127. No blind retry or automatic rollback.

Run automated tests offline with isolated HOME, XDG and Qt settings and only fake or Demo transports. Never probe devices automatically. Any physical work requires explicit new user authorization. No inherited permission for hardware, persistent writes, reset or restore.

Keep comments, docstrings, UI, technical docs and commits in English. Keep both READMEs aligned. Update specifications, evidence boundaries, catalogs and regression tests together. See [development](docs/development.md) and [protocol](docs/protocol.md). Local `archive/` and `research/` may exist. Never depend on them for runtime, testing or packaging.
