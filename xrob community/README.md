# XROB Community · v0.1.1

A self-hosted multi-agent control room. Weather Pro, Football Pro and XROB Community run as separate Telegram bot identities, while one FastAPI service manages their settings, schedules, reports and activity.

## What is included

- Responsive browser control panel with agent cards, status, schedules, activity, integrations and settings.
- Multiple Telegram Bot API accounts in one application process, using long polling. No public webhook URL or reverse proxy is required for the Telegram connection.
- Encrypted bot-token storage in SQLite using Fernet. Tokens are never returned by the dashboard API.
- Telegram group posting with one shared default group ID and optional per-agent group overrides.
- Weather Pro: current conditions plus a two-day forecast from Open-Meteo, including temperature, rain probability, precipitation, wind, UV and sunrise/sunset.
- Football Pro: daily fixtures filtered and ranked using the user's favourite teams and competitions.
- Persistent daily scheduling in SQLite, with one scheduled run per agent per local date.
- Health endpoint and activity/error events.

The project is intentionally a new application. It does not modify or depend on the existing XROB Assistant/Mikasa database.

## Compact project structure

The project has been consolidated to reduce file count while keeping the main responsibilities separate:

```text
app/
  main.py             FastAPI routes, authentication and app lifecycle
  database.py         SQLite storage and migrations
  telegram.py         Telegram polling, commands and message delivery
  scheduler.py        Daily specialist scheduling
  agents.py           All built-in specialist classes and registry
  config.py           Environment settings and encrypted-secret helpers
  static/index.html   Complete dashboard (HTML, CSS and JavaScript together)
tests/test_core.py    Core behaviour tests
.env.example          Starter environment configuration
```

The HTML, CSS and browser JavaScript intentionally live in one dashboard file, and the specialist classes share one module. Database operations, Telegram transport and scheduling remain separate because they have different responsibilities and are easier to debug independently. The `.env` file and `data/` database remain outside the application code.

## Architecture

```text
Browser dashboard
       |
       v
FastAPI control plane ---- SQLite (agents, encrypted tokens, settings, events, last-run dates)
       |
       +---- Telegram hub ---- Weather Pro bot token
       |                   +-- Football Pro bot token
       |                   +-- Community bot token
       |
       +---- Daily scheduler ---- Open-Meteo
                            +---- API-Football or football-data.org
```

Specialists are defined and registered together in `app/agents.py`. Add a class, map its `kind`, define its config and add its command routes to extend the network. This release includes the weather and football specialists plus a community helper.

## Telegram design

Create a separate Telegram bot identity for each specialist with @BotFather. Add the bots to the same Telegram supergroup and grant permission to send messages. Keep group privacy enabled initially: users address a specialist explicitly, for example:

```text
/weather@WeatherProBot
/matches@FootballProBot
/agents@XrobCommunityBot
/id@XrobCommunityBot
```

Replace the example usernames with the exact usernames returned by Telegram. The app's scheduler posts directly as the corresponding specialist bot.

The code does not require bots to read every group message or talk to each other. The backend coordinates work internally, which avoids unnecessary group chatter and bot-to-bot loops. Telegram's current Bot API also supports bot-management and bot-to-bot communication modes; those can be integrated for managed bot provisioning in a later release. This starter uses manually supplied bot tokens so onboarding is transparent and easy to debug.

## Setup on Debian / Docker

1. Copy the project folder to your Debian Docker host.
2. Create `.env` from `.env.example`.
3. Set a unique dashboard password and generate an encryption key:

   ```bash
   python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

4. Paste the generated key into `ENCRYPTION_KEY` in `.env`. Do not lose this key; encrypted bot tokens cannot be decrypted without it.
5. Start the service:

   ```bash
   docker compose up -d --build
   docker compose logs -f xrob-community
   ```

6. Open `http://SERVER-IP:8088` and sign in with `ADMIN_USERNAME` / `ADMIN_PASSWORD`.
7. Connect each Telegram bot token using its agent card's **Configure** button. Enable the agent when it is ready.
8. Add the Community bot to your supergroup, send `/id@YourCommunityBot`, then paste the returned chat ID into Settings.
9. Add the Football API key to `.env` and restart the container if you want Football Pro to fetch real fixtures.

The database is stored in `./data/community.db`. Back up both `data/` and the `ENCRYPTION_KEY` from `.env`.

## Data providers

### Weather Pro

Uses Open-Meteo's forecast endpoint. The starter defaults to Oujda and `Africa/Casablanca`; latitude, longitude, city and daily notification time can be changed in the agent settings. The public Open-Meteo API currently documents no API key for non-commercial use, a 10,000-call daily limit and CC BY 4.0 attribution requirements. This app adds a source credit to its weather message. Check the provider's current terms before using this for a commercial service or increasing volume.

### Football Pro

Preferred provider: API-Football (`API_FOOTBALL_KEY`). Its current published free plan lists 100 requests/day and includes fixtures, livescores and many other endpoints; coverage and history are limited by plan. The code makes one fixture request per daily run plus manual runs.

