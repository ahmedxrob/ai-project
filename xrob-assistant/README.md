# XROB Assistant 3.3.2

XROB Assistant is a self-hosted personal control center with Mikasa, planning, routines, meals, fitness, finance, bills, Home Assistant energy analytics, optional Telegram notifications, and a responsive web dashboard.

## 3.3.2 — responsive design refinement

- Restores the split Overview: agenda on the left, daily snapshots on the right, and the Energy outlook beneath both. Tablet widths preserve the two-column composition; phones use a compact single-column reading order.
- Rebuilds “Live energy & solar outlook” into separate solar-estimate and measured Home Assistant flow panels, with compact Solar/Grid/Home/Inverter/Battery tiles on phones.
- Removes oversized blank mobile header space on Planner, Routines, Fitness, Mikasa and the app guide.
- Moves Meals and Bills actions out of empty decorative header cards; aligns Financials actions more predictably on phones.
- Makes the six Energy headline metrics align across desktop, tablet and phone breakpoints.
- Unifies nested card surfaces and the primary accent while retaining semantic state colors and Mikasa’s restrained identity accent.
- Adds small touch-press feedback and preserves reduced-motion, keyboard focus and safe-area behavior.

## 3.3.1 — cross-page polish and responsive quality

- Normalizes card sizing, spacing, typography, long-text wrapping, form controls, button heights, keyboard focus and subtle page transitions across all workspaces.
- Fixes the desktop Overview agenda card growing to the height of the adjacent card stack.
- Removes repeated page titles where the shared header already supplies the page title.
- Fixes the Home Energy expandable analysis heading extending outside its parent.
- Preserves the compact mobile energy-flow tiles, horizontal touch navigation, safe-area spacing and reduced-motion support.

## 3.3.0 — Aurora redesign, mobile flow, health and login

- Reworks the shared visual system with a premium dark navy/indigo palette, distinct accents for agenda, meals, finances, fitness and energy, consistent cards and controls, more balanced spacing, clearer typography, responsive text wrapping, subtle card entrance/hover motion and reduced-motion support.
- Rebuilds the phone energy-flow experience. Narrow layouts show compact Solar, Grid, Home, Inverter and Battery readings, plus route chips only for sensor-confirmed active power movement. The animated SVG topology stays on larger screens.
- Rebuilds mobile navigation as a horizontal bottom bar with full-size touch targets, swipe scrolling and automatic positioning of the selected destination.
- Hardens browser authentication with random opaque session tokens. SQLite stores only the token hash; logout revokes the session server-side. Credential changes invalidate prior sessions, failed-login tracking is bounded, and expired sessions redirect cleanly to sign-in.
- Adds unauthenticated `/healthz` liveness and `/readyz` readiness probes. Readiness checks SQLite integrity, the bundled Mikasa API, app startup state and background workers. The protected system diagnostics page adds disk headroom, session count, backup, worker and persona status.
- Adds a container health check against `/readyz`.
- Improves Mikasa's morning briefing using the verified daily agenda: overdue work, first actions, timed appointments, today's meal and workout plan, and a short remainder section.

## Mikasa single-file architecture

- Mikasa's personality, command routing, Telegram/web replies, live-energy response, learned-reply handling, phrase normalization, activity classification, response variation and capability catalog remain consolidated in `rootfs/mikasa_persona.py`.
- Mikasa remains independently upgradeable: Settings → Mikasa → Check for updates fetches, validates, backs up and atomically replaces only `/config/mikasa_persona.py`. Main XROB, its database and settings are not upgraded by a persona-only update.
- Compatibility migration for older installs remains in place: an older `/config/mikasa_persona.py` can be backed up and merged with the bundled conversation engine; a legacy `/config/mikasa_runtime.py` is backed up and retired only after the single-file persona passes its full engine validation.
- Existing persistent Mikasa learning and knowledge tables are retained.

## Compatibility and upgrade notes

- Add-on port remains `8090`; Home Assistant add-on targets are `amd64` and `aarch64` (64-bit ARM). Both use the official multi-architecture Home Assistant Python base image. The web UI is responsive across modern phone, tablet and desktop browser viewports.
- Existing SQLite records, Mikasa learning/knowledge, photos, energy history, Home Assistant sensor mappings, estimator settings, battery configuration, finance data, and user settings are preserved.
- Version 3.3.0 adds an `auth_sessions` table through normal schema initialization; no manual database migration is required.
- **Sign in again once after upgrading.** The previous 3.2.13 stateless browser cookies are intentionally no longer accepted by the new server-revocable session system. This does not reset user records.
- The new Mikasa persona remains independently updatable and is bundled as a single file; its own version is reported in diagnostics.

## Health endpoints

- `GET /healthz` — minimal unauthenticated liveness response.
- `GET /readyz` — readiness response; returns HTTP 503 until the app, SQLite database, Mikasa API and tracked background workers are ready.
- `GET /api/health` — authenticated application version and health summary.
- `GET /api/system/diagnostics` — authenticated operational diagnostics used by the dashboard.

## Security notes

- Configure both `login_username` and `login_password` to enable password-protected access. Supplying only one is rejected at startup.
- Browser auth cookies are HttpOnly and SameSite Strict. They are marked Secure when the request is HTTPS.
- The bearer token is never stored in SQLite in plaintext. Logout revokes the server-side session; the separate recognized-device identifier is not an authentication credential.
- Device MAC discovery is best-effort through the server's local IPv4 ARP neighbor table. Ingress/proxies, IPv6, randomized/private MACs and network isolation can prevent MAC visibility; the browser identifier is used as a fallback and identifies a browser profile, not guaranteed physical hardware.
- Do not expose the add-on port directly to the public internet. Prefer a trusted VPN or correctly configured HTTPS reverse proxy.

## Validation

Validation for 3.3.1 includes the complete repository suite (**367 tests passed, 157 subtests passed**), focused live HTTP login/session-revocation checks, live `/healthz` and `/readyz` checks, Python/JavaScript syntax checks, CSS and YAML parsing, ZIP integrity, and Chromium checks across 10 workspaces at 8 viewport widths. The full Telegram/UI module now completes in one process; its tests also restore fake Telegram credentials and isolate solar-estimator reset state to avoid cross-test contamination.

Browser tests use static/empty API responses. Live Home Assistant sensor access/direction, actual Telegram delivery, Supervisor installation, device MAC availability and behavior across every individual browser still require verification on the target Home Assistant system.


## 3.3.1 patch compatibility

Upgrading from 3.3.0 does not require a new sign-in and does not change the database schema. Existing app data and authentication sessions remain compatible. See `GITHUB_CHANGE_REPORT_3.3.1.md` for the patch details.
