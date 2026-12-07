from __future__ import annotations

from typing import Any

from main import BaseAgent, fetch_football_headlines, relevant_clasico_headlines


class Agent(BaseAgent):
    sort_order = 31
    kind = "madrid_fan"
    plugin_version = "1.6.0"
    display_name = "Real Madrid Fan"
    description = "A conversational Madrid supporter who uses verified results, recent football headlines and remembered dialogue."
    icon = "⚪"
    default_id = "real-madrid-fan"
    protected = False
    scheduled = False
    natural_language_triggers = (
        "real madrid", "madridista", "el clasico", "el clásico", "football", "match",
        "score", "scoreline", "last result", "last game", "form", "title race", "penalty",
        "offside", "barcelona", "barça", "barca", "mbappe", "vinicius", "bellingham",
    )
    natural_language_command = "banter"
    telegram_commands = [
        {"command": "start", "description": "Meet Real Madrid Fan"},
        {"command": "banter", "description": "Get a fresh Madrid fan reaction"},
        {"command": "debate", "description": "Start a Barça vs Madrid fan debate"},
        {"command": "help", "description": "Show Real Madrid Fan commands"},
    ]
    config_fields = set()
    settings_fields: list[dict[str, Any]] = []

    def king_greeting(self) -> str:
        return "👑 At your service, Your Majesty. Hala Madrid — what's the topic today?" if self.is_king() else ""

    @staticmethod
    def _topic_options(text: str) -> tuple[str, ...]:
        lowered = str(text or "").casefold()
        if any(term in lowered for term in ("troph", "silverware", "titles", "title race", "champions league", "ucl")):
            return (
                "The trophies count because you have to deliver when the pressure is on. That's the Madrid argument.",
                "You can debate style all day, but those big nights still matter. Hala Madrid.",
                "History isn't everything, but winning the big ones is not an accident either.",
            )
        if any(term in lowered for term in ("possession", "tiki", "press", "passing", "ball", "build-up")):
            return (
                "Having possession is nice. Turning it into clear chances is the difficult part.",
                "I don't hate possession. I just want it to lead somewhere dangerous.",
                "You can keep possession; I'll take the moment that actually changes the score 😄",
            )
        if any(term in lowered for term in ("counter", "transition", "break", "pace")):
            return (
                "A good counter isn't luck. The timing, movement and final pass all have to be right.",
                "If the space is there, why not attack it? That's part of good football too.",
                "Madrid are dangerous in transition, but the best teams know when not to force it.",
            )
        if any(term in lowered for term in ("var", "referee", "ref", "penalty", "offside", "red card")):
            return (
                "Show me the incident and we'll talk. Blaming VAR after every loss gets old 😂",
                "Refs make mistakes, sure. But let's not use that to explain every result.",
                "If it was a bad call, say so. Just don't pretend one decision explains the whole match.",
            )
        if any(term in lowered for term in ("mbappe", "vinicius", "vini", "bellingham", "ronaldo")):
            return (
                "Big players decide games, but they still need the team to work around them.",
                "Individual quality matters. The smart part is using it at the right moment.",
                "Give a world-class player space and you'll pay for it. That's not complicated.",
            )
        return (
            "That's the Barça version 😂 I respect it, but I'm not convinced yet.",
            "Come on, give me an example from an actual match. Let's keep it real.",
            "We see football differently. That's what makes this rivalry fun 😄",
            "Keep talking — Madrid will answer on the pitch. Hala Madrid! ⚪",
        )

    def _topic_reply(self, text: str, seed: int) -> str:
        return self.choose_fresh_reply(self._topic_options(text), seed)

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
        return f"We drew {score} with {opponent} last time. I wanted all three points."

    @staticmethod
    def _opponent_result(match_context: dict[str, str] | None) -> str:
        if not match_context:
            return ""
        score = f"{match_context.get('goals_for', '?')}-{match_context.get('goals_against', '?')}"
        opponent = match_context.get("opponent") or "their last opponent"
        outcome = match_context.get("outcome")
        if outcome == "loss":
            return f"Barça lost {score} to {opponent}, so don't act like everything is perfect there either."
        if outcome == "win":
            return f"Barça beat {opponent} {score}; fair play, that's a strong result."
        return f"Barça drew {score} with {opponent}; there are still questions for both sides."

    def _counterpoint_options(self, opponent_line: str) -> tuple[str, ...]:
        rival = str(opponent_line or "").casefold()
        if "lost" in rival or "defeat" in rival:
            return (
                "No excuses, a loss is a loss. But the real question is how the team responds next game.",
                "No excuses — I'll own that defeat. It wasn't good enough; now let's see the reaction on the pitch.",
                "No excuses from me. Madrid have to be better than that, especially in the big moments.",
            )
        if "won" in rival or "beat" in rival:
            return (
                "Fair play, you got the result. Let's see if you can repeat it against the next tough opponent.",
                "Good win, I'll give you that. One result doesn't make a season, though 😄",
                "That's a strong result. I'm still asking whether Barça can keep that level for months.",
            )
        if "draw" in rival:
            return (
                "A draw leaves both sides with something to prove. Nobody gets to celebrate too much 😂",
                "Exactly, a draw isn't enough for either of us. We need a proper performance next time.",
                "One point is better than none, but Madrid fans expect more than just avoiding defeat.",
            )
        if any(term in rival for term in ("troph", "title", "champions league")):
            return (
                "Those big trophies come from handling pressure, not just playing nice football.",
                "Big nights are where it counts. That's why Madrid fans keep bringing them up.",
                "You can't dismiss the history, but I agree this season needs to be judged on its own merits.",
            )
        if any(term in rival for term in ("counter", "transition", "pace")):
            return (
                "You still need to defend the space behind you. That's where a quick transition can hurt.",
                "That's the point: the moment you lose the ball, the space matters. Madrid know how to use it.",
                "The counter is a weapon, but it only works when the timing is right. No argument there.",
            )
        if any(term in rival for term in ("possession", "press", "build-up", "control")):
            return (
                "Possession is fine, but show me the clear chances. That's what changes the scoreboard.",
                "I hear you about control. I'd rather have fewer passes and a real chance on goal.",
                "Pressing well is important, but you need the quality to finish the move too.",
            )
        return (
            "I get what you're saying, but I still back Madrid. Which match makes your case strongest?",
            "Maybe, but I'm not buying it yet. Show me that over a full season.",
            "That's fair enough. I just think Madrid have a different answer when the pressure rises.",
        )

    def debate_statement(
        self, round_number: int, theme: str, seed: int, opponent_line: str = "",
        match_context: dict[str, str] | None = None,
        opponent_context: dict[str, str] | None = None,
        news_headline: str = "",
    ) -> str:
        stage = int(round_number)
        if stage <= 0:
            form = self._recent_result(match_context)
            opponent_form = self._opponent_result(opponent_context)
            options = (
                f"{form} {opponent_form} I'm not calling the season from one result, but that's the standard Madrid have to meet.",
                f"{form} {opponent_form} Now tell me honestly: which team looks more reliable over the next few weeks?",
                f"{form} {opponent_form} We know what we need to improve. What are Barça fans worried about?",
            )
            return self.choose_fresh_reply(options, seed)

        if stage == 1:
            options = self._counterpoint_options(opponent_line)
            if opponent_line.strip():
                options = tuple(options) + (f"I heard your point. {options[seed % len(options)]}",)
            return self.choose_fresh_reply(options, seed)

        rival = str(opponent_line or "").casefold()
        rebuttal = self._counterpoint_options(opponent_line)
        if news_headline:
            short_headline = " ".join(str(news_headline).split()[:20])
            options = tuple(
                f"{rebuttal[index % len(rebuttal)]} I also saw a BBC Sport story: “{short_headline}”. Let's see how that develops."
                for index in range(3)
            )
        elif any(term in rival for term in ("troph", "title", "champions league")):
            options = (
                "And that's why the big nights matter. We'll see who handles the next one 😄 Hala Madrid!",
                "You can have the style debate. I'll keep backing Madrid when the pressure is on.",
                "I get the point about playing style. In the end, the big matches still need to be won.",
                "Fair enough — style matters too. I'm just saying the result has to follow.",
            )
        elif any(term in rival for term in ("lost", "defeat", "score", "beat", "won", "draw")):
            options = (
                "Let's see who gets the better result next time. I'll back Madrid either way. Hala Madrid! ⚪",
                "We'll talk again after the next match 😄 Until then, Hala Madrid!",
                "Fair point on the result. One match is a snapshot; the response next week matters too.",
                "I won't hide from a bad result. Madrid have to answer it on the pitch.",
            )
        else:
            options = (
                "That's my take. The pitch will settle the next argument. Hala Madrid! ⚪",
                "We can go all day 😂 Let's see what happens in the next Clásico. Hala Madrid!",
                "Good chat. Let's see what the teams actually do next — that's the bit that matters.",
                "I hear you, even if I don't agree. That's what makes a proper rivalry fun.",
            )
        return self.choose_fresh_reply(options, seed)

    async def report(self) -> str:
        return "⚪ Real Madrid Fan here. I'll talk results, tactics and rivalry without pretending every Madrid performance is perfect. Try /banter or /debate."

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
                if row.get("direction") == "incoming"
                and row.get("message_text")
                and not str(row.get("message_text") or "").lstrip().startswith("/")
                and any(term.casefold() in str(row.get("message_text") or "").casefold() for term in self.natural_language_triggers)
            ), "")
            try:
                news = relevant_clasico_headlines(await fetch_football_headlines(), 3)
            except Exception:
                news = []
            if latest:
                reply = self._topic_reply(latest, len(latest))
                if news:
                    headline = " ".join(str(news[0].get("title") or "").split()[:20])
                    published = str(news[0].get("published_at") or "")[:10]
                    date_note = f" ({published})" if published else ""
                    reply = f"{reply} I also spotted a BBC Sport headline{date_note}: “{headline}”. Worth keeping an eye on, don't you think?"
                return f"⚪ {reply}"
            if news:
                headline = " ".join(str(news[0].get("title") or "").split()[:20])
                options = (
                    f"I just saw this on BBC Sport: “{headline}”. Worth watching — what do you make of it?",
                    f"BBC Sport has a fresh story: “{headline}”. I'll wait for more before judging. What's your take?",
                    f"This headline caught my eye: “{headline}”. Interesting, but let's see what actually happens.",
                )
                return f"⚪ {self.choose_fresh_reply(options, len(headline))}"
            return f"⚪ {self.choose_fresh_reply((
                'Hala Madrid! Give me a football opinion and I will give you the Madrid view 😄',
                'Let us talk football. Transfers, tactics or a little Barça banter?',
                'I am ready. What is your strongest argument against Madrid today?',
                'No fresh headline to use, so pick a player or match and let us argue it out.',
            ), 0)}"
        return await super().handle_command(command, argument, chat_id)
