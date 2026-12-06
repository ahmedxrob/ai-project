# XROB Community 0.3.0 — Release notes

## Home Assistant add-on packaging
- Added Home Assistant add-on metadata, Dockerfile, build configuration, icon and bashio launcher.
- Added the Web UI URL, TCP port 8088 and an Ingress sidebar panel.
- Persistent application state, SQLite database and generated Fernet key live in `/config`.
- Added configuration options for dashboard credentials, timezone, Telegram group ID and football data providers.

## Python file consolidation
- Merged shared settings, encryption, SQLite, Telegram transport, scheduler, FastAPI routes, BaseAgent contract and plugin discovery into `rootfs/main.py`.
- Retained only independent specialist implementation files in `rootfs/agents/`: `weatherpro.py`, `footballpro.py`, `community.py`.
- Removed `core.py` and the separate agent registry module.

## Home Assistant dashboard access
- Added an Ingress-aware relative API URL so the dashboard can load when opened inside the Home Assistant sidebar.
- Kept a direct Web UI link on port 8088, matching the existing XROB Assistant add-on experience.

## Compatibility
- Stable agent kinds remain `weather`, `football`, and `community`.
- SQLite tables and data format are unchanged. To migrate from the previous Docker Compose version, back up `data/community.db` and place it at `/config/community.db` before starting the add-on.
- Bot tokens remain encrypted; the Fernet key must be retained. Copy the previous `ENCRYPTION_KEY` to the add-on `encryption_key` option when migrating old encrypted token records. If the old key is unavailable, reconnect the Telegram bots.

## Validation performed
- Python compilation for merged main and each plugin.
- Unit tests for plugin discovery, plugin independence, Telegram addressed commands and token encryption.
- HTML and inline JavaScript syntax checks.
- YAML parsing and ZIP integrity checks.
- A Docker image build and a real Home Assistant Supervisor install were not available in this environment.
