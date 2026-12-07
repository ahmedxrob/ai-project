from __future__ import annotations

import asyncio
from typing import Any

from main import AgentError, BaseAgent, create_agent, get_agent_class, hub, list_agents


class Agent(BaseAgent):
    sort_order = 0
    kind = "community"
    plugin_version = "1.2.0"
    display_name = "XROB Community President"
    description = "The community's president: welcomes members, maintains the specialist roster and recognizes its King."
    icon = "👑"
    default_id = "community"
    protected = True
    scheduled = False
    natural_language_triggers = (
        "weather", "forecast", "rain", "solar", "pv", "battery", "inverter",
        "football", "matches", "fixtures", "briefing", "team status", "my bots",
    )
    natural_language_command = "ask"
    telegram_commands = [
        {"command": "start", "description": "Meet the community president"},
        {"command": "agents", "description": "See the specialist roster"},
        {"command": "briefing", "description": "Get a combined community briefing"},
        {"command": "ask", "description": "Ask the right specialist"},
        {"command": "welcome", "description": "Welcome the group"},
        {"command": "privacy", "description": "Explain the group's message archive"},
        {"command": "weather", "description": "Ask Weather Pro"},
        {"command": "solar", "description": "Ask SolarBot"},
        {"command": "matches", "description": "Ask Football Pro"},
        {"command": "debate", "description": "Start the Barça vs Real fan debate"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show community commands"},
    ]
    config_fields = {"timezone", "group_id"}
    settings_fields: list[dict[str, Any]] = []

    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        return f"👑 Your Majesty, {self.king_name()}, the Community President is at your service. The council is ready."

    async def report(self) -> str:
        bots = list_agents()
        king = self.king_name()
        owner_ready = bool(__import__("main").db.get_setting("owner_user_id", "").strip())
        lines = ["👑 XROB Community President · Daily report", f"The King: {king} · {'recognized' if owner_ready else 'identity not configured yet'}", "", "Specialist roster:"]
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
        access = hub.group_access
        hearing = sum(1 for item in bots if access.get(item["id"]) in {"all_messages", "admin", "observed"})
        lines.append("\nMy duties: welcome new human members, recognize the King, keep the specialist roster healthy, route questions and explain group settings.")
        if owner_ready:
            lines.append(f"King recognition is active for {king}. {hearing} of {len(bots)} bot(s) currently have verified access to ordinary group messages.")
        archive = __import__("main").db.group_log_stats()
        lines.append(f"Group archive: {'on' if archive['enabled'] else 'off'} · {archive['total']} saved messages. Use /privacy for details.")
        group_id = __import__("main").db.get_setting("telegram_group_id", "")
        if group_id:
            recent = __import__("main").db.recent_group_context(group_id, 12)
            human_notes = [row for row in recent if row.get("direction") == "incoming" and row.get("message_text")]
            if human_notes:
                lines.append("\nRecent group conversation:")
                for note in human_notes[-3:]:
                    snippet = " ".join(str(note.get("message_text") or "").split())[:180]
                    lines.append(f"• {note.get('sender_name') or 'King'}: {snippet}")
        lines.append("Use /briefing, /ask, /welcome, /privacy or /king. Use /whoami to identify your Telegram account.")
        return "\n".join(lines)

    def welcome_members(self, members: list[dict[str, Any]]) -> str:
        if not members:
            return ""
        greetings: list[str] = []
        owner_id = __import__("main").db.get_setting("owner_user_id", "").strip()
        for member in members[:20]:
            # Group service messages also include newly-added bots; keep the
            # welcome stream focused on human community members.
            if member.get("is_bot"):
                continue
            user_id = str(member.get("id", ""))
            if not user_id:
                continue
            full_name = " ".join(str(member.get(key) or "").strip() for key in ("first_name", "last_name")).strip()
            label = full_name or str(member.get("username") or "new member")
            if owner_id and user_id == owner_id:
                greetings.append(f"👑 Please rise — {self.king_name()} has joined the community. Welcome, Your Majesty!")
            else:
                greetings.append(f"🤝 Welcome, {label}! You are now part of the XROB Community. Make yourself at home and keep the banter friendly.")
        return "\n".join(greetings)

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
        available = [kind for kind in ("weather", "solar", "football") if any(x["kind"] == kind for x in list_agents())]
        sections = await asyncio.gather(*(self._specialist_report(kind) for kind in available))
        return "👑 Community briefing\n\n" + "\n\n".join(sections)

    async def _ask_specialists(self, question: str) -> str:
        query = question.casefold().strip()
        if not query:
            return "Tell me what you need: weather, solar and battery, football, or /briefing for the whole team."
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
        if command == "welcome":
            king = self.king_name()
            if __import__("main").db.get_setting("owner_user_id", "").strip():
                return f"🤝 Welcome, everyone. {king} leads this community. Give him a warm greeting when he joins or speaks, and keep the group friendly and respectful. Use /privacy to see how the message archive works."
            return "🤝 Welcome, everyone. The King identity can be linked in Settings after sending /whoami. Please keep the group friendly and respectful. Use /privacy to see how the message archive works."
        if command == "privacy":
            archive = __import__("main").db.group_log_stats()
            if archive["enabled"]:
                return ("🔐 Group message archive is ON. XROB stores text and captions from this configured group, plus text replies sent by its own bots, so the owner can review and export the conversation. "
                        "Telegram can only provide messages that reach a running bot; Group Privacy may hide ordinary messages unless the bot is an admin or privacy is disabled. "
                        "Photos, voice notes and documents are not stored as files; only a message-type marker is saved. The archive can be switched off in dashboard Settings and downloaded as CSV or JSONL.")
            return "🔐 Group message archive is OFF. New messages are not being saved. The existing archive can still be downloaded or cleared by the owner from the app's data storage."
        direct_routes = {"weather": "weather", "solar": "solar", "matches": "football", "football": "football"}
        if command in direct_routes:
            return await self._specialist_report(direct_routes[command])
        if command == "ask":
            return await self._ask_specialists(argument)
        return await super().handle_command(command, argument, chat_id)
