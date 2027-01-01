# XROB Assistant 3.12.4

A local-first Home Assistant add-on for planning, routines, meals, fitness, bills,
financial tracking, home-energy monitoring, Telegram and the dedicated Mikasa assistant.

## 3.12.4 highlights

- Reorganises the desktop Overview into a 50/50 top row: Agenda occupies the left half; Today’s plate fills the top of the right half, with Financial report and Your fitness side-by-side beneath it. The Home Energy section spans the full width underneath. Tablet and mobile layouts retain a readable stacked arrangement.
- Fixes a battery SOC migration defect discovered in the 2027-01-01 learning report. The previous v2 estimator could accept a clipped 0% charging-curve observation below the calibrated charging-voltage range, then integrate from that false baseline.
- Upgrades the estimator to v3. On model upgrade it reconstructs SOC from the latest valid interior or near-full low-current anchor in the last 24 hours, only replaying signed-current samples with matching sensor-map fingerprints and valid intervals. It also re-anchors SOC at validated near-full charge and reserve-safe measured-capacity endpoints so an old nominal-Ah assumption cannot keep drifting after calibration. In the supplied report this recovers an anchor of 21.1% at 08:41 and replays to approximately 44.0% at 12:25; this is a history-based estimate, not a measured capacity test.
- Requires low-current voltage anchors to be inside the direction-specific voltage range; interior 5–95% points and validated near-full charging points can anchor SOC, while out-of-range clipped low endpoints are rejected. A below-reserve SOC now has a visible warning. Capacity learning remains reserve-safe and current usable kWh/runtime remain withheld until two qualifying measured cycles are available. The rated-new 3.0 kWh figure is not treated as current capacity for the reported aged, weakened GEL bank.
- Updates the battery learning report guide to describe the v3 anchor recovery and reserve-safe capacity criteria. No database records or historical energy rows are deleted; invalid/legacy data stays excluded from the active SOC model. No new production dependency or port change.

## 3.12.2 highlights

- Fixes a SOC initialization defect: v1/legacy sample percentages are not reused as the first hybrid estimate. The v2 estimator waits for a direction-confirmed low-current anchor, then integrates signed current. Previous v1 sample tags are retained for audit but excluded from v2 integration.
- Treats the configured 3.0 kWh as a rated-new reference only. For the reported two-year-old weakened GEL bank, current usable kWh, remaining energy and runtime are withheld until two reserve-safe measured cycles have been collected. No deliberate deep discharge is required.
- Capacity observations now average actual reserve-safe cycles and can recognize a materially weakened bank down to 25% of nominal Ah; the rated 250 Ah value is not blended into the measured result.
- Improves the Energy page's battery wording and empty solar-chart state, removes misleading runtime prompts, balances the desktop Overview agenda/snapshot geometry, and makes missing finance transaction counts resilient.
- Release QA covers all primary desktop workspaces and mobile layouts with a mocked API, frontend syntax/CSS checks, API/report serialization, and battery model tests. Live Home Assistant/inverter verification remains required.


## Installation

1. Copy this add-on folder into your Home Assistant add-ons directory.
2. Refresh the local add-on store and install **XROB Assistant**.
3. Configure login credentials, timezone and optional Telegram settings. If both login fields are left blank, save the generated first-run password from the add-on log.
4. Start the add-on and open its web interface on port `8090`.

## Data and backups

Application data is stored in `/config`. Existing databases are kept in place; this
release applies additive SQLite schema migrations automatically on startup. It archives legacy voltage/BMS-only SOC values for audit and begins a fresh hybrid-estimator history; unrelated records and settings remain in place. Automatic database backups retain the
three newest verified snapshots by default. The `backup_retention` option can be
configured from 3 to 60. An unverified backup never triggers deletion of older copies.


## 3.12.2 — Battery safety calibration and interface QA

