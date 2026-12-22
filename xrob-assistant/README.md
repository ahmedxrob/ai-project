# XROB Assistant 2.8.0

## 2.8.0 — overview, meals, billing, and scheduled financial confirmations

- Reorganized Overview into a responsive, content-sized card grid so cards no longer stretch into awkward equal-height rows.
- Removed the global Chat with Mikasa shortcut while viewing Meals.
- Reduced Meal options card padding, title size, chip spacing and action-button height; kept the full two-week meal planner in normal page flow without an internal slider/scroll container.
- Removed the unrelated Gym average/week statistic from Fitness.
- Removed Open tasks from Bills and expanded the Unpaid bills / Next bill summary cards.
- Added scheduled date and time to automatic finance transactions.
- Added optional Telegram confirmation after an automatic transaction is recorded, including amount, account, date and time. Telegram confirmations are retried after delivery failures and marked sent only after Telegram accepts the message.
- Updated Mikasa quick actions with Today, Tomorrow, Week, Add weight and Add treadmill.
- Added `🗓 Week` to Telegram keyboard/callback navigation.
- Added additive SQLite migrations for transaction time and notification delivery metadata. Existing transaction history and recurring schedules are preserved.

Automatic transactions only create entries in XROB's local ledger. They do not access banking services or move real money. Telegram messages require a valid bot token and allowed chat ID.

## Upgrade

1. Back up `/config/xrob_assistant.db` and the add-on configuration.
2. Replace the add-on source with this release and rebuild/reinstall the add-on image.
3. Restart XROB Assistant and hard-refresh the browser.
4. Keep the existing database; new columns are added by safe migrations.

Run regression tests with `python -m unittest discover -s tests -p 'test*.py' -v`.
