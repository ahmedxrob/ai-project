# XROB Assistant 3.4.5

## 3.4.5 — corrected energy direction layout, premium interaction and unified theme

- Reworked the live energy circuit so desktop paths run horizontally from Solar/Grid into the inverter and from the inverter to Home/Battery. On narrow screens the same routes reflow to vertical arrows that match the stacked source/converter/destination layout.
- Corrected the mobile arrow/particle direction mismatch. Solar and grid paths flow down into the inverter; the home path flows down to household load; the battery flows down while charging and up while discharging on phones. Desktop battery discharge travels left back toward the inverter.
- Balanced the desktop circuit into equal-sized source and destination tiles with a compact, vertically centred inverter, larger type, concise component-plus-wattage route labels, clearer status chips and a stronger semantic colour key. The battery badge says CHARGING / DISCHARGING without a fixed arrow so it never contradicts the current layout direction.
- Added mouse hover, keyboard focus, click-to-pin and Escape-to-clear component inspection. Hover previews are quiet for assistive technology; explicit selection is announced.
- Unified the global application accent and focus treatment around emerald green with neutral deep-green surfaces. Solar amber, grid blue, battery cyan and warning red/amber remain reserved for meaningful data categories and states.
- Added restrained hover feedback for desktop cards and controls while retaining touch-friendly mobile behavior and the operating-system reduced-motion preference.
- Kept all energy interpretation conservative: only fresh sensor-confirmed routes animate; battery direction is never guessed from SOC, voltage, current or a signed-only power value; uncertain grid sign remains unassigned.
- Preserved Home Assistant mappings, numeric readings, API endpoints, forecast and history logic, database schema, port 8090, and amd64/aarch64 support. No database migration is introduced.

## Validation

Validation is recorded in `GITHUB_CHANGE_REPORT_3.4.5.md`. It includes the complete regression suite, package checks, syntax/markup/style checks, and Chromium coverage for desktop/mobile arrows, battery reverse direction, hover/focus/click inspection, responsive widths and reduced motion. Physical Home Assistant and MUST inverter readings still require on-device confirmation.

---

## 3.4.3 — sensor-led energy flow and live-reading safety

- Rebuilt the live power diagram around the hybrid-inverter topology: PV and utility import feed the inverter, the inverter supplies measured household load, and the battery is a separate bidirectional branch.
- Replaced aggregate animated bridges with four independent paths. Solar, grid, home and battery routes animate only when their own mapped sensor confirms movement; battery discharge runs from the battery back to the inverter.
- Added Home Assistant reading-freshness metadata to the existing dashboard payload. Stale values remain visible for context, but stale paths pause instead of displaying misleading live movement. `last_reported` is preferred and `last_updated` is the fallback; `last_changed` alone is not considered proof of freshness.
- Suppressed battery direction when dedicated charge/discharge sensors conflict, are unavailable, are stale, or report invalid negative values. A generic signed battery-power sensor remains direction-unknown. A single mapped direction channel cannot prove standby when it reads zero; map both charge and discharge channels for reliable idle detection.
- Kept grid-negative values direction-unknown and added warnings for negative PV/load sensor values. No source-to-load allocation or energy balance is invented.
- Added a premium compact desktop/mobile circuit, a colour key, per-component interactive inspection, keyboard focus styling and reduced-motion support.
- Preserved Home Assistant sensor mappings, numeric readings, API routes, forecasts, energy history, database schema, add-on port 8090 and amd64/aarch64 targets. The dashboard response only gains additive `readings.sensor_meta` metadata.

## Validation

Validation: **437 tests passed with zero failures**; Python compilation, both inline JavaScript syntax checks, HTML/CSS/YAML validation and duplicate-ID checks passed. Chromium tests covered charging at 1440/1024/768/430/390/320 px, discharging at 1440/430/320 px, the inspector and reduced-motion behavior. The packaged ZIP is separately integrity-checked and tested after extraction. Browser fixtures use representative values; they do not replace verification against the actual Home Assistant instance or MUST inverter.

---

# XROB Assistant 3.4.2

## 3.4.2 — compact Live Energy & Solar Outlook rebuild

- Rebuilt the Overview energy workspace into a balanced solar forecast and live-energy composition.
- Replaced the oversized five-lane flow scene with two grouped sources, one inverter, and two grouped destinations.
- Added compact sensor nodes, clear status and direction indicators, restrained semantic colors, and reduced-motion-safe energy particles.
- Reorganized the solar outlook into a forecast summary, three compact KPIs, hourly production curve, array-rating meter, and calibration footer.
- Fixed desktop panel stretching and reduced unnecessary mobile vertical space.
- Preserved Home Assistant entity mappings, sensor interpretation, all forecast fields, API endpoints, history, and runtime calculations.

## Previous release 3.4.1