- Adds a hybrid battery SOC estimator. Fresh signed battery current is integrated between accepted samples (positive = discharge, negative = charge); direction-aware voltage seeds the estimate and makes small corrections only at low current. A mapped signed battery-power sensor can provide an estimated current when voltage is also fresh and no current reading is available. Sensor conflicts pause integration rather than silently choosing a direction.
- Adds a daily battery-learning ledger with charge/discharge amp-hours and watt-hours, voltage observations, sample coverage, estimated SOC range, equivalent cycles and capacity evidence. It retains 60 days of raw battery samples and 180 days of daily summaries.
- Learns bank capacity gradually only from broad, confirmed charge-to-reserve cycles with a low-current endpoint. It does not require deliberate deep discharge. The rated-new usable-capacity reference is not used as the live bank capacity until two qualifying capacity observations are collected; GEL batteries should continue to be operated within the user's configured reserve.
- Adds an Energy-page Battery estimator card and a dedicated JSON learning report. Adds a privacy-conscious Full app report in System Health for future diagnostics. The full report excludes credentials, tokens, private chat contents and detailed planner/finance records.
- Makes the Overview solar forecast bars, Energy hourly forecast and daily production charts, power history, Finance daily breakdown and Fitness weight charts easier to inspect with hover, touch/click and keyboard focus, with exact values shown in a visible detail line or tooltip. The Fitness no-activity heatmap uses a neutral color. Chart sizing and horizontal scrolling preserve narrow-screen values instead of clipping them.
- Keeps the complete frontend in one `rootfs/www/index.html`, adds no production dependencies and preserves the existing add-on port.

### 3.12.2 verification scope

- Checks include Python compilation, inline JavaScript syntax, CSS parsing, isolated SQLite migration/integrity, battery sensor polarity/conflict tests, signed-current integration, low-current SOC anchoring, two-cycle capacity calibration with a synthetic weakened bank, report generation, mocked desktop/mobile workspace rendering, and package integrity.
- The frontend review used representative mocked API responses; it is not a live browser session against Home Assistant or the inverter. The app still needs real-device validation for sensor freshness, direction and current calibration.
- Battery confidence is a data-coverage indicator, not a measured accuracy guarantee. Until two qualifying reserve-safe cycles are recorded, the app withholds usable kWh and runtime instead of assuming the original 3.0 kWh reference.

## Premium interface update in 3.9.15

The existing single-file dashboard now includes restrained card hover lighting, tactile
button and tab feedback, staggered workspace transitions, softer dialog/toast motion,
and loading skeleton shimmer. Pointer effects are enabled only for fine pointers, and
all new motion respects the operating system reduced-motion preference. No frontend
libraries or additional runtime dependencies are required.

## Runtime

The add-on supports `amd64` and `aarch64`. The web dashboard is served locally by the add-on. The frontend is intentionally delivered as one self-contained `rootfs/www/index.html` file: all HTML, CSS, the reusable UI kit and the application JavaScript are embedded in it. No external stylesheet or JavaScript files are required. The logo and web-app manifest remain separate static assets.


## 3.9.15 visual and energy-flow update

The utility-grid sensor uses the confirmed sign convention for this installation: negative watts mean importing from the grid, positive watts mean exporting to it. The live power-flow animation reverses with that direction. Large desktop workspaces use a wider responsive canvas, and each workspace receives a coordinated accent color while preserving semantic status colors.


## 3.9.15 energy flow and responsive visual update

- Grid power sign convention for this installation: negative watts mean grid import (utility to inverter); positive watts mean grid export (inverter to utility). The live path animates in the corresponding direction on desktop and mobile. Readings within ±5 W remain in standby, and stale/unverified readings remain paused.
- Large workspaces use a responsive wide canvas up to 2280 px, expanding to 2440 px on ultrawide displays. The full content area remains fluid on smaller screens.
- Workspaces use coordinated teal, blue, rose, amber, coral, violet, sky and lilac accents. Overview cards retain distinct nutrition, finance, fitness, agenda and energy identities; success/warning/error colors remain semantic.
- The installed web-app theme color matches the midnight-blue application background.

This release changes only presentation and grid-direction interpretation. It does not change the database schema, API contracts, production dependencies, add-on port or backup retention policy.


## 3.9.16 finance and solar-estimator export

- Financials now presents Your accounts, Bills this week and This week’s transactions as the first three cards in one aligned responsive row; automatic transactions remains below.
- Estimator Controls includes a Download learning report action. The authenticated JSON export contains retained hourly forecasts, per-cloud-band calibration, the retained measured PV samples, estimator rules, safe PV configuration and data-quality summary.
- The report excludes credentials, tokens, exact location coordinates and unrelated personal/financial/Mikasa records. No database schema migration or production dependency change is included.


## 3.9.17 solar estimator and interface refinement