Alternative: football-data.org (`FOOTBALL_DATA_TOKEN`). Its current free plan lists 12 competitions, delayed scores/schedules and 10 requests/minute. Set one token or the other in `.env`. API-Football takes precedence if both are set.

Match ranking is preference-based, not an outcome prediction: favourite clubs rank first, then preferred competitions. It does not recommend bets or claim to predict results. Set favourite team names and competition names in Football Pro settings.

## Security and operational notes

- Change the default dashboard password before startup; the service refuses to start with the sample password.
- Keep port 8088 on a trusted LAN until you put it behind HTTPS and additional access controls. Do not expose it directly to the public internet.
- Telegram tokens are encrypted at rest. The encryption key is a separate secret and must be backed up.
- The admin dashboard uses HTTP Basic authentication. Use a strong password and HTTPS if accessing it outside your trusted LAN.
- The app does not store Telegram user phone numbers or group message histories. It processes bot-directed commands and keeps operational events.
- Keep Telegram privacy enabled initially. This starter handles explicit commands/mentions and scheduled messages; it does not need broad access to group conversations.
- Scheduler jobs are marked as attempted before a Telegram send to avoid duplicates. A failed scheduled run is logged; use **Run now** to retry.
- A football provider API key is optional at startup. Football Pro will report the missing key until you configure one.

## Similar projects researched

- **Minibot** is a self-hosted, Telegram-first Python assistant with persistent memory, tools, scheduling and specialist-agent delegation. Its documented pattern is a main agent delegating to named specialist definitions. It is a useful reference for agent skills and orchestration.
- **Praktor** is a self-hosted Telegram-connected agent orchestrator with named agents, routing, per-agent Docker isolation and a Mission Control dashboard. It is focused on coding agents, so it is more of a reference for the control plane than a direct weather/football product.
- **Telegram Mini Apps** can host a richer management interface inside Telegram. This first release is a responsive web dashboard; a Telegram Mini App entry point can be added after the control plane and authentication are proven.

## Current limitations

- Specialist identities are connected by manually pasting their BotFather tokens. Telegram managed-bot provisioning is not yet wired into the dashboard.
- The first set of working specialists is Weather Pro and Football Pro. More agent modules can be added without changing the Telegram transport or dashboard structure.
- Football Pro currently lists fixture-based recommendations only. Team-form weighting, lineup/injury analysis and live-score alerts are later enhancements.
- No LLM is required for weather or fixture retrieval. Natural-language routing is limited to explicit commands and addressed mentions in this release.
- No real Telegram group, bot token or football provider key has been connected or live-tested in this build environment.

### Telegram-managed bot provisioning (next integration)

Telegram's current Bot API documents Bot Management Mode. A manager bot can receive `managed_bot` updates and call `getManagedBotToken` for specialist bots created under its management. Telegram also documents a Bot-to-Bot Communication Mode for addressed messages and group coordination. The current XROB Community dashboard deliberately uses direct bot-token entry in v0.1; manager-mode provisioning can replace that manual step once the core group workflow is stable.


## Version 0.1.1 · File consolidation

This maintenance release reduces the project from 24 files to 17 files while keeping the main responsibilities separate. It combines specialist classes into `app/agents.py`, combines environment settings and token encryption helpers in `app/config.py`, and embeds the dashboard CSS and JavaScript in `app/static/index.html`. Telegram transport, the daily scheduler, database access and HTTP routes remain separate to preserve clear responsibilities.

The documented `.env.example` is now included in the archive. No database schema or stored data format was changed. Existing `data/community.db` files and existing encrypted Telegram tokens remain in place; keep the same `ENCRYPTION_KEY` when upgrading.

### Exact file-change report

**Modified**
- `app/config.py` — now also owns Fernet encryption/decryption helpers.
- `app/agents.py` — new consolidated module containing the base class, community, weather and football agents, and the registry.
- `app/main.py` — imports updated, static mount removed, version bumped to 0.1.1.
- `app/telegram.py` — imports secret decryption from `app.config`.
- `app/static/index.html` — now contains HTML, CSS and JavaScript in one file.
- `tests/test_core.py` — imports the consolidated agent module.
- `README.md` — updated structure and upgrade notes.

**Added**
- `.env.example` — documented starter settings.

**Deleted after merging**
- `app/security.py` — merged into `app/config.py`.
- `app/agents/__init__.py`, `app/agents/base.py`, `app/agents/community.py`, `app/agents/weather.py`, `app/agents/football.py` — merged into `app/agents.py`.
- `app/static/app.css`, `app/static/app.js` — merged into `app/static/index.html`.
- `RELEASE_NOTES.md` — merged into this README to keep one project guide.

**Inspected and unchanged**
- `app/database.py`, `app/scheduler.py`, `Dockerfile`, `docker-compose.yml`, `requirements.txt`, `.dockerignore`, `.gitignore`, `tests/` apart from the import update, and the persistent `data/` mount.

No existing database or Telegram token values are included in the source archive.
