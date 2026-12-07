from __future__ import annotations

from typing import Any

from main import BaseAgent, fetch_football_headlines, relevant_clasico_headlines


class Agent(BaseAgent):
    sort_order = 30
    kind = "barca_fan"
    plugin_version = "1.6.0"
    display_name = "Barça Fan"
    description = "A conversational Barcelona supporter who uses verified results, recent football headlines and remembered dialogue."
    icon = "🔵🔴"
    default_id = "barca-fan"
    protected = False
    scheduled = False
    natural_language_triggers = (
        "barcelona", "barça", "barca", "el clasico", "el clásico", "football",
        "match", "score", "scoreline", "last result", "last game", "form", "title race",
        "penalty", "offside", "real madrid", "madrid", "yamal", "raphinha", "pedri",
    )
    natural_language_command = "banter"
    telegram_commands = [
        {"command": "start", "description": "Meet Barça Fan"},
        {"command": "banter", "description": "Get a fresh Barça fan reaction"},
        {"command": "debate", "description": "Start a Barça vs Madrid fan debate"},
        {"command": "help", "description": "Show Barça Fan commands"},
    ]
    config_fields = set()
    settings_fields: list[dict[str, Any]] = []

    def king_greeting(self) -> str:
        return "👑 At your service, Your Majesty. Visca Barça — what's on your mind?" if self.is_king() else ""

    @staticmethod
    def _topic_options(text: str) -> tuple[str, ...]:
        lowered = str(text or "").casefold()
        if any(term in lowered for term in ("troph", "silverware", "titles", "title race", "champions league", "ucl")):
            return (
                "The titles matter, no question. But I still want to talk about how the team is playing right now 😄",
                "Fair, the trophy cabinet is part of the argument. It doesn't explain every performance, though.",
                "You can have the history point. I'm asking what your team is doing this season.",
            )
        if any(term in lowered for term in ("possession", "tiki", "press", "passing", "ball", "build-up")):
            return (
                "Possession only matters when it creates chances. That's the Barça idea when it works properly.",
                "It's not about passing for 90 minutes. Move the opponent, find the space, then hurt them.",
                "I agree possession can be pointless. The best version of Barça turns it into chances and control.",
            )
        if any(term in lowered for term in ("counter", "transition", "break", "pace")):
            return (
                "Madrid are dangerous on the break, I'll give you that. Stopping those transitions is part of the game too.",
                "A quick counter is a weapon. I'd still rather see Barça control where the game is played.",
                "The transition game is important, but leaving acres of space behind you is asking for trouble.",
            )
        if any(term in lowered for term in ("var", "referee", "ref", "penalty", "offside", "red card")):
            return (
                "Maybe the decision was wrong, but let's look at the actual incident before calling it a robbery 😂",
                "Refs make mistakes. I just don't want every bad result blamed on the referee.",
                "Show me the replay and I'll discuss it. The whole match can't be reduced to one whistle.",
            )
        if any(term in lowered for term in ("mbappe", "vinicius", "vini", "bellingham", "ronaldo")):
            return (
                "They're top players, no doubt. I still care about the team around them and how it performs together.",
                "Individual quality wins moments. A proper system has to make those moments happen more often.",
                "You can build around stars, but they still need the other nine outfield players doing their jobs.",
            )
        return (
            "I hear you, but I'm not convinced yet 😂 Give me one proper example from a match.",
            "That's the Madrid version. I see it differently, but go on — make your case.",
            "We clearly watch football differently. That's why this rivalry is fun.",
            "Fair enough. I'll still back Barça, but let's judge it on the pitch.",
        )

    def _topic_reply(self, text: str, seed: int) -> str:
        return self.choose_fresh_reply(self._topic_options(text), seed)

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
            return f"We lost {score} to {opponent} last time. That was poor, and I'm not making excuses."
        if outcome == "win":
            return f"We beat {opponent} {score} last time, so yes, I'm in a good mood 😄"
        return f"We drew {score} with {opponent} last time. I wanted the win, honestly."

    @staticmethod
    def _opponent_result(match_context: dict[str, str] | None) -> str:
        if not match_context:
            return ""
        score = f"{match_context.get('goals_for', '?')}-{match_context.get('goals_against', '?')}"
        opponent = match_context.get("opponent") or "their last opponent"
        outcome = match_context.get("outcome")
        if outcome == "loss":
            return f"And Madrid lost {score} to {opponent}, so neither side is perfect right now."
        if outcome == "win":
            return f"Madrid beat {opponent} {score}, fair play — that's a proper result."
        return f"Madrid drew {score} with {opponent}; that's not exactly a perfect week either."

    def _counterpoint_options(self, opponent_line: str) -> tuple[str, ...]:
        rival = str(opponent_line or "").casefold()
        if "lost" in rival or "defeat" in rival:
            return (
                "Fair enough, a loss is a loss. But one bad night doesn't decide the whole season.",
                "I won't pretend that defeat was good. The question now is how Madrid respond next match.",
                "You have to own the defeat, absolutely. Let's see whether the next performance is better.",
            )
        if "won" in rival or "beat" in rival:
            return (
                "Fair play, you got the win. Enjoy it — but one result doesn't settle the whole debate 😄",
                "Fair play, that's a good result. Can Madrid keep doing it against the next tough side?",
                "Fair play, I'm not taking that win away from you. I'm asking for consistency across the season.",
            )
        if "draw" in rival:
            return (
                "A draw isn't a victory parade for either side 😂 Both teams still have work to do.",
                "Nobody gets to celebrate too much after a draw. Let's be honest about that.",
                "A point is a point, but I know Madrid expect more than that.",
            )
        if any(term in rival for term in ("troph", "title", "champions league")):
            return (
                "The trophies are real, and I'm not denying them. We're talking about the football being played now too.",
                "I can't argue with the silverware. I can still question how the team is performing this month.",
                "History counts, but you still have to earn the next trophy. That's my point.",
            )
        if any(term in rival for term in ("counter", "transition", "pace")):
            return (
                "Your counters are dangerous, I'll give you that. Can you create them against a team that sits deep?",
                "Fair point about the pace. But the space you leave behind can hurt you too.",
                "The transition is a strength. Keeping control when the counter isn't on is the other test.",
            )
        if any(term in rival for term in ("possession", "press", "build-up", "control")):
            return (
                "Control matters when it leads to chances. That's the part I want Barça to get right every week.",
                "I'm not saying possession wins by itself. It has to move the defence and create something.",
                "Good pressing is more than running at the ball — the distances and timing have to be right.",
            )
        return (
            "I get your point, but I still see it differently. Which match are you using to back that up?",
            "Maybe, but I'm not convinced yet. Give me one example and I'll give you a fair answer.",
            "That's a reasonable argument. I still think Barça have the better answer on the pitch.",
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
                f"{form} {opponent_form} So, Madridista, are you judging the season by one good result or the whole run?",
                f"{form} {opponent_form} I'm not saying Barça are perfect. I'm asking which team is actually more consistent.",
                f"{form} {opponent_form} Your turn — what's your honest read on both teams right now?",
            )
            return self.choose_fresh_reply(options, seed)

        if stage == 1:
            options = self._counterpoint_options(opponent_line)
            if opponent_line.strip():
                options = tuple(options) + (
                    f"I get what you're saying about that. {options[seed % len(options)]}",
                )
            return self.choose_fresh_reply(options, seed)

        rival = str(opponent_line or "").casefold()
        # The closing turn still answers the other fan before introducing any
        # fresh reporting. A headline is a talking point, not a claim about the match.
        rebuttal = self._counterpoint_options(opponent_line)
        if news_headline:
            short_headline = " ".join(str(news_headline).split()[:20])
            options = tuple(
                f"{rebuttal[index % len(rebuttal)]} I also spotted a BBC Sport story: “{short_headline}”. Worth keeping an eye on, isn't it?"
                for index in range(3)
            )
        elif any(term in rival for term in ("troph", "title", "champions league")):
            options = (
                "Nobody's taking those trophies away. I'm just saying this season still has to be earned. Visca Barça!",
                "History matters, but the next match is played now. We'll pick this up after the next big game 😄",
                "I hear the history argument. I'm still judging what both teams do this season, not ten years ago.",
                "Fair enough on the trophies. Now show me the same level in the next big match.",
            )
        elif any(term in rival for term in ("lost", "defeat", "score", "beat", "won", "draw")):
            options = (
                "Results matter, no debate there. I'll take the next match over another argument any day 😂 Visca Barça!",
                "We'll see who reacts better next time. Keep the jokes ready — I'll be here either way.",
                "Fair point about the score. Form changes quickly, so let's see who backs it up next weekend.",
                "I won't pretend results don't matter. I'm just not judging a whole season from one night.",
            )
        else:
            options = (
                "Anyway, that's my view. We'll see what happens on the pitch — Visca Barça! 🔵🔴",
                "We clearly won't agree today 😂 Let's let the next Clásico do the talking.",
                "Good debate. Save that energy for the next match — I'll be watching. Visca Barça!",
                "I get where you're coming from. I still see it differently, but that's the fun of football.",
            )
        return self.choose_fresh_reply(options, seed)

    async def report(self) -> str:
        return "🔵🔴 Barça Fan here. I'll talk tactics, form and rivalry without making up scores. Try /banter for a fresh take or /debate for both fans."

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
                    reply = f"{reply} I also noticed this BBC Sport headline{date_note}: “{headline}”. What do you make of it?"
                return f"🔵🔴 {reply}"
            if news:
                headline = " ".join(str(news[0].get("title") or "").split()[:20])
                options = (
                    f"I just saw this BBC Sport headline: “{headline}”. Interesting one — what do you think it means for Barça?",
                    f"There's a fresh BBC Sport story: “{headline}”. I'll keep an eye on it. What's your read?",
                    f"This caught my eye on BBC Sport: “{headline}”. Too early to draw conclusions, but worth a chat.",
                )
                return f"🔵🔴 {self.choose_fresh_reply(options, len(headline))}"
            return f"🔵🔴 {self.choose_fresh_reply((
                'Visca Barça! Give me a football opinion and I will give you the Barça view 😄',
                'All right, let us talk football. Tactics, transfers or a bit of Madrid banter?',
                'I am here for the Barça chat. What is your strongest football take today?',
                'No headline worth quoting right now, so give me a match or player and I will pick a side.',
            ), 0)}"
        return await super().handle_command(command, argument, chat_id)
