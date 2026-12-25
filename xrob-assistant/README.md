# XROB Assistant 3.0.4 — iPhone NFC, hourly solar forecast and adaptive energy estimates

## Release highlights

- Expands the main application pages to use the full available dashboard width, including Bills, Financials, Meals, Fitness and Settings.
- Reorganizes Financials around the selected week, account balances, one **Analysis** card with **Basic** and **Weekly** views, bills due, transactions and recurring entries.
- Removes the Monthly financial insights panel and the separate Weekly cash flow chart from the dashboard. The saved transaction ledger, weekly overview, exports, recurring entries and Mikasa's finance-aware answers remain available.
- Reworks Bills into a full-width workspace with balanced summary cards and a contained, scrollable bill list.
- Improves Meals layout density, responsive planner columns, meal-card ingredient overflow and independent scroll areas for recipes, the two-week plan and shopping list.
- Replaces the Fitness, Financials and Settings navigation glyphs with sport, dollar and adjustment controls icons. Mikasa's navigation icon now uses the same profile photo as the rest of the app and Telegram-synchronized avatar surfaces.
- Groups Settings into five collapsed categories: Activity & meal settings, Financial setup, Assistant preferences, Energy & solar setup, and iPhone NFC shortcuts. Existing control IDs and backend handlers are preserved.
- Adds consistent contained scrolling for long record lists and expandable data inside relevant cards across the app.
- Adds **Groceries** as a separate expense category, with grocery/supermarket quick-entry phrases mapped ahead of generic Shopping. Existing saved category values remain editable.
- Adds a seven-day **Monday–Sunday income vs expenses** comparison to Basic Analysis. Each day is included even when it has no transactions; bars and net figures come from the selected week's actual ledger entries.
- Adds Telegram **Snooze** and **Tomorrow** actions to Prepare Meals reminders. Snooze remains quiet for the current empty-stock cycle and reactivates only after stock is replenished and runs out again; Tomorrow moves only the reminder date.
- Pre-fills an editable Mikasa Telegram message suggestion when a Home Assistant action and entity are selected. User-edited text is preserved and the message remains optional.
- Improves page-wide card spacing, panel gaps, responsive wrapping and daily chart layout to keep controls and long content aligned across desktop and mobile.
- Retains the existing FastAPI endpoints, SQLite schema, authentication, Telegram integration, meal scheduling rules, bill/ledger synchronization, Home Assistant actions, Mikasa memories, automatic backups and diagnostics.

## Finance behaviour

The Basic analysis view summarizes selected-week income, expenses, net result, savings rate and spending by category. The Weekly view compares the selected week with the previous week and shows recent weekly totals. Both views use saved transactions; transfers are excluded from income/expense totals by the existing finance summary endpoint. The analysis is a ledger summary, not bank connectivity or financial advice.

The monthly finance analytics API is retained for the built-in Mikasa finance commands and existing data consumers, but the monthly insights dashboard card is removed. No database migration is required.

## Installation

Back up `/config` before upgrading. Replace the add-on source with this release, rebuild/reinstall and restart. Existing login credentials, SQLite data, finance accounts, bills, meal plans, photos and Telegram configuration remain in `/config`.

## Verification

Run:

```bash
python -m unittest discover -s tests -p 'test*.py' -v
python -m py_compile rootfs/main.py rootfs/mikasa_persona.py
```

The release tests validate the unified HTML/JavaScript entry point, CSP hash generation, full-width pages, Groceries categorization, the Monday–Sunday daily income/expense chart, the Basic/Weekly finance analysis, Telegram meal reminder actions, editable Mikasa message suggestions, responsive card spacing, scroll containment, API behavior and existing regression paths.

See [GITHUB_CHANGE_REPORT_3.0.2.md](GITHUB_CHANGE_REPORT_3.0.2.md) for the exact relative-path change report and [FEATURE_ROADMAP_3.0.1.md](FEATURE_ROADMAP_3.0.1.md) for the prioritized future-feature backlog.


