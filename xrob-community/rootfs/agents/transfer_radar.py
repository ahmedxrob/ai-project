from __future__ import annotations

from typing import Any

from main import AgentError
from agents._virtual_base import DEFAULT_TRACKED_TEAMS, VirtualAgent

TRANSFER_TERMS = ("transfer", "signing", "signed", "deal agreed", "bid", "loan", "contract extension", "contract talks", "agrees terms", "medical", "release clause", "transfer window")


class Agent(VirtualAgent):
    sort_order = 41
    kind = "transfer_radar"
    plugin_version = "1.5.0"
    display_name = "Transfer Radar"
    description = "Tracks fresh transfer and contract stories from dated football news sources, with duplicate suppression."
    icon = "🔁"
    default_id = "transfer-radar"
    autonomous_interval_minutes = 45
    natural_language_triggers = ("transfer news", "transfer rumors", "transfer rumours", "who is signing", "transfer market", "new signing", "contract extension")
    natural_language_command = "transfers"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id", "max_age_hours", "favorite_teams"}
    telegram_commands = [
        {"command": "transfers", "description": "Show recent transfer stories"},
        {"command": "transfer", "description": "Show recent transfer stories"},
        {"command": "help", "description": "Show Transfer Radar commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Post new transfer stories automatically", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Check transfer sources every (minutes)", "type": "number", "min": 5, "max": 1440, "default": 45},
        {"key": "max_age_hours", "label": "Maximum story age (hours)", "type": "number", "min": 1, "max": 96, "default": 36},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value["max_age_hours"] = 36
        value["favorite_teams"] = list(DEFAULT_TRACKED_TEAMS)
        return value

    async def stories(self) -> list[dict[str, str]]:
        items = await self.news(40)
        max_age = max(1, min(96, int(self.config.get("max_age_hours", 36))))
        favorites = [str(value).casefold().strip() for value in self.config.get("favorite_teams", []) if str(value).strip()]
        result = []
        for item in items:
            age = self.headline_age_hours(item)
            title = str(item.get("title") or "").casefold()
            if age is None or age < -1 or age > max_age or not any(term in title for term in TRANSFER_TERMS):
                continue
            if favorites and not any(team in title for team in favorites):
                continue
            result.append(item)
        if not result:
            teams = ", ".join(str(value) for value in self.config.get("favorite_teams", [])[:8])
            query = "latest football transfer and contract news" + (f" for {teams}" if teams else "")
            for item in await self.search_web(query, 6):
                title = str(item.get("title") or "").casefold()
                combined = title + " " + str(item.get("snippet") or "").casefold()
                if not any(term in combined for term in TRANSFER_TERMS):
                    continue
                if favorites and not any(team in combined for team in favorites):
                    continue
                result.append({
                    "title": item.get("title", ""), "link": item.get("link", ""),
                    "source": item.get("source", "web search"),
                    "published_at": item.get("published_at", ""),
                    "snippet": item.get("snippet", ""),
                })
        return result

    async def report(self) -> str:
        items = await self.stories()
        if not items:
            return "🔁 No recent, dated transfer story passed the source and freshness checks. I'll stay quiet rather than recycle an old rumour."
        return "🔁 Recent transfer watch\n\n" + "\n\n".join(self.format_article(item) for item in items[:4]) + "\n\nRumours are not confirmations; check the source wording before treating a deal as complete."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🔁 Transfer Radar tracks dated transfer, contract and loan reports. Try /transfers. I label reports as reports, not confirmed signings."
        if command in {"transfers", "transfer", "report", "status"}:
            return await self.report()
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        items = await self.stories()
        for item in items:
            # Search snippets without a source publication date are useful for
            # manual discovery, but never eligible for autonomous breaking-news posts.
            if self.headline_age_hours(item) is None:
                continue
            key = str(item.get("link") or item.get("title") or "").strip()
            if not key or self.already_published("transfer-news:" + key):
                continue
            return self.envelope(
                "🔁 Transfer Radar · fresh report\n" + self.format_article(item) + "\n\nThis is a report, not a confirmed transfer unless the source explicitly says it is completed.",
                "transfer-news:" + key,
                event_type="football_news",
                payload={"article": item, "category": "transfer"},
                targets=["intelligence_keeper"],
            )
        return None
