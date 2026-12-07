# XROB Community v1.6.2 — stability and functional fixes

- Fixed the dashboard's local-model connection test so it tests the URL and model currently entered in Settings, even before the settings are saved or Local AI is enabled. Saving remains a separate action.
- Added bounded message/context validation before local model requests, with clear errors instead of forwarding oversized prompts.
- Disabled inherited HTTP proxy settings for Telegram Bot API and Home Assistant Supervisor API clients so bot tokens and Supervisor bearer credentials are not silently forwarded through environment-configured proxies.
- Fixed manual physical-agent report delivery to use the same report renderer as scheduled reports. Football Pro's combined match-card output is now used when pressing **Run report**, rather than being bypassed by plain-text delivery.
- Improved mobile dialog sizing, safe-area toast placement, activity-filter accessibility labels and Escape-key dismissal for report dialogs.
- Kept local AI optional and local-only; no paid API, subscription, model download, or new runtime dependency was added.

## Verification

- `pytest -q`: 110 passed, 11 subtests passed.
- Python compilation, dashboard JavaScript syntax, YAML parsing, API route smoke tests and direct-auth checks passed.
- Live Ollama inference, Telegram delivery, real Home Assistant Supervisor access and amd64/aarch64 image builds still require deployment-side testing.

# XROB Community v1.6.1

## Free-only local AI and no paid-service dependency

- Clarified that every built-in feature works without ChatGPT, OpenAI, a paid API key, subscription, or AI credits.
- Restricted the optional conversational model endpoint to localhost, private/LAN IPs, local DNS names and local container hostnames. Public hosted AI endpoints are rejected by validation.
- Removed API-key configuration and Authorization-header support from the local AI brain. The local model request sends no API key.
- Updated dashboard copy and settings so users are guided to a free self-hosted model such as Ollama. The brain remains optional; deterministic agents, schedules, RSS research and direct commands continue without it.
- Existing legacy encrypted API-key setting, if present from v1.6.0, is ignored and never sent.

## Verification

- `pytest -q`: 103 passed, 11 subtests passed. Python compilation, YAML parsing and dashboard JavaScript syntax passed. Live Ollama, Telegram and Home Assistant deployment remain installation-side checks.

# XROB Community v1.6.0

## Optional local AI brain and conversational collaboration

- Added an opt-in OpenAI-compatible local model client for Ollama, LM Studio and other local chat-completions servers. It adds no mandatory dependency, no bundled weights and no paid cloud service.
- The original v1.6.0 dashboard allowed an optional endpoint key; v1.6.1 removes that capability and blocks public endpoints. Current configuration is local-only and keyless.
- Added a context-aware coordinator that chooses one lead agent, searches existing public RSS sources for fresh topics, delegates data-driven tasks to deterministic handlers, or stays silent when a reply would interrupt.
- Added a bounded colleague handoff so one selected agent may add one distinct follow-up after the lead agent. Persistent event processing, deduplication and cooldowns prevent reply loops and bot choruses.
- Enabled ordinary group-member natural conversation only when Local AI is enabled and the all-members option is on; the King identity and existing deterministic command paths remain intact.
- Current group messages and up to eight recent retained group messages may be sent to the configured model endpoint. Private chats are not sent. Owners should inform members when group archiving and AI conversation are enabled.
- The local model endpoint must be reachable from the add-on. For a separate Ollama host, use its private LAN address rather than `localhost` inside the add-on container.
- Retained v1.5.0's autonomous scheduler isolation, bounded retries, Bing/Google News fallback, URL validation and event depth/deduplication controls.

## Verification boundaries

- Verification in this build workspace: `pytest -q` → 102 passed, 5 subtests passed; Python compilation passed for `rootfs/main.py` and every agent module; `config.yaml` and `build.yaml` parsed successfully; dashboard inline JavaScript passed `node --check`.
- Local model inference, Telegram group privacy/permissions, real RSS provider availability, Home Assistant ingress and amd64/aarch64 image builds require deployment-side testing and are not claimed as live-verified.
