# XROB Assistant

## Release 1.5.39 — Financials, Home Assistant routine actions and smarter local Mikasa

This release adds an account-based personal finance workspace, deletion controls, scheduled Home Assistant actions from routines and an optional private Ollama conversation mode. Existing user records are retained; finance tables and routine action logs are created additively.

- **Routine deletion:** Delete individual routines from the Routines page. Completion history and the routine's Home Assistant action logs are removed with that routine.
- **Bill deletion:** Delete an individual bill or an entire recurring bill series. Confirmation explains that linked payment-ledger entries are also removed. Paid bill edits synchronize their linked expense entry; reopening a paid bill removes the linked expense to avoid a misleading ledger.
- **Memory management:** Delete a memory individually or clear all saved memories after confirmation. Existing legacy `goal` memory category labels migrate to `context`; there is no separate Goals feature or category in the UI.
- **Routine → Home Assistant:** Configure a specific `scene.*`, `automation.*` or `script.*` on a routine, and choose whether it runs when due, when completed, or both. A manual **Run HA** control is available for a configured routine. Scene/script actions call `turn_on`; automations use `automation.trigger` with conditions retained. Scheduled actions use a unique per-routine/day key so two app loops cannot execute the same occurrence twice. Results are logged locally.
- **Home Assistant permissions:** `homeassistant_api: true` is enabled in this add-on release. Rebuild/reinstall the add-on after updating so the Supervisor API permission is applied. XROB never exposes the Supervisor token to the browser.
- **Financials page:** Track accounts (cash, bank, savings, wallet, credit and other), opening balances, income, expenses, transfers, category budgets, monthly and six-month cash flow, upcoming unpaid bills and transaction history. All amounts are recorded in MAD. Transfers change account balances but do not count as income or expenses.
- **Bill-to-ledger synchronization:** Marking a bill paid creates one linked expense entry in the default active account. Editing a paid bill keeps that entry synchronized. The Bills page remains the source for linked payment corrections; linked bill expenses are protected from accidental direct deletion.
- **CSV export:** Export the selected month's transactions. User-supplied text cells are escaped against spreadsheet-formula injection.
- **Smarter Mikasa (optional local AI):** Configure a private Ollama URL, model and timeout in Settings. The AI is disabled by default; only free-form conversation is sent to the configured private Ollama service. Its prompt context now includes relevant planner tasks, routines, upcoming events, meal plan, weight/training progress, financial summary, budgets, unpaid bills, expiring documents and saved memories. It cannot call tools, modify records, trigger Home Assistant, or pay bills. App actions remain on deterministic validated handlers; if Ollama is unavailable, Mikasa falls back to her deterministic response.
- **Stability:** Home Assistant scheduled-action insertion is atomic/idempotent; Telegram routine completion awaits the same completion path as the dashboard before confirming the action; account archiving cannot hide a non-zero balance or archive the last active account; if an older database has only archived accounts, startup reactivates one so finance entry remains usable. An extra closing Fitness-page container was removed after HTML parsing found it. Frontend JavaScript/CSP and responsive finance layout are checked.

### Changed files

| Change | Relative path | Description |
|---|---|---|
| Modified | `config.yaml` | Version 1.5.39, Home Assistant API permission and updated feature description. |
| Modified | `rootfs/main.py` | Finance schema/APIs/CSV export, bill-ledger synchronization, routine and bill deletion behavior, safe Home Assistant service execution and idempotency, local Ollama settings/context and account integrity checks, CSP hash. |
| Modified | `rootfs/www/index.html` | Financials page, CSV export, account/transaction/budget forms, routine HA controls and delete actions, memory controls, optional local-AI settings, responsive styling and HA result feedback. |
| Modified | `README.md` | Release notes, setup, security boundaries and verification. |
| Modified | `tests/test_telegram_ux.py` | Finance API, bill-ledger sync, memory deletion, retired Goals category, HA action validation/idempotency and Telegram regressions. |
| Deleted | None | No existing project files or personal records are intentionally removed. |

### Upgrade notes

1. Back up `/config/xrob_assistant.db` and the Home Assistant add-on configuration.
2. Replace the add-on source with this release and rebuild/reinstall the add-on.
3. Restart XROB Assistant. No database reset is required.
4. Open **Financials** and confirm the automatically created **Cash** account. Add your real accounts and opening balances before entering transactions.
5. Open **Routines**, edit a routine, choose its Home Assistant action type and entity, then select the due/completed timing. Use **Run HA** to test manually. Start with a harmless scene before configuring any automation that affects devices.
6. For AI-like free-form conversation, open **Settings → Mikasa's local language model**, enter a private Ollama base URL (for example `http://192.168.1.162:11434` if that is the LAN address of your Ollama host), choose an installed model, test the connection, then enable and save it. Keep it disabled if you do not want personal XROB context sent to another machine on your LAN.

### Verification for 1.5.39

