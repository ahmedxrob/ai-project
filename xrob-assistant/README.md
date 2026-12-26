# XROB Assistant 3.2.12

## 3.2.12 Mikasa single-file architecture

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

## 3.2.12 energy-flow and card consistency

- Rebuilt the energy topology styling as one canonical responsive layout rather than a chain of conflicting release overrides.
- Increased vertical connector lanes to keep directional arrow tiles centered between the Solar, MUST inverter and Battery nodes without touching card borders.
- Preserved horizontal route alignment, staggered active-flow particles, reverse battery discharge direction and `prefers-reduced-motion` support.
- Applied shared radius, shadow and transition tokens to the dashboard panels, Overview stats, Solar Outlook, history and energy insight cards.
- Updated stale Overview and API diagnostic release markers to 3.2.12.
- Removed all historical `GITHUB_CHANGE_REPORT_*.md` files and the old feature roadmap from the package. The archive contains only `GITHUB_CHANGE_REPORT_3.2.12.md`.

## 3.2.12 verification

- 120 offline tests passed across the non-network-dependent modules.
- Chromium geometry checks passed at 1440, 1024, 390 and 320 CSS pixels for both compact Overview and full Energy flow cards. All 16 connector gaps were verified; no nodes overlap arrows, no document horizontal overflow was detected, and no JavaScript runtime errors were reported.
- Reduced-motion mode disables active flow animations without hiding directional indicators.
- 23 Python files compile; both inline JavaScript blocks pass Node syntax checks; CSS parsing reports zero errors; YAML files parse; 257 HTML IDs are unique.
- The complete test run exceeded the 90-second limit in the network-dependent Telegram UX module. Live HAOS sensor behavior, Telegram delivery and installed-addon upgrade behavior remain to be checked on the Home Assistant host.
