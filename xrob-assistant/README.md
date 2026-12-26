# XROB Assistant 3.2.11

## 3.2.11 Mikasa single-file architecture

- Removes the separate `mikasa_runtime.py` module and its Settings updater. Mikasa's personality, command routing, Telegram/web replies, live-energy response, learned-reply handling, phrase normalization, activity classification, response variation and capability catalog are consolidated into the existing `rootfs/mikasa_persona.py`.
- Keeps Mikasa independently upgradeable: Settings → Mikasa → Check for updates fetches, validates, backs up and atomically replaces only `/config/mikasa_persona.py`. Main XROB, its database and settings are not upgraded by a persona-only update.
- Adds a compatibility migration for older installs: if `/config/mikasa_persona.py` contains only the older personality layer, the add-on backs it up and appends the bundled conversation engine into that same file. A legacy `/config/mikasa_runtime.py` is backed up and retired only after the single-file persona has passed its full engine validation. The obsolete file is never loaded by this release.
- Retains the previous conversation engine behavior and the existing persistent learning tables; no user learning records are discarded.

## Compatibility

- Add-on port remains `8090`.
- Existing SQLite database, Mikasa learning/knowledge tables, photos, energy history, HA sensor mappings, estimator settings and battery configuration are preserved.
- The new persona file is version `12.3.0`, with embedded conversation engine version `1.3.0`. The persona updater validates both APIs before replacing the file.
- A legacy `mikasa_persona.py` is backed up to `/config/backups/mikasa_persona/` before its engine is merged in place. A legacy `mikasa_runtime.py` is copied to `/config/backups/retired_mikasa_runtime/` before its active copy is removed. No database, learning rows or finance data are removed.

## Validation

The release report lists the exact changed/added/deleted paths and test results. Live HAOS and Telegram delivery still require verification on the user's installation.
