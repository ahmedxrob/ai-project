# How XROB Assistant works

**Version:** 1.4.0 · **Mikasa persona:** 7.1.0 · **Default reply-language preference:** Moroccan Darija

XROB is a local-first personal-management app. SQLite is the source of truth for dates, weights, meal plans, stock, statuses and every record change. The web interface, deterministic Mikasa command router, and application APIs run on the Home Assistant add-on host.

## 1.4.0 local-only Mikasa and review logs

- **No cloud AI:** no OpenAI API/client, API key setting, cloud inference, prompt forwarding or AI data-sharing option remains.
- **No Ollama or local LLM runtime:** no Ollama client, host setting, model download or model server dependency remains. Mikasa is a deterministic local assistant, not a general-purpose language model.
- Supported commands and phrase patterns route through `rootfs/main.py`; persona wording and fallback replies live in `rootfs/mikasa_persona.py`. User-created exact phrase/reply entries in `mikasa_knowledge` are checked before other routing.
- Moroccan Darija remains the saved default reply-language preference. Built-in Darija phrases and user-taught Darija replies remain available; command responses without a local Darija wording may still be in English. The language/tone settings do not create a translation or language-understanding model.
- Unknown inputs are saved to `mikasa_learning_log`, grouped by normalized phrase/fingerprint with occurrence count and review state. You can teach an exact reply, ignore the phrase, reopen it or delete it from the Learning inbox.
- `mikasa_activity_log` records each Mikasa interaction: source, event type (action, command, conversation, missed or error), intent, operation category, outcome, user text, reply text, persona version and timestamp. The log is local, default ON and capped at 5,000 newest entries. Logging can be paused without disabling Mikasa commands.
- The Activity log screen supports filters, search, pagination, export and individual deletion. Clearing the activity audit requires typing `CLEAR` and does not delete conversation history, learned phrases or application records.
- Conversation history is retained separately and capped at 1,000 exchanges. Learning examples remain in their own table. Backups include all these local tables.
- The logs are engineering evidence for future improvements to `mikasa_persona.py`: inspect repeated misses, fix the rule/intent handler, add regression tests and release a new version. The app does not automatically modify its source code or train a model.
- Existing application data and custom learning are preserved during upgrade. The migration deletes only obsolete AI/model preference keys. An old `mikasa_translation_cache` table, if present, is left untouched but is no longer used.

## Privacy and separate network features

AI prompts and saved XROB records are never sent to a cloud or local AI service because no such integration exists. The optional Telegram bot still uses Telegram's network API for delivery and interaction. The optional Mikasa persona updater still retrieves a signed-off project script from its configured GitHub raw source; it is not an AI service and can be disabled in the Learning inbox. Keep port 8090 behind trusted/authenticated access because the dashboard itself does not provide user login.

## 1.0.6 routine, billing and state handling

- Routine completion accepts exact saved-name phrases such as `done Shower`, `shower done`, `I showered` and `I took a shower`. Matching is checked against saved routine names; ambiguous matches are clarified and no record is changed until one routine is identified.
- The routine list and today's agenda offer **Tomorrow**. It moves `next_due` to tomorrow without adding a completion log.
- Bill amount is optional on create and edit. The next bill name/date is the primary summary; historical amounts are retained and displayed only where entered.
- Calendar detail markers follow state: completed green, due orange, overdue red; scheduled/pending items use a neutral blue.
- Missed Mikasa messages are retained across persona upgrades until the user resolves or deletes them.

## Telegram record management

- Add routine: `add routine Stretching every 2 days at 08:00` or `add routine Stretching|2|08:00`.
- Add bill: `add bill Internet|30/11/26` (amount optional) or `add bill Internet|299|30/11/26|monthly` (recurrence: `none`, `monthly`, `quarterly` or `yearly`).
- Add document: `add document Passport|31/12/27`.
- Add event: `add event Dentist|25/11/26 10:00`.
- Log a workout: `log workout Upper body`.
- Add a weekly workout-plan entry: `add workout plan Monday|Upper body|optional notes`.
- Add a shopping item: `add shopping item Tomatoes` (or use `/additem`).
- Edit: `edit task Study | due_date=tomorrow,priority=high`. Use the exact saved item name/date and valid field names from XROB. Multiple fields are comma-separated key/value pairs.
- Remove: `delete task Study`. Mikasa asks for YES/NO confirmation before the database is changed.
- Existing task, meal/recipe, shopping, weight and treadmill commands remain available; the website remains the complete interface for settings, backups and advanced planner configuration.

