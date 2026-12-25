# XROB Assistant 2.13.0 — Unified Frontend, Mikasa Commands & Financial Analytics

## Release highlights

- Consolidates the web app into one maintained `rootfs/www/index.html` file with one inline JavaScript bundle for dashboard and login behavior. No separate login HTML/JavaScript files or external application scripts remain.
- Keeps the protected `/login` route and signed HTTP-only session cookie. Content Security Policy hashes the exact unified script.
- Adds monthly finance analytics: month-over-month comparisons, savings rate, average income/expense per transaction, average daily spending, spending/no-spend days, category shares, largest expense, six-month trends, active recurring-expense monthly equivalents and a clearly labelled current-month run-rate estimate. The Financials page includes dedicated highlights for largest expense, recurring monthly commitments and expense movement.
- Adds deterministic Mikasa command normalization for common natural-language read requests, explicit task/routine completion phrases, task creation, fitness logging and finance questions. Record changes still flow through XROB's existing validated handlers; ambiguous phrases are not converted into destructive actions.
- Adds finance-aware Mikasa answers for monthly reports, account balances, recurring commitments, category breakdowns, largest expenses and month comparisons. It also accepts clear quick entries such as `I spent 45 on Groceries` and `I earned 1500 Salary`, then uses the existing validated ledger save handler. The help and feature-tour messages document these commands. Existing `/finance` weekly behavior remains unchanged; `/financeanalytics` opens the monthly report.
- Preserves 2.12.0 reliability features: diagnostics, event history, Telegram startup/error alerts, automatic snapshots and temporary-database restore verification.

## Finance calculations

Analytics use only saved XROB transactions and active recurring schedules. Transfers are excluded from income and expense totals. The current-month projection is a straight month-to-date run-rate estimate, not a bank forecast or guarantee. Recurring expense totals are monthly equivalents derived from schedule frequency. No-spend days count elapsed calendar days with no saved expense transaction.

## Installation

Back up `/config` before upgrading. Replace the add-on source with this release, rebuild/reinstall and restart. No database migration is required. Existing login credentials and the existing SQLite database are preserved.

## Verification

Run `python -m unittest discover -s tests -p 'test*.py' -v` from the project root. The current regression suite contains 146 tests covering unified login routing, finance analytics, Mikasa command interpretation and existing reliability/Telegram flows.
