# Change report — XROB Community v1.8.0

## Added
- `rootfs/init.py` — single production Python entrypoint containing the API, SQLite layer, Telegram transport, Community Brain, six real bot implementations, five embedded skills, routing, autonomous scheduler, event bus and report API.
- `ROADMAP.md` — report-driven development plan and release gate.
- `tests/test_embedded_skills.py` — regression coverage for embedded skills, migrations, startup order and the single-file runtime (renamed from `tests/test_virtual_agents.py`).

## Deleted
- `rootfs/main.py` — replaced by `rootfs/init.py`.
- `rootfs/agents/__init__.py`
- `rootfs/agents/_virtual_base.py`
- `rootfs/agents/barca_fan.py`
- `rootfs/agents/community.py`
- `rootfs/agents/footballpro.py`
- `rootfs/agents/intelligence_keeper.py`
- `rootfs/agents/league_race.py`
- `rootfs/agents/madrid_fan.py`
- `rootfs/agents/quality_guardian.py`
- `rootfs/agents/solarbot.py`
- `rootfs/agents/squad_scout.py`
- `rootfs/agents/transfer_radar.py`
- `rootfs/agents/weatherpro.py`
- `tests/test_virtual_agents.py` — renamed to `tests/test_embedded_skills.py`.
- `IDEAS_BACKLOG.md` — replaced by the architecture-aligned `ROADMAP.md`.
- Runtime GitHub self-updater endpoints and UI controls (removed from the old `rootfs/main.py` / `rootfs/www/index.html` implementation).

## Modified
- `Dockerfile` — copies and compiles only `/app/init.py`; no runtime agent folder.
- `config.yaml` — release version `1.8.0`.
- `rootfs/run.sh` — starts `/app/init.py`.
- `rootfs/www/index.html` — removes separate virtual-agent and updater UI, adds embedded-skill settings/test buttons and the Community Brain report download.
- `README.md` — documents the six-bot/five-skill design, commands, setup and limitations.
- `RELEASE_NOTES.md` — records the v1.8.0 changes.
- `tests/test_credential_transport.py` — imports the new single runtime module.
- `tests/test_fan_agents.py` — imports the new runtime and removes updater-specific test assumptions.
- `tests/test_local_ai.py` — tests the `CommunityBrain` class.
- `tests/test_manual_report_delivery.py` — tests the real-bot delivery path without virtual-agent branches.
- `tests/test_web_research.py` — tests the embedded-skill research base.

## Database migration
- Legacy Transfer Radar, Squad & Injury Scout and League Race profiles are migrated into `Football Pro.config.internal_skills`.
- Legacy Intelligence Keeper and Quality Guardian profiles are migrated into `Community President.config.internal_skills`.
- Per-skill options, disabled monitoring preferences, stable runtime state and deduplication identity are retained; non-canonical legacy skill state IDs are consolidated into each skill's stable ID.
- The five separate specialist profile rows are removed. Their event destinations remain valid and are dispatched through the host bot.
- The four previously retired specialists and Prediction League data remain retired.
- General group archive, diagnostic history, six real bot credentials, encryption key and unrelated settings are preserved.

## Preserved / unchanged
- `build.yaml`, `rootfs/requirements.txt`, `icon.png`, `logo.png`, `rootfs/www/logo.png` and the six real Telegram bot identities.
- No new paid API, cloud AI account or Python runtime dependency is introduced.
- Development tests stay separate under `tests/` and are not copied into the Docker runtime image.
