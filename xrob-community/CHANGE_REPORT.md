# Change report — XROB Community v1.7.0

## Modified files

- `config.yaml`: advanced app version to 1.7.0; retained the existing Home Assistant port, ingress, architecture and options contract.
- `rootfs/main.py`: removed four retired profiles from runtime registration, personas and event destinations; added the retirement migration; preserved app-upgrade archive/diagnostic history; improved natural-language intent routing; narrowed factual-vs-fan routing; strengthened link/domain sanitation; retained King-only greeting/addressing and optional free local AI behavior.
- `rootfs/agents/_virtual_base.py`: changed web-research handoffs to Intelligence Keeper and kept Telegram research output link-free; removed an unused link extraction.
- `rootfs/agents/transfer_radar.py`: changed research handoff target to Intelligence Keeper.
- `rootfs/agents/squad_scout.py`: changed research handoff target to Intelligence Keeper and removed stale wording that implied Telegram links.
- `rootfs/agents/league_race.py`: routes useful league context to Intelligence Keeper only.
- `rootfs/agents/intelligence_keeper.py`: stores incoming research/football context and league-race notes without dependency on retired specialist types.
- `rootfs/agents/barca_fan.py`, `rootfs/agents/madrid_fan.py`: updated help wording to avoid stale link language.
- `rootfs/www/index.html`: removed a fabricated initial agent count and retained the dynamically populated five-specialist setup text and responsive/accessibility improvements.
- `tests/test_virtual_agents.py`: added regression coverage for agent retirement, migration, update blocking, natural-language routing, King-only greetings and link/domain removal; removed tests for features that no longer ship.
- `tests/test_fan_agents.py`: updated upgrade-preservation expectations.
- `README.md`: rewrote team roster, commands, automatic routing, free-only local AI, privacy, web research and upgrade behavior for v1.7.0.
- `RELEASE_NOTES.md`: documented v1.7.0 removals, routing, link sanitation and migration behavior.

## Deleted files

- `rootfs/agents/fact_checker.py`
- `rootfs/agents/football_historian.py`
- `rootfs/agents/match_intelligence.py`
- `rootfs/agents/prediction_league.py`

## Inspected and retained

- Six physical bot modules: `community.py`, `footballpro.py`, `weatherpro.py`, `solarbot.py`, `barca_fan.py`, `madrid_fan.py`.
- Five logical specialist modules: `transfer_radar.py`, `squad_scout.py`, `league_race.py`, `intelligence_keeper.py`, `quality_guardian.py`.
- `rootfs/requirements.txt`, `Dockerfile`, `build.yaml`, `rootfs/run.sh`: no new dependencies or container build changes were required.
- Existing local-AI client/settings, Telegram credential transport, database encryption key, bot credentials and unrelated settings: retained.

## Migration impact

On the first v1.7.0 startup, the app deletes profiles, queued events, runtime state, autonomous publication records and reply memory for the four retired specialist kinds, and drops the prediction-only `prediction_entries` table. It preserves general group messages, diagnostic history, unrelated agent profiles, all current credentials/settings and encryption key. Back up the database before upgrading.

## Verification

- `pytest -q`: **107 passed, 21 subtests passed**.
- `compileall` passed for all Python source and test modules.
- `config.yaml` and `build.yaml` parsed successfully.
- Dashboard JavaScript passed Node syntax validation; CSS parsed with no errors (301 rules); static HTML check found 75 unique IDs and 14 labelled form controls.
- FastAPI smoke test passed for `/healthz`, unauthenticated dashboard denial, authenticated dashboard and authenticated `/api/agents`; the app registered exactly 11 expected agent kinds and no retired kinds.
- Final ZIP integrity and extracted-package tests passed.
- Live Telegram, real local-model inference, Home Assistant Supervisor, physical mobile browser and amd64/aarch64 deployment tests require the user's installation and are not represented as completed here.
