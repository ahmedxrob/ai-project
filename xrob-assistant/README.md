# XROB Assistant 3.2.13

## 3.2.13 Mikasa single-file architecture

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

The release report lists the exact changed/added/deleted paths and test results. The 136-test offline suite and 213 Telegram/UI cases (run by test class) pass. Live HAOS and Telegram delivery still require verification on the user's installation.

## 3.2.13 — energy, login and navigation reliability

- Rebuilt the combined Live Energy & Solar Outlook card using one responsive, container-aware layout. Forecast and flow panels sit side-by-side only when the card itself has enough width; tablet/narrow layouts stack the panels rather than squeezing the flow diagram.
- Added clear subheading spacing, compact metadata pills, improved SVG label/value sizing, balanced forecast metrics and cleaner route/node hierarchy. The SVG scene keeps nodes and directional paths in one coordinate system, with unique desktop/mobile marker IDs.
- Confirmed route animation is sensor-driven: Solar → inverter, Grid → inverter, inverter → House and inverter ↔ Battery only animate when the associated sensor confirms direction. A negative grid value and signed-only battery reading are not guessed as import/export or charge/discharge.
- Fixed the Mikasa navigation status-loader compatibility error with a safe loader that checks both the current status function and the legacy global alias. Missing update-status support now resolves safely rather than throwing a `ReferenceError`.
- Added recognized browser/device login records. A first login from a new browser is recorded and a Telegram notice is queued after successful login. The notice includes the device record ID and asks whether it should be named; `/name_device <id> My iPhone`, `/name_device My iPhone`, `/rename_device <id> name` and `/devices` are supported. Settings also lists and renames known devices.
- MAC address capture is best-effort through the server's local IPv4 ARP neighbor table only. Browsers cannot read their own MAC addresses; Home Assistant ingress/proxies, IPv6, randomized/private MACs and network isolation can prevent MAC visibility. A hashed browser-generated identifier is the fallback and represents a browser profile, not guaranteed physical hardware identity. If browser localStorage is unavailable, XROB reuses the existing HttpOnly device cookie on repeat logins and retains that non-authenticating identifier across logout, instead of assigning a new record each time.
- The previous `GITHUB_CHANGE_REPORT_3.2.12.md` was removed from the release. The package contains only the current `GITHUB_CHANGE_REPORT_3.2.13.md`.

### Validation

- The focused offline suite includes regression checks for SVG marker references, active route directions, reduced motion, safe Mikasa navigation fallback, device registration/repeat-login detection, optional MAC handling, Telegram naming and authenticated device rename/list endpoints.
- Browser rendering is checked at 1440, 1024, 390 and 320 CSS pixels. The tablet layout responds to the energy card's actual width; no horizontal document overflow or browser JavaScript errors were observed in the preview harness.
- Static checks cover Python compilation, inline JavaScript syntax, CSS parsing, YAML parsing, unique HTML IDs, and ZIP integrity.
- Live HAOS sensor direction, real ARP/MAC availability, Telegram delivery and actual Home Assistant add-on installation still require validation on the user's host. MAC availability is not guaranteed by design.

### Compatibility

- Port remains `8090`; existing database, Mikasa single-file `mikasa_persona.py`, learning data, solar estimator, HA mappings, and battery settings are preserved.
- No manual database migration is required. New device-tracking tables are created automatically by the normal schema initialization.
