# XROB Assistant 2.7.0

## 2.7.0 — simpler automatic transactions and routine-aware weekly reports

- Automatic transaction setup now uses one name field; the name is reused as the generated ledger description.
- Removed Notes, duplicate Description, first transaction date and Stop after fields from the automatic transaction form. A new schedule starts today and continues until it is paused or deleted. Legacy database columns remain for upgrade compatibility.
- Kept the existing Pause/Resume and Delete controls for recurring schedules.
- Added quick Telegram income and expense entry using `/income` and `/expense`, including guided entry, concise syntax (for example `/expense 45 Groceries`) and a weekly `/finance` summary.
- Added Financials shortcuts to Mikasa’s in-app command center as well as Telegram. The floating chat button remains on Overview only, preventing it from covering controls on working pages; the global header shortcut and navigation remain available.
- Added Income, Expense and Financials shortcuts to Mikasa's persistent and inline Telegram menus and registered the new bot commands.
- Weekly reports now include a routine consistency fraction, e.g. `Completed routines: 15/17 (88%)`, based on scheduled routine cadence and completion logs for the report week.
- Refined automatic transaction cards on desktop and mobile for clearer alignment and more compact actions.
- Kept transaction generation local to XROB; it does not connect to a bank or move money.

## Upgrade notes

- No database reset is required. A one-time, non-destructive migration preserves recurring schedule IDs, accounts, cadence dates and generated transactions while clearing the retired notes and Stop after fields and aligning the generated description with the schedule name.
- Existing schedules continue on their configured cadence until paused or deleted. No bank account is accessed and no real money is moved.
- Existing one-off transaction descriptions and notes are not changed.

## Validation

See the 2.7.0 regression suite for coverage of guided Telegram entry, menu callbacks, recurring-template simplification and routine completion fractions.
