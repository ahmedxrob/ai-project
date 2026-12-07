# XROB Community v1.7.0 — Home Assistant app

XROB Community is a local-first Telegram community for Home Assistant. It combines six physical Telegram sender bots with five logical specialists. The FastAPI dashboard, Telegram polling, encrypted token storage, SQLite database, local AI coordinator, autonomous scheduler and cross-agent event bus are maintained in `rootfs/main.py`. Logical specialists share an existing Telegram sender and do not create extra Telegram pollers.

## Free-only design

- All built-in functions work without ChatGPT, OpenAI, paid APIs, subscriptions, cloud AI accounts or AI credits.
- Public RSS/web research and supported open data feeds are used without a paid API key. Availability depends on those public providers; source failures fall back cleanly.
- Optional conversational AI can connect to a free model running on your own computer or private LAN, for example an Ollama server. No model weights are bundled and no cloud provider is contacted.
- The local AI brain is optional and off by default. With it disabled or unreachable, deterministic natural-language routing, direct commands, autonomous checks and the dashboard continue working.
- The local model connection is restricted to localhost/private-LAN/local-hostname addresses. Public hosted AI endpoints and API-key fields are not supported.

## v1.7.0 — simplified agent team and reliability improvements

- Retired four specialist roles: Football Historian, Football Fact Checker, Match Intelligence Scout and Prediction League Manager. Their modules, registration, dashboard profiles, scheduled runs and event destinations are removed. The old score-prediction feature and its dedicated table are retired as well.
- The remaining team has 11 agents: six physical bots and five logical specialists. Existing custom bot credentials and unrelated settings are preserved during upgrade.
- Transfer Radar and Squad & Injury Scout now pass source-backed findings directly to Intelligence Keeper for local memory. League Race Analyst also shares useful table context with Keeper. No old handoff targets remain.
- Natural-language routing is broadened for weather, energy, football fixtures, transfers, injuries, standings, community summaries and health questions. Fan bots are routed for supporter opinions and banter, not ordinary factual fixture questions.
- The verified owner is addressed respectfully as **My King** or **Your Majesty** in direct replies. Other group members are not incorrectly called King.
- Telegram output is cleaned centrally: Markdown links, full URLs, bare hostnames and link/source headings are removed from bot replies. Publisher names and publication dates can remain as plain text.
- App version upgrades now preserve the local group archive and diagnostic history. The retirement migration removes old specialist profiles, old queued work, their runtime state and the prediction table without deleting general community messages, current bot credentials, settings or encryption key.
- The dashboard no longer shows a fabricated agent count before the API finishes loading. Existing mobile dialog, notification and accessible-control improvements remain.

## Current team

### Physical Telegram sender bots

| Agent | Responsibility | Main commands |
|---|---|---|
| XROB Community President | Welcome, owner recognition, community setup, shared routing and web search | `/start`, `/agents`, `/briefing`, `/ask`, `/search`, `/welcome`, `/king`, `/whoami`, `/privacy`, `/id`, `/help` |
| Football Pro | Fixtures, results, teams and competition schedules | `/matches`, `/week`, `/teams`, `/leagues`, `/help` |
| Weather Pro | Weather, forecast, rain and UV information | `/weather`, `/forecast`, `/rain`, `/uv`, `/help` |
| XROB SolarBot | Solar generation, hourly output, battery and inverter information where configured sensors are available | `/solar`, `/generation`, `/hourly`, `/battery`, `/help` |
| Barça Fan | Supporter conversation, banter and coordinated debate | `/banter`, `/debate`, `/help` |
| Real Madrid Fan | Supporter conversation, banter and coordinated debate | `/banter`, `/debate`, `/help` |

### Logical specialists (five)

| Agent | Responsibility | Main commands | Default check interval |
|---|---|---|---:|
| Transfer Radar | Recent transfer and contract reporting; rumours remain labelled as reports | `/transfers`, `/transfer` | 45 min |
| Squad & Injury Scout | Dated injury, suspension and availability reports; avoids recycling old or undated claims | `/squad`, `/injuries` | 50 min |
| League Race Analyst | League-table position, points gaps and changes in the title/top-four/relegation picture | `/race`, `/standings` | 12 hours |
| XROB Intelligence Keeper | Local community activity counts, retained research context and recurring community insights | `/insights`, `/community_stats` | 7 days |
| XROB Quality Guardian | Database integrity, agent registry, pollers, scheduler and publication-queue health | `/healthcheck`, `/agent_report` | 5 min |

Intervals are check schedules, not promises that a new message will be published each time. A specialist remains quiet when it has no new, useful, evidence-backed update.

## Automatic behaviour and collaboration

- A plain-text message from the configured King is checked once by the shared router. A clear intent is sent to one relevant agent; the app does not broadcast the same message to all six bots.
- Examples: weather/umbrella questions go to Weather Pro; battery/inverter questions go to SolarBot; fixture/score questions go to Football Pro; transfer questions go to Transfer Radar; injuries and player availability go to Squad Scout; table/race questions go to League Race Analyst; community-history questions go to Intelligence Keeper; system-health questions go to Quality Guardian.
- Barça Fan and Real Madrid Fan are reserved for supporter opinions and banter. Factual match questions are handled by Football Pro.
- A standalone greeting from the verified King receives one respectful, varied President greeting. Greetings from other members are not misidentified as the King.
- With Local AI enabled and a local model configured, open-ended group conversation can be handled by one selected specialist persona. The coordinator may request a public RSS search or ask one colleague for a distinct, short follow-up. It may also stay silent when a reply would interrupt.
- With Local AI disabled, all deterministic routes and all scheduled/data-driven functions continue to work. Unmatched casual chat is intentionally not answered by a canned bot; this avoids spam.
- Specialists exchange bounded internal events. Event chains are destination-validated and depth-limited. A failed specialist does not stop the remaining schedule.
- Autonomous public messages share a persistent rate limiter and deduplication store. Internal context handoffs do not automatically become extra group posts.

