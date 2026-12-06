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
        bots = [f"• {item['name']} — {'on' if item['enabled'] else 'off'}" for item in list_agents()]
        return "👋 Here are your XROB bots:\n" + "\n".join(bots)

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return await self.report() + "\n\nUse /id to see this chat's ID. To ask a bot, use its command or @username."
        if command in {"agents", "bots", "report", "status"}:
            return await self.report()
        if command in {"id", "chatid"}:
            return f"This chat's ID is {chat_id}."
        return "Try /agents to see your bots, or send a command to the specialist you need."
