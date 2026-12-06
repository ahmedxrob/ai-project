# XROB Community · v0.2.1

A self-hosted multi-agent control room. Each specialist runs as its own Telegram bot identity, while one FastAPI service manages the shared network, bot tokens, schedules, reports and activity.

## Included

- Responsive dashboard with agent cards, schedules, settings, activity and Telegram integrations.
- Separate Telegram long-polling client for every configured bot token.
- Fernet-encrypted Telegram tokens in SQLite.
- Shared Telegram group destination, with optional per-agent group overrides.
- Weather Pro: current conditions and a two-day local forecast from Open-Meteo.
- Football Pro: daily fixtures ranked against favourite teams and competitions.
- XROB Community: specialist directory and group helper.
- Persistent timezone-aware daily scheduler.
- Dynamic agent discovery: adding a plugin does not require editing the core app, Telegram hub, scheduler, API routes or dashboard.

XROB Community is a separate application. It does not modify or depend on your existing XROB Assistant/Mikasa database.

## Project structure

```text
xrob-community/
├── app/
│   ├── main.py                  # FastAPI routes, auth and app lifecycle
│   ├── core.py                  # Config + database + Telegram + scheduler
│   ├── agents/
│   │   ├── __init__.py          # Base contract + auto-discovery
│   │   ├── weatherpro.py        # Weather Pro only
│   │   ├── footballpro.py       # Football Pro only
│   │   └── community.py         # Community helper only
│   └── static/index.html        # Complete dashboard: HTML/CSS/JS
├── tests/test_core.py
├── data/.gitkeep
├── .env.example
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── .dockerignore
├── .gitignore
└── README.md
```

The platform's former `config.py`, `database.py`, `telegram.py` and `scheduler.py` have been merged into `app/core.py`. The specialists are deliberately *not* merged: each bot has one independent Python file directly inside `app/agents/`.

## How plugin discovery works

At startup, XROB scans every direct Python file in `app/agents/`, excluding `__init__.py` and private files whose names start with `_`. Each plugin file must export a class named `Agent` that extends `BaseAgent`. The filename is a readable label (such as `weatherpro.py`); the class `kind` is the stable internal/database identifier (such as `weather`). They do not need to match. Each plugin declares its own metadata, commands, schedule behaviour, default config and settings form fields. The app builds the dashboard create/edit form from this metadata. Duplicate `kind` values are rejected so one plugin cannot silently replace another.

### Develop a bot independently

To add News Pro, create only this new file:

`app/agents/newspro.py`

```python
from app.agents import BaseAgent


class Agent(BaseAgent):
    kind = "news"
    sort_order = 30
    display_name = "News Pro"
    description = "Personalized news briefings."
    icon = "📰"
    default_id = "news-pro"
    protected = False
    scheduled = True

    natural_language_triggers = ("news", "headlines")
    natural_language_command = "news"
    telegram_commands = [
        {"command": "news", "description": "Get today's headlines"},
        {"command": "help", "description": "Show News Pro help"},
        {"command": "id", "description": "Show this chat ID"},
    ]

    # These keys are the only settings the API will accept for this bot.
    config_fields = {"timezone", "daily_time", "topics"}
    settings_fields = [
        {"key": "daily_time", "label": "Daily briefing time", "type": "time", "default": "08:00"},
        {"key": "topics", "label": "Topics", "type": "list", "placeholder": "One topic per line"},
    ]

    @classmethod
    def default_config(cls, timezone):
        return {"timezone": timezone, "daily_time": "08:00", "topics": []}

    async def report(self):
        return "📰 NEWS PRO\nYour personalized briefing is ready."

    async def handle_command(self, command, argument, chat_id):
        if command in {"news", "report", "status"}:
            return await self.report()
        return await super().handle_command(command, argument, chat_id)
```

Then restart the container. News Pro will automatically appear in:

- `/api/agent-types` and the dashboard's Add Agent menu;
- the specialist filters and cards;
- Telegram command registration;
- the daily scheduler when `scheduled = True`;
- the SQLite agent list when created in the dashboard.

