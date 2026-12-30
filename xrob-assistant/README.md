# XROB Assistant 3.9.20

A local-first Home Assistant add-on for planning, routines, meals, fitness, bills,
financial tracking, home-energy monitoring, Telegram and the dedicated Mikasa assistant.

## Installation

1. Copy this add-on folder into your Home Assistant add-ons directory.
2. Refresh the local add-on store and install **XROB Assistant**.
3. Configure the login credentials, timezone and optional Telegram settings.
4. Start the add-on and open its web interface on port `8090`.

## Data and backups

Application data is stored in `/config`. Existing databases are kept in place; this
release does not require a schema migration. Automatic database backups retain the
three newest verified snapshots by default. The `backup_retention` option can be
configured from 3 to 60. An unverified backup never triggers deletion of older copies.

## Premium interface update in 3.9.15

The existing single-file dashboard now includes restrained card hover lighting, tactile
button and tab feedback, staggered workspace transitions, softer dialog/toast motion,
and loading skeleton shimmer. Pointer effects are enabled only for fine pointers, and
all new motion respects the operating system reduced-motion preference. No frontend
libraries or additional runtime dependencies are required.

## Runtime

The add-on supports `amd64` and `aarch64`. The web dashboard is served locally by the add-on. The HTML page shell loads ordered local CSS modules and a small reusable JavaScript UI kit; the existing application controller remains bundled with the page to preserve its established runtime behavior.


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

- Moves the existing CSS out of `index.html` into ordered stylesheet modules. The
  historical rule order is preserved to avoid changing the established layouts while
  creating a clear migration path away from legacy overrides.
- Adds shared design tokens for spacing, card geometry, controls, surfaces and motion.
- Adds a dependency-free `XrobUI` component kit with reusable cards, stats and empty
  states. Overview/Fitness/Energy stats, Financials stats and meal recipe cards now use
  the shared renderers.
- Adds dedicated visual regression snapshots and Playwright tests for desktop, tablet
  and mobile component layouts. Tests are development-only; production dependencies
  and the add-on runtime remain unchanged.
- Refreshes Mikasa's persona and common reply libraries: shorter, more conversational
  messages, more varied openings, occasional low-pressure flirting, fewer repetitive
  pet names/emojis, and context-sensitive warmth. Factual records, action confirmations,
  privacy boundaries and English-only behavior remain unchanged.
- Bumps the bundled Mikasa persona to 12.5.0 and persona engine to 1.5.0.

### Frontend module order

1. `rootfs/www/css/00-foundation.css`
2. `rootfs/www/css/10-workspaces.css`
3. `rootfs/www/css/20-experience.css`
4. `rootfs/www/css/30-layout-overrides.css`
5. `rootfs/www/css/31-layout-overrides-continued.css`
6. `rootfs/www/css/32-layout-overrides-continued.css`
7. `rootfs/www/css/33-layout-overrides-continued.css`
8. `rootfs/www/css/34-layout-overrides-final.css`
9. `rootfs/www/css/40-design-tokens.css`
10. `rootfs/www/css/50-components.css`

The historical override layer is split into five ordered files to keep each module smaller
without changing the established CSS cascade. New components should use the design tokens
and `XrobUI` instead of appending another global override.

### Development checks

Install `requirements-dev.txt`, install the matching Playwright Chromium browser, then run `pytest -q`. Update reviewed screenshot baselines with `UPDATE_VISUAL=1 pytest -q tests/visual/test_visual_regression.py`. The visual suite uses static demo data and does not connect to Home Assistant or write to application databases.