## Telegram setup

1. Create/connect the six physical Telegram bots you plan to use. Logical specialists do not need their own bot tokens.
2. Add the physical sender bots to your private Telegram supergroup and allow them to send messages.
3. Make Community President a group administrator or disable Group Privacy for that listener bot so Telegram delivers ordinary human group messages to it. Remove/re-add the bot after changing privacy settings.
4. Connect tokens in **Community & Bots**. Start only the physical bots you use; logical specialists share the configured delivery bot.
5. Send `/id@BotUsername` in the target group or enter the group ID in Settings.
6. Confirm the King identity in Settings or use `/whoami` from the intended owner account. The first human speaker is used only for initial bootstrap when the owner/group have not yet been configured.
7. Enable the logical agents you want. Use **Quiet check** to test a capability without posting publicly; use **Send test** only when you intentionally want a Telegram message.

Telegram's bot privacy settings matter: Community President must receive regular group messages for automatic routing to work. A bot that cannot see group messages can still send messages if its token and permissions are configured.

## Optional local AI (free)

The local AI brain uses an OpenAI-compatible chat-completions endpoint, but it is restricted to private/local network endpoints and sends no API key. It is optional; there is no dependency on ChatGPT, OpenAI, a subscription or paid credits.

1. Install and run a local model server separately, for example Ollama, on a computer reachable from the Home Assistant add-on.
2. In **Settings → Optional local AI brain**, enable the feature and enter the model server base URL ending in `/v1` and the exact installed model name.
3. For a model on another computer, use that computer's private LAN address, not `localhost` inside the add-on container.
4. Use **Test local model connection** before saving/enabling conversation routing.
5. Enable all-member conversation only after informing group members that their messages and a small recent group context may be sent to the local model server. Private chats are not sent through the group conversation coordinator.

A local model is not bundled and needs sufficient RAM/CPU/GPU resources on its host. Model quality and response speed depend on the model and hardware. Without a running model, XROB remains fully functional through its deterministic agents, commands and free data feeds; open-ended conversation will be more limited.

## Web research and evidence handling

- The virtual specialists use cached public RSS/search feeds (including Bing RSS and Google News RSS) for current football topics.
- Transfer and squad stories must pass relevance and age checks before being eligible for autonomous reporting. Undated discovery results are not used for autonomous announcements.
- Search leads are not independent fact verification. Transfer rumours remain rumours unless a source confirms an agreement or completion. Injury return dates can change.
- Telegram replies never include clickable links or raw domains. The title, publisher name and publication time may be shown in ordinary text.
- Public-feed availability is not guaranteed; when sources are unavailable, agents avoid inventing an answer and continue without web context.

## Reliability, storage and upgrade notes

- Six physical bots own Telegram polling. Logical agents share the President's sender by default and do not start additional getUpdates loops.
- The autonomy scheduler persists check times, isolates each agent with a timeout, retries failures with bounded backoff and records diagnostics. Queued internal events are deduplicated, destination-validated and expire after 48 hours.
- App-version upgrades preserve the group archive, diagnostic history, handled-trigger history, response cooldowns, agent reply-variation memory, settings, credentials, encryption key, polling offsets, schedules and match-result deduplication. Old queued agent events are closed when the app is upgraded.
- The v1.7.0 migration permanently removes the four retired agent profiles and the prediction-entry table because those features no longer exist. General group messages and unrelated settings are preserved. Back up the database before upgrading.
- Individual bot-plugin self-updates have a separate runtime-history reset policy; review the confirmation shown by the updater before accepting one.
- Telegram updates queued before a changed poller revision are discarded once, preventing old commands from replaying after a plugin update. Ordinary restarts preserve pending updates.

## Project layout

```text
xrob_community/
├── config.yaml
├── build.yaml
├── Dockerfile
├── README.md
├── RELEASE_NOTES.md
├── CHANGE_REPORT.md
├── rootfs/
│   ├── main.py
│   ├── requirements.txt
│   ├── run.sh
│   ├── agents/
│   │   ├── _virtual_base.py
│   │   ├── community.py
│   │   ├── footballpro.py
│   │   ├── weatherpro.py
│   │   ├── solarbot.py
│   │   ├── barca_fan.py
│   │   ├── madrid_fan.py
│   │   ├── transfer_radar.py
│   │   ├── squad_scout.py
│   │   ├── league_race.py
│   │   ├── intelligence_keeper.py
│   │   └── quality_guardian.py
│   └── www/
│       ├── index.html
│       └── logo.png
└── tests/
```

## Verification boundaries

The source package is checked with automated unit/regression tests, Python compilation, YAML parsing, dashboard JavaScript syntax, CSS parsing, static HTML checks and FastAPI/API smoke tests. Mocked model-server requests do not prove a real model is installed or reachable. Live Telegram delivery, a real Home Assistant Supervisor environment, browser rendering on physical phones and amd64/aarch64 container builds must be verified on the target installation.