- `python -m unittest discover -s tests -v` — 36 passing tests, including finance account and transfer balances, budgets, CSV escaping, bill-ledger synchronization, account archive safeguards, routine/bill/memory deletion, Home Assistant actions from Telegram and the dashboard, action idempotency, local-AI URL validation and existing coaching/Telegram regressions.
- Python compilation for the application and test suite.
- Inline JavaScript parsed with Node.js; 1,507 CSS rules parsed without errors; add-on YAML validated; all 172 HTML IDs are unique; HTML parser reports zero structural errors; Content Security Policy hash matches the actual inline script.
- Isolated FastAPI smoke tests return HTTP 200 for the dashboard, health, summary, Financials, accounts, categories, Mikasa settings, memories and Home Assistant entity discovery. Actual Home Assistant execution, Telegram delivery, Ollama inference and device-specific rendering require testing against your running services after installation.

No release can honestly be guaranteed completely bug-free. The checks above cover the behaviors exercised in this build; live integrations and device-specific rendering still need deployment verification.

---

## Release 1.5.38 — Local memory, progress awareness and coaching

Mikasa now connects explicitly saved conversational context with the real records already stored by XROB. The feature remains deterministic and local; no cloud AI, language-model service or second personal-data store was added.

- **Local conversational memory:** Save preferences, routines, motivations and useful context from Telegram/web chat with `remember that ...`; review it with `/memory` or `what do you remember about me`; remove a specific note with `forget ...`. The Memory & coaching dashboard tab also supports adding, reviewing and deleting saved entries. `/memory` is included in the Telegram command list and inline quick menu. Clear-all requires a confirmation phrase. Memory is separate from your XROB records and never deletes weights, workouts, tasks or routines.
- **Progress-aware encouragement:** New weigh-ins, treadmill logs, gym sessions, completed tasks and checked routines from Telegram or the dashboard are added to a local progress-event feed. Mikasa can acknowledge those events on the next greeting/check-in; Telegram logging commands react immediately. She compares a new weight with the previous recorded measurement and keeps normal short-term fluctuations in perspective.
- **Consistency snapshot:** The dashboard and conversation context calculate saved activity across the last seven days: task completions, routine checks, treadmill sessions/minutes/distance, gym sessions/minutes, training days and a training streak. Training streak means consecutive days with a saved treadmill or gym session; it is not a general-life streak.
- **Whole-app review:** `what do you know about me` and the general status review now return the live XROB overview, saved-record counts, weekly consistency and a short selection of explicitly saved memories. `what do you remember about me` remains limited to notes the user asked Mikasa to store.
- **Greeting and coaching context:** Greetings and motivation check-ins can mention an actual new activity, saved personal context or current weekly evidence instead of repeating a generic greeting. Mikasa does not claim unlogged activity happened.
- **Reliability refinements:** Progress notifications acknowledge only the events actually shown; dashboard task records created as completed receive a completion date; duplicate automatic weight-routine completion was removed; frontend script hash and release metadata were refreshed.

### File-change report

| Change | Relative path | Description |
|---|---|---|
| Modified | `config.yaml` | Bump add-on version to 1.5.38; retain port 8090 and existing add-on options. |
| Modified | `rootfs/main.py` | Add local memory and progress-event schema/helpers/APIs; connect memory commands and progress events to Telegram/dashboard actions; expand coaching context; fix progress acknowledgement and task completion edge cases; update CSP hash. |
| Modified | `rootfs/mikasa_persona.py` | Bump persona to 11.5.0; include weekly consistency and saved-memory highlights in whole-app status reports; distinguish live data reviews from saved-memory questions. |
| Modified | `rootfs/www/index.html` | Add the Memory & coaching workspace, memory controls, consistency snapshot and progress feed; improve safe rich-message rendering and responsive three-tab layout. |
| Modified | `README.md` | Document local-memory commands, coaching behavior, data scope, verification and installation. |
| Modified | `tests/test_telegram_ux.py` | Add memory CRUD, command parsing, progress acknowledgement, weight comparison, treadmill coaching, dashboard task event and context endpoint tests. |
| Deleted | None | No existing files or user records are removed. |

**Existing data:** The new tables are created automatically on application start. Existing weight, treadmill, workout, task and routine rows are not migrated or reset; their history is immediately available to the comparison and consistency summaries. Progress-event notifications begin for new or updated actions after this release. Saved conversational memory starts empty unless you add entries.

## Installation for 1.5.38

1. Back up `/config/xrob_assistant.db` and your Home Assistant add-on settings.
2. Replace the repository/source with the contents of this release archive.
3. Refresh the local add-on repository, install **1.5.38**, and restart XROB Assistant.
4. Open Mikasa → **Memory & coaching** to add your personal context and preferred encouragement style, or send `remember that ...` in Telegram.
5. Send `/start` to refresh Telegram's menu, then test `/memory`, `/status`, `weight ...` and `treadmill ...`.

No database reset is required. The bundled persona is **11.5.0**. If `/config/mikasa_persona.py` is a custom override with a higher version number, the loader may continue to prefer that override; check the startup log to confirm which persona file was loaded.

