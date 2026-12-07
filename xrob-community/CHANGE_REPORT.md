# Change report — XROB Community v1.7.1

## Modified files

- `config.yaml`: advanced add-on version to 1.7.1; no port, ingress, architecture, or secret-setting names changed.
- `rootfs/main.py`: adds idempotent normalized cleanup for retired profiles and their runtime/publication/reply/cooldown records; excludes retired kinds from database list/detail reads; makes unsupported profile serialization fail-safe; adds Telegram token URL redaction and disables HTTPX/HTTPCore request URL INFO logging.
- `tests/test_virtual_agents.py`: tests stale retired rows against `/api/overview` and `/api/agents`, safe serialization of unknown kinds, and case/whitespace-normalized cleanup.
- `tests/test_credential_transport.py`: verifies HTTP request logs redact token URLs and HTTPX/HTTPCore request logging is suppressed.
- `README.md`: documents the v1.7.1 upgrade fixes and security behavior.
- `RELEASE_NOTES.md`: adds v1.7.1 notes and the required credential rotation warning for previously exposed tokens.

## Added files

- None.

## Deleted files

- None beyond the four specialist files already deleted in v1.7.0.

## Inspected and retained

- All 11 active agent modules, the local-only AI layer, RSS research, Telegram polling/delivery, Home Assistant API integration, dashboard files, requirements, Dockerfile, build config, run script and existing data schema remain in place.
- No additional dependencies or paid services were added.

## Database migration behavior

- Re-runs removal of the four retired kinds using `lower(trim(kind))`, so mixed-case or padded legacy values are cleaned.
- Removes associated agent events, runtime state, autonomous publication rows, reply-memory entries and response cooldowns, then removes the stale agent profiles.
- Drops the retired prediction-only table if it still exists.
- Preserves unrelated agent profiles and credentials, current configuration, encryption key, general group messages and diagnostic events.
- Active agent listing/detail queries also hide these retired kinds as a fail-safe if database cleanup is delayed or a partial package is deployed. Unknown non-retired plugin records serialize as inactive/unsupported and do not crash dashboard APIs.

## Security behavior

- HTTPX and HTTPCore request URL INFO logs are suppressed because Telegram embeds bot tokens in URL paths.
- A log filter redacts Telegram Bot API token URLs if such a URL is included in a propagated log record.
- Previously exposed bot tokens cannot be revoked by software; the owner must rotate them in BotFather and update the replacement values in the app.

## Verification

- `pytest -q`: **110 passed, 21 subtests passed**.
- Python compilation passed.
- YAML validation passed.
- Dashboard JavaScript, CSS and static HTML checks passed (dashboard assets unchanged from v1.7.0).
- Regression tests execute the overview and agent-list route functions with a simulated stale `fact_checker` row and confirm no HTTP 500 occurs.
- ZIP integrity and tests against extracted packaged sources must be confirmed before release.
- Live Telegram, real Home Assistant deployment and real local-model inference remain untested here.

## Root cause from uploaded log

The log shows `/api/overview` and `/api/agents` failing inside `_safe_agent()` because the database returned `kind='fact_checker'` after that agent type had been removed from the v1.7.0 registry. The API assumed every stored row mapped to an installed plugin and raised `ValueError`, causing HTTP 500. v1.7.1 filters retired profiles at database read time, repeats cleanup during startup and safely handles unsupported records.
