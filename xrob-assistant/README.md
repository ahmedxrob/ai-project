# XROB Assistant 3.7.0

## 3.7.0 — runtime reliability, diagnostics and form consistency

This release builds on 3.6.1 and keeps the existing local-first planner, routines, meals, fitness, bills, finances, Mikasa, Telegram and Home Assistant energy behavior. No database schema migration is introduced.

### Runtime reliability

- Supervises background jobs and restarts workers when they fail or stop sending heartbeats.
- Records each worker's phase, heartbeat age, last successful cycle, last error and restart count.
- Heartbeats continue during scheduled idle periods, avoiding false stuck-worker alarms.
- Adds a periodic SQLite-connectivity and storage-capacity monitor with state-change events and low-storage alerts.
- Runs automatic database snapshots off the async event loop so a large backup cannot freeze API requests.

### Diagnostics and error reporting

- Adds SQLite connection and integrity-check timings, database/WAL/SHM sizes, storage capacity and free-space percentage.
- Adds request correlation IDs to unexpected HTTP errors and structured runtime logs.
- Keeps browser errors and Python tracebacks redacted before they are persisted or sent to notifications.
- Preserves previous health and diagnostics API fields while adding new detail fields.

### User interface

- Moves page and modal form-field labels above their controls with consistent left alignment and spacing.
- Preserves inline checkbox/toggle rows, shopping-list rows, metric labels and the single-file HTML/CSS frontend.
- Extends the System Health & Backups view with worker and SQLite/storage telemetry.

### Verification

Run `pytest -q`. The suite includes real Chromium browser tests powered by Playwright; install its development dependency with `pip install -r requirements-dev.txt`, then install Chromium using `python -m playwright install chromium` (or use a system Chromium executable). The add-on runtime dependencies remain unchanged.

See `GITHUB_CHANGE_REPORT_3.7.0.md` for exact modified, added, removed, inspected and unchanged paths. Historical reports for 3.4.11, 3.5.0, 3.5.1 and 3.6.1 are retained.
