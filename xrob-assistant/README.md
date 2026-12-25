# XROB Assistant 3.0.5

A local-first Home Assistant add-on for personal planning, routines, meals, fitness, bills, finance tracking, solar-energy monitoring and the Mikasa Telegram companion.

## 3.0.5 release changes

- **Mikasa simplified:** removed the unused saved-app-data drawer, personal-memory interface and legacy tab handler. The page now focuses on Chat & quick actions, local progress analysis, and Activity & exports. The redundant “Open full Mikasa workspace” popup link is removed.
- **Legacy data safety:** the historical `mikasa_memory` SQLite table is retained only so existing databases open without destructive migration. Mikasa no longer stores, retrieves, displays or exports a separate personal-memory list. Existing rows are left untouched.
- **App guide rebuilt:** App Info contains 12 collapsed, Settings-style sections explaining what each page does, where its data comes from, and the rules behind its actions.
- **Overview simplified:** the daily agenda remains the single place for meal-preparation reminders and their Snooze/Tomorrow actions. The duplicate Meals to Prepare card is removed. It is replaced by **This week’s transactions**, showing at most two rows before scrolling, and the solar card now focuses on **Tomorrow’s forecast**.
- **Thursday-first finance week:** the default Financials period runs Thursday through Wednesday. Daily income-versus-expense bars and the weekly ledger use that same seven-day order; the visible toolbar label now matches the actual date calculations.
- **NFC is iPhone-native:** routine completion uses an iPhone Shortcuts NFC personal automation that sends a signed request to XROB. The Home Assistant `tag_scanned` listener and its old routine-scanning endpoints have been removed. A routine card’s **Copy iPhone setup** action copies the routine-specific URL, method, security header and JSON body. The private token is not returned by normal settings/status requests; it is only included after the user explicitly requests the copy action. Rotating the token invalidates existing Shortcut setups.
- **Energy page stays focused:** live Home Assistant readings, tomorrow’s hourly solar forecast, forecast accuracy and expandable local history are the main content. Sensor mappings and technical settings remain inside collapsed Settings categories.
- **UI/code cleanup:** removed stale JavaScript handlers, retired memory CSS, and unused NFC event code; kept the existing data model and current app pages intact.

## Main app areas

- **Overview:** today's agenda, meal, finance, fitness, weekly transactions, tomorrow's solar forecast and daily progress.
- **Planner:** calendar, tasks, events, productivity previews, evening recap and optional scheduled Telegram summaries.
- **Routines:** personal and Mikasa routines, due dates, late reminders, skip/tomorrow actions, completion history, optional Home Assistant actions and optional iPhone NFC.
- **Meals:** meal choices, two-week plan, ready-plate stock, ingredient inventory with optional pictures and kcal basis, plus a separate shopping checklist.
- **Fitness:** treadmill sessions, weight history, gym workouts and weekly trends.
- **Bills:** due dates, payment state, reminders and optional synchronization with the finance ledger.
- **Financials:** Thursday–Wednesday income, expense and transfer ledger, account balances, category analysis, bills, recurring local ledger entries and CSV export. XROB does not connect to a bank or move money.
- **Energy:** Home Assistant sensor readings, hourly Open-Meteo solar forecast, measured-versus-predicted history and local calibration.
- **Mikasa:** deterministic local intent routing, chat, supported app actions, saved-record analysis and activity exports. No paid cloud model is required.
- **Settings:** collapsed categories for app preferences, finance, Mikasa, Home Energy and iPhone NFC.
- **App guide:** expandable explanations of each page and its operational rules.

## iPhone NFC setup

1. Edit a routine in XROB, enter a short **iPhone NFC label**, and save it.
2. Tap **📱 Copy iPhone setup** on that routine card.
3. On iPhone, open **Shortcuts → Automation → NFC**, scan the physical sticker, and add **Get Contents of URL**.
4. Set the method to `POST`, then paste the copied URL, security header and JSON request body into their matching fields. Save the automation. Create one personal automation per tag/routine pair.

This is native iPhone NFC through Shortcuts, not Home Assistant tag scanning. iOS does not let a website silently create a personal automation; the one-time Shortcuts setup must be completed on the iPhone. The routine can still be completed manually in XROB. If the security token is rotated, copy the setup again for each affected automation.

## Energy estimates and learning

Energy sensor mapping is in **Settings → Home Energy**. Map the actual PV power, household load, grid and battery entities, then verify the panel capacity, tilt, azimuth and reserve settings. XROB samples Home Assistant states locally and integrates power into estimated kWh. It starts collecting local history after installation and does not pretend to backfill older Recorder data.

Tomorrow's forecast uses hourly tilted-plane irradiance, cloud cover and temperature from Open-Meteo, together with the configured array size and panel geometry. When a forecast hour has near-complete real PV sample coverage, XROB compares predicted energy with measured energy and slowly adjusts a correction factor. This is local statistical calibration, not a guarantee of accurate weather or inverter output. Open-Meteo's free API has non-commercial-use and fair-use conditions; attribution is shown in the dashboard. See the [Open-Meteo documentation](https://open-meteo.com/en/docs) and [terms](https://open-meteo.com/en/terms).

## Installation and data safety

Back up `/config` before upgrading. Replace the add-on source with this release, rebuild/reinstall it, and restart the add-on. The SQLite database, credentials, photos, meal history, finance data, routines, fitness records and Telegram configuration are stored under `/config` and are not intentionally reset by this release. No manual database migration is required.

## Verification

Run from the project root:

```bash
python -m unittest discover -s tests -v
python -m compileall -q rootfs tests
```

The 3.0.5 regression suite covers app page structure, Thursday–Wednesday finance dates, seven-day analysis order, the compact Overview transaction card, meal reminders in the agenda, NFC token privacy and signed iPhone routine completion, removal of the old Home Assistant tag-event path, App Info sections, sensor and forecast calculations, and existing finance, meal, routine, Telegram and backup behavior.

Static release checks also verify the single inline JavaScript bundle, JavaScript syntax, content-security-policy hash generation, unique HTML IDs, collapsed Settings/App Guide sections, version consistency and ZIP integrity. A live Home Assistant deployment, actual inverter and physical iPhone NFC scan still need to be checked on the target devices after installation.
