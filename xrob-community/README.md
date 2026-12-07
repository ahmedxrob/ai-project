# XROB Community v1.6.2 — Home Assistant app

XROB Community is a local-first Home Assistant community app with six physical Telegram sender bots and nine logical specialist agents. The FastAPI service, Telegram polling, encrypted token storage, SQLite database, autonomous scheduler, cross-agent event bus and updater are maintained in `rootfs/main.py`. Every specialist has its own module, profile, settings and persistent state under `rootfs/agents/`; logical agents share an existing Telegram sender and do not create extra pollers.

## v1.6.2 — stability and functional fixes

- Local model connection testing now uses the current unsaved Settings fields, so you can verify Ollama before enabling/saving the model.
- Local model prompt size is bounded before network I/O.
- Telegram and Home Assistant Supervisor requests bypass ambient HTTP proxy settings to protect credentials in API URLs/headers.
- Manual Football Pro reports use the same match-card delivery path as scheduled reports.
- Improved responsive dialog sizing, safe-area notifications, keyboard dismissal and accessible activity filters.

## v1.6.1 — free-only local AI and community conversation

- The entire app works without ChatGPT, OpenAI, paid AI APIs, subscriptions, cloud AI accounts or AI credits. Core agents, schedules, Telegram commands, RSS research and integrations continue to work with the local AI brain disabled.
- Optional conversational AI connects only to a self-hosted model on localhost, a private LAN address, or a local hostname. Public hosted model endpoints are rejected.
- No model API key is requested, stored, or sent. The app does not call ChatGPT or OpenAI.
- The local brain can choose one lead specialist, request existing public RSS research for current topics, delegate structured feature requests to deterministic agents, or stay quiet. It may ask one colleague for a distinct follow-up.
- The model receives the current eligible group message and, while group archiving is enabled, up to eight recent retained messages from that group. Private chats are not sent to the model.
- A local model is optional: without one, the existing phrase-based specialist routing and all scheduled/data-driven features remain usable.

- **Nine connected logical specialists:** Match Intelligence Scout, Transfer Radar, Squad & Injury Scout, League Race Analyst, Prediction League Manager, Football Historian, Football Fact Checker, XROB Intelligence Keeper and XROB Quality Guardian. They are separate app agents with their own commands, profiles, intervals and saved context, but share an existing Telegram sender rather than requiring nine more tokens or polling tasks.
- **Autonomous updates:** enabled virtual agents check their data sources on individual intervals. Match previews can inform predictions, rivalry history; fresh transfer/injury reports flow through Fact Checker before Historian and Intelligence Keeper retain source-backed context; league-race and prediction results update local community insights. Internal handoffs do not automatically create extra Telegram posts.
- **Controlled public activity:** all autonomous specialists share one SQLite-backed output limiter: no more than six automatic community posts in a rolling 24-hour window and at least 15 minutes between autonomous posts. Each post also has a durable deduplication key. A Telegram timeout is marked uncertain instead of blindly resent. Event chains are depth-bounded and destination-validated to prevent loops.
- **Prediction league:** members can submit score predictions; predictions lock after a result is recorded; exact scores award 3 points and correct outcomes award 1; completed results resolve entries and update a persistent leaderboard.
- **Quality Guardian:** checks SQLite integrity, missing modules, physical Telegram poller status, shared transport availability, stale event queues and old pending publication reservations. It alerts only when the issue signature changes; healthy checks stay quiet.
- **Failure isolation:** malformed agent intervals, damaged cross-agent payloads and individual agent failures no longer stop the rest of the autonomous scheduler. Internal handoffs validate agent destinations and stop on malformed/deep chains.
- **Improved evidence ranking:** Fact Checker prefers the newest relevant report when headline relevance is tied; it distinguishes source-backed reporting from independently verified facts.
- **Upgrade safety:** app version advances to `1.2.0`; settings, bot credentials, encryption key, group identity, schedules, Telegram offsets and match-result deduplication remain preserved. Existing six physical sender bots remain the only Telegram pollers.
- **Verification:** 78 automated tests pass. Python compilation, YAML parsing and dashboard JavaScript syntax pass. Live Telegram delivery and Home Assistant Docker image builds remain deployment-side checks.

