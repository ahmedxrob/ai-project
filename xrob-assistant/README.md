# XROB Assistant

## Release 1.5.35 — meal scheduling guard, Mikasa variation and reliability fixes

- **Outside meals:** automatic meal generation now enforces a maximum of one automatically scheduled Outside plate per Monday–Sunday week. The scheduler checks all existing pending/eaten Outside entries before adding another automatic plate.
- **Manual choices stay yours:** manually selecting Outside meals is unrestricted. A previously scheduled automatic plate is preserved alongside manual extras; the automatic planner simply stops adding further Outside plates that week. Older weeks are repaired by pruning excess automatic pending reservations, without deleting eaten history, manual choices or legacy unclassified rows.
- **Accurate meal overview:** the Meals page now reports planned plus eaten Outside plates for the current week and explains the automatic/manual distinction.
- **Mikasa variety:** the agenda opening and closing libraries are expanded, and the response selector remembers the last three variants per reply type in SQLite across restarts. Existing response-history data migrates in place.
- **Natural confirmations:** `Yea`, `Yeah`, `Yep` and `Yup` are accepted as affirmative replies in the relevant meal and confirmation flows, reducing avoidable unmatched-message entries.
- **Agenda dates:** items displayed under TOMORROW now say “Due tomorrow” instead of “Due today.”
- **Port consistency:** the add-on dashboard/API, Home Assistant companion integration default and setup instructions now consistently use port **8088**, matching the requested `webui: "http://[HOST]:[PORT:8088]"` configuration.
- No database reset is required. The new schema change only adds a short variant-history column; existing saved records and manual meals are preserved.
- **Upgrade:** back up the add-on configuration, refresh the local add-on repository, install **1.5.35**, and restart XROB Assistant. If `/config/mikasa_persona.py` is a custom override, use **Settings → Mikasa personality → Check for updates** to install persona **11.3.0**; the app's existing override mechanism remains in place.

### File-change report

| Change | Relative path | Description |
|---|---|---|
| Modified | `config.yaml` | Bump release to 1.5.35; expose 8088 and set the requested Web UI URL. |
| Modified | `rootfs/main.py` | Enforce weekly automatic Outside cap; repair overbooked automatic rows; expose accurate weekly counts; persist three-choice Mikasa reply history; accept affirmative aliases; serve on 8088; update export version. |
| Modified | `rootfs/mikasa_persona.py` | Expand agenda reply variety, persistently avoid recent wording, and label tomorrow items correctly; bump persona to 11.3.0. |
| Modified | `rootfs/www/index.html` | Update version labels and clarify that the Outside counter includes planned and eaten plates. |
| Modified | `homeassistant_custom_component/xrob_assistant/const.py` | Align the companion integration's default API URL with port 8088. |
| Modified | `README.md` | Document the 1.5.35 behavior and exact release changes. |
| Added | `tests/test_meal_scheduler.py` | Regression tests for the weekly automatic cap, manual overrides, legacy cleanup, reply variation, affirmative meal replies and tomorrow labels. |
| Deleted | None | No existing project files were removed. |

XROB Assistant is a local Home Assistant add-on for planning, routines, fitness, bills, meals and Mikasa, its deterministic personal assistant. The app stores its database and user-managed content in `/config`; updates do not reset those records.

## Release 1.5.30 — Mikasa assistant and web-search upgrade

- Updated Mikasa to persona **10.9.0**. Removed overwritten duplicate dialogue keys and consolidated repeated affection triggers; kept all functions required by XROB and the persona updater.
- Refined her into a consistent, app-aware secretary: casual motivation and boredom replies can use today's saved Planner item/time, and app reviews can read the actual shopping list and documents approaching/ past expiry.
- Expanded the built-in help with working examples for Planner, tasks, routines, meals, stock, shopping, bills, documents, workouts, treadmill, weight and the three independent Daily Rating scores.
- Added explicit public web-search phrases, including `search web ...`, `research ... online`, `what's the latest on ...` and `latest news about ...`. Mikasa returns up to three public search-result links and snippets. These are discovery results, not a full-page reading or fact-check.
- Web search is opt-in: the search terms alone are sent to DuckDuckGo. The XROB database, saved records and private app context are not added to the web request. App edits and personal-data reviews continue through XROB's local validated handlers.
- Telegram and the built-in XROB Mikasa chat use the same command router. Everyday app actions do not require opening a dashboard link. Ambiguous matches are clarified and deletions still require YES/NO confirmation.
- Kept the existing database, APIs, Daily Rating history and user configuration. No migration or database reset is required.

## Release 1.5.29 — Daily Rating reliability and Planner cleanup

This release corrected Daily Rating reliability and Mikasa consistency behaviour:

- The Planner contains exactly **one** recurring `Daily Rating` item per day at the configured time (22:00 by default). Opening it leads to the three independent scores.
- Responsibility, Self-care and Happiness each receive their own score out of 10. There is no overall score.
- Individual item intensity controls its weight within its category. Category importance defaults to 5 (neutral); lower or higher values soften or amplify that category's result around 5/10. It never changes Mikasa.
- Optional actions (preparing food, eating out, movies/matches and gaming) are bonus-only. Not doing them does not reduce a category score; completed optional activities add points according to their configured intensity.
- Study can be excluded on days when it is not necessary. Prayer and healthy eating remain explicit Responsibility entries. Shower, nail care and treadmill are read from existing routine/activity records.
- Daily Rating reads use request cancellation/last-request-wins behaviour, four GET attempts, malformed/empty JSON retries, a 20-second request timeout and optional-field compatibility fallbacks. Saving locks date navigation until the write finishes; a failed load disables editing so answers from another date cannot be saved accidentally.
- Completed historical check-ins show their saved scores until an answer is edited, preventing newer settings from silently rewriting what the page displays for old days.
- Mikasa has one consistent affectionate secretary personality with natural wording variation and live access to XROB records. The autonomous/score-driven mood system, mood endpoint and saved mood state are removed.

## Daily Rating settings

The settings page supports custom category names, category importance, per-item names, enable/disable toggles and item intensity. The check-in reminder time is configurable. The Planner item remains scheduled even if Telegram notifications are disabled.

## Release 1.5.35 verification

- `python -m unittest discover -s tests -v` — eight regression tests covering the weekly cap, manual extras (including preserving an already scheduled automatic plate), old overbooked schedules, schema migration, persistent Mikasa variation, confirmation aliases and tomorrow labels.
- Python compile check for the application, persona, regression tests and Home Assistant companion integration.
- Static frontend checks: inline JavaScript syntax, Content Security Policy hash, unique HTML element IDs and valid add-on YAML.
- Isolated FastAPI smoke test: `/`, `/api/health`, `/api/system/diagnostics` and `/api/summary` returned successfully; SQLite `quick_check` reported `ok`.

## Installation

1. Back up `/config/xrob_assistant.db` and the Home Assistant add-on configuration.
2. Replace the GitHub project with the contents of this release.
3. Refresh the local add-on repository, install **1.5.35**, and restart XROB Assistant.
4. If `/config/mikasa_persona.py` is a custom override, use **Settings → Mikasa personality → Check for updates** to install persona **11.3.0**. Existing custom files can remain until explicitly updated.

No database reset is required. The startup migration only removes obsolete Mikasa mood-state keys from `telegram_state`; all app records and Daily Rating history are retained.

## Historical testing notes (release 1.5.30)

The 1.5.30 release suite checked Python syntax, embedded JavaScript syntax, the CSP hash, unique HTML IDs, the single Planner entry, independent category scoring, bonus-only items, Daily Rating load-race/error handling, persona compatibility, app-context wiring and release version consistency.