No changes to `main.py`, `core.py`, the plugin registry, dashboard HTML or existing bots are required.

#### Agent contract

| Class attribute / method | Purpose |
|---|---|
| `kind` | Unique stable internal key, e.g. `news`; does not have to match the filename |
| `display_name`, `description`, `icon` | Dashboard identity |
| `default_id` | Optional seed record ID; leave empty to make it addable only from the dashboard |
| `protected` | Prevent deletion of built-in core agents |
| `scheduled` | Include or exclude the daily scheduler |
| `telegram_commands` | BotFather-style command menu registered with Telegram |
| `natural_language_triggers`, `natural_language_command` | Trigger words for private chats / explicitly addressed group messages |
| `config_fields` | Allow-list of configuration keys accepted by the API |
| `settings_fields` | Dashboard form descriptors: `text`, `time`, `number`, `email`, `url`, `list`, `textarea`, `checkbox`, `select` |
| `default_config(timezone)` | Initial configuration for a new instance |
| `report()` | Produce the specialist's response/report |
| `handle_command(command, argument, chat_id)` | Handle Telegram commands; call `super()` for common help/report behaviour |

For unusual validation, override `validate_config(incoming, existing)` in the plugin and return the merged configuration or raise `ValueError` with a safe validation message. Keep provider-specific clients and helper logic inside that agent's own file where practical. If the specialist grows substantially, it can still import helper modules from a separate shared utility package, but the main plugin entry point remains one independent file. Install extra Python dependencies by updating `requirements.txt` only when the new plugin needs them.

## Architecture

```text
Browser dashboard
       |
       v
FastAPI control plane  ---- SQLite (agents, encrypted tokens, settings, events)
       |
       +---- app/core.py
       |       +-- Telegram Hub -> one polling loop per connected specialist bot
       |       +-- Daily Scheduler -> dynamic plugin reports
       |       +-- encrypted token/config helpers + database functions
       |
       +---- app/agents/<specialist>pro.py
               +-- external provider API
               +-- specialist-specific preferences and report logic
               +-- commands and settings metadata
```

## Telegram setup

1. Create a separate Telegram bot for each specialist using `@BotFather`.
2. Add all specialist bots to the same Telegram supergroup and allow them to send messages.
3. Connect each token from its agent card in the XROB dashboard.
4. Send `/id@YourCommunityBot` in the group and save the returned chat ID in Settings.
5. Use addressed commands such as:

   ```text
   /weather@WeatherProBot
   /matches@FootballProBot
   /agents@XrobCommunityBot
   ```

Replace the example usernames with the actual bot usernames. Keep group privacy enabled initially. The backend coordinates agents internally; the bots do not need to read one another's messages or generate noisy bot-to-bot loops. Scheduled reports are sent directly by each corresponding bot.

## Install on Debian with Docker

1. Copy the project directory to your Debian Docker host.
2. Create a private environment file:

   ```bash
   cp .env.example .env
   ```

3. Set a unique dashboard password in `.env`. Generate an encryption key:

   ```bash
   python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

4. Put the generated key in `ENCRYPTION_KEY`. Keep it secret and back it up. Existing tokens cannot be decrypted if the key is lost or changed.
5. Start the application:

   ```bash
   docker compose up -d --build
   docker compose logs -f xrob-community
   ```

6. Open `http://SERVER-IP:8088` and sign in with `ADMIN_USERNAME` / `ADMIN_PASSWORD`.
7. Connect and enable the specialist bots from their dashboard cards.
8. Set the Telegram group ID and timezone under Settings.
9. Add a football provider token to `.env` and restart the container if you want live fixture data.

The database is `./data/community.db`. Back up both `data/` and `.env` (especially `ENCRYPTION_KEY`). The application does not include your live database or bot secrets in the source ZIP.

## Configuration and data providers

### Environment variables

