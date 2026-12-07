# XROB Community v1.7.1 — stale-profile recovery and secret-safe logs

## Fixes

- Prevents `/api/overview` and `/api/agents` from failing when old or unsupported agent rows remain in SQLite.
- Hides retired specialist rows from active agent listings and detail lookups; unsupported residual plugin rows are shown as inactive instead of raising.
- Re-runs an idempotent retirement cleanup before Telegram polling starts, including case/whitespace-normalized legacy values and response cooldown state. General archive, diagnostics, bot tokens, other settings and keys remain preserved.
- Suppresses HTTPX and HTTPCore request URL INFO logs and redacts Telegram Bot API token URLs from log records.

**Security action required for anyone who shared earlier logs:** revoke and regenerate any Telegram bot tokens visible in those logs, then update the tokens stored in XROB Community. v1.7.1 prevents future request-URL logging from exposing them; it cannot invalidate already exposed credentials.

---

# XROB Community v1.7.0 — leaner agent team and smarter automatic routing

## Agent roster and collaboration

- Removed Football Historian, Football Fact Checker, Match Intelligence Scout and Prediction League Manager from the shipped agent modules, runtime registry, local-AI personas and autonomous/event destinations.
- Retired the score-prediction feature and its dedicated SQLite table. The upgrade migration removes old profiles, pending events, runtime state, autonomous publication keys and reply memory belonging to those four roles.
- Rewired Transfer Radar and Squad & Injury Scout reports directly to XROB Intelligence Keeper. League Race Analyst continues to share useful table context with Keeper.
- The active roster now consists of six physical Telegram bots and five logical specialists. Logical specialists continue to use the shared sender and do not create extra polling loops.

## More accurate and natural routing

- Extended deterministic command-free intent detection for natural phrasing about weather, solar generation, batteries, fixtures, scores, transfers, injuries, league standings, community summaries and system health.
- Narrowed fan-bot activation to supporter opinions and banter. Ordinary factual fixture/score questions mentioning Barcelona or Real Madrid are no longer intercepted by the fan personas.
- Kept one-lead-agent routing, optional local-AI colleague handoff, bounded retries, timeouts, event validation and publication deduplication.
- Verified King greetings are respectful and varied. Only the configured owner is addressed as My King / Your Majesty; other members are not assigned that identity.

## Link-free Telegram replies

- Centralized output sanitation now removes Markdown links, full URLs, bare domains/hostnames, and link/source headings before Telegram delivery.
- Publisher names and dates remain available as readable plain text. Search results are still treated as discovery leads, not independent fact checks.
- Removed stale phrasing implying a clickable report link from Squad Scout and fan-agent help replies.

## Dashboard, migrations and continuity

- Changed the initial Total Agents placeholder from a fabricated value to an em dash while the API data loads.
- App-version upgrades now preserve the group archive and diagnostic history as well as current settings, credentials, encryption key, offsets, schedules, reply memory and deduplication state.
- The v1.7.0 retirement migration removes only the four obsolete agent profiles and prediction-specific records/table. General group messages, unrelated settings and existing sender credentials remain intact.
- Kept the free-only model boundary: local AI is optional, keyless and limited to local/private-network endpoints. No paid AI API, new mandatory dependency, or model download is added.

## Verification

- Automated regression suite: **107 passed, 21 subtests passed**.
- `compileall` passed for all Python source and test modules.
- `config.yaml` and `build.yaml` parsed successfully.
- Dashboard inline JavaScript passed Node syntax validation; CSS parsed with no errors (301 rules); static HTML check found 75 unique IDs and 14 labelled form controls.
- FastAPI smoke test passed for health endpoint, unauthenticated dashboard denial, authenticated dashboard, and authenticated agent registry. The database seeded exactly 11 expected agent kinds; all four retired kinds were absent.
- ZIP integrity and the extracted packaged source are checked as part of release packaging.
- Live Telegram delivery, real Ollama inference, Home Assistant Supervisor access, physical-browser rendering and architecture-specific Docker builds are not performed in the source build workspace and must be checked on deployment.
