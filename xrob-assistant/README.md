# XROB Assistant 2.1.0

XROB is a local-first personal life manager with a built-in, deterministic Mikasa assistant.

## Release 2.1.0 — dashboard consistency and routine workspace

- Merged the startup watchdog and dashboard JavaScript into one inline bundle in `rootfs/www/index.html`; removed the two separate JavaScript assets.
- Kept a strict Content Security Policy. The FastAPI middleware calculates the SHA-256 hash from the exact HTML bundle served, so the app does not rely on a manually copied CSP hash.
- Fixed the About page leaking below other pages: inactive pages now have a high-specificity hidden rule, and About switches to its grid layout only while active.
- Replaced the split Mikasa/Mine routine panels with an All / Mikasa / Mine filter selector.
- The Home Assistant action editor is hidden for personal routines and appears only when the routine group is set to Mikasa. Saving a personal routine always clears any HA action fields.
- Added consistent routine filter layout, focus-visible controls, disabled-button styling and a page visibility contract.
- Preserved the 2.0.1 API, database schema, finance features, reminders, and Home Assistant execution behavior.

## Installation

1. Back up `/config/xrob_assistant.db` and the add-on configuration.
2. Replace the existing add-on source with this archive.
3. Rebuild/reinstall the add-on image, then restart it.
4. Hard-refresh the browser after the add-on reports healthy.
5. Check `/api/health` and confirm the version is `2.1.0`.

Do not delete the existing database.

## Runtime notes

The dashboard is a single HTML file with one inline JavaScript bundle. The backend derives its CSP script hash from the exact page bytes on each home-page request. The static directory no longer needs `app.js` or `boot.js`.
