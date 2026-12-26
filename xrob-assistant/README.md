# XROB Assistant 3.0.8

A local-first Home Assistant add-on for personal planning, routines, meals, fitness, bills, finance tracking, solar-energy monitoring and the Mikasa Telegram companion.

## 3.0.6 release changes

- **Fixed the Energy overview database error:** the live database stores each forecast hour as `predicted_kwh`; the overview now selects that existing field and aliases it as the one-hour average `predicted_kw`. This avoids querying a column that was never part of the schema and requires no database reset or migration.
- **Overview simplified:** removed the duplicate “This week’s transactions” card. Transactions now appear in Financials only; the Overview remains focused on the agenda, daily summaries and tomorrow's solar forecast.
- **Finance transaction list compacted:** the Financials transaction viewport is sized for two entries at a time, with a contained scrollbar for older entries. Each row is height-limited and long descriptions are ellipsized rather than expanding the card.
- **iPhone NFC setup simplified:** each linked routine now has a **Copy scan URL** action. The URL is a routine-scoped HMAC capability link. On iPhone, create a Shortcuts NFC personal automation, add **Get Contents of URL**, and paste the single copied URL. Leave the action on its default GET method; no token header or JSON body is required.
- **Ingress-aware NFC links:** link generation uses Starlette's route URL builder so the copied URL preserves the Home Assistant add-on ingress root path as well as direct-port access.
- **NFC key rotation copy fixed:** rotation messaging now correctly explains that previously copied URLs stop working and must be recopied; it no longer refers to updating a request header.
- **Shared layout polish:** applied consistent page width, responsive spacing tokens and card rhythm to direct page panels while retaining each page's existing responsive layout and contained scrolling.

## Main app areas

- **Overview:** today's agenda, concise meal/fitness/finance summaries, tomorrow's solar forecast and daily progress. The detailed transaction history is not duplicated here.
- **Planner:** calendar, tasks, events, productivity previews, evening recap and optional scheduled Telegram summaries.
- **Routines:** personal and Mikasa routines, due dates, late reminders, skip/tomorrow actions, completion history, optional Home Assistant actions and optional iPhone NFC.
- **Meals:** meal choices, two-week plan, ready-plate stock, ingredient inventory with optional pictures and kcal basis, plus a separate shopping checklist.
- **Fitness:** treadmill sessions, weight history, gym workouts and weekly trends.
- **Bills:** due dates, payment state, reminders and optional synchronization with the finance ledger.
- **Financials:** Thursday–Wednesday income, expense and transfer ledger, account balances, category analysis, bills, recurring local ledger entries and CSV export. The transaction list displays two rows at a time and scrolls internally. XROB does not connect to a bank or move money.
- **Energy:** Home Assistant sensor readings, hourly Open-Meteo solar forecast, measured-versus-predicted history and local calibration.
- **Mikasa:** deterministic local intent routing, chat, supported app actions, saved-record analysis and activity exports. No paid cloud model is required.
- **Settings:** collapsed categories for app preferences, finance, Mikasa, Home Energy and iPhone NFC.
- **App guide:** expandable explanations of each page and its operational rules.

## iPhone NFC setup

1. In XROB → **Routines**, edit a routine, enter a short **iPhone NFC label**, and save it.
2. Tap **📱 Copy scan URL** on that routine card.
3. On iPhone, open **Shortcuts → Automation → NFC**, scan the physical sticker, and add **Get Contents of URL**.
4. Paste the copied URL into the URL field. Leave the method as its default **GET**. No custom header or request body is needed.
5. Save the automation. Repeat for each routine/sticker pair.

XROB signs the URL for one routine and checks the signature before completing it. Scans are idempotent for the local day. The URL acts like a private key: do not share it. Rotating the NFC key invalidates all previously copied scan URLs, which must then be copied again. Manual routine completion remains available. This is native iPhone NFC through Shortcuts, not Home Assistant tag scanning; iOS requires the personal automation to be created on the iPhone.

## Energy estimates and learning

Energy sensor mapping is in **Settings → Energy & Solar**. Map the actual PV power, household load, grid and battery entities, then verify panel capacity, tilt, azimuth and reserve settings. XROB samples Home Assistant states locally and integrates power into estimated kWh. It starts collecting local history after installation and does not pretend to backfill older Recorder data.

Tomorrow's forecast uses hourly tilted-plane irradiance, cloud cover and temperature from Open-Meteo, together with the configured array size and panel geometry. When a forecast hour has near-complete real PV sample coverage, XROB compares predicted energy with measured energy and slowly adjusts a correction factor. This is local statistical calibration, not a guarantee of accurate weather or inverter output. Open-Meteo's free API has non-commercial-use and fair-use conditions; attribution is shown in the dashboard. See the [Open-Meteo documentation](https://open-meteo.com/en/docs) and [terms](https://open-meteo.com/en/terms).

## Installation and data safety

Back up `/config` before upgrading. Replace the add-on source with this release, rebuild/reinstall it, and restart the add-on. The SQLite database, credentials, photos, meal history, finance data, routines, fitness records and Telegram configuration are stored under `/config` and are not intentionally reset by this release. No manual database migration is required.

## Verification

Run from the project root:

```bash
python -m unittest discover -s tests -v
python -m compileall -q rootfs tests
```

Targeted 3.0.6 verification covers the existing forecast schema (without a `predicted_kw` column), Energy overview response, removal of the Overview transactions card, the two-row Finance viewport, signed iPhone NFC completion, duplicate-scan behavior, key rotation and Home Assistant ingress URL preservation. Five finance-category regression checks and 65 Overview/Energy/NFC/UI regression checks pass. Broader legacy tests are present; in this environment, the complete test runner printed all test outcomes but did not exit cleanly, so a clean full-suite shutdown remains unverified.

Static release checks also verify the inline JavaScript bundle, Python compilation, unique HTML IDs, version consistency, and archive integrity. A live Home Assistant deployment, actual inverter and physical iPhone NFC scan still need to be checked on the target devices after installation.


## 3.0.8 Planner and Overview improvements

- Removed the duplicate legacy Planner calendar renderer that shadowed the compact `+N` overflow display.
- Calendar month data now covers all 42 visible grid dates, including adjacent-month spillover days.
- Added date-specific income/expense transactions and routine completion history with source labels (You, Mikasa, iPhone NFC, Home Assistant).
- Added stable transaction-time ordering to Planner entries.
- Rebuilt Overview into a responsive three-column card grid with a full-width agenda and consistent card spacing.
- Solar Overview now shows expected daily energy, PV array capacity, strongest production hour/time, cloud cover and daylight-hour context instead of the unhelpful forecast-row count.
- Kept the 3.0.6 Energy SQL compatibility fix and existing database structures intact.