### Release 1.5.38 verification

- `python -m unittest discover -s tests -v` — 25 passing regression tests, including the original 14 Telegram tests plus 11 local-memory/progress/coaching tests.
- Python compilation for application, persona and tests.
- Frontend static checks: 151 unique HTML IDs, valid inline JavaScript syntax, matching Content Security Policy SHA-256 hash, CSS parsing and valid add-on YAML.
- Isolated FastAPI smoke test: `/`, `/api/health`, `/api/summary`, `/api/system/diagnostics`, `/api/mikasa/memory` and `/api/mikasa/context-preview` returned HTTP 200; memory create/list/confirmed-clear passed.

Live Telegram delivery and rendering on your Home Assistant host still require installation and a real bot session. No application can be guaranteed completely bug-free; this release is validated by the listed tests and isolated checks.

---

## Release 1.5.37 — Mikasa Telegram UX and reliability

- **Rich Telegram messages:** headings, status labels, bold/italic text, inline code and safe HTTP links now render with Telegram HTML. User-entered names and notes are escaped before formatting.
- **Long-reply protection:** long agendas and reports are split into Telegram-sized messages at sensible line/word boundaries. Navigation buttons are attached only to the final part. If Telegram rejects formatting, the same part is retried as plain text.
- **Interactive quick menu:** `/start`, `/menu` and `/help` show inline shortcuts for Today, Tomorrow, Tasks, Routines, Meals, Shopping, Fitness, Bills, Weight, Treadmill and XROB status. Callback actions are allowlisted, acknowledged, restricted to the configured chat and stored in the existing durable inbox before delivery.
- **More useful unknown-message handling:** when a request is not a supported command, Mikasa now offers relevant local examples for tasks, routines, meals, shopping, bills, documents, fitness, the Planner or status. This remains deterministic and local; no cloud AI or language-model dependency was added.
- **Less repetitive dialogue:** duplicate dictionary entries are removed, duplicate reply strings are filtered, and the SQLite selector continues to avoid the last three variants for each reply intent. A malformed saved last-variant value no longer breaks reply selection.
- **Telegram command menu:** the BotFather command list now includes Menu, Routines, Bills, Documents, Status and Fitness.
- **No database schema change:** existing records, guided flows and message history are preserved. No database reset or migration is required.

### File-change report

| Change | Relative path | Description |
|---|---|---|
| Modified | `config.yaml` | Bump add-on release to 1.5.37; keep the existing 8090 port and Home Assistant Web UI URL. |
| Modified | `rootfs/main.py` | Add secure Telegram HTML formatting, message splitting and plain-text fallback; add callback menu handling and command shortcuts; improve unknown-request suggestions and Telegram error reporting; harden response-history parsing. |
| Modified | `rootfs/mikasa_persona.py` | Bump persona to 11.4.0, remove overwritten duplicate dialogue keys and deduplicate exact reply variants. |
| Modified | `rootfs/www/index.html` | Update the frontend release label to 1.5.37. |
| Modified | `README.md` | Document the new Telegram behavior, release files, verification and upgrade steps. |
| Added | `tests/test_telegram_ux.py` | Regression tests for safe rich text, splitting, fallback, inline actions, replay behavior, suggestions and reply variation. |
| Deleted | None | No existing project files were removed. |

XROB Assistant remains a local Home Assistant add-on. App data stays in `/config`; Telegram delivery uses Telegram's API, while everyday command routing and assistant suggestions remain deterministic and local.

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

## Release 1.5.37 verification

- `python -m unittest discover -s tests -v` — 14 regression tests covering Telegram HTML safety, Markdown rendering, safe links, chunk limits, plain-text fallback, inline callback allowlisting and replay behavior, deterministic feature suggestions, persona duplicate removal and persistent reply variation.
- Python compile check for the application, persona, tests and Home Assistant companion integration.
- Static frontend checks: inline JavaScript syntax, matching Content Security Policy hash, unique HTML element IDs and valid add-on YAML.
- Isolated FastAPI smoke test: `/`, `/api/health`, `/api/system/diagnostics` and `/api/summary`; SQLite `quick_check` expected to report `ok`.

## Installation

1. Back up `/config/xrob_assistant.db` and the Home Assistant add-on configuration.
2. Replace the GitHub project with the contents of this release.
3. Refresh the local add-on repository, install **1.5.37**, and restart XROB Assistant.
4. The bundled Mikasa persona is **11.4.0**. If `/config/mikasa_persona.py` is a custom override with a higher version number, the loader will continue to prefer that newer override; otherwise the bundled 11.4.0 persona is used.

No database reset or migration is required. Existing app records, Telegram settings, reply history and guided entries remain in place.

## Historical testing notes (release 1.5.30)

The 1.5.30 release suite checked Python syntax, embedded JavaScript syntax, the CSP hash, unique HTML IDs, the single Planner entry, independent category scoring, bonus-only items, Daily Rating load-race/error handling, persona compatibility, app-context wiring and release version consistency.