- Corrects the Open-Meteo azimuth convention at the API boundary. XROB continues to use compass bearings (0° north, 90° east, 180° south, 270° west), while Open-Meteo expects 0° south, -90° east, +90° west and ±180° north. A one-time migration retires forecasts and correction factors produced with the old convention, while preserving raw measured energy history and retaining old forecasts for audit.
- Solar forecast timestamps and measured-sample windows now use the configured IANA timezone explicitly; sample windows compare absolute instants to remain correct when older samples and new forecasts have different UTC offsets.
- Accuracy reporting separates legacy model records and reports daylight MAPE only for completed hours with meaningful predicted and actual energy.
- Overview Solar outlook no longer stretches to match the taller live-flow card, eliminating the oversized blank area below the forecast.
- Finance bills, transactions and accounts now have distinct, coordinated card surfaces while retaining semantic income/expense and overdue colors.
- Fitness combines Weight progress and Weekly average weight in a shared responsive analytics card.

The add-on port, production dependencies, raw measured energy records and existing user data are preserved. The migration only retires model-derived calibration that was produced with the incorrect API azimuth convention.


## 3.9.18 design-system refinement

- Refines the shared visual foundation to a neutral midnight-blue canvas, leaving each workspace accent to define its identity.
- Standardizes typography hierarchy, card radii, borders, elevation, control sizing, section spacing and focus states across Overview, Planner, Routines, Meals, Fitness, Bills, Financials, Energy, Settings, Mikasa and App Info.
- Makes the active top-navigation state follow the selected workspace accent.
- Adds restrained pointer-hover feedback while preserving touch layouts and reduced-motion preferences.
- Presentation-only release: no API, database, estimator, backup, authentication or business-logic changes.


## 3.9.18 final visual QA

- Overrides remaining legacy green-tinted nested surfaces in Energy with distinct teal live-flow and amber solar forecast treatments.
- Restyles the Financials week selector in the violet workspace palette and aligns the three lower finance cards.
- Aligns browser chrome and installed PWA theme colors with the midnight-blue global canvas.


## 3.9.19 responsive layout and card-size fixes

- Rebuilds the Overview composition: Today’s agenda uses a full-width row, while meal, finance and fitness snapshots align in a responsive three-card/two-card/single-card grid. This removes the unused desktop column beneath a short agenda.
- Stretches the Energy battery/electrical details card to match the Solar outlook card at desktop and tablet sizes, while stacking both naturally on mobile.
- Hides the empty battery-runtime element until it contains useful information, removing the thin blank strip below the voltage/current readings.
- Adds shrink-safe grid rules for card content and long labels to prevent neighboring cards from being compressed by oversized text.
- Presentation-only release: no API, database schema, estimator, backup, authentication, or business-logic changes.


## 3.9.20 frontend architecture and Mikasa voice refresh

- Keeps the complete frontend in one `rootfs/www/index.html` file. The ten ordered CSS sections are embedded in one `<style>` block, and the reusable UI kit is embedded before the main application script. No external CSS or JavaScript files are loaded.
- Preserves the historical CSS cascade order while grouping the foundation, workspace, experience, legacy layout, design-token and reusable-component rules in clearly labelled sections.
- Adds shared design tokens for spacing, card geometry, controls, surfaces and motion.
- Adds a dependency-free `XrobUI` component kit with reusable cards, stats and empty states. Overview/Fitness/Energy stats, Financials stats and meal recipe cards use the shared renderers.
- Adds dedicated visual regression snapshots and Playwright tests for desktop, tablet and mobile component layouts. Tests are development-only and are not loaded by the running dashboard.
- Refreshes Mikasa's persona and common reply libraries: shorter, more conversational messages, more varied openings, occasional low-pressure flirting, fewer repetitive pet names/emojis, and context-sensitive warmth. Factual records, action confirmations, privacy boundaries and English-only behavior remain unchanged.
- Bumps the bundled Mikasa persona to 12.5.0 and persona engine to 1.5.0.

### Embedded CSS order

The single `<style>` block preserves this exact order: foundation, workspaces, experience, layout overrides (including the five ordered continuation segments), design tokens, then shared components. Section comments inside `index.html` identify the original source section for easier maintenance.

### Release packaging

The installation ZIP contains only the application, static assets and production runtime dependencies. Developer-only test tools and browser automation are intentionally kept out of the add-on package; the running add-on does not need a development requirements file.


The logo and web-app manifest remain separate static assets; HTML, CSS and JavaScript are all contained in `index.html`.


## 3.9.21 security, backup recovery and Planner readability

