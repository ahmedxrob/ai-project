from __future__ import annotations

from typing import Any

from main import BaseAgent


class Agent(BaseAgent):
    sort_order = 30
    kind = "barca_fan"
    plugin_version = "1.2.0"
    display_name = "Barça Fan"
    description = "A natural Barcelona supporter who talks about verified recent results and debates like a real fan."
    icon = "🔵🔴"
    default_id = "barca-fan"
    protected = False
    scheduled = False
    natural_language_triggers = (
        "barcelona", "barça", "barca", "el clasico", "el clásico", "football",
        "match", "score", "real madrid", "madrid",
    )
    natural_language_command = "banter"
    telegram_commands = [
        {"command": "start", "description": "Meet Barça Fan"},
        {"command": "banter", "description": "Get a Barça fan reaction"},
        {"command": "debate", "description": "Start a Barça vs Madrid fan debate"},
        {"command": "help", "description": "Show Barça Fan commands"},
    ]
    config_fields = set()
    settings_fields: list[dict[str, Any]] = []

    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        return f"🔵🔴 Hey {self.king_name()}! Visca Barça 😄 What's up?"

    @staticmethod
    def _topic_reply(text: str, seed: int) -> str:
        lowered = str(text or "").casefold()
        topics = (
            (("troph", "silverware", "titles", "champions league", "ucl"), (
                "Trophies count, of course. But you can't use a cabinet to explain every single match 😄",
                "Fair, the titles are there. I still want to talk about how the team actually played.",
            )),
            (("possession", "tiki", "press", "passing", "ball"), (
                "Possession is useful when it creates chances. That's the Barça idea when it works properly.",
                "It's not about passing for 90 minutes. It's about moving the opponent and finding space.",
            )),
            (("counter", "transition", "break", "pace"), (
                "Madrid are dangerous on the break, I'll give you that. But stopping those transitions is part of the game too.",
                "A counter is a good weapon. I'd still rather see a team control more of the match.",
            )),
            (("var", "referee", "ref", "penalty", "offside"), (
                "Maybe the decision was wrong, but let's not blame the ref for everything. What happened in the other 90 minutes?",
                "Show me the actual incident and I'll discuss it. Just shouting 'robbery' doesn't prove much 😂",
            )),
            (("mbappe", "vinicius", "vini", "bellingham", "ronaldo"), (
                "Great players make a difference, no doubt. I still care about the team around them.",
                "One superstar doesn't explain the whole match. The system matters too.",
            )),
        )
        for terms, replies in topics:
            if any(term in lowered for term in terms):
                return replies[int(seed) % len(replies)]
        replies = (
            "Haha, that's the Madrid version 😄 I don't buy it, but go on.",
            "I hear you. Give me one proper example from a match and we'll talk.",
            "We clearly see football differently 😂 That's why this rivalry is fun.",
            "Fair enough, Madridista. I'm still backing Barça. Visca! 🔵🔴",
        )
        return replies[int(seed) % len(replies)]

    def react_to_peer_message(self, text: str, message_id: int) -> str:
        return f"🔵🔴 {self._topic_reply(text, message_id)}"

    @staticmethod
    def _recent_result(match_context: dict[str, str] | None) -> str:
        if not match_context:
            return "I don't have a verified recent Barça score in front of me, so I'm not going to make one up."
        score = f"{match_context.get('goals_for', '?')}-{match_context.get('goals_against', '?')}"
        opponent = match_context.get("opponent") or "our last opponent"
        outcome = match_context.get("outcome")
        if outcome == "loss":
            return f"We lost {score} to {opponent} last time. That was disappointing, I'm not making excuses."
        if outcome == "win":
            return f"We beat {opponent} {score} last time, so yeah, I'm in a good mood 😄"
        return f"We drew {score} with {opponent} last time. Not terrible, but I'd wanted the win."

    @staticmethod
    def _counterpoint(opponent_line: str) -> str:
        rival = str(opponent_line or "").casefold()
        if "lost" in rival or "defeat" in rival:
            return "At least we're being honest about the result. One defeat doesn't settle the whole argument, though."
        if "won" in rival or "beat" in rival:
            return "Fair play, you got the win. Enjoy it — but one good result doesn't make every question disappear."
        if "draw" in rival:
            return "A draw isn't exactly a victory parade for either side 😂"
        if any(term in rival for term in ("troph", "title", "champions league")):
            return "The trophies are real, but we're talking about the football on the pitch as well."
        if any(term in rival for term in ("counter", "transition", "pace")):
            return "Your counterattacks are dangerous, I'll give you that. The question is whether you can do it against every setup."
        if any(term in rival for term in ("possession", "press", "build-up", "control")):
            return "Control matters when it leads to chances. That's the part I want Barça to get right every week."
        return "I get your point, but I still see it differently. Let's judge the actual performances, not just the badge."

    def debate_statement(
        self, round_number: int, theme: str, seed: int, opponent_line: str = "",
        match_context: dict[str, str] | None = None,
    ) -> str:
        """Short supporter-style reply; verified form is mentioned only when available."""
        stage = int(round_number)
        if stage == 0:
            form = self._recent_result(match_context)
            if match_context and match_context.get("outcome") == "loss":
                return f"{form} But I'm not writing Barça off after one bad game. Let's see who responds better."
            if match_context and match_context.get("outcome") == "win":
                return f"{form} Still, one win doesn't win a season. What's your answer, Madridista?"
            if match_context and match_context.get("outcome") == "draw":
                return f"{form} That's why I want to see a proper response next match."
            if not match_context:
                return f"{form} Anyway, {theme}. I'm backing Barça, but we have to prove it on the pitch."
            return f"Look, {theme}. I'm backing Barça, but I know we have to prove it on the pitch."
        if stage == 1:
            return self._counterpoint(opponent_line)
        return "We'll see what happens in the next match. You can keep the jokes ready — I'll be here either way 😂 Visca Barça!"

    async def report(self) -> str:
        return "I'm Barça Fan. I'll talk football, react to verified results and keep the rivalry playful. Try /banter or ask the President to start /debate."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help", "report", "status"}:
            return await self.report()
        if command == "debate":
            return "🔥 The President coordinates both fan bots. Use /debate in the linked XROB Community group as the configured King."
        if command == "banter":
            context = self.sender.get("group_context") or []
            latest = next((
                str(row.get("message_text") or "")
                for row in reversed(context)
                if row.get("message_text") and not str(row.get("message_text") or "").lstrip().startswith("/")
            ), "")
            if latest:
                return f"🔵🔴 {self._topic_reply(latest, len(latest))}"
            return "🔵🔴 Visca Barça! Give me a football opinion and I'll give you the Barça view."
        return await super().handle_command(command, argument, chat_id)