| Variable | Purpose |
|---|---|
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | Dashboard HTTP Basic credentials |
| `ENCRYPTION_KEY` | Fernet key for bot tokens at rest |
| `APP_TIMEZONE` | Global IANA timezone; defaults to `Africa/Casablanca` |
| `TELEGRAM_GROUP_ID` | Default destination for scheduled reports |
| `API_FOOTBALL_KEY` | Preferred football fixtures provider |
| `FOOTBALL_DATA_TOKEN` | Alternative football fixtures provider |
| `DATABASE_PATH` | SQLite database path; defaults to `/data/community.db` |
| `LOG_LEVEL` | Application log level |

### Weather Pro

Uses Open-Meteo. The starter defaults to Oujda and `Africa/Casablanca`; the bot settings let you change city, coordinates, daily time and rain-alert threshold. Open-Meteo's public forecast API does not require an API key for non-commercial use, subject to its current terms, usage limits and attribution requirements. The forecast message includes a source credit.

### Football Pro

Uses API-Football when `API_FOOTBALL_KEY` is set; otherwise it uses football-data.org when `FOOTBALL_DATA_TOKEN` is set. API coverage and request limits depend on the selected plan. Match ranking is preference-based: favourite teams are prioritized, followed by favourite competitions. It is not a prediction of match outcomes and does not recommend bets.

## Security and operational notes

- The app refuses to start with the sample dashboard password. Choose a strong unique value.
- Keep port 8088 on your trusted LAN until HTTPS and additional access controls are configured. Do not expose it directly to the public internet.
- Bot tokens are encrypted before being stored in SQLite and are never returned by the dashboard API.
- Do not change the encryption key while existing tokens are saved unless you first reconnect/re-encrypt them.
- The dashboard uses HTTP Basic authentication; use HTTPS outside a trusted local network.
- The service processes bot-directed messages and stores operational events, not whole group chat histories.
- Scheduler runs are recorded per local date to avoid repeated posts after restarts. A failed post is logged; use Run now to retry.
- If an agent plugin file is removed while its database record exists, polling and scheduling for that agent pause safely; restore the file to resume it.

## Verification status for v0.2.1

- 11 unit tests pass, including plugin auto-discovery and agent-isolated settings validation.
- FastAPI smoke test passes: dashboard authentication, dynamic catalog, seeded agent records, create/edit agent config and dashboard serving.
- Python compilation and inline JavaScript syntax checks pass.
- No live Telegram token, Telegram group or football provider key was configured during this build, so external bot/provider delivery has not been live-tested.

## v0.2.1 file-change report (from v0.2.0)

**Added / relocated**
- `app/agents/weatherpro.py` — Weather Pro entry point, moved from `app/agents/weather/agent.py`.
- `app/agents/footballpro.py` — Football Pro entry point, moved from `app/agents/football/agent.py`.
- `app/agents/community.py` — Community helper entry point, moved from `app/agents/community/agent.py`.

**Modified**
- `app/agents/__init__.py` — discovers direct `*.py` plugins, validates each exported `Agent` class and rejects duplicate `kind` identifiers.
- `app/main.py` — application/API version updated to 0.2.1.
- `app/static/index.html` — dashboard version labels updated to 0.2.1.
- `tests/test_core.py` — checks direct-file discovery and adding a new plugin file without central edits.
- `README.md` — documents the flat agent layout and updated developer workflow.

**Deleted**
- `app/agents/weather/agent.py` — moved to `app/agents/weatherpro.py`.
- `app/agents/football/agent.py` — moved to `app/agents/footballpro.py`.
- `app/agents/community/agent.py` — moved to `app/agents/community.py`.

**Inspected and unchanged**
- `Dockerfile`, `docker-compose.yml`, `requirements.txt`, `.env.example`, `.dockerignore`, `.gitignore`, `data/.gitkeep`.

The project keeps the same shared core and data files; only the agent plugin layout changed from nested folders to direct files. The database `kind` values (`weather`, `football`, `community`) and stored bot-token ciphertext are unchanged. Keep the same `.env` and `data/` when upgrading.