- Authentication is always enabled. If both login fields are blank on first run, XROB creates an `admin` login with a cryptographically random password, prints it once to the add-on log, and stores only a salted PBKDF2-HMAC-SHA256 verifier (`310,000` iterations) in `/config/.xrob_login_credentials.json` with restrictive file permissions. Set both `login_username` and `login_password` in add-on options to use your own credentials. Setting only one is rejected at startup.
- Browser write requests now require same-origin Fetch Metadata or matching Origin/Referer host headers. The iPhone NFC completion API remains separately protected by its high-entropy NFC token. Signed NFC GET links now use `no-referrer` to reduce capability leakage.
- Adds a Backup Library in App Info: list retained snapshots, download any snapshot, verify any snapshot, and restore a selected snapshot. Restore validates the source, creates and verifies a fresh safety backup, serializes SQLite connections during file replacement, applies schema migrations, verifies the restored database, and rolls back to the previous database if promotion or verification fails. A restore rewinds database-backed records (including recognized-device/session records) to the selected snapshot date; XROB refreshes afterward and may ask you to sign in again.
- Planner month/day surfaces, day numbers, weekday labels and event pills now use readable contrast with distinct event, task, routine, fitness, meal, bill, care, document and finance colors. Today and selected dates have separate high-contrast treatments.
- No new production Python dependencies, no new external frontend assets, and no split frontend files. All dashboard HTML, CSS and JavaScript remain in `rootfs/www/index.html`.

### First-run login note

If `login_username` and `login_password` are both empty, open the add-on log immediately after first startup and save the one-time generated password. The first-run password is not written back into add-on options. You can set your own values in the add-on configuration at any time; changing credentials revokes existing sessions.



## 3.9.22 integration health and verified Mikasa actions

- Adds an Integration Health Center in App Info with live checks for Home Assistant Core access, Telegram Bot API authentication, the Telegram polling worker and all supervised background workers. Results include service status, response latency or heartbeat age, worker phase, restart count, last successful run and redacted error details. Credentials and bot tokens are never returned to the browser.
- Adds an explicit Telegram delivery test. It sends a single test message only after the user presses the test button and confirms the browser prompt; it uses the configured allowed chat ID and records the result in the system event history.
- Mikasa mutating commands now capture a before/after fingerprint of the relevant business tables. The chat response and activity ledger receive a verification outcome for supported local-data mutations. A success claim is only presented as verified when a relevant saved-data change is observed; when no change can be verified, Mikasa says so instead of claiming completion. External Home Assistant actions are not judged by SQLite table changes and retain their integration/action response rather than receiving a misleading local-data receipt. Confirmation-required, needs-input, already-satisfied, failed and verification-unavailable outcomes remain distinct. Guided multi-step actions (including confirmation replies) retain their original operation context for verification.
- The web chat includes a compact action receipt, and the Mikasa activity history displays the corresponding verification status. This verification is evidence that relevant application data changed during the command; it is not an external guarantee that a Home Assistant device or third-party service physically completed an action.
- No database schema migration, new production dependency, external frontend asset or add-on port change. The complete frontend remains in the single `rootfs/www/index.html` file. Existing data and configured integrations are preserved.

### Operational note

The Integration Health Center needs the add-on's existing Home Assistant Supervisor API permission and, for Telegram checks, a configured bot token. The Telegram delivery test also requires the allowed chat ID. Unconfigured integrations are reported as **Not configured** rather than treated as successful. Health checks are live at the time they run; they do not replace checking the actual Home Assistant or Telegram service logs during an outage.


## 3.10.0 full experience and stability refinement

- Reviews and refines the existing workspaces: Overview, Planner, Routines, Meals, Fitness, Bills, Financials, Energy, Mikasa, Settings and App Info. No Unified Planner workflow or new workspace is introduced.
- Adds a final shared visual layer inside the single `rootfs/www/index.html`: consistent typography, readable secondary text, card geometry, spacing, form controls, button/touch targets, dialogs, tables, empty states, keyboard focus, hover feedback and reduced-motion handling.
- Retains workspace identities and semantic colors, including the Energy live-flow/solar distinction, Finance income/expense states, Meals/Fitness accents, Mikasa surfaces and Planner category colors.
- Improves narrow-screen readability for Planner event labels, navigation labels and form controls; keeps the existing 2-row/5-column mobile navigation and all current page layouts.
- Standardizes browser and PWA canvas colors to the midnight slate palette.
- Bumps the API/add-on/frontend release identifier to `3.10.0`.
- No database schema migration, business-logic/API contract change or new production dependency. Existing integrations, authentication, backup/recovery and saved records are preserved.

