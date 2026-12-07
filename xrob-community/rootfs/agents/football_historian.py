from __future__ import annotations

from typing import Any

from main import AgentError, set_agent_state
from agents._virtual_base import VirtualAgent, wikipedia_summary


class Agent(VirtualAgent):
    sort_order = 46
    kind = "football_historian"
    plugin_version = "1.5.0"
    display_name = "Football Historian"
    description = "Adds concise, linked historical context to club discussions, rivalries and major fixtures."
    icon = "📚"
    default_id = "football-historian"
    autonomous_interval_minutes = 1440
    natural_language_triggers = ("football history", "historically", "historical record", "history of", "legendary match", "all time record", "all-time record", "who won more historically")
    natural_language_command = "history"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id"}
    telegram_commands = [
        {"command": "history", "description": "Find historical context for a football topic"},
        {"command": "help", "description": "Show Football Historian commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Add historical context to major rivalry events", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Check historical event opportunities every (minutes)", "type": "number", "min": 60, "max": 10080, "default": 1440},
    ]

    async def lookup(self, query: str) -> str:
        topic = query or "El Clásico"
        try:
            data = await wikipedia_summary(topic)
            excerpt = data["extract"]
            if len(excerpt) > 800:
                excerpt = excerpt[:797].rsplit(" ", 1)[0] + "..."
            return f"📚 {data['title']}\n{excerpt}\nSource: Wikipedia · {data['url']}"
        except AgentError:
            results = await self.search_web(topic, 5)
            if not results:
                raise
            lines = [f"📚 Historical web research · {topic}", "These are source leads, not independently verified historical claims."]
            for item in results[:4]:
                lines.append(f"{item.get('title', 'Untitled')}\n{item.get('source', 'Web source')} · {item.get('published_at') or 'date unavailable'}\n{item.get('link', '')}")
            return "\n\n".join(lines)

    async def report(self) -> str:
        return await self.lookup("El Clásico")

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "📚 Football Historian adds cited context from an encyclopedia source. Try /history El Clasico, /history Johan Cruyff or /history Champions League."
        if command in {"history", "historian", "report", "status"}:
            if not argument.strip():
                return "Give me a player, club, competition or football event. Example: /history El Clasico."
            return await self.lookup(argument)
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        # No generic daily history spam. The historian speaks when a genuine
        # rivalry/fixture event is passed through the shared agent event bus.
        return None

    async def on_agent_event(self, event_type: str, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
        if event_type == "research_context_reviewed":
            import json
            query = " ".join(str(payload.get("query") or "").split())[:180]
            results = payload.get("results") or []
            if query and isinstance(results, list) and results:
                set_agent_state(self.default_id, "latest_research_context", json.dumps({"query": query, "title": str(results[0].get("title") or "")[:220], "source": str(results[0].get("source") or ""), "url": str(results[0].get("link") or "")}, ensure_ascii=False))
            return None
        if event_type == "news_context_verified":
            title = " ".join(str(payload.get("title") or "").split())[:220]
            if title:
                set_agent_state(self.default_id, "last_fact_checked_news", title)
            return None
        if event_type != "fixture_preview":
            return None
        fixture = payload.get("fixture") or {}
        names = f"{fixture.get('home', '')} {fixture.get('away', '')}".casefold()
        if not any(term in names for term in ("barcelona", "barça", "barca", "real madrid")):
            return None
        try:
            history = await self.lookup("El Clásico")
        except AgentError:
            return None
        return self.envelope(
            "📚 A little rivalry context for the upcoming fixture:\n" + history,
            f"history-rivalry:{payload.get('fixture_key', '')}",
        )