## 3.0.2 additions

- Added an ingredient inventory manager on Meals with optional compressed photos, kcal basis, quantity remaining, quick-use deductions and low/empty stock states.
- Added scheduled evening recap and weekly productivity review preferences, plus Planner preview cards. Both scheduled messages are opt-in and use the add-on timezone.
- Removed duplicate treadmill/weight routine lines from the shared agenda when the real fitness record is present.
- Simplified Mikasa's daily recap wording and added a small, readable emoji-led summary.
- Existing recipe data, meal history and finance/fitness records are retained. The ingredient inventory table is created additively by the normal database initialization; no manual migration is required.


## 3.0.2 kitchen inventory and planner reviews

Mikasa persona: `12.2.0`.

- Ingredient manager supports an optional compressed image, kcal per 100 g / 100 ml / item, quantity left in g / kg / ml / l / pieces, remaining-calorie estimates when units are compatible, low-stock flags and atomic quantity deductions.
- Weekly productivity and evening recap are available as Planner previews and optional scheduled Telegram messages. Morning briefing remains unchanged.
- Agenda output suppresses duplicate treadmill and weigh-in routine reminders when the actual activity record exists. Mikasa's agenda and check-in wording is shorter, emoji-led and easier to scan.
- The `meal_ingredients` table is created additively during database initialization; there is no manual database migration and existing meal/recipe history is unchanged.


## 3.0.3 — Home Assistant energy and NFC

- Adds a dedicated Home Assistant & Solar page with live power/battery readings, daily energy estimates, a 14-day history chart, editable sensor mappings and local trend analysis.
- Stores the source entity ID with each power sample and skips integration across a sensor remap, so changing sensor mappings cannot mix readings from two devices.
- Ignores malformed NFC scan events without restarting the Home Assistant WebSocket listener.
- Reads Home Assistant sensor states through the add-on Supervisor proxy; no long-lived token or cloud AI is required.
- Samples numeric HA sensors every five minutes and integrates power readings into estimated kWh with trapezoidal integration. Estimates are clearly labeled and only begin after the add-on starts collecting samples.
- Auto-suggests likely PV, house-load, grid, battery SOC, battery voltage/current and daily energy sensors; every mapping remains editable.
- Adds an optional NFC tag ID to each routine. The add-on subscribes to Home Assistant's `tag_scanned` WebSocket event; a linked tag completes its routine once per local day and records the source as NFC.
- Adds recent/unassigned scan history and a “Use latest scan” action in the routine editor. Ordinary manual completion remains available.
- Uses an additive `nfc_tag_id` routine column and two additive HA telemetry tables; existing routine logs, user data and previous sensor history are not rewritten.

### Energy estimates and accuracy

Daily PV/load/grid totals are locally integrated from sampled power readings. The estimate uses the trapezoidal rule and does not interpolate across gaps longer than 15 minutes or across midnight. Integration is reset when a mapped sensor entity changes, so values from separate devices are never combined. XROB starts collecting local samples after installation; it does not backfill historical Home Assistant Recorder data. Useful comparisons become available as several days of samples accumulate. It is not an official utility meter reading. If a daily kWh sensor is mapped, its current value is used for the matching headline total. Historical daily bars remain based on locally sampled power data. Battery runtime is approximate and depends on the editable usable-capacity field and reserve. The initial 3.0 kWh usable-capacity / 50% minimum-SOC defaults are a starting estimate for the configured 24 V, 250 Ah battery bank (about 6 kWh nominal with a 50% discharge limit); confirm these values against the inverter/BMS readings and adjust them in Sensor setup.

### NFC setup — superseded in 3.0.4

The original 3.0.3 Home Assistant `tag_scanned` implementation is not the routine-check workflow in 3.0.4. Use the iPhone-native Apple Shortcuts NFC personal automation described in the 3.0.4 section below. The iPhone scans the physical tag and Shortcuts sends a signed request directly to XROB; no Home Assistant tag registration or HA tag event is required.

