from __future__ import annotations

import re
from datetime import date
from typing import Any

from main import AgentError
from agents._virtual_base import VirtualAgent
from agents.footballpro import COMPETITIONS, _competition_names


class Agent(VirtualAgent):
    sort_order = 43
    kind = "league_race"
    plugin_version = "1.3.0"
    display_name = "League Race Analyst"
    description = "Builds a transparent league table from verified season results and explains the current title/qualification race."
    icon = "🏆"
    default_id = "league-race-analyst"
    autonomous_interval_minutes = 720
    natural_language_triggers = ("league table", "standings", "title race", "top four", "relegation battle", "points gap", "who is top", "laliga table", "premier league table")
    natural_language_command = "race"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id", "league"}
    telegram_commands = [
        {"command": "race", "description": "Show a calculated league table and race summary"},
        {"command": "standings", "description": "Show league standings"},
        {"command": "help", "description": "Show League Race commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Post meaningful league-race changes automatically", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Recheck league table every (minutes)", "type": "number", "min": 30, "max": 10080, "default": 720},
        {"key": "league", "label": "Default competition", "type": "text", "default": "LaLiga"},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value["league"] = "LaLiga"
        value["autonomous_interval_minutes"] = 720
        return value

    def _league_name(self, value: str) -> str:
        query = (value or str(self.config.get("league") or "LaLiga")).casefold().strip()
        for name, (_, aliases) in COMPETITIONS.items():
            if query == name.casefold() or any(query == alias or query in alias for alias in aliases):
                return name
        return "LaLiga"

    async def table(self, league: str = "") -> list[dict[str, Any]]:
        selected = self._league_name(league)
        now = self.now(str(self.config.get("timezone") or "Africa/Casablanca"))
        season_start = date(now.year if now.month >= 7 else now.year - 1, 7, 1)
        matches = await self.matches(season_start, (now.date() - season_start).days + 1)
        table: dict[str, dict[str, Any]] = {}
        for match in matches:
            if match.get("league") != selected:
                continue
            score = re.fullmatch(r"\s*(\d+)\s*[-–:]\s*(\d+)\s*", str(match.get("score") or ""))
            if not score:
                continue
            home, away = match.get("home", ""), match.get("away", "")
            hg, ag = int(score.group(1)), int(score.group(2))
            for name in (home, away):
                table.setdefault(name, {"team": name, "played": 0, "won": 0, "drawn": 0, "lost": 0, "gf": 0, "ga": 0, "points": 0})
            h, a = table[home], table[away]
            h["played"] += 1; a["played"] += 1
            h["gf"] += hg; h["ga"] += ag; a["gf"] += ag; a["ga"] += hg
            if hg > ag:
                h["won"] += 1; h["points"] += 3; a["lost"] += 1
            elif hg < ag:
                a["won"] += 1; a["points"] += 3; h["lost"] += 1
            else:
                h["drawn"] += 1; a["drawn"] += 1; h["points"] += 1; a["points"] += 1
        rows = list(table.values())
        for row in rows:
            row["gd"] = row["gf"] - row["ga"]
        rows.sort(key=lambda r: (-r["points"], -r["gd"], -r["gf"], r["team"].casefold()))
        return rows

    async def report(self, league: str = "") -> str:
        selected = self._league_name(league)
        rows = await self.table(selected)
        if not rows:
            return f"🏆 I couldn't build a verified {selected} table from the current season results feed. The source may be incomplete; I won't invent standings."
        lines = [f"🏆 {selected} · calculated from completed results", "Pos  Team                         Pts  GD  P"]
        for index, row in enumerate(rows[:10], 1):
            lines.append(f"{index:>2}.  {row['team'][:25]:<25} {row['points']:>3} {row['gd']:>4} {row['played']:>3}")
        if len(rows) > 1:
            gap = rows[0]["points"] - rows[1]["points"]
            lines.append(f"\nGap at the top: {gap} point{'s' if gap != 1 else ''}.")
        lines.append("Source coverage can lag for some competitions; this table only counts results present in the feed.")
        return "\n".join(lines)

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🏆 League Race Analyst calculates standings from completed results. Try /race laliga or /race premier league."
        if command in {"race", "standings", "table", "report", "status"}:
            return await self.report(argument)
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self.table(str(self.config.get("league") or "LaLiga"))
        if len(rows) < 2:
            return None
        # Avoid calling a title race after only one or two recorded games; the
        # results feed may be incomplete early in the season.
        if min(int(rows[0].get("played") or 0), int(rows[1].get("played") or 0)) < 5:
            return None
        gap = rows[0]["points"] - rows[1]["points"]
        if gap > 8:
            return None
        signature = f"{rows[0]['team']}:{rows[0]['points']}:{rows[1]['team']}:{rows[1]['points']}"
        dedupe_key = f"league-race:{signature}"
        if context.get("state", {}).get("last_race_signature") == dedupe_key or self.already_published(dedupe_key):
            return None
        message = await self.report(str(self.config.get("league") or "LaLiga"))
        return self.envelope(message, dedupe_key, event_type="league_race_update", payload={"league": self.config.get("league", "LaLiga"), "leader": rows[0], "runner_up": rows[1]}, targets=["prediction_league", "intelligence_keeper"])
