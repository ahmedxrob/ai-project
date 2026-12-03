# XROB Assistant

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

## Installation

1. Back up `/config/xrob_assistant.db` and the Home Assistant add-on configuration.
2. Replace the GitHub project with the contents of this release.
3. Refresh the local add-on repository, update to **1.5.30**, and restart.
4. If `/config/mikasa_persona.py` is a custom override, use **Settings → Mikasa personality → Check for updates** to install persona **10.9.0**. Existing custom files can remain until explicitly updated.

No database reset is required. The startup migration only removes obsolete Mikasa mood-state keys from `telegram_state`; all app records and Daily Rating history are retained.

## Testing

The release test suite checks Python syntax, embedded JavaScript syntax, the CSP hash, unique HTML IDs, the single Planner entry, independent category scoring, bonus-only items, Daily Rating load-race/error handling, persona compatibility, app-context wiring and release version consistency.