### Verification

```bash
python -m unittest discover -s tests -p 'test*.py' -v
python -m py_compile rootfs/main.py rootfs/mikasa_persona.py
```


## 3.0.4 — iPhone-native NFC, solar forecast and overview improvements

- Replaces the Home Assistant `tag_scanned` routine workflow with **iPhone-native Apple Shortcuts NFC personal automations**. The iPhone scans the physical NFC tag; the Shortcut makes a signed HTTPS/HTTP POST to XROB. The XROB flow does not depend on Home Assistant tag events.
- Each routine can be enabled with an optional iPhone NFC label. The routine card can copy the exact JSON body for the Shortcuts `Get Contents of URL` action. A private XROB token is stored in app settings and can be rotated; old Shortcuts must be updated after rotation.
- Moves sensor mapping, battery reserve/capacity, PV capacity, panel tilt/azimuth, performance ratio and location settings into the closed-by-default **Energy & Solar** Settings category. The Energy page now focuses on live data, forecasts, trends and measured-vs-predicted accuracy.
- Adds hourly tomorrow forecasts using Open-Meteo `global_tilted_irradiance`, cloud cover and temperature, with estimated average PV power (kW) and energy per hour (kWh). The default array capacity is 2.32 kWp (four 580 W panels); verify it and the panel orientation in Settings.
- Compares each completed forecast hour with locally sampled PV energy only when the hour is near-complete (at least 10 valid readings, at least 50 minutes of coverage, and readings close to both hour boundaries). This prevents a short partial hour from being compared with a full-hour forecast. The system updates a conservative per-cloud-band correction factor over time and shows verified hourly count, daily predicted-vs-actual totals and mean absolute error. This is statistical calibration, not a guarantee of forecast accuracy.
- Adds an Energy snapshot card to Overview and makes active Prepare Meals reminders (including future-dated reminders) visible there with Snooze and Tomorrow actions.
- Moves Ingredient Manager directly above Shopping List and applies another consistent responsive spacing, typography, numeric alignment and scroll-containment pass across the app.

### iPhone NFC setup

1. In XROB, open Settings → iPhone NFC shortcuts and copy the endpoint and private token.
2. On iPhone, open Shortcuts → Automation → New Personal Automation → NFC; scan the physical sticker and create the personal automation.
3. Add **Get Contents of URL**, use the XROB endpoint, set POST, and add `Content-Type: application/json` and `X-XROB-NFC-Token` headers. Use the routine card's **Copy Shortcut body** JSON as the request body.
4. Save the automation. Create one automation per physical tag/routine pair. iPhone NFC is handled by Shortcuts; no Home Assistant tag registration is required.

### Solar forecast and learning

Open-Meteo provides hourly tilted-plane irradiance, cloud-cover and temperature data. Configure the real PV array capacity, tilt, azimuth and location in Settings. Azimuth follows the Open-Meteo convention: 0° north, 90° east, 180° south and 270° west. The default Oujda location and 2.32 kWp array are starting values, not a verified inverter configuration.

Forecast power is estimated as average hourly PV power from irradiance × configured array capacity × performance ratio, with a conservative temperature factor and the learned cloud-band correction. One hourly average kW value corresponds to that hour's estimated kWh. Local learning only updates when the hour has near-complete PV sample coverage; short gaps are normalized conservatively and missing hours are not interpreted as zero production. Historical samples begin after installation; the app does not import older Recorder history.

Open-Meteo's free API is for non-commercial use and subject to fair-use limits. The dashboard credits Open-Meteo. Commercial use requires a separate licensing arrangement. See the official [Open-Meteo API documentation](https://open-meteo.com/en/docs) and [terms](https://open-meteo.com/en/terms).

No existing finance, meals, fitness, routines, ingredient inventory, or Mikasa user records are intentionally reset. Database changes are additive; back up `/config` before replacing the add-on and rebuilding.
