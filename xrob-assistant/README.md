# XROB Assistant 2.10.1

## 2.10.0 — Premium Overview redesign

- Redesigned the Overview hero, statistic cards and five existing information cards with a unified premium dark-green visual system.
- Improved card hierarchy, borders, spacing, typography, contrast, hover feedback and focus visibility.
- Refined the responsive layout for desktop, tablet and mobile, including a balanced full-width Daily progress section.
- Consolidated the new visual treatment into Overview-scoped CSS; no other application page was intentionally restyled.
- Preserved existing Overview markup, data bindings, API calls, navigation actions and application behavior.
- No database migration or new dependency is required.

## Upgrade

1. Back up `/config/xrob_assistant.db` and the add-on configuration.
2. Replace the add-on source with this release and rebuild/reinstall the add-on image.
3. Restart XROB Assistant and hard-refresh the browser.
4. Keep the existing database; this release does not require a database migration.


## 2.9.0 — Overview, Fitness and Mikasa navigation refinement

- Reorganized the Overview into a deliberate card sequence: Today’s agenda + suggested plate, Fitness + weekly Financials, then full-width Daily progress.
- Added a live weekly financial snapshot to Overview using the existing weekly finance API. If the finance endpoint is temporarily unavailable, the card shows a recoverable empty state and the rest of the dashboard still loads.
- Combined treadmill, gym and weight entry into one unified Fitness logging card with responsive compact form columns.
- Simplified Mikasa’s in-app quick actions and removed Tasks and Shopping shortcuts while retaining those features in their dedicated app pages and preserving old Telegram callback command compatibility.
- Simplified Telegram persistent and inline menus: Today, Tomorrow, Week, Routines, Meals, weight, treadmill, fitness, bills and finance.
- Tightened Meal, Overview and Fitness card spacing with page-scoped responsive CSS.
- Updated all release/version metadata to 2.9.0.

## Upgrade

1. Back up `/config/xrob_assistant.db` and the add-on configuration.
2. Replace the add-on source and rebuild/reinstall the add-on image.
3. Restart XROB Assistant and hard-refresh the browser.
4. Keep the existing database; this release does not require a database migration.

Run regression tests with `python -m unittest discover -s tests -p 'test*.py' -v`.

## Final 2.9.0 UI refinement

- Overview card order is now: agenda + suggested meal, Fitness + Finance, then Daily progress.
- Fitness quick-entry forms (treadmill, gym and weight) share one `Log an activity` card; saved entries remain grouped under `Your records`.
- Meal option cards use tighter spacing and smaller controls while retaining ingredient lists, stock controls, reminder status and edit/delete actions.
- Mikasa's quick-action menus focus on Today/Tomorrow/Week, Routines, Meals, Fitness, Money and Mikasa; Tasks and Shopping are removed from the assistant menus while their dedicated app pages remain available.
- Added regression assertions for Overview card order, Fitness form grouping, page structure and compact meal card styling.

Verification in this build environment: 115 automated tests pass; Python/JavaScript/YAML validation, CSS parsing, HTML structure, CSP hash, API health and finance weekly summary checks pass. Interactive Chromium navigation was blocked by the environment's browser policy, so a live rendered-browser sign-off remains to be completed after installation.


## 2.9.1 routine-group fix

- Home Assistant action fields are enabled only for Mikasa routines.
- Personal routines discard hidden/stale Home Assistant fields on create and edit.
- The backend rejects manual Home Assistant execution for personal routines.
- The due-time scheduler queries Mikasa routines only.

- One-time database cleanup removes stale Home Assistant actions from personal routines while preserving routine records and completion history.

## 2.10.1 — Overview stability and Financials account balances

- Consolidated the Overview page layout into one scoped design pass with consistent compact spacing, responsive breakpoints, stable grid sizing, and safer overflow handling.
- Added a live account-balance section to Financials showing every active account, its type, individual balance, and the combined active-account total.
- Reused the existing `/api/finance/accounts` balance calculation; no schema change or migration is required.
- Account-balance loading is isolated from weekly reports, transactions, and recurring entries so a failed account request does not break the Financials page.
- Refined Financials card hierarchy, spacing, responsive layouts, and keyboard focus visibility.
- Other application pages and existing integrations are unchanged.
