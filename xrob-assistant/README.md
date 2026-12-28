# XROB Assistant 3.9.13

A local-first Home Assistant add-on for planning, routines, meals, fitness, bills,
financial tracking, home-energy monitoring, Telegram and the dedicated Mikasa assistant.

## Installation

1. Copy this add-on folder into your Home Assistant add-ons directory.
2. Refresh the local add-on store and install **XROB Assistant**.
3. Configure the login credentials, timezone and optional Telegram settings.
4. Start the add-on and open its web interface on port `8090`.

## Data and backups

Application data is stored in `/config`. Existing databases are kept in place; this
release does not require a schema migration. Automatic database backups retain the
three newest verified snapshots by default. The `backup_retention` option can be
configured from 3 to 60. An unverified backup never triggers deletion of older copies.

## Premium interface update in 3.9.13

The existing single-file dashboard now includes restrained card hover lighting, tactile
button and tab feedback, staggered workspace transitions, softer dialog/toast motion,
and loading skeleton shimmer. Pointer effects are enabled only for fine pointers, and
all new motion respects the operating system reduced-motion preference. No frontend
libraries or additional runtime dependencies are required.

## Runtime

The add-on supports `amd64` and `aarch64`. The web dashboard is served locally by
the add-on; the frontend remains a single HTML file with inline CSS and JavaScript.
