from __future__ import annotations

from typing import Any

from main import BaseAgent


class Agent(BaseAgent):
    sort_order = 90
    kind = "community"
    display_name = "XROB Community"
    description = "Community directory, specialist discovery and Telegram group helper."
    icon = "✣"
    default_id = "community"
    protected = True
    scheduled = False
    telegram_commands = [
        {"command": "start", "description": "Start XROB Community"},
        {"command": "agents", "description": "List community specialists"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show community commands"},
    ]
    config_fields = {"timezone", "group_id"}
    settings_fields: list[dict[str, Any]] = []

    async def report(self) -> str:
        from main import list_agents
        bots = [f"• {item['name']} — {'enabled' if item['enabled'] else 'disabled'}" for item in list_agents()]
        return "👥 XROB COMMUNITY\nYour specialist team:\n" + "\n".join(bots)

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return await self.report() + "\n\nUse /id to get this group's chat ID. Address a specialist with its Telegram @username."
        if command in {"agents", "bots", "report", "status"}:
            return await self.report()
        if command in {"id", "chatid"}:
            return f"This chat ID is: {chat_id}"
        return "Mention the specialist bot you need, or use /agents to see the community directory."
