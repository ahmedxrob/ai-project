# XROB Community Home Assistant Add-on

XROB Community is a separate Home Assistant add-on from XROB Assistant. It provides one dashboard to manage multiple independent Telegram specialist bots. Each specialist stays in its own Python file; the shared backend, database, Telegram transport, scheduler, API and plugin registry are consolidated into `rootfs/main.py`.

## What is included

- Weather Pro (`rootfs/agents/weatherpro.py`)
- Football Pro (`rootfs/agents/footballpro.py`)
- XROB Community (`rootfs/agents/community.py`)
- Responsive dashboard (`rootfs/www/index.html`)
- Separate Telegram bot token per specialist, encrypted at rest
- Daily reports using the configured Home Assistant add-on timezone
- Persistent SQLite database and generated encryption key under `/config`

## Install as a Home Assistant add-on

This release is packaged as a Home Assistant add-on (not a standalone Docker Compose project).

### Option A — Local add-on

1. In Home Assistant, enable Advanced Mode in your user profile.
2. Copy the complete `xrob_community` folder to the Home Assistant add-ons directory `/addons/xrob_community/` using the Samba or SSH add-on.
3. Open **Settings → Add-ons → Add-on Store**, open the three-dot menu and choose **Check for updates** / reload local add-ons.
4. Find **XROB Community** under **Local add-ons**, install it, and open its Configuration tab.
5. Set a strong `admin_password`. Keep `encryption_key` empty to let the add-on generate and persist one automatically. Save and start the add-on.
6. Open the add-on Web UI or the XROB Community sidebar panel.

If the local add-on is not listed, verify that the `config.yaml` and `Dockerfile` are directly inside `/addons/xrob_community/`, not one directory deeper.

### Option B — Custom add-on repository

Place `xrob_community/` at the root of a Git repository, publish it to your own GitHub account, then add that repository URL under **Settings → Add-ons → Add-on Store → Repositories**. Refresh the store and install XROB Community. A GitHub repository URL is not bundled because the user's repository does not yet exist.

## Add-on settings

| Setting | Purpose |
|---|---|
| `admin_username` | Dashboard username |
| `admin_password` | Required dashboard password |
| `encryption_key` | Optional Fernet key; blank generates a persistent key in `/config/encryption.key` |
| `timezone` | IANA timezone; default `Africa/Casablanca` |
| `telegram_group_id` | Shared Telegram supergroup ID |
| `api_football_key` | Optional API-Football key |
| `football_data_token` | Optional football-data.org token |
| `log_level` | Logging verbosity |

The database is `/config/community.db`. The generated token-encryption key is `/config/encryption.key`. Back up the entire add-on configuration directory. Do not delete or replace the encryption key while encrypted Telegram bot tokens exist.

## Telegram setup

1. Create one Telegram bot per specialist through `@BotFather`.
2. Add the bot accounts to one Telegram supergroup and allow them to send messages.
3. Open XROB Community, connect each token on its own agent card, and enable that agent.
4. Send `/id@YourCommunityBot` in the group, then save the returned group ID in Settings.
5. Use addressed commands such as `/weather@WeatherProBot` and `/matches@FootballProBot`.

Each bot has its own identity and polling loop. Group commands should be explicitly addressed to prevent duplicate responses. Scheduled reports are sent by the corresponding specialist bot.

## Add a new specialist

Create one file directly inside `rootfs/agents/`, for example `newspro.py`. The file must export an `Agent` class extending `BaseAgent` from `main`:

```python
from main import BaseAgent

class Agent(BaseAgent):
    kind = "news"
    display_name = "News Pro"
    description = "Personalized daily news briefing."
    icon = "📰"
    default_id = "news-pro"
    scheduled = True
    config_fields = {"timezone", "daily_time", "topics"}
    settings_fields = [
        {"key": "daily_time", "label": "Daily briefing time", "type": "time", "default": "08:00"},
        {"key": "topics", "label": "Topics", "type": "list", "placeholder": "One topic per line"},
    ]

    @classmethod
    def default_config(cls, timezone):
        return {"timezone": timezone, "daily_time": "08:00", "topics": []}

    async def report(self):
        return "📰 NEWS PRO\nYour briefing is ready."
```

Restart the add-on after adding the plugin. The registry discovers direct `*.py` files and the dashboard renders the declared settings automatically. Do not reuse an existing `kind`. Existing database kinds (`weather`, `football`, `community`) are unchanged.

## Developer tests

The bundled tests can be run from the add-on folder in a Python environment with `rootfs/requirements.txt` installed:

```bash
python -m unittest discover -s tests -v
python -m py_compile rootfs/main.py rootfs/agents/*.py
```

## Network and security

- The dashboard is exposed on TCP 8088 and through Home Assistant Ingress.
- Dashboard HTTP Basic authentication is still required behind ingress.
- Keep direct port access on a trusted LAN; use a secure Home Assistant access method when accessing remotely.
- Telegram tokens are encrypted before database persistence and are never returned from the API.
- No real Telegram token or provider key is included in this source archive.

See [CHANGE_REPORT.md](CHANGE_REPORT.md) for the exact added, migrated, modified, and deleted relative paths.

## Release 0.3.0

- Converted to a native Home Assistant add-on layout with `config.yaml`, Home Assistant base image, launcher, persistent `/config` mapping, Web UI and sidebar Ingress panel.
- Merged the old `app/main.py`, `app/core.py` and `app/agents/__init__.py` into `rootfs/main.py`.
- Kept one independent plugin file per specialist under `rootfs/agents/`.
- Moved the self-contained dashboard to `rootfs/www/index.html`.
- Database schema and stable agent `kind` identifiers remain compatible with 0.2.1 when the old database is copied to `/config/community.db`.
