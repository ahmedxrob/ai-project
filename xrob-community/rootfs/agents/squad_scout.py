from __future__ import annotations

from typing import Any

from main import AgentError
from agents._virtual_base import DEFAULT_TRACKED_TEAMS, VirtualAgent

SQUAD_TERMS = ("injury", "injured", "injury update", "fitness", "hamstring", "knee injury", "ankle", "surgery", "ruled out", "unavailable", "suspended", "suspension", "return to training", "back in training", "setback")


class Agent(VirtualAgent):
    sort_order = 42
    kind = "squad_scout"
    plugin_version = "1.5.0"
    display_name = "Squad & Injury Scout"
    description = "Tracks recent player availability, injuries and suspensions from dated football reporting."
    icon = "🩺"
    default_id = "squad-scout"
    autonomous_interval_minutes = 50
    natural_language_triggers = ("injury news", "injury update", "who is injured", "who is suspended", "player availability", "squad news", "is he fit", "is he injured")
    natural_language_command = "squad"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id", "max_age_hours", "favorite_teams"}
    telegram_commands = [
        {"command": "squad", "description": "Show recent injury and squad reports"},
        {"command": "injuries", "description": "Show recent injury reports"},
        {"command": "help", "description": "Show Squad Scout commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Post new injury/suspension reports automatically", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Check squad sources every (minutes)", "type": "number", "min": 5, "max": 1440, "default": 50},
        {"key": "max_age_hours", "label": "Maximum story age (hours)", "type": "number", "min": 1, "max": 96, "default": 36},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value.update({"max_age_hours": 36, "favorite_teams": list(DEFAULT_TRACKED_TEAMS)})
        return value

    async def stories(self) -> list[dict[str, str]]:
        items = await self.news(40)
        max_age = max(1, min(96, int(self.config.get("max_age_hours", 36))))
        favorites = [str(value).casefold().strip() for value in self.config.get("favorite_teams", []) if str(value).strip()]
        selected = []
        for item in items:
            age = self.headline_age_hours(item)
            title = str(item.get("title") or "").casefold()
            if age is not None and -1 <= age <= max_age and any(term in title for term in SQUAD_TERMS):
                if favorites and not any(team in title for team in favorites):
                    continue
                selected.append(item)
        if not selected:
            teams = ", ".join(str(value) for value in self.config.get("favorite_teams", [])[:8])
            query = "latest football injury suspension and squad availability news" + (f" for {teams}" if teams else "")
            for item in await self.search_web(query, 6):
                title = str(item.get("title") or "").casefold()
                combined = title + " " + str(item.get("snippet") or "").casefold()
                if not any(term in combined for term in SQUAD_TERMS):
                    continue
                if favorites and not any(team in combined for team in favorites):
                    continue
                selected.append({
                    "title": item.get("title", ""), "link": item.get("link", ""),
                    "source": item.get("source", "web search"),
                    "published_at": item.get("published_at", ""),
                    "snippet": item.get("snippet", ""),
                })
        return selected

    async def report(self) -> str:
        items = await self.stories()
        if not items:
            return "🩺 No fresh, dated injury or squad-availability report passed the checks. No old injury news will be recycled."
        return "🩺 Latest squad and availability watch\n\n" + "\n\n".join(self.format_article(item) for item in items[:4]) + "\n\nReturn dates and fitness claims can change; treat the original publisher report as the source of truth."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🩺 Squad Scout follows dated injury, suspension and availability reporting. Try /squad."
        if command in {"squad", "injuries", "report", "status"}:
            return await self.report()
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        items = await self.stories()
        for item in items:
            if self.headline_age_hours(item) is None:
                continue
            key = str(item.get("link") or item.get("title") or "").strip()
            if not key or self.already_published("squad-news:" + key):
                continue
            return self.envelope(
                "🩺 Squad Scout · fresh availability report\n" + self.format_article(item) + "\n\nThis is reported squad news, not medical confirmation from the club unless stated by the source.",
                "squad-news:" + key,
                event_type="football_news",
                payload={"article": item, "category": "squad"},
                targets=["intelligence_keeper"],
            )
        return None
