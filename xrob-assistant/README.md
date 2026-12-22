# XROB Assistant 2.6.0

## 2.6.0 — weekly finance, automatic ledger transactions and deeper local Mikasa analysis

### Financials
- Replaced the month selector with a Monday–Sunday weekly view and previous/next week navigation.
- Added an eight-week cash-flow history and a focused list of unpaid Financials-visible bills due in the selected week.
- Added recurring automatic transactions for income, expenses and transfers (weekly, every two weeks, monthly, quarterly or yearly).
- Automatic transactions create local XROB ledger entries only. They do not connect to bank accounts, initiate payments or move real money.
- Recurring occurrences use a unique template/date key and an atomic scheduler to prevent duplicate entries after restarts or overlapping worker runs.
- Pausing, editing or deleting a schedule never deletes transactions already recorded. Deleting a schedule preserves its historical ledger entries.
- Kept the existing weekly Telegram financial report schedule and CSV export, updated the export to the selected week.

### Mikasa built-in intelligence
- Expanded local conversational memory to 1,000 entries and 2,000 characters per entry.
- Added paginated memory retrieval and relevance-ranked memory selection for ordinary questions, greetings and coaching context.
- Added local 7-, 30- and 90-day analysis covering treadmill, gym, weight records, completed tasks, routines, finance transactions and overdue items.
- Added `/analyse` and the Personal Data Analysis panel in the Mikasa memory workspace.
- No Ollama, local model server, external generative model or cloud AI dependency was added. Analytics are calculated deterministically from saved XROB records; unknown or missing data is not estimated.


### 2.6.0 visual QA and polish
- Fixed the empty weekly cash-flow chart so its empty-state message spans the chart instead of occupying a single grid column and reserving unused chart height.
- Reduced the floating Mikasa shortcut to a compact avatar button; its label expands on desktop hover so it obscures less page content.
- Ran the complete dashboard in headless Chromium against an in-process FastAPI test server at 1440px desktop, 820px tablet and 390px mobile widths. All 10 pages loaded without horizontal overflow, browser console errors, failed requests or HTTP errors.
- Exercised the Add transaction and Add automatic transaction dialogs and Mikasa Memory tab in the browser.
- Final automated suite: 84 tests passed; the health endpoint returned HTTP 200 and reported version 2.6.0 with a connected SQLite database.

### Compatibility and safety
- Additive SQLite migration adds recurring schedule storage and nullable transaction source fields; existing records remain intact.
- Existing month-based finance API remains available for compatibility; the Financials page now uses weekly endpoints.
- CSV formula-injection protection is retained.
- Accounts used by recurring schedules cannot be archived/deleted until those schedules are paused or removed.
- User-facing labels make it explicit that automatic transactions record ledger entries only.

### Verification
- The release includes tests for recurring date calculations, idempotent posting, generated-transaction retention, weekly overview boundaries, memory pagination/relevance and the Mikasa analysis API.
- Python, JavaScript, HTML, CSS and YAML validation plus isolated database/API smoke checks are performed before packaging.
- A live Home Assistant browser session, live Telegram delivery and external bank behavior are not available in the build environment and are not claimed as tested.