## Current capability and privacy boundaries

Mikasa can query and update XROB's local records using the documented routes. Bill payment status is record-keeping only: she never transfers money or initiates a payment. She cannot access unconnected external services. Telegram photo/image contents are not analysed, voice notes/audio are not transcribed, videos are not analysed and Telegram file contents are not opened in this local build. No XROB prompts or records are sent to an AI provider. There is no cloud AI or Ollama/local LLM runtime. The optional Telegram bot and optional persona updater use their own network services and are not AI inference.

## The rules

1. **One plate per date.** SQLite enforces this, even when two actions arrive together.
2. **Intervals are minimum gaps.** A meal set to every 3 days is next due 3 days after its latest planned or eaten occurrence. Choosing it manually restarts that interval from the chosen date. Later automatic suggestions for that meal are rebuilt; future manual choices and eaten history stay intact.
3. **Unavailable dates are skipped.** Closed weekdays, days you mark free, and dates already occupied are not overwritten. A due meal waits until the next eligible date, so the actual gap may be longer than its interval, never shorter.
4. **Home stock is reserved, not consumed.** A pending Home plate reserves one ready plate. Stock drops only after you confirm that you ate it. Moving a later automatic reservation to today requires confirmation. Outside meals do not use stock.
5. **All screens share one plan.** Website, weekly card, Planner, Home Assistant and Telegram read or update the same records. Telegram does not keep a separate meal schedule.
6. **Weekly edits trigger a replan.** Assigning, replacing, skipping or restoring a day rebuilds all upcoming automatic suggestions from tomorrow. Today, past and eaten records, future manual choices and existing day-off markers remain; only the explicit Reset action replaces all upcoming pending choices.
7. **A repeat interval is a minimum gap.** Both the website and backend reject an early repeat, including a choice that would land too close before an already selected future meal. If a day is closed, occupied or out of Home stock, the meal moves later, never earlier.

## What common actions do

| Action | Result |
|---|---|
| Change a day in the weekly plan | Save the change and rebuild all automatic suggestions from tomorrow, using every meal's minimum interval. |
| Add/remove a meal, change its interval, closures or Home stock | Rebuild future automatic suggestions using the updated options and rules. |
| Mark a day free | Keep the day free and rebuild later suggestions around it. |
| Restore a day | Rebuild the upcoming plan; fill the restored date only when a meal is due and available. |
| Confirm “I ate it” | Keep the date as history; subtract one Home plate. |
| Undo “I ate it” | Return the same date to pending; restore one Home plate, without shifting the meal plan. |
| Reply “NO / Not today” | Move the pending sequence forward without overwriting closed, skipped or occupied dates. |
| Reset the upcoming plan | Rebuild pending plans from tomorrow; keep today, past dates and eaten history unchanged. |

8. **Routine late reminders are same-day.** The routine reminder is sent at the configured target time; the late reminder is sent later on that same due day. If still incomplete after the late alert, the due date advances to tomorrow. If the service was offline and the date is already past, opted-in routines rebase to today before today's reminders so they do not remain stuck on yesterday.
9. **Fitness history is reversible.** Deleting a weight or the final treadmill session for a date removes its activity-generated routine check. A manually checked-off routine remains complete. Multiple treadmill sessions on the same date count as one activity check until the final session is removed.
10. **The server timezone is authoritative.** The API supplies today's date, so browser pages use the add-on timezone rather than each device's local clock. iPhone, Android, desktop and Telegram therefore agree on date boundaries.


11. **One daily agenda is the source of truth.** `build_today_agenda(day)` returns open overdue/due tasks and routines, bills from their 3-day alert window onward, documents from their configured expiry reminder window onward, today's events and workout plan, today's meal and cook alerts, and completed routine/fitness logs. It returns `overdue`, `due`, `pending`, `scheduled`, `upcoming`, and `completed` states with shared counts. The dashboard, current-day Planner, Telegram `/today`, and Home Assistant sensors all consume this result; clients do not independently decide what belongs in today's list. Invalid legacy date values are skipped per record, so one malformed row cannot break the full agenda response.
12. **Changes propagate between clients.** A successful web-app write broadcasts a change to other open tabs, which refresh their shared data. The app also refreshes on tab focus/visibility and periodically, so actions made through Telegram or Home Assistant are reflected without requiring a manual reload. The server timezone remains authoritative for the date.
13. **Telegram Today is composed by Mikasa.** The agenda data still comes from `build_today_agenda(day)`. The persona file adds only a short opening and closing; each agenda entry between them remains a factual line with its saved title, time, value and status. Morning briefings use the same compact factual renderer. A logged gym session satisfies the matching planned workout so it is not shown twice.
14. **The newest valid persona wins.** On startup, XROB compares the bundled voice and `/config/mikasa_persona.py`. A same-version or newer user override remains active, but an older override cannot silently mask a newer release. The persona file controls wording only; command execution and saved facts remain in `main.py`.