### 3.10.0 verification scope

The release was checked for HTML structure, unique element IDs, one self-contained frontend file, inline JavaScript syntax, CSS parsing, Python compilation, package metadata consistency and authenticated API smoke coverage on an isolated temporary SQLite database. Home Assistant devices, Telegram delivery and real sensor freshness must still be confirmed on the target installation.

## 3.11.0 Energy calibration, Finance clarity and Mikasa context

- Energy adds a direction-aware voltage-derived battery percentage using the installation's selected calibration: discharging 24.0 V = 0% and 26.0 V = 100%; charging 25.0 V = 0% and 28.8 V = 100%. At that release, the estimate was displayed separately from the BMS value. In 3.11.1, the voltage-derived estimate becomes the only battery percentage used by XROB; the BMS SOC entity is no longer mapped or read.
- Financial transaction history groups identical visible ledger entries into one row, with a count and expandable individual records. The underlying transactions are retained and remain individually editable/deletable where permitted. Ancillary notes do not split otherwise identical visible entries.
- Rapid identical form submissions and Telegram quick entries trigger an explicit duplicate confirmation. Telegram confirmations expire after five minutes so an old pending prompt cannot accidentally approve a later transaction.
- Finance transaction descriptions are suggested from previously used merchants/names while typing, and the previously used category is offered with the matching description.
- Mikasa's weekly and broad monthly finance responses show named transactions and their amounts in DH instead of only an aggregate transaction count. Saved context is opt-in and can be reviewed or deleted in the existing Mikasa workspace; natural-language memory questions, short follow-ups and relevant saved context are supported.
- Adds targeted SQLite indexes, an 8 MB page cache and memory-mapped reads (64 MB where supported). Month-filtered finance queries use index-friendly date ranges rather than applying `substr()` to every transaction date. `PRAGMA optimize` runs during database initialization. Merchant autocomplete is debounced and uses a short-lived in-memory cache that is cleared after transaction writes.
- Builds on the existing supervised-worker health system: workers heartbeat while active/idle, expose their last success and redacted error, and are restarted when they fail or stop heartbeating. GET requests retain bounded retry/error handling; live Energy readings are not cached as stale data.
- Existing database tables and records are preserved; only indexes and cache settings are adjusted. No new production dependency or external frontend asset is added.

### 3.11.0 verification scope

The release was checked with isolated SQLite tests for both battery curves and boundary voltages, stale/standby/conflicting telemetry, duplicate transaction rejection and explicit override, merchant suggestions, finance summary output, saved-memory creation/list/removal, five-minute confirmation expiry, indexed month queries, Python compilation, JavaScript syntax, CSS parsing and ZIP integrity. Live Home Assistant voltage/current polarity, real Telegram delivery and production performance still need to be confirmed on the target installation.

The frontend remains one self-contained `rootfs/www/index.html`; the installation ZIP excludes development-only files and `requirements-dev.txt`.


## 3.11.1 — Calibrated battery percentage and Overview layout

- XROB no longer maps, reads, displays, or falls back to the inverter/BMS `battery_soc` entity.
- The displayed battery percentage is derived from the user's voltage calibration and a fresh confirmed direction: discharging 24.0–26.0 V; charging 25.0–28.8 V.
- Standby, stale, unavailable, or conflicting direction telemetry leaves the estimate unavailable instead of guessing.
- Existing energy history is migrated once: prior SOC percentages are archived in a legacy-only database column because historic samples do not retain source freshness timestamps. They are removed from active SOC history; future samples store only fresh XROB-estimated SOC values. Other historical power/voltage/current records remain intact.
- Battery runtime and reserve warnings use only the new estimate.
- Mikasa's live energy message uses the same estimate and identifies it as estimated.
- Overview is reorganized into a 50/50 desktop layout: Agenda on the left, Today's plate / Financial report / Your fitness stacked on the right, and Home Energy across the full width below. Tablet and mobile layouts collapse before becoming cramped.
- No database records are deleted; no new production dependencies; frontend remains one `index.html`.


## 3.12.3 — Mikasa reporting overhaul

