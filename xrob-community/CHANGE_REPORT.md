# XROB Community 0.3.0 — exact file-change report

Compared with `xrob-community-0.2.1.zip`.

## Added
- `xrob_community/config.yaml` — Home Assistant add-on identity, schema, port, Web UI, Ingress panel, and architecture declaration.
- `xrob_community/Dockerfile` — builds the app on the Home Assistant Python base image.
- `xrob_community/build.yaml` — Home Assistant image mapping for amd64.
- `xrob_community/icon.png` — add-on icon, matching the XROB Assistant visual identity.
- `xrob_community/rootfs/main.py` — consolidated FastAPI application, settings, encryption, SQLite database, Telegram transport, scheduler, agent base contract, and plugin discovery.
- `xrob_community/rootfs/run.sh` — bashio launcher; reads add-on options, maps persistent storage to `/config`, and generates a persistent Fernet key if none is supplied.
- `xrob_community/rootfs/requirements.txt` — runtime dependencies in the add-on image.
- `xrob_community/rootfs/agents/weatherpro.py` — independent Weather Pro specialist.
- `xrob_community/rootfs/agents/footballpro.py` — independent Football Pro specialist.
- `xrob_community/rootfs/agents/community.py` — independent Community specialist.
- `xrob_community/rootfs/www/index.html` — self-contained dashboard, with API URLs compatible with both direct Web UI and Home Assistant Ingress.
- `xrob_community/tests/test_addon.py` — tests for plugin discovery, independent configuration, Telegram command addressing, and secret encryption.
- `xrob_community/README.md` — add-on installation, configuration, migration, and specialist-development instructions.
- `xrob_community/RELEASE_NOTES.md` — release summary and compatibility notes.
- `xrob_community/CHANGE_REPORT.md` — this report.

## Modified / migrated content
- The former `app/main.py` API and app lifecycle are migrated into `rootfs/main.py`.
- The former `app/core.py` settings, database, encryption, Telegram Hub, and scheduler are merged into `rootfs/main.py`.
- The former `app/agents/__init__.py` BaseAgent contract and plugin registry are merged into `rootfs/main.py`.
- The specialist plugins are relocated from `app/agents/` into `rootfs/agents/`; each remains its own file and retains its database `kind` (`weather`, `football`, `community`).
- The former `app/static/index.html` is relocated to `rootfs/www/index.html`; the API URL helper now supports Home Assistant Ingress paths and the UI version label is updated to 0.3.0.

## Deleted from the previous standalone layout
- `app/main.py` — merged into `rootfs/main.py`.
- `app/core.py` — merged into `rootfs/main.py`.
- `app/agents/__init__.py` — registry and BaseAgent moved into `rootfs/main.py`.
- `app/agents/weatherpro.py` — moved to `rootfs/agents/weatherpro.py`.
- `app/agents/footballpro.py` — moved to `rootfs/agents/footballpro.py`.
- `app/agents/community.py` — moved to `rootfs/agents/community.py`.
- `app/static/index.html` — moved to `rootfs/www/index.html`.
- `docker-compose.yml` — no longer needed for native Home Assistant add-on installation.
- `Dockerfile` — replaced by the Home Assistant add-on Dockerfile.
- `.env.example` — replaced by the Home Assistant add-on Configuration tab and `config.yaml` schema.
- `.dockerignore` and `.gitignore` — removed from this add-on package; runtime secrets/data stay in Home Assistant-managed `/config`.
- `tests/test_core.py` — replaced by `tests/test_addon.py`.
- `data/.gitkeep` — persistent data now resides in the add-on configuration mount at `/config`.
- The old `app/` directory tree is removed.

## Verification
- Python compilation passed for `rootfs/main.py` and all specialist files.
- 7/7 included unit tests passed.
- FastAPI lifespan, health endpoint, authenticated dashboard, agent catalog, agent list, and overview smoke test passed.
- Home Assistant `config.yaml` and `build.yaml` parsed; add-on slug, amd64 declaration, Ingress port, and Web UI URL checked.
- Shell syntax check passed for `rootfs/run.sh`.
- HTML static IDs: 53 unique; no duplicate static IDs.
- Inline dashboard JavaScript syntax check passed.
- ZIP integrity verified.
- Docker CLI and a Home Assistant Supervisor instance were unavailable in this build environment; image build and real Supervisor installation were not run.