## 3.4.1 — polished live energy circuit and premium visual refinement

### 3.4.1 improvements

- Reworked the live energy circuit into clearly labelled **Inputs → Conversion → Powered outputs** stages.
- Added distinct solar amber, grid blue, home green and battery cyan cues while retaining the Overview green as the primary accent.
- Replaced the tiny corner chevrons with larger, color-coded directional arrows, animated sensor-confirmed energy particles and clear active-path chips. Solar uses amber, grid blue, home green and battery cyan.
- Corrected the desktop connector-lane width and battery-discharge arrow orientation; mobile discharge now animates upward toward the inverter.
- Tightened the phone circuit, stage legend, inspector and battery-value layout to reduce excess vertical space without hiding any sensor data (details remain available through the node inspector).
- Added live/idle/unmapped/check status indicators, improved touch sizing and restrained the surrounding Overview surfaces with a premium green-and-amber finish.
- Ensured the operating-system reduced-motion preference disables every energy-flow particle, arrow pulse and active-status animation, including compact phone-specific motion rules.
- Preserved Home Assistant sensor mappings, data interpretation, API routes, forecast calculations, history, storage and all existing app functionality.


### 3.4.0 improvements

- Rebuilt Live energy & solar outlook around a connected Solar/Grid → inverter → Home/Battery topology. Desktop uses clear left-to-right routing; phones reflow to source, converter and destination stages without clipping.
- Restored sensor-confirmed route animation with restrained moving flow markers. Idle and unknown paths remain visually inactive; signed-only battery readings and negative grid values are not assigned invented directions.
- Made each energy node a keyboard-accessible control. Selecting Solar, Grid, Inverter, Home or Battery updates a live inspector with the existing measured value and sensor status.
- Refined the solar outlook and flow surfaces as one green-accented energy dashboard, with consistent component styling, responsive sizing, focus states and reduced-motion support.
- Standardized the Overview accent tokens to one green. Semantic warning/error text and neutral information contrast are retained.
- Preserved all Home Assistant sensor mappings, data calculations, forecast model, energy history, API routes, database tables, stored records, authentication and Telegram integrations. No database migration is required.

## 3.3.5 — refined color system, energy-flow visuals and reliability audit
- Introduced a balanced blue, violet, cyan, amber and coral accent palette while reserving green for positive/healthy states.
- Standardized live energy-flow node and arrow colors by source/destination; increased arrow visibility and strengthened active-route animation.
- Added consistent card accents, keyboard focus styles, hover feedback, restrained entrance motion and reduced-motion safeguards.
- Revalidated the power-flow direction rules and preserved conservative handling of ambiguous signed sensor readings.
- Passed 387 regression tests and 157 subtests; Python, both inline JavaScript bundles, CSS parsing, YAML, duplicate-ID and ZIP integrity checks passed. Responsive Chromium previews covered phone through ultrawide widths.


XROB Assistant is a self-hosted personal control center with Mikasa, planning, routines, meals, fitness, finance, bills, Home Assistant energy analytics, optional Telegram notifications, and a responsive web dashboard.

## 3.3.4 — Overview, solar forecast and finance fixes

- Overview agenda now renders every item in a bounded, accessible scroll area; removed the planner shortcut and overflow link.
- Rebuilt the Overview solar outlook with the daily estimate, peak time/power, cloud cover, daylight window, hourly production curve, panel rating and honest model-confidence details.
- Overview solar requests now refresh stale cached forecasts through the same freshness path as the Energy page. Weather-band corrections are held back until at least six complete measured hours are available.
- Increased the visibility and motion of active power-flow arrows and simplified the inverter label.
- Financials now shows overdue unpaid bills as well as bills due by the end of the selected week, normalises date/timestamp values, and makes both cash-balance displays use the same active cash-account total.
- Bills and transaction panels now size to their content with an inner scrollbar only for long lists.

## 3.3.3 — premium green redesign and unified energy flow

- Restores genuinely full-width desktop workspaces: the 1,680 px content cap is removed while the adaptive desktop/tablet sidebar and full-width phone layout remain intact.
- Rebuilds the live energy flow as one semantic five-node topology (Solar, Grid, MUST Inverter, House Load and Battery). The same component is used in Overview and the full Energy page; it no longer mixes an SVG renderer with unrelated legacy topology styles.
- Reflows the diagram by its actual card width. Wide cards use connected directional paths; narrow cards become a balanced two-column layout with readable labels and a full-width battery card. There are no duplicated desktop/mobile node sets or tiny six-pixel mobile labels.
- Animates connector pulses only for routes supported by sensor readings. Battery discharge reverses the route; signed-only battery values remain direction-unknown; a negative grid sensor is not interpreted as export.
- Replaces the blue-toned brand treatment with a forest-green and emerald palette. Surfaces, nested cards, form fields, navigation, buttons, focus rings and status elements use the same design tokens.
- Normalizes card sizing, text wrapping, header/action alignment, button heights, spacing and tap feedback. Adds restrained page/card transitions and respects `prefers-reduced-motion`.
- Leaves the API, authentication/session model, database schema, Mikasa persona, existing records and Home Assistant sensor mappings unchanged.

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