## Telegram reliability

Telegram's main menu contains **Today**, **Meals**, **I ate it**, **Not today**, **Undo eaten**, **Add weight**, **Add treadmill** and **Fitness week**. Today opens the agenda; Meals shows today's plate or opens the selector when no plate is assigned. Undo eaten reverses an accidental confirmation, restores Home stock and leaves the planned date unchanged; Not today remains the action that moves a pending plate forward. Fitness week reports weight, treadmill and gym activity only; it does not combine bills, routines or meals. The bot accepts commands only from the configured chat ID. Replies are queued before sending, and an update is marked delivered only after Telegram confirms it. Failed connections retry with a capped delay instead of polling rapidly. A fresh Mikasa photo approval prompt is resolved before the ordinary meal YES/NO handler; the photo prompt expires after 15 minutes, and unrelated messages cancel a pending replacement request.

## Network security

The dashboard is intended for a trusted local network. Do not expose the API or dashboard directly to the public internet; use an authenticated reverse proxy or equivalent security layer if remote access is required.

## Where to check

- `rootfs/main.py` — scheduling rules, validation, stock and Telegram actions; selects the newest valid bundled/config persona.
- `rootfs/mikasa_persona.py` — all persona wording, including natural Today and morning agenda composition.
- `rootfs/www/app.js` — displays the data and sends user actions; it does not decide the schedule.
- `/config/xrob_assistant.db` — saved meals, daily plates, skips, task completion dates and Telegram delivery state.
- `tests/test_release.py` — the regression suite shipped with this release. It covers route correctness, weight trends, Mikasa command routing, routine completion, safe deletion, optional bill amounts, workout-plan/shopping actions, and static asset delivery.

If no meal is eligible, a day can remain empty. XROB does not invent meals, exceed Home stock, overwrite an eaten plate or place two meals on one date.


## Telegram buttons

The persistent menu keeps the quick actions people use every day: **Today**, **Meals**, **I ate it**, **Not today**, **Undo eaten**, **Add weight**, **Add treadmill**, and **Fitness week**. Meal actions call the same scheduler and confirmation functions as the website. “Undo eaten” restores the current plate and Home stock after an accidental confirmation; “Not today” moves the pending plate and later pending sequence forward without breaking repeat intervals or closed-day rules.

## Bills and payment reminders

Bills have a stable series identity that groups recurring occurrences into one logical bill. Amounts are optional and omitted from summaries/reminders when not supplied; the next bill name and due date are the primary tracking details. The Bills page shows the next unpaid due date and the last payment on a single card; past payments are listed under an expandable **Payment history** section. The latest payment can be corrected directly, while any older payment can be edited from the history. Editing a due date or amount changes that occurrence, not previously paid periods. Marking a recurring occurrence paid records its payment and creates the next occurrence in the same series. The Overview, Planner, Telegram lists and reminder scheduler all select the same earliest unpaid occurrence per series. Legacy 0.4.15 records are linked only when adjacent recurring occurrences match unambiguously; one-off and ambiguous records remain separate.

Telegram sends one first-stage reminder when three days remain (or as a catch-up if the service was offline during that window). Starting one day before the due date, it sends another reminder at least every four hours until the bill is marked paid. The four-hour interval continues while overdue. Editing a due date resets that bill's reminder schedule; paid bills are excluded.



## Mikasa — Telegram and in-app assistant persona (7.1.0)

Mikasa is a warm, deterministic personal assistant for XROB: respectful, attentive, service-minded, clear and encouraging. She follows the user’s lead, uses the six approved forms of address, recognises concrete effort and celebrates real accomplishments. She does not claim to be human, and her conversational style is appropriate and non-explicit. The implementation lives in `rootfs/mikasa_persona.py`; XROB can load an optional `/config/mikasa_persona.py` override so the voice pack can be updated independently.

