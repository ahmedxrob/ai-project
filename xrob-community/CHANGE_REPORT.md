# Change report — XROB Community v1.6.2

## Files changed

### Modified
- `config.yaml`: advanced the Home Assistant app version to 1.6.2.
- `rootfs/main.py`: added an unsaved-configuration local model connection test path; validates and bounds model message context; disables ambient proxies for Telegram Bot API and Supervisor API requests; fixes manual physical-agent report delivery to use the common renderer (including Football Pro match cards).
- `rootfs/www/index.html`: local model test button now sends the current URL/model fields; added accessible names for activity filters, safer mobile dialog sizing, safe-area toast positioning, and Escape-key dismissal/focus for report dialogs.
- `tests/test_local_ai.py`: adds tests for unsaved endpoint testing, public endpoint rejection, context bounds and API route behavior.
- `tests/test_credential_transport.py`: verifies Telegram token validation and message delivery do not inherit environment proxy settings.
- `tests/test_manual_report_delivery.py`: verifies manual physical-agent reports use the standard report renderer.
- `README.md`: documents v1.6.2 functional and security fixes.
- `RELEASE_NOTES.md`: adds v1.6.2 release notes and verification boundaries.

### Added
- `tests/test_manual_report_delivery.py`: regression coverage for manual report rendering.
- `tests/test_credential_transport.py`: regression coverage for credential-safe HTTP transport.

## Inspected but unchanged
- `rootfs/agents/*.py`: all 15 agent modules inspected at the integration level; no speculative agent behavior changes made without live data-source tests.
- `rootfs/requirements.txt`, `Dockerfile`, `build.yaml`, `rootfs/run.sh`: no new dependencies or build/runtime changes required.
- SQLite schema and user data model: unchanged; existing `community.db` and `encryption.key` remain compatible.

## Verification
- `pytest -q`: 110 passed, 11 subtests passed.
- Python compilation passed for the main app and all agent modules.
- Dashboard JavaScript syntax and CSS parser checks passed; static HTML checks found no duplicate IDs or unlabeled visible form controls.
- YAML parsing passed for `config.yaml` and `build.yaml`.
- FastAPI lifespan/API smoke tests passed for health, dashboard authentication, overview, agent types, agents, settings and events.
- Live Telegram, Ollama, Home Assistant Supervisor and Docker multi-architecture deployment tests are not available in this workspace and are not claimed.