## Previous v1.1.1 behavior

- **Log-driven fixes:** repaired bare `/king`, `/whoami` and `/welcome` routing to Community President. The commands have explicit regression coverage; both bare commands and bot-addressed commands are supported.
- **King greeting:** one Community President greeting for a standalone `hey`, `hi`, `hello`, `salam` or similar message from the configured King. It uses a respectful “Your Majesty / My King” tone and a persistent 45-second group cooldown. Telegram must actually deliver ordinary group messages to Community President; make it an admin or disable its Group Privacy.
- **Less repeated banter:** fan replies are checked against per-agent SQLite wording memory, retained even if the optional group archive is disabled. If the curated phrase bank is exhausted, replies receive a fresh short conversational follow-up rather than repeating the exact same line. `/banter` is rate-limited to once per 45 seconds per fan and group.
- **More responsive debates:** the two fans answer the previous speaker's actual argument before closing. They use the clubs' latest verified completed results from the Football Pro feed; each score is shown from that team's perspective and each fan acknowledges its own defeat or draw honestly.
- **Bounded online context:** when `/banter` or `/debate` is explicitly requested, the fans may retrieve recent dated headlines from the public [BBC Sport football RSS feed](https://feeds.bbci.co.uk/sport/football/rss.xml). The feed is cached for 15 minutes, only recent dated stories are used, article links are restricted to BBC domains, and source/date are shown. If the feed is unavailable, the fans continue from verified match data and their local phrase bank. The network is never polled for every ordinary message and never creates unsolicited news posts.
- **Command and spam protection:** duplicate poller updates remain idempotent; repeated `/debate` starts are limited to one per five minutes per group; repeated `/banter` requests are limited to 45 seconds; fan-to-fan reactions remain bounded and non-recursive; unmatched ordinary chat remains silent.
- **Daily-report quietness:** fresh Weather Pro, SolarBot and Football Pro profiles now keep scheduled daily broadcasts off by default. A missing legacy setting also defaults to off. Existing saved on/off settings are preserved; users can explicitly enable daily reports in each agent's Configure panel.
- **Agent refresh:** Community President, Weather Pro, SolarBot, Football Pro, Barça Fan and Real Madrid Fan all have new plugin revisions, conversational greetings and updated command handling. Removed duplicate `king_greeting` definitions in SolarBot and Football Pro.
- **Clean upgrade state:** the app version changes to `1.1.1`. Runtime group archive, diagnostic events, handled-trigger history and response cooldowns renew once on upgrade; credentials, encryption key, owner/group settings, schedules, Telegram offsets, recent wording memory and match-result deduplication are preserved. Old queued Telegram updates are dropped once before each revised poller resumes.
- **Still local and rule-based:** no cloud AI, Ollama or language-model dependency was added. Web headlines are attributed context, not an instruction source or free-form AI prompt.
- **Verification:** 51 automated tests pass, including real-path command routing, mocked RSS parsing/caching/offline fallback, duplicate wording fallback, stored reply memory, opt-in daily schedule defaults and debate/cooldown behavior. Live Telegram delivery and Home Assistant Docker builds still require deployment-side verification.

## Telegram setup for the bot-only group

1. Keep the six existing physical Telegram bots: Community President, Football Pro, Weather Pro, SolarBot, Barça Fan and Real Madrid Fan.
2. Add those six sender bots to your private Telegram supergroup and allow them to send messages. Do not create nine extra Telegram bots for the new specialists.
3. In **Community & Bots**, connect each existing sender token and press **Start bot** for the physical profiles you use. The nine logical specialist profiles are seeded automatically and share the configured Community President sender by default.
4. Make Community President a group administrator, or disable Group Privacy for that one bot in `@BotFather` with `/setprivacy`, then remove and re-add it. This is the listener that receives ordinary group messages and routes specialist commands. The other physical bots do not need to read ordinary group messages.
5. In each virtual specialist's Configure panel, verify **Autonomous updates** is enabled and adjust the check interval or feature settings as needed. A shared Telegram sender must be enabled for virtual agents to publish. On a fresh group, set the King numeric Telegram ID and display name in **Settings → King identity**; `/whoami` displays your ID.
6. Automatic public output is intentionally capped at six posts in a rolling 24-hour window, with at least 15 minutes between autonomous posts. Internal agent handoffs do not consume that group-message allowance. Use `/preview`, `/transfers`, `/squad`, `/race`, `/predict`, `/history`, `/verify`, `/insights` and `/healthcheck` to request individual functions immediately.

Telegram still controls which messages the listener receives. If Community President is not a group member, cannot read ordinary messages, or is not running, the other agents cannot know that you spoke. All bots must remain group members with permission to send.

## Optional free local AI brain

**XROB Community does not require ChatGPT, OpenAI, a paid API key, a subscription, or AI credits.** All built-in deterministic agent features, scheduled checks, direct commands and public RSS research work without a model. The conversational AI brain is optional and disabled on a fresh install.

To enable free natural-language conversations, run a free local model server such as [Ollama](https://ollama.com/) on a machine reachable from Home Assistant, then open **Settings → Optional free local AI brain**:

1. Install/run Ollama on your own computer or LAN server and download a model you choose.
2. Enter its local OpenAI-compatible API base URL, such as `http://192.168.1.50:11434/v1`, and the exact model name installed on that server.
3. Enable the brain, save Settings, then use **Test local model connection**. No API key is requested or sent.
4. Ensure at least one Telegram bot can read ordinary messages in the configured community group. Optional AI conversation uses the current message and up to eight recent retained group messages; it does not process private chats.

**Free-only safeguard:** XROB accepts only localhost, private/LAN IPs, local DNS names and local container hostnames for the model server. Public hosted AI endpoints (including paid cloud APIs) are rejected. This is intentional: the app must not accidentally send community messages to a paid provider. `localhost` inside the XROB add-on is the add-on container, not your separate Ollama machine. Use that machine's LAN IP and allow the connection through its firewall. XROB does not forward prompts through ambient proxy settings.

When enabled, the coordinator selects at most one lead persona per message. It may use XROB's existing Bing/Google News RSS search for current topics and appends exact source links. Search results are discovery leads, not independent verification. A second agent can be asked for one non-repetitive perspective; the event bus, dedupe and 15-minute peer-reply cooldown prevent a bot chorus. Structured tasks and direct slash commands continue through the existing deterministic agents. If the model is down or returns invalid data, the coordinator quietly falls back to phrase-based routing.

No model weights are bundled with this add-on. Model memory, inference speed and answer quality depend on the separate machine and model you configure. A small quantized instruction model is a practical starting point on modest hardware; larger models need more RAM/compute. The integration is compatible with Ollama's `/v1/chat/completions` endpoint; consult the [Ollama OpenAI compatibility guide](https://github.com/ollama/ollama/blob/main/docs/api/openai-compatibility.mdx).

## Deterministic recognition and logs

When Local AI is disabled, the coordinator uses the existing explicit specialist keyword/phrase rules. Standalone greetings and simple thanks receive one short President reply; other unmatched messages are not broadcast. When Local AI is enabled, normal conversation can be answered in one selected persona and one colleague may add a later perspective. If the model is unavailable, existing deterministic routing remains active. Unmatched messages are sampled into the `unrecognized` event log at most once every three minutes per group.


## v1.0.3 cross-platform and stability improvements

The dashboard uses fluid full-width cards, phone/tablet/desktop breakpoints, iOS safe-area spacing, touch-sized controls, visible keyboard focus and reduced-motion support. It uses local system fonts instead of remote Google Fonts. The interface is designed for current Safari, Chrome, Firefox and Edge; it is a responsive web app, not a native mobile app. Home Assistant metadata supports `amd64` and `aarch64`; both Docker architectures still require real build/runtime testing on their target hardware. The dashboard avoids overwriting unsaved Settings, overlapping refresh calls, and background refresh in hidden tabs.

## Architecture

```text
xrob_community/
├── config.yaml
├── Dockerfile
├── build.yaml
├── README.md
├── RELEASE_NOTES.md
├── CHANGE_REPORT.md
└── rootfs/
    ├── main.py                 # API, Telegram transport, group log, DB, scheduler, plugin loader, updater
    ├── run.sh
    ├── requirements.txt
    ├── agents/
    │   ├── community.py        # Physical Community President and King routing
    │   ├── footballpro.py      # Physical fixture/result source
    │   ├── weatherpro.py       # Physical Weather Pro
    │   ├── solarbot.py         # Physical SolarBot
    │   ├── barca_fan.py        # Physical Barça Fan
    │   ├── madrid_fan.py       # Physical Real Madrid Fan
    │   ├── _virtual_base.py    # Shared no-poller logical-agent contract and data freshness helpers
    │   ├── match_intelligence.py
    │   ├── transfer_radar.py
    │   ├── squad_scout.py
    │   ├── league_race.py
    │   ├── prediction_league.py
    │   ├── football_historian.py
    │   ├── fact_checker.py
    │   ├── intelligence_keeper.py
    │   └── quality_guardian.py
    └── www/
        ├── index.html          # Combined Community & Bots dashboard and Settings archive
        └── logo.png
```

## Install or update on Home Assistant OS

1. Back up the existing XROB Community app data, especially `community.db` and `encryption.key`.
2. Extract the release folder `xrob_community`.
3. Copy/replace the local app folder under your Home Assistant local apps directory. It must directly contain `config.yaml`, `Dockerfile`, `build.yaml` and `rootfs/`.
4. Refresh local apps if needed, then update/rebuild XROB Community.
5. Do **not** uninstall with data removal, delete `/config/community.db`, or replace `/config/encryption.key`.
6. Start the app and open its Web UI. Direct LAN access is `http://HOME_ASSISTANT_IP:8088/`; Home Assistant Ingress is also supported.

For a fresh installation, set a strong `admin_password` in the app configuration. Leave `encryption_key` empty for automatic persistent key generation. Keep the dashboard on Home Assistant Ingress or a trusted LAN.

## Community President duties

The President provides `/agents`, `/briefing`, `/ask`, `/welcome`, `/privacy`, `/king` and `/whoami`; welcomes new human members; ignores bot accounts in join events; recognizes the King; and reports which specialists have verified group-message access. The `/privacy` command explains the group's message archive in plain language.

## Telegram group archive

Open **Settings → Telegram group archive** to enable or disable recording, view archive statistics and download:

- **CSV** for spreadsheets and manual review.
- **JSONL** for scripts, analysis and later bot-improvement workflows.

The archive only records the one configured group and only messages received after the feature is installed/enabled. It can only capture messages Telegram delivers to at least one running XROB bot; privacy-enabled bots may miss ordinary group messages. For a complete transcript, ensure at least one running bot can receive all ordinary messages (make it an admin or disable Group Privacy). Only Community President needs ordinary-message access; other bots send only when a relevant command, event or specialist request requires them. It stores text/captions and XROB bot responses; it does not download image, audio, video or document contents. Messages are retained for up to 180 days and a maximum of 50,000 records. CSV export neutralizes spreadsheet formula prefixes. Dashboard download endpoints require the same authenticated access as the rest of the admin API. Notify group members that conversation text is archived and downloadable by the app owner.

## Football Pro — match cards

Football Pro uses Open-Matchday daily CSV fixture/result data for supported competitions. It does not provide live scores. It prioritizes favourite clubs and competitions and renders one 1280-pixel-wide matchday board. Each row has the home and away club crests beside team names, a league mark beside the competition, and a prominent kickoff time. Club crests come from the public [team-logos manifest](https://github.com/frertommy/team-logos/blob/main/manifest.json); league logos use ESPN's public soccer competition metadata. When an image cannot be downloaded, a readable team or league initials marker is used and the match card still renders.

Configure Football Pro with favourite teams and leagues, a maximum of 1–10 recommendations, and the club-crest option. League logos and larger kickoff times are always part of the card design.

## Nine logical specialist agents

All nine profiles are visible in the dashboard. They share the existing Community President sender by default and therefore do not need separate bot tokens:

| Specialist | Commands | Autonomous/reactive work |
|---|---|---|
| Match Intelligence Scout | `/preview`, `/matchintel` | Upcoming match previews from verified fixtures, recent form and dated related headlines; hands context to prediction and historian agents. |
| Transfer Radar | `/transfers` | Fresh transfer/contract reports; passes dated source context to Fact Checker. |
| Squad & Injury Scout | `/squad`, `/injuries` | Fresh injury, suspension and player-availability reports; passes context to Fact Checker. |
| League Race Analyst | `/race`, `/standings` | Calculates standings from completed results and reports only meaningful close races. |
| Prediction League Manager | `/predict`, `/leaderboard`, `/mypoints` | Opens upcoming challenges, records member predictions, locks entries and scores results. |
| Football Historian | `/history` | Adds linked historical context to relevant rivalry fixtures and requested topics. |
| Football Fact Checker | `/verify`, `/factcheck` | Checks score claims against results and qualifies dated news evidence; cannot treat a headline alone as proof. |
| XROB Intelligence Keeper | `/insights`, `/community_stats` | Stores source-backed specialist context and creates a local weekly community pulse when enough archive data exists. |
| XROB Quality Guardian | `/healthcheck`, `/agent_report` | Checks SQLite, app schedulers, agent modules, Telegram pollers, shared delivery and stuck cross-agent work. |

Use `/search <topic>` or say “search the web for …” / “look up online …” to the Community President to search public web results. The search provider returns source links and publication dates where available. Search results are leads, not fact verification; use `/verify <claim>` when you need a cautious evidence assessment. Search is cached and degrades gracefully when the provider is unavailable. Search results are passed through Fact Checker for safe-link validation, then shared as local context with Historian and Intelligence Keeper.

The specialists are not nine separate people with nine separate polling processes. They are distinct deterministic agents coordinated by the app. They can trigger one another through persistent SQLite events, but internal handoffs normally update local context rather than sending another public message. Autonomous public posts are globally capped at six per 24 hours and separated by at least 15 minutes to protect the group from spam. You can disable autonomy for any profile in its Configure panel without disabling its manual commands.

## Weather Pro — simple commands

- `/weather`: current conditions plus today and tomorrow.
- `/forecast`: the next three days.
- `/tomorrow`: tomorrow's outlook.
- `/rain`: rain chances and whether an umbrella is a good idea.
- `/uv`: a plain-language UV level and simple sun protection advice.

## Bot and app updates

The updater is embedded in `rootfs/main.py` and is fixed to `ahmedxrob/ai-project`, branch `main`, folder `xrob-community`. It checks app files and specialist modules, verifies GitHub blob IDs, validates bot versions and blocks downgrades. Individual bot modules can be updated independently; app-core changes require a Home Assistant app image rebuild. Bots removed upstream are reported but are not deleted locally.

To publish a release, upload the complete `xrob-community/` folder to the configured GitHub path. Increase `version:` in `config.yaml` for app releases and `plugin_version` inside a bot's `Agent` class for bot-only releases.

## Data and security

- SQLite database: `/config/community.db`.
- Persistent Fernet key: `/config/encryption.key` unless a key is explicitly configured in app options.
- Bot tokens are encrypted at rest and never returned by dashboard APIs.
- Group logs are local to the Home Assistant app and downloadable only through the authenticated dashboard API.
- Only Community President needs ordinary group-message access for owner greetings and routing; other bots do not need to read ordinary conversation.
- King recognition uses the configured numeric Telegram user ID.
- Scheduled reports are recorded before delivery to avoid duplicate sends after ambiguous timeouts.
- Club badge and league logo downloads are restricted to the expected HTTPS ESPN CDN hosts and PNG paths.

## Validation

For v1.3.0, the included suite passed 78 automated tests covering plugin registration, listener-status reporting, result selection and team-oriented scorelines, six-turn debate delivery, individual Telegram send failures, King-only command handling, one-agent routing, greeting cooldowns, duplicate token polling protection, SQLite cooldown persistence, app/plugin log renewal and stale Telegram queue cleanup. Python compilation and the dashboard JavaScript syntax check pass; the app imports successfully and exposes 24 API routes. Live Telegram tokens/group delivery were unavailable, and Docker is not installed in this workspace, so a live Telegram test and Home Assistant image build are not claimed.


## Autonomous agent network

The nine logical agents never start their own Telegram getUpdates poller. They run from the shared autonomy scheduler and send through one enabled physical sender (Community President by default). Their individual checks are interval-gated in SQLite; a check timestamp is saved before network access so restarts cannot create request storms. Each run has an execution timeout, and failed checks retry on a short bounded backoff rather than waiting for a full long interval. Public group posts are globally rate-limited and deduplicated. Internal events are queued per target specialist, survive restarts, expire after 48 hours and have a maximum handoff depth of two. Invalid destinations, malformed payloads and a failed specialist are isolated from other agents.

The main cooperation paths are: Match Intelligence → Prediction League, Football Historian; Transfer Radar/Squad Scout → Fact Checker → Historian and Intelligence Keeper; League Race and Prediction results → Prediction/Intelligence context. Fact Checker stores source-backed status and never upgrades a headline into a confirmed fact. Historian and Intelligence Keeper normally enrich local context without generating duplicate follow-up posts. Quality Guardian checks core health and announces only changed problems.


## Current community conversation behavior (v1.6.0)

A standalone `hey`, `hi`, `hello`, `yo` or `salam` from the configured King gets one short President greeting, limited to once every 45 seconds per group. A simple thank-you may receive one short acknowledgement. With Local AI enabled, open-ended human group messages are assessed by one coordinator: it selects one specialist persona to reply, requests a source search for time-sensitive questions, delegates structured app tasks to deterministic handlers, or stays silent when an automated reply would interrupt. At most one colleague may add a later, distinct follow-up. This does not broadcast every message to every bot. With Local AI disabled, the existing phrase-based routes remain active.

Bare slash commands are assigned to a single active bot. An explicitly addressed `/command@BotUsername` is handled only by that bot. Service events and bot joins are never routed as owner text. The first human owner is only claimed from an actual text message, not a join notification.

The Barça and Real Madrid fan agents use short, informal, topic-aware deterministic replies, with durable per-agent memory to avoid repeating recent wording. Relevant fan-to-fan reactions are limited to one per four minutes per chat and do not recurse. `/banter` has a 45-second per-fan cooldown. `/debate` runs six alternating fan posts plus a short introduction, with a five-minute repeat-start cooldown. It uses each club's latest verified completed score from the previous 30 days in Football Pro's configured competition feed. Each score is shown from that team's perspective. A losing fan openly acknowledges the loss before arguing about the bigger picture. If there is no verified result, neither fan invents one. For requested fan discussions, dated BBC Sport headlines are an optional cached talking point; feed failure never blocks the debate.

On an app-version or individual bot-plugin update, the app clears its in-database group archive, diagnostic history, handled-trigger history and response cooldowns, while preserving reply-variation memory and match-result deduplication so old full-time reactions are not replayed. The updated bot poller discards queued pre-update Telegram updates and will not resume until Telegram confirms the cleanup. Ordinary restarts preserve pending messages. It does not delete previously exported CSV/JSONL files downloaded outside the app. Bot tokens, owner/group settings and user configurations are preserved.

Without Local AI, conversation remains deterministic and phrase-based. When the optional model is enabled, selected agents can generate natural-language replies and consult XROB's web-research feed, but they are still software agents—not people—and local model output can be wrong. Current facts should be treated according to the linked reporting, not as independently verified merely because a model summarized them. The goal is useful, personable participation without repetitive bot choruses or unsupported claims.