The Telegram and in-app assistant uses deterministic local phrase matching, command routing and persona functions. It has no cloud AI provider, Ollama dependency or language-model server. Known app commands and explicitly taught phrase/reply pairs are handled locally; unknown phrases are stored in the Learning inbox and Activity log. The activity journal lets the next engineering update improve `mikasa_persona.py` and add regression tests. Mikasa does not claim general multilingual understanding: only implemented phrases and aliases are supported. She answers truthfully if asked whether she is human or a language model.

### Telegram capability boundaries

- **Planning:** show the shared Today agenda, individual task/routine/bill/document lists and the next seven days; create tasks, events, routines, bills and documents; add weekly workout-plan entries; edit supported fields; complete tasks and routines; record bills as paid (no money is transferred).
- **Meals:** show the current plate and upcoming plan; choose or replace today's plate; confirm eating, undo an accidental confirmation, or move the pending sequence; list home/outside meals; add/remove meal options; update home stock; add, edit, mark purchased and remove shopping items.
- **Fitness:** log weight, treadmill sessions and gym workouts; add weekly workout-plan entries; edit or remove supported fitness records; compare the latest weigh-in with the previous one and report the measured change; show current-day and seven-day fitness summaries.
- **Alerts:** proactive task, routine, bill, meal and home-cooking reminders. Today also includes due-soon document alerts and workout-plan information.
- **Web-app-only actions:** advanced planner configuration, integration settings, backup management and full dashboard configuration stay in the website. Telegram does not execute payments or bank actions.

The Overview's primary desktop row now places the daily agenda first and the compact suggested plate second. On narrow screens they stack in that order. The Meals page retains its full meal details, picker and management actions.


## Mikasa daily review and guided feature tour

Persona 7.1.0 retains the read-only daily-review response for requests such as “did I do well today?”, “how did I do today?” and “are you proud of me?”. It uses the same `build_today_agenda()` source as the dashboard and Telegram Today view. Completed entries are listed as tracked wins; open and scheduled items are shown separately. When no completed entry exists, Mikasa says that the tracker has no recorded win yet rather than assuming the user did nothing.

`/tour` and `/demo` show a guided, non-mutating feature demonstration with actual supported Telegram examples and a live snapshot of completed, open and scheduled agenda records. The tour is generated from the known XROB command surface; it does not claim payment execution, Home Assistant settings control, external-account access or unsupported media understanding.

The persona is more deferential and expressive, and occasionally seeks feedback after praise. It remains non-explicit. Mikasa can speak naturally in character but must answer honestly if asked whether she is literally human or conscious.


## Mikasa profile photo gallery (1.0.5)

The `/config/mikasa_photos` directory is persistent add-on storage. The dashboard accepts validated JPG/JPEG uploads through raw-byte HTTP requests; filenames are normalised and path traversal is rejected. The thumbnail gallery is collapsed by default and is revealed with an accessible Show/Hide button, while upload and rotation settings remain visible. Automatic rotation is opt-in, accepts daily/every-three-days/weekly intervals, avoids selecting the active photo consecutively, and calls Telegram Bot API 9.4 `setMyProfilePhoto` with a freshly uploaded `InputProfilePhotoStatic`. It records state in the existing `telegram_state` table (no schema migration). After a confirmed profile update it sends a preview and asks whether the user likes the new picture. A recent bare YES/NO response is scoped to the active photo prompt; explicit replies such as `I like it` and `another photo` remain supported. Requesting another picture opens a separate 15-minute YES/NO confirmation; YES queues a different gallery image and NO leaves the current one unchanged. An unrelated message cancels the replacement prompt, preventing a later unrelated YES from changing the picture. A newer delivered app or meal notification supersedes an older photo prompt, and the bare YES/NO is routed to the most recent active confirmation. When no recent photo prompt exists, bare YES/NO retains the existing meal-check-in and guided-confirmation behavior. Rotation remains opt-in and can be disabled at any time. Failures are logged, throttled and leave the existing profile picture in place.


## 1.1.0 weight awareness and conservative routine matching (carried forward)

- `build_weight_progress()` is the single backend source for weigh-in comparisons. It deduplicates legacy same-day rows by keeping the latest ID, sorts by date, and compares the latest entry with the previous recorded day.
- The summary API, Fitness dashboard, Mikasa's status context and Home Assistant state all consume this shared result. A weight-specific question is answered with the saved latest value, previous value, date interval and exact change. One saved entry is described as insufficient for a trend rather than inventing a direction.
- Natural routine completion is accepted only for explicit completion patterns or a controlled list of action phrases. An arbitrary sentence is no longer converted into a possible routine name.
- The command router continues to use the validated resource handlers for record changes; delete operations still require an explicit YES/NO confirmation.
