from __future__ import annotations

import asyncio
from typing import Any

from main import AgentError, BaseAgent, create_agent, get_agent_class, hub, list_agents


class Agent(BaseAgent):
    sort_order = 90
    kind = "community"
    plugin_version = "1.1.1"
    display_name = "XROB Community"
    description = "Your bot team coordinator: see who's available, ask specialists, or get one combined briefing."
    icon = "🤝"
    default_id = "community"
    protected = True
    scheduled = False
    natural_language_triggers = (
        "weather", "forecast", "rain", "solar", "pv", "battery", "inverter",
        "football", "matches", "fixtures", "briefing", "team status", "my bots",
    )
    natural_language_command = "ask"
    telegram_commands = [
        {"command": "start", "description": "Meet your XROB bot team"},
        {"command": "agents", "description": "See your bots and their status"},
        {"command": "briefing", "description": "Get a combined home, weather and football update"},
        {"command": "ask", "description": "Ask the right specialist a question"},
        {"command": "weather", "description": "Ask Weather Pro"},
        {"command": "solar", "description": "Ask SolarBot"},
        {"command": "matches", "description": "Ask Football Pro"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show community commands"},
    ]
    config_fields = {"timezone", "group_id"}
    settings_fields: list[dict[str, Any]] = []

    async def report(self) -> str:
        bots = list_agents()
        lines = ["🤝 Your XROB team is here:"]
        for item in bots:
            try:
                specialist = get_agent_class(item["kind"])
                icon = specialist.icon
                label = specialist.display_name
            except ValueError:
                icon, label = "🤖", item["name"]
            task = hub.tasks.get(item["id"])
            if not item["token_enc"]:
                state = "needs setup"
            elif not item["enabled"]:
                state = "paused"
            elif task and not task.done():
                state = "online"
            else:
                state = "starting"
            lines.append(f"{icon} {label} · {state}")
        lines.append("\nAsk me for /weather, /solar, /matches or /briefing. I'll bring the right specialist in.")
        return "\n".join(lines)

    async def _specialist_report(self, kind: str) -> str:
        item = next((row for row in list_agents() if row["kind"] == kind), None)
        if not item:
            return f"I can't find the {kind} specialist yet."
        cls = get_agent_class(kind)
        try:
            result = await create_agent(kind, item["config"]).report()
        except AgentError as exc:
            return f"{cls.icon} {cls.display_name} is having trouble: {exc}"
        except Exception:
            return f"{cls.icon} {cls.display_name} couldn't prepare an update just now."
        return f"{cls.icon} {cls.display_name}\n{result}"

    async def _briefing(self) -> str:
        sections = await asyncio.gather(
            self._specialist_report("weather"),
            self._specialist_report("solar"),
            self._specialist_report("football"),
        )
        return "🤝 Your community briefing\n\n" + "\n\n".join(sections)

    async def _ask_specialists(self, question: str) -> str:
        query = question.casefold().strip()
        if not query:
            return "Tell me what you need: weather, solar and battery, or football. You can also use /briefing for the whole team."
        if any(term in query for term in ("everything", "all bots", "full briefing", "whole team", "all topics")):
            return await self._briefing()

        topic_terms = {
            "weather": ("weather", "forecast", "rain", "temperature", "wind", "sun", "uv", "umbrella"),
            "solar": ("solar", "pv", "battery", "inverter", "electricity", "power", "production", "generation", "energy"),
            "football": ("football", "soccer", "match", "matches", "fixture", "team", "league", "score", "club"),
        }
        selected = [kind for kind, terms in topic_terms.items() if any(term in query for term in terms)]
        if not selected:
            return "I can help with weather, solar and battery, or football. Try /weather, /solar, /matches or /briefing."
        if len(selected) == 1:
            return await self._specialist_report(selected[0])
        reports = await asyncio.gather(*(self._specialist_report(kind) for kind in selected))
        return "🤝 I asked the right specialists for you\n\n" + "\n\n".join(reports)

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return await self.report()
        if command in {"agents", "bots", "report", "status"}:
            return await self.report()
        if command in {"id", "chatid"}:
            return f"📍 This chat's ID is {chat_id}."
        if command in {"briefing", "summary", "all"}:
            return await self._briefing()
        direct_routes = {"weather": "weather", "solar": "solar", "matches": "football", "football": "football"}
        if command in direct_routes:
            return await self._specialist_report(direct_routes[command])
        if command == "ask":
            return await self._ask_specialists(argument)
        return "Try /agents to meet the team, /ask to reach a specialist, or /briefing for one combined update."
