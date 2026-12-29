# XROB Assistant 3.9.17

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

The add-on supports `amd64` and `aarch64`. The web dashboard is served locally by
the add-on; the frontend remains a single HTML file with inline CSS and JavaScript.


## 3.9.15 visual and energy-flow update

The utility-grid sensor uses the confirmed sign convention for this installation: negative watts mean importing from the grid, positive watts mean exporting to it. The live power-flow animation reverses with that direction. Large desktop workspaces use a wider responsive canvas, and each workspace receives a coordinated accent color while preserving semantic status colors.


## 3.9.15 energy flow and responsive visual update

- Grid power sign convention for this installation: negative watts mean grid import (utility to inverter); positive watts mean grid export (inverter to utility). The live path animates in the corresponding direction on desktop and mobile. Readings within ±5 W remain in standby, and stale/unverified readings remain paused.
- Large workspaces use a responsive wide canvas up to 2280 px, expanding to 2440 px on ultrawide displays. The full content area remains fluid on smaller screens.
- Workspaces use coordinated teal, blue, rose, amber, coral, violet, sky and lilac accents. Overview cards retain distinct nutrition, finance, fitness, agenda and energy identities; success/warning/error colors remain semantic.
- The installed web-app theme color matches the dark green application background.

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
