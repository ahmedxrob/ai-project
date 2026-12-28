# XROB Assistant 3.8.0

## 3.8.0 — unified navigation and workspace design system

This release builds on 3.7.0. It preserves the existing local-first planner, routines, meals, fitness, bills, finances, Mikasa, Telegram and Home Assistant energy behavior. No database schema migration is introduced.

### Navigation redesign

- Moves the ten page destinations into a shared topbar instead of a tall left rail or fixed bottom dock.
- Keeps every page name visible on desktop, tablet and mobile; mobile uses a compact two-row, five-column topbar.
- Makes the topbar sticky at the top, with a clear active state and keyboard navigation matching its horizontal/compact layout.
- Preserves the existing page IDs, `navigate(page)` handler, click targets, and page-specific load actions.

### Unified visual system

- Defines one shared color, surface, border, radius and spacing token palette for every workspace.
- Aligns page headings, section headings, panels, KPI cards, form controls, buttons, pills and status colors.
- Normalizes card borders, radii, surfaces and shadows without replacing specialized energy-flow, calendar, meal-planner or chart layouts.
- Adds responsive spacing and component sizing for desktop, tablet, mobile and narrow phones.
- Keeps form labels above fields and preserves checkbox, switch and shopping-row interactions.

### Reliability retained from 3.7.0

- Keeps worker heartbeats, stuck-worker recovery, request correlation IDs, SQLite/storage diagnostics, browser error reporting and the existing health endpoints.
- Keeps the single-file HTML/CSS/JavaScript frontend and production `rootfs/requirements.txt` unchanged.

### Verification

Run `pytest -q`. The suite includes real Chromium tests for page navigation, topbar position, all ten labels, mobile layout, keyboard navigation, form layout and horizontal overflow. Browser tests use the app's real frontend with deterministic mocked API responses; the backend regression suite runs separately. Install development tools with `pip install -r requirements-dev.txt`, then install Chromium using `python -m playwright install chromium` (or use a system Chromium executable).

See `GITHUB_CHANGE_REPORT_3.8.0.md` for exact modified, added, removed, inspected and unchanged paths. Historical reports are retained.
