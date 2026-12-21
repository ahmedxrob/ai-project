# XROB Assistant 2.0.1

XROB Assistant is a local-first personal life manager for planning, recurring routines, meals, fitness, bills, personal finance and Home Assistant actions. Mikasa is built into the application and works through bundled intent rules, validated command handlers, saved memories and live XROB records. There is no model server, model download or external AI runtime to configure.

## Release 2.0.1 hotfix

### Mikasa built-in intelligence
- Removed the optional external conversational-model integration and its settings UI. Old saved connection settings are purged during the database migration.
- Mikasa's in-app conversation, contextual replies, memory retrieval and validated app actions remain inside XROB.
- The Mikasa workspace now explains the built-in runtime and displays live counts for enabled knowledge and learned replies.

### Routines and Home Assistant
- The Routines page is divided into **Mikasa routines** and **My routines**.
- Routines with a configured Home Assistant action default to Mikasa routines; users can change the group in the editor.
- Choose a `scene.*`, `automation.*` or `script.*`, and trigger it when due, when completed or both.
- After Home Assistant confirms success, XROB sends a single Telegram message. Disable the notification or write a custom message (up to 500 characters). If the message is blank, Mikasa sends `I started <routine name>.`
- A successful scheduled Home Assistant action (including one that is overdue after an app restart) is recorded in routine history and advances the next due date by the configured interval, so an automatic cleaner routine really repeats every 3 days without requiring a manual Done tap. A failed action does not advance the routine or send a success notification. Scheduled action keys remain idempotent so the reminder and action loops cannot execute the same occurrence twice.

### Financials and bills
- The Financials page removes the category-spending panel and explanatory block, and instead shows accounts, budgets, transactions, selected bills and weekly report controls.
- Each bill has a **Show this bill in Financials** option. Turn it off for a family member's bill that should still send reminders but must not appear in Financials or the weekly financial report.
- Paid bills marked for Financials create or synchronize one linked expense entry. Hidden bills do not create finance ledger entries.
- Mikasa can send a seven-day financial digest every Friday. The report is enabled by default at 18:00 and can be paused or rescheduled to another time on Friday from Financials. Telegram credentials and an allowed chat ID are required.
- Reports use recorded transactions, active account balances and only Financials-visible upcoming bills. They do not connect to a bank or execute payments.

### Product and reliability polish
- About & help has been redesigned with app version, diagnostics, backups, Telegram setup, Home Assistant guidance and local-storage information.
- Database changes remain additive and retain existing records. No destructive database reset is required.
- Existing 1.5.x finance, memory, task, meal, fitness and bill data remains available.

## Upgrade

1. Back up `/config/xrob_assistant.db` and the Home Assistant add-on configuration.
2. Replace the add-on source with this release and rebuild/reinstall the add-on.
3. Preserve `homeassistant_api: true` in `config.yaml`; Home Assistant API permission is required for scene, automation and script actions.
4. Restart XROB Assistant. The database migration is additive; do not delete the database.
5. Open **Routines** and review each configured Home Assistant routine's group, entity, timing and Telegram notification message. Test with a harmless scene first.
6. Open **Bills & payments** and uncheck **Show this bill in Financials** for family/reminder-only bills.
7. Open **Financials** and confirm the Friday report time and Telegram connection status.

## Security and behavior boundaries

- The browser never receives the Home Assistant Supervisor token. Home Assistant service calls are performed by the add-on backend after validating the entity domain and ID.
- Scheduled routine actions are logged and de-duplicated by routine, timing and date.
- Telegram access is restricted to the configured allowed chat ID.
- Personal records and memories are stored in the local SQLite database at `/config/xrob_assistant.db`.
- Mikasa's replies are produced by the in-app rule and intent engine, not a separately hosted conversational model. When an intent is unsupported, she should ask for clarification or explain the available actions rather than inventing a result.

## Verification

The release test suite and static checks should be run before installation with:

```bash
python -m unittest discover -s tests -v
python -m py_compile rootfs/main.py rootfs/mikasa_persona.py
```

Browser rendering, live Telegram message delivery and Home Assistant scene/automation execution still require deployment testing on the user's Home Assistant installation.


### 2.0.1 dashboard bootstrap hotfix
- Moved the dashboard application JavaScript into a versioned same-origin `/static/app.js` asset instead of relying on a large inline script and a manually maintained CSP hash.
- Added an early startup watchdog and a visible Retry connection banner if JavaScript fails to initialize or the API does not respond.
- Added bounded API request timeouts and made the connection status update as soon as the summary endpoint responds.
- The API status in the sidebar can now be clicked or keyboard-activated to retry the dashboard refresh.
