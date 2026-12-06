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
        from main import hub, list_agents

        bots: list[str] = []
        for item in list_agents():
            task = hub.tasks.get(item["id"])
            if not item.get("token_enc"):
                status = "needs setup"
            elif hub.poll_errors.get(item["id"]):
                status = "needs attention"
            elif item["enabled"] and task is not None and not task.done():
                status = "online"
            elif item["enabled"]:
                status = "starting"
            else:
                status = "stopped"
            bots.append(f"• {item['name']} — {status}")

        if not bots:
            return "👥 XROB COMMUNITY\nNo specialist bots are configured yet. Add an agent in the dashboard to get started."
        return "👥 XROB COMMUNITY\nYour specialist bots:\n" + "\n".join(bots)

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return await self.report() + "\n\nUse /id to save this group's destination. Address a specialist with its @username."
        if command in {"agents", "bots", "report", "status"}:
            return await self.report()
        if command in {"id", "chatid"}:
            return f"This chat ID is: {chat_id}"
        return "Mention the specialist bot you need, or use /agents to see the community directory."