Validation for 3.3.5: repository test results are recorded in the release report below. Additional checks passed for Python compilation, Node JavaScript syntax, CSS parsing, YAML parsing, and ZIP integrity. Chromium responsive checks covered 320, 390, 700, 768, 1,024, 1,440, 1,920 and 2,560 px viewports: the page has no horizontal overflow, the Overview and flow nodes remain within their cards, and the battery card keeps its intended full-row placement. Dedicated charging, discharging and signed-only battery-sensor cases were checked separately. Flow previews use representative readings; this environment is not connected to the user's Home Assistant instance.

Validation for 3.3.1 includes the complete repository suite (**367 tests passed, 157 subtests passed**), focused live HTTP login/session-revocation checks, live `/healthz` and `/readyz` checks, Python/JavaScript syntax checks, CSS and YAML parsing, ZIP integrity, and Chromium checks across 10 workspaces at 8 viewport widths. The full Telegram/UI module now completes in one process; its tests also restore fake Telegram credentials and isolate solar-estimator reset state to avoid cross-test contamination.

Browser tests use static/empty API responses. Live Home Assistant sensor access/direction, actual Telegram delivery, Supervisor installation, device MAC availability and behavior across every individual browser still require verification on the target Home Assistant system.


## 3.3.5 patch compatibility

Upgrading from 3.3.2 does not require a new sign-in and does not change the database schema. Existing app data and authentication sessions remain compatible. See `GITHUB_CHANGE_REPORT_3.3.5.md` for the current patch details. Earlier fixes remain documented in `GITHUB_CHANGE_REPORT_3.3.4.md`.

## 3.3.6 release notes
- Unified the page-level accent palette and motion behavior.
- Finance weekly Bills and Transactions lists now share a larger, consistent scroll viewport and show complete transaction text.
- Meal options now use a single horizontal scrolling rail.
- Energy-flow arrow lanes and arrowheads are larger, with semantic route/node colors.
- Solar outlook accents now match the wider design system.
- Validation: 392 automated tests passed; Python compilation, inline JavaScript syntax, HTML parsing and CSS parsing passed.


## 3.3.7 release notes

- Finance weekly Bills and Transactions panels now share a compact, equal-height two-row viewport with independent scrolling for longer lists.
- Meal options support mouse grab-and-drag as well as native touch swiping.
- Overview energy styling returns to the unified green palette; semantic multi-color energy accents remain on the full Energy page.
- Live flow arrows and lanes are larger, longer, and use consistent motion cues.
- The Overview routine action now says “Tomorrow” instead of the ambiguous “Later”; the existing endpoint still schedules the routine for the next local calendar day.


## 3.3.8 — meal action reliability and premium energy-flow redesign
- Fixed mouse drag handling on Meal options: dragging starts only from card whitespace, while Edit/Delete and other interactive controls remain clickable. Touch swipe remains native.
- Rebuilt the live energy-flow diagram with compact, balanced node and connector geometry across desktop, tablet and mobile widths. Removed pulsing arrows and animated particle trails in favor of calm, sensor-confirmed static route emphasis.
- Applied a consistent green visual system to all Overview energy elements, including forecast KPIs, daily metrics, warnings and flow nodes.


## 3.3.9 — Overview simplification and energy dashboard rebuild
- Removed the oversized “Your personal control center / A clear plan for today” hero from Overview; the live stats and useful dashboard cards now begin immediately.
- Rebuilt Live energy & solar outlook into a compact forecast plus a four-node live power layout, with the battery shown as a separate status row.
- Replaced competing energy accents, oversized arrows, pulsing and particle motion with a restrained green system and static sensor-confirmed state.
- Unified the Overview accent language to the original single-green style, including the solar forecast and live energy details.
- No database schema or stored user data changes.


## 3.4.2 — compact energy workspace rebuild
- Rebuilt the Overview Live Energy & Solar Outlook into a compact, consistent layout: grouped Solar/Grid inputs, a central inverter and Home/Battery outputs; compact route indicators; and a separate, structured solar forecast.
- Rebalanced component sizes, connector spacing, labels, responsive behavior and selected-sensor inspection for desktop and small phones.
- Kept sensor-confirmed direction rules, including unknown signed-only battery direction and cautious negative-grid handling.
- Preserved all Home Assistant sensors, calculations, API endpoints, forecast fields, history and configuration behavior. No database migration or stored-data changes.
