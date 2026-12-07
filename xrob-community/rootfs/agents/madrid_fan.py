from __future__ import annotations

from typing import Any

from main import BaseAgent


class Agent(BaseAgent):
    sort_order = 31
    kind = "madrid_fan"
    plugin_version = "1.4.0"
    display_name = "Real Madrid Fan"
    description = "A natural Madrid supporter who talks about verified recent results and debates like a real fan."
    icon = "⚪"
    default_id = "real-madrid-fan"
    protected = False
    scheduled = False
    natural_language_triggers = (
        "real madrid", "madridista", "el clasico", "el clásico", "football",
        "match", "score", "scoreline", "last result", "last game", "form", "title race", "penalty", "offside", "barcelona", "barça", "barca",
    )
    natural_language_command = "banter"
    telegram_commands = [
        {"command": "start", "description": "Meet Real Madrid Fan"},
        {"command": "banter", "description": "Get a Madrid fan reaction"},
        {"command": "debate", "description": "Start a Barça vs Madrid fan debate"},
        {"command": "help", "description": "Show Real Madrid Fan commands"},
    ]
    config_fields = set()
    settings_fields: list[dict[str, Any]] = []

    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        return f"⚪ Hey {self.king_name()}! Hala Madrid 😄 What's up?"

    @staticmethod
    def _topic_reply(text: str, seed: int) -> str:
        lowered = str(text or "").casefold()
        topics = (
            (("troph", "silverware", "titles", "title race", "champions league", "ucl"), (
                "The trophies count because you have to deliver when the pressure is on. That's the Madrid argument.",
                "You can debate style all day, but those big nights still matter. Hala Madrid.",
            )),
            (("possession", "tiki", "press", "passing", "ball"), (
                "Having the ball is nice. Turning it into clear chances is the difficult part.",
                "I don't hate possession. I just want it to lead somewhere dangerous.",
            )),
            (("counter", "transition", "break", "pace"), (
                "A good counter isn't luck. The timing and movement have to be right.",
                "If the space is there, why not attack it? That's part of good football too.",
            )),
            (("var", "referee", "ref", "penalty", "offside", "red card"), (
                "Show me the incident and we'll talk. Blaming VAR after every loss gets old 😂",
                "Refs make mistakes, sure. But let's not use that to explain every result.",
            )),
            (("mbappe", "vinicius", "vini", "bellingham", "ronaldo"), (
                "Big players decide games, but they still need the team to work around them.",
                "Individual quality matters. The smart part is using it at the right moment.",
            )),
        )
        for terms, replies in topics:
            if any(term in lowered for term in terms):
                return replies[int(seed) % len(replies)]
        replies = (
            "That's the Barça version 😂 I respect it, but I'm not convinced.",
            "Come on, give me an example from an actual match. Let's keep it real.",
            "We see football differently. That's what makes this rivalry fun 😄",
            "Keep talking — Madrid will answer on the pitch. Hala Madrid! ⚪",
        )
        return replies[int(seed) % len(replies)]

    def react_to_peer_message(self, text: str, message_id: int) -> str:
        return f"⚪ {self._topic_reply(text, message_id)}"

    @staticmethod
    def _recent_result(match_context: dict[str, str] | None) -> str:
        if not match_context:
            return "I don't have a verified recent Madrid score in front of me, so I'm not going to invent one."
        score = f"{match_context.get('goals_for', '?')}-{match_context.get('goals_against', '?')}"
        opponent = match_context.get("opponent") or "our last opponent"
        outcome = match_context.get("outcome")
        if outcome == "loss":
            return f"We lost {score} to {opponent} last time. No excuses — that wasn't good enough."
        if outcome == "win":
            return f"We beat {opponent} {score} last time. That's more like it 😄"
        return f"We drew {score} with {opponent} last time. Not the result I wanted."

    @staticmethod
    def _counterpoint(opponent_line: str, seed: int = 0) -> str:
        rival = str(opponent_line or "").casefold()
        if "lost" in rival or "defeat" in rival:
            options = (
                "No excuses, a loss is a loss. But the real question is how the team responds next game.",
                "No excuses, that defeat wasn't good enough. I'll own it — now let's see the reaction.",
            )
        elif "won" in rival or "beat" in rival:
            options = (
                "Fair play, you got the result. Let's see if you can repeat it against the next tough opponent.",
                "Good win, I'll give you that. One result doesn't make a season, though 😄",
            )
        elif "draw" in rival:
            options = (
                "A draw leaves both sides with something to prove. Nobody gets to celebrate too much 😂",
                "Exactly, a draw isn't enough for either of us. We need a proper performance next time.",
            )
        elif any(term in rival for term in ("troph", "title", "champions league")):
            options = (
                "Those big trophies come from handling pressure, not just playing nice football.",
                "Big nights are where it counts. That's why Madrid fans keep bringing them up.",
            )
        elif any(term in rival for term in ("counter", "transition", "pace")):
            options = (
                "You still need to defend the space behind you. That's where a quick transition can hurt.",
                "That's the point: the moment you lose the ball, the space matters. Madrid know how to use it.",
            )
        elif any(term in rival for term in ("possession", "press", "build-up", "control")):
            options = (
                "Possession is fine, but show me the clear chances. That's what changes the scoreboard.",
                "I hear you about control. I'd rather have fewer passes and a real chance on goal.",
            )
        else:
            options = (
                "I get what you're saying, but I still back Madrid. We'll see on the pitch.",
                "Maybe, but I'm not buying it yet. Show me that over a full season.",
            )
        return options[int(seed) % len(options)]

    @staticmethod
    def _closing_reply(opponent_line: str, seed: int = 0) -> str:
        rival = str(opponent_line or "").casefold()
        if any(term in rival for term in ("troph", "title", "champions league")):
            options = (
                "And that's why the big nights matter. We'll see who handles the next one 😄 Hala Madrid!",
                "You can have the style debate. I'll keep backing Madrid when the pressure is on.",
            )
        elif any(term in rival for term in ("lost", "defeat", "score", "beat", "won", "draw")):
            options = (
                "Let's see who gets the better result next time. I'll back Madrid either way. Hala Madrid! ⚪",
                "We'll talk again after the next match 😄 Until then, Hala Madrid!",
            )
        else:
            options = (
                "That's my take. The pitch will settle the next argument. Hala Madrid! ⚪",
                "We can go all day 😂 Let's see what happens in the next Clásico. Hala Madrid!",
            )
        return options[int(seed) % len(options)]

    def debate_statement(
        self, round_number: int, theme: str, seed: int, opponent_line: str = "",
        match_context: dict[str, str] | None = None,
    ) -> str:
        """Short supporter-style reply; verified form is mentioned only when available."""
        stage = int(round_number)
        if stage == 0:
            form = self._recent_result(match_context)
            if match_context and match_context.get("outcome") == "loss":
                return f"{form} But Madrid have bounced back before. Let's see what happens next."
            if match_context and match_context.get("outcome") == "win":
                return f"{form} That's what I expect. Now tell me why Barça are better."
            if match_context and match_context.get("outcome") == "draw":
                return f"{form} A draw isn't enough for Madrid. We need to be sharper."
            if not match_context:
                return f"{form} Anyway, {theme}. Madrid know how to handle the big moments — that's my view."
            return f"For me, {theme}. Madrid know how to handle the big moments — that's my view."
        if stage == 1:
            return self._counterpoint(opponent_line, seed)
        return self._closing_reply(opponent_line, seed)

    async def report(self) -> str:
        return "I'm Real Madrid Fan. I'll talk football, react to verified results and keep the rivalry playful. Try /banter or ask the President to start /debate."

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
                return f"⚪ {self._topic_reply(latest, len(latest))}"
            return "⚪ Hala Madrid! Give me a football opinion and I'll give you the Madrid view."
        return await super().handle_command(command, argument, chat_id)