- Rebuilds the scheduled weekly financial report as an itemised financial digest: saved income, expenses, transfers, repeated purchases, top expense categories, account balances, overdue bills and bills due in the next seven days. Repeated identical entries retain the unit amount and clearly show both quantity and combined total (for example, `−30 MAD · Bistro ×2 (−60 MAD total)`).
- Removes the unrelated Routine Consistency block from the weekly financial report. Weekly routine completion is reported in the productivity review instead.
- Separates financial transaction counts from transfer counts; transfers are listed explicitly and are not included in cash income/expense totals. Adds expense-to-income ratio and net cash-flow margin only when the denominator is valid.
- Improves `/finance` and monthly `/financeanalytics` presentation with consistent income/expense/transfer symbols, MAD formatting, transaction details and more legible report sections. The monthly finance overview now includes top expense categories and the largest expense when available.
- Reworks Mikasa's daily/evening recap to include the names of saved completed tasks and routines, plus treadmill, gym, meal and weigh-in details and a concise next-step/overdue section.
- Expands the weekly productivity report with completed task names, routine check-ins, workout names, meals, outside meals, calendar event count and weight change between saved entries when available.
- Reorganises the 7/30/90-day review into Fitness & Health, Productivity & Routines, Financial Snapshot and Needs Attention sections. It now includes named recent ledger entries and a clear source-of-data note.
- Adds type-specific emoji markers to morning agenda items and preserves the existing report scheduling/preferences.
- Bumps Mikasa persona version to 12.6.0, conversation/report engine to 1.6.0 and XROB Assistant release to 3.12.3. No database schema migration or production dependency change.

### 3.12.3 verification scope

- Validates report formatting against an isolated SQLite dataset containing repeated purchases, income, expenses, transfers, multiple accounts, overdue bills and bills due in the next week.
- Checks zero-income and zero-activity periods, missing weigh-ins, repeated task/routine records, report-length handling, date boundaries, Python compilation, frontend JavaScript/CSS parsing, HTML structure and ZIP integrity.
- Telegram delivery, saved account balances and the actual records on the live Home Assistant installation still require confirmation after installation.


## 3.12.4 — Desktop Overview layout and battery SOC anchor recovery

- Restores a clear desktop hierarchy: Agenda at 50% width on the left; Today’s plate at the top of the right-hand 50%; Financial report and Your fitness share the row beneath the meal; Home Energy spans the full width below. Medium screens stack the right-hand cards, and phones return to a single-column flow.
- Corrects v2's invalid charging-curve seed. A charging voltage below 25.0 V had been clamped to 0% by the chart formula and could be accepted as a low-current anchor. Version 3 requires a low-current anchor to be inside the direction-specific calibrated voltage band and away from clipped endpoints.
- On upgrade, the v3 model replays up to 24 hours of recent signed-current telemetry from the latest valid interior or near-full low-current anchor, requiring matching sensor mapping and quality flags. The supplied report replays from 21.1% at 08:41 to approximately 44.0% at 12:25. If no valid anchor exists, the model waits instead of manufacturing a 0% starting point.
- Retains the 50% reserve and requires two measured reserve-safe cycles before publishing current usable kWh or remaining runtime. The 3.0 kWh setting is a rated-new reference only; present GEL bank capacity remains unverified.
- Uses a confirmed near-full, low-current charge point to re-anchor SOC at a measured cycle start, and re-anchors again when a qualifying reserve-safe cycle yields a measured capacity. This prevents old 250 Ah assumptions from causing SOC drift after the bank's capacity is learned.
- Adds an explicit Below reserve state and warning when the current estimate falls under the configured reserve; because SOC is estimated, the warning tells the user to treat it as a caution and avoid further discharge while charging.
- Updates the daily learning ledger during a model reset so its start SOC is filled when the first valid anchor appears later in the day. Report interpretation text now reflects the v3 model.

### 3.12.4 verification scope

- Replayed the supplied 2,044-row battery report in an isolated SQLite fixture. The history recovery selected the latest valid low-current anchor (21.1% at 08:41), integrated 46 valid intervals from 49 samples and returned approximately 44.0% at the end of the report window.
- Ran the full model-upgrade path against a temporary SQLite database: v2 state was discarded, v3 history reconstruction seeded SOC at approximately 44.0%, capacity remained unverified, and estimated usable kWh/runtime remained null.
- Simulated two independent capacity-learning cycles ending at the 52% discharge-curve point (above the 50% reserve), verified the capacity average unlocks only after both observations, and confirmed SOC re-anchors at the measured endpoint. Re-ran Python compilation, inline JavaScript syntax, CSS parsing, HTML structure/unique-ID checks and package integrity. Visual layout is verified by the authored responsive CSS and mocked layout checks; actual Home Assistant browser rendering and inverter telemetry still need on-device confirmation.
