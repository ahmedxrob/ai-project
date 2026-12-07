from __future__ import annotations

from typing import Any

from main import BaseAgent


class Agent(BaseAgent):
    sort_order = 30
    kind = "barca_fan"
    plugin_version = "1.1.0"
    display_name = "Barça Fan"
    description = "A lively Barcelona supporter with match-aware arguments, playful rivalry and King recognition."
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
        return f"🔵🔴 Your Majesty {self.king_name()}! Barça Fan reporting for duty. Visca el Barça — and yes, I saved you the best seat. 👑"

    @staticmethod
    def _topic_reply(text: str, seed: int) -> str:
        lowered = str(text or "").casefold()
        topics = (
            (("troph", "silverware", "titles", "champions league", "ucl"), (
                "Trophies matter, nobody is denying that. But a trophy list is not a tactical analysis — tell me how the team controlled the game.",
                "The trophy cabinet is part of the argument, not the whole argument. I want to hear about the football across all 90 minutes.",
            )),
            (("possession", "tiki", "press", "passing", "ball"), (
                "Possession is not just passing for the sake of it. Done properly, it moves the opposition, controls the tempo and opens spaces.",
                "You call it sterile possession; I call it a tool. The question is whether the movement creates chances, not just the possession percentage.",
            )),
            (("counter", "transition", "break", "pace"), (
                "Madrid's transitions can be dangerous — I'll give you that. But defending deep and waiting for a break is not the only way to play top football.",
                "A counter-attack is a weapon, sure. So is pressing high, keeping the ball and making the opponent defend for long spells.",
            )),
            (("var", "referee", "ref", "penalty", "offside"), (
                "Let's not make the referee the whole debate. Show the actual phase of play and explain why the decision changed the match.",
                "Every fan remembers the call that hurt them. I'd rather discuss the chances and the decisions the teams could control.",
            )),
            (("mbappe", "vinicius", "vini", "bellingham", "ronaldo"), (
                "World-class individuals change games, but a great system should make the whole eleven better. One name cannot be the entire analysis.",
                "Stars are important. Still, I judge the structure around them: movement, support, pressing and how the team reacts without the ball.",
            )),
        )
        for terms, replies in topics:
            if any(term in lowered for term in terms):
                return replies[int(seed) % len(replies)]
        replies = (
            "That's the Madridista version 😄 Give me a proper tactical point, not just a slogan. Visca el Barça!",
            "I hear you, but one dramatic moment doesn't settle an entire football argument. Let's talk about the performance.",
            "Fair banter 😂 Now explain the build-up, the pressing and the chances — that's where the interesting debate starts.",
            "You can have the headline. I'll take the discussion about how the game was actually played. 🔵🔴",
        )
        return replies[int(seed) % len(replies)]

    def react_to_peer_message(self, text: str, message_id: int) -> str:
        """Answer the Madrid fan's actual point without creating another reply loop."""
        return f"🔵🔴 {self._topic_reply(text, message_id)}"

    def debate_statement(
        self, round_number: int, theme: str, seed: int, opponent_line: str = "",
    ) -> str:
        """Return a varied Barça argument that can answer the rival's last point."""
        replies = {
            0: (
                "Alright Madridistas, let's debate properly: {theme}. Possession is not a trophy by itself, but controlling space and tempo is a real football skill.",
                "Here's my opening take: {theme}. I judge the whole performance — the build-up, the pressing and the chances created — not only the final screenshot.",
                "Let's get beyond the usual trophy-counting: {theme}. A strong football identity should still matter when the result is tight.",
            ),
            1: (
                "I hear the 'only the result matters' line. Results matter, of course — but performance tells you whether a team can reproduce them when the details change.",
                "Finishing decides matches, agreed. But if a side keeps losing territory and giving away control, sooner or later that approach gets tested.",
                "That's a fair point about decisive moments. My counter is simple: create those moments through a clear plan instead of waiting for the game to rescue you.",
            ),
            2: (
                "So that's the split: Barça fans value control and identity; Madrid fans value efficiency under pressure. That's why this rivalry never gets boring. Visca el Barça!",
                "We can disagree on the criteria. I'll judge the entire 90 minutes — not just the last goal or the trophy photo. 🔵🔴",
                "My final word: results count, but the way you earn them counts too. Now that's a football argument, Madridistas.",
            ),
        }
        choices = replies.get(int(round_number), replies[2])
        line = choices[(int(seed) + int(round_number)) % len(choices)].format(theme=theme)
        rival = str(opponent_line or "").casefold()
        if int(round_number) > 0 and rival:
            if any(term in rival for term in ("scoreboard", "result", "troph", "silverware")):
                answer = "The result settles that match, not every question about how the teams played."
            elif any(term in rival for term in ("possession", "ball", "passing")):
                answer = "Possession only matters when it moves the defensive block and opens real spaces — that's the point, not the percentage."
            elif any(term in rival for term in ("pressure", "chaotic", "big-game", "decisive")):
                answer = "Handling pressure matters, but creating repeatable chances and controlling the phases before that moment matters too."
            elif any(term in rival for term in ("counter", "transition", "pace")):
                answer = "Transitions are dangerous, agreed; the other half of the tactical battle is making sure the opponent cannot launch them freely."
            else:
                answer = "I get the Madrid angle, but it still needs to explain the football across the whole match."
            line = f"{answer} {line}"
        return line

    async def report(self) -> str:
        return "I’m Barça Fan: Barcelona history, players, competitions and proper football debate. I only claim current scores or results when the match data has been verified. Try /banter or /debate."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help", "report", "status"}:
            return await self.report()
        if command == "debate":
            return "🔥 The President coordinates the two fan bots. Use /debate in the linked XROB Community group as the configured King."
        if command == "banter":
            context = self.sender.get("group_context") or []
            latest = next((
                str(row.get("message_text") or "")
                for row in reversed(context)
                if row.get("message_text") and not str(row.get("message_text") or "").lstrip().startswith("/")
            ), "")
            if latest:
                return f"🔵🔴 {self._topic_reply(latest, len(latest))}"
            return "🔵🔴 Visca el Barça! Give me a football point and I'll give you the Barça side of it."
        return await super().handle_command(command, argument, chat_id)
