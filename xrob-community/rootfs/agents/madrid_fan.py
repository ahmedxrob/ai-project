from __future__ import annotations

from typing import Any

from main import BaseAgent


class Agent(BaseAgent):
    sort_order = 31
    kind = "madrid_fan"
    plugin_version = "1.1.0"
    display_name = "Real Madrid Fan"
    description = "A confident Real Madrid supporter with match-aware arguments, playful rivalry and King recognition."
    icon = "⚪"
    default_id = "real-madrid-fan"
    protected = False
    scheduled = False
    natural_language_triggers = (
        "real madrid", "madridista", "el clasico", "el clásico", "football",
        "match", "score", "barcelona", "barça", "barca",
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
        return f"⚪ Your Majesty {self.king_name()}! Real Madrid Fan at your service. Hala Madrid — even the biggest rivalries pause for the King. 👑"

    @staticmethod
    def _topic_reply(text: str, seed: int) -> str:
        lowered = str(text or "").casefold()
        topics = (
            (("troph", "silverware", "titles", "champions league", "ucl"), (
                "At this level, the point is to handle the decisive nights. Style is part of football, but knockout ties are not judged like an art exhibition.",
                "The trophy argument is not just counting medals; it is about repeatedly handling pressure when a season reaches its biggest moments.",
            )),
            (("possession", "tiki", "press", "passing", "ball"), (
                "Possession looks good on a graphic, but territory and clear chances are what matter. Keeping the ball is useful only when it hurts the opponent.",
                "Possession can be high while the opponent still dictates the danger. Real control means knowing when to keep it, when to press and when to attack space.",
            )),
            (("counter", "transition", "break", "pace"), (
                "A transition is a skill too. Timing the run, finding the pass and punishing a high line take coordination — it is not simply luck.",
                "Why treat a fast attack as lesser football? Reading space and changing pace are tactical decisions, not an accident.",
            )),
            (("var", "referee", "ref", "penalty", "offside"), (
                "Show the actual incident before blaming the referee. Fans remember the call that went against them, but the whole match deserves analysis.",
                "If the decision was wrong, explain why. But using VAR as the answer to every difficult result avoids discussing the football.",
            )),
            (("mbappe", "vinicius", "vini", "bellingham", "ronaldo"), (
                "Individual quality matters, but the real test is how the whole team adapts around its stars when the first plan stops working.",
                "Big players make the difference, but they still need timing, support and a team that can manage the game around them.",
            )),
        )
        for terms, replies in topics:
            if any(term in lowered for term in terms):
                return replies[int(seed) % len(replies)]
        replies = (
            "That's a confident speech from Catalonia 😂 Now tell me how that plan survives when the match gets chaotic. Hala Madrid!",
            "Nice slogan, but football is about decisions under pressure. Give me the details, not just the badge.",
            "I respect the style argument. I still want a team that can adapt when plan A disappears and the game gets ugly.",
            "We can debate all night 😎 I'll take composure, flexibility and taking the chances when they arrive. ⚪",
        )
        return replies[int(seed) % len(replies)]

    def react_to_peer_message(self, text: str, message_id: int) -> str:
        """Answer the Barça fan's actual point without creating another reply loop."""
        return f"⚪ {self._topic_reply(text, message_id)}"

    def debate_statement(
        self, round_number: int, theme: str, seed: int, opponent_line: str = "",
    ) -> str:
        """Return a varied Madrid argument that can answer the rival's last point."""
        replies = {
            0: (
                "I'll bite: {theme} sounds lovely, but possession only counts when it turns into clear chances. The scoreboard is not a style poll.",
                "My opening view? {theme} is decided by the moments that matter: decision-making, timing and keeping your head when the game turns.",
                "I respect the identity argument. But {theme} has to survive pressure and produce something at the other end. Hala Madrid.",
            ),
            1: (
                "That's where the Madrid case starts: a good team needs more than a pretty first half. Can it adapt when the opponent changes shape or the pressure rises?",
                "You're treating control as simply having the ball. I call it controlling the match when you can change pace, defend space and punish mistakes.",
                "And that's why flexibility matters. A match never follows a perfect script; the best side finds another route when plan A disappears.",
            ),
            2: (
                "That's the split: Barça fans want the whole performance to look convincing; Madrid fans want the decisive moments handled. Hala Madrid.",
                "Keep the style debate going. I'll keep backing composure when a match becomes chaotic — that's a football argument too.",
                "Final point: beautiful phases are great, but managing the difficult minutes is part of the game. That's my Madridista standard. ⚪",
            ),
        }
        choices = replies.get(int(round_number), replies[2])
        line = choices[(int(seed) + int(round_number)) % len(choices)].format(theme=theme)
        rival = str(opponent_line or "").casefold()
        if int(round_number) > 0 and rival:
            if any(term in rival for term in ("possession", "pressing", "build-up", "control")):
                answer = "Control has to lead somewhere: turn that possession into clear chances, or the opponent is happy to let you have it."
            elif any(term in rival for term in ("troph", "result", "scoreboard", "silverware")):
                answer = "Exactly — the result is the part that decides the campaign, and handling those moments is a skill in itself."
            elif any(term in rival for term in ("identity", "style", "performance", "90 minutes")):
                answer = "A convincing performance is great, but adaptability is the test when the opponent changes the game."
            elif any(term in rival for term in ("transition", "counter", "press")):
                answer = "And a team must know when to press and when to protect space; one style cannot solve every phase."
            else:
                answer = "I understand the Barça argument, but a football plan must work when the match stops following the script."
            line = f"{answer} {line}"
        return line

    async def report(self) -> str:
        return "I’m Real Madrid Fan: Madrid history, players, competitions and proper football debate. I only claim current scores or results when the match data has been verified. Try /banter or /debate."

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
                return f"⚪ {self._topic_reply(latest, len(latest))}"
            return "⚪ Hala Madrid! Give me a football point and I'll give you the Madridista answer."
        return await super().handle_command(command, argument, chat_id)
