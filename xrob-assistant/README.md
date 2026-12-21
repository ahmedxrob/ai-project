# XROB Assistant 2.2.0

XROB is a local-first personal life manager with the built-in, deterministic Mikasa assistant. It runs as a Home Assistant add-on and keeps application records in its local SQLite database.

## Release 2.2.0 — settings and layout refinement

- Moved the weekly Financials report schedule to **Settings → Financial cycle**. Choose any weekday, set the send time, and pause or enable the Telegram report.
- Moved financial account creation, editing and archiving to **Settings → Financial accounts**.
- Simplified Financials to focus on cash flow, transactions and bills explicitly marked to appear in Financials.
- Retired monthly budgets from the interface and API. The startup migration removes the unused `finance_budgets` table while preserving accounts, transactions, payments and bill records.
- Rebuilt the Overview cards as a balanced two-by-two desktop grid and a single-column mobile layout.
- Standardized card spacing, wrapping, button groups and history-list heights across the dashboard to reduce uneven tall cards and horizontal overflow.
- Kept the one-file dashboard JavaScript bundle and dynamically derived Content Security Policy hash.
- Hardened weekday validation so booleans, decimal values and invalid weekday names are rejected.

## Installation

1. Back up `/config/xrob_assistant.db` and your add-on configuration.
2. Replace the existing add-on source with this archive.
3. Rebuild/reinstall the add-on image, then restart it.
4. Hard-refresh the browser after the add-on reports healthy.
5. Check `/api/health` and confirm the version is `2.2.0`.

Do not delete the existing database. The release preserves personal records and account/transaction history. Only the retired optional monthly budget table is removed during migration.

## Financial report settings

Open **Settings → Financial cycle**. The report is weekly and defaults to Friday at 18:00 in the configured add-on timezone (`Africa/Casablanca` by default). Change the weekday, time or enabled state and select **Save financial cycle**. Telegram must be configured for delivery.

Financial accounts are managed separately under **Settings → Financial accounts**. The Financials page contains cash flow, the selected month's transactions and bills with **Show in Financials** enabled.

## Dashboard architecture

The dashboard is a single `rootfs/www/index.html` file with one inline JavaScript bundle. The backend derives the CSP script hash from the exact HTML bytes served. No external `app.js` or `boot.js` assets are required.
