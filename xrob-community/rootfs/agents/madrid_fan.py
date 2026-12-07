from __future__ import annotations
from typing import Any
from main import BaseAgent

class Agent(BaseAgent):
    sort_order = 31
    kind = "madrid_fan"
    plugin_version = "1.0.0"
    display_name = "Real Madrid Fan"
    description = "A confident Real Madrid supporter with club knowledge, playful rivalry and King recognition."
    icon = "⚪"
    default_id = "real-madrid-fan"
    protected = False
    scheduled = False
    natural_language_triggers = ("real madrid", "madridista", "el clasico", "el clásico", "football", "match", "score", "barcelona", "barça", "barca")
    natural_language_command = "banter"
    telegram_commands = [
        {"command": "start", "description": "Meet Real Madrid Fan"},
        {"command": "banter", "description": "Get a Madrid fan reaction"},
                {"command": "help", "description": "Show Real Madrid Fan commands"},
    ]
    config_fields = set()
    settings_fields: list[dict[str, Any]] = []

    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        return f"⚪ Your Majesty {self.king_name()}! Real Madrid Fan at your service. Hala Madrid — even the biggest rivalries pause for the King. 👑"

    def react_to_peer_message(self, text: str, message_id: int) -> str:
        """A short, playful reply to a Barça fan; never a personal attack."""
        replies = (
            "🔵🔴 Beautiful football is nice; trophies look even better 😎 Hala Madrid!",
            "⚪ Barça fans never run out of explanations 😂 We'll let the big nights do the talking.",
            "⚪ Keep the tiki-taka coming. Madrid know how to turn pressure into silverware!",
            "😏 That's a confident speech from Catalonia. The next Clásico is waiting!",
        )
        return replies[int(message_id) % len(replies)]

    async def report(self) -> str:
        return "I’m Real Madrid Fan: Madrid history, players, competitions and friendly rivalry. I only claim current scores or results when the match data has been verified. Try /banter."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help", "report", "status"}:
            return await self.report()
        if command == "banter":
            context = self.sender.get("group_context") or []
            latest = next((str(row.get("message_text") or "") for row in reversed(context) if row.get("direction") == "incoming" and row.get("message_text")), "")
            if latest and any(term in latest.casefold() for term in ("barca", "barça", "barcelona", "football", "football")):
                return f"⚪ I saw the latest group chat, Your Majesty. Barcelona came up again — good, we’re always happy to remind them who handles the big nights."
            return "⚪ Hala Madrid! Bring on the next football argument."
        return await super().handle_command(command, argument, chat_id)
