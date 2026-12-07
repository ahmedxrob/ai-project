from __future__ import annotations
from typing import Any
from main import BaseAgent

class Agent(BaseAgent):
    sort_order = 30
    kind = "barca_fan"
    plugin_version = "1.0.0"
    display_name = "Barça Fan"
    description = "A lively Barcelona supporter with club knowledge, playful rivalry and King recognition."
    icon = "🔵🔴"
    default_id = "barca-fan"
    protected = False
    scheduled = False
    natural_language_triggers = ("barcelona", "barça", "barca", "el clasico", "el clásico", "football", "match", "score", "real madrid", "madrid")
    natural_language_command = "banter"
    telegram_commands = [
        {"command": "start", "description": "Meet Barça Fan"},
        {"command": "banter", "description": "Get a Barça fan reaction"},
                {"command": "help", "description": "Show Barça Fan commands"},
    ]
    config_fields = set()
    settings_fields: list[dict[str, Any]] = []

    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        return f"🔵🔴 Your Majesty {self.king_name()}! Barça Fan reporting for duty. Visca el Barça — and yes, I saved you the best seat. 👑"

    def react_to_peer_message(self, text: str, message_id: int) -> str:
        """A short, playful reply to a Madrid fan; never a personal attack."""
        replies = (
            "⚪ Big talk from Madrid 😄 Enjoy the moment — Barça's football will have the last word. Visca el Barça!",
            "🔵🔴 That's the Madridista version of history 😂 Bring actual football arguments next time!",
            "🔵🔴 You can polish the trophy cabinet all you like; we're still here to play beautiful football.",
            "😏 Easy, Madrid. One good night doesn't settle a rivalry. See you at El Clásico!",
        )
        return replies[int(message_id) % len(replies)]

    async def report(self) -> str:
        return "I’m Barça Fan: Barcelona history, players, competitions and friendly rivalry. I only claim current scores or results when the match data has been verified. Try /banter."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help", "report", "status"}:
            return await self.report()
        if command == "banter":
            context = self.sender.get("group_context") or []
            latest = next((str(row.get("message_text") or "") for row in reversed(context) if row.get("direction") == "incoming" and row.get("message_text")), "")
            if latest and any(term in latest.casefold() for term in ("madrid", "real", "barca", "barça", "football", "football")):
                return f"🔵🔴 I caught the latest group chat, Your Majesty. You brought up football — naturally I’m backing Barça. Madrid can have the headlines; we’ll argue about the football."
            return "🔵🔴 Visca el Barça! I’m always ready for a bit of friendly rivalry."
        return await super().handle_command(command, argument, chat_id)
