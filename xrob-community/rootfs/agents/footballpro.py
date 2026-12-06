from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo
import httpx

from main import AgentError, BaseAgent, settings


class Agent(BaseAgent):
    sort_order = 20
    kind = "football"
    display_name = "Football Pro"
    description = "Personalized football fixtures ranked by favourite clubs and competitions."
    icon = "⚽"
    default_id = "football-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("football", "soccer", "matches", "match", "fixtures", "game", "games")
    natural_language_command = "matches"
    telegram_commands = [
        {"command": "matches", "description": "Get today's recommended matches"},
        {"command": "football", "description": "Show today's football picks"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show Football Pro commands"},
    ]
    config_fields = {"timezone", "daily_time", "favorite_teams", "favorite_leagues", "max_recommendations", "group_id"}
    settings_fields = [
        {"key": "daily_time", "label": "Daily match picks time", "type": "time", "default": "09:00"},
        {"key": "favorite_teams", "label": "Favourite teams", "type": "list", "placeholder": "One team per line"},
        {"key": "favorite_leagues", "label": "Favourite leagues / competitions", "type": "list", "placeholder": "One competition per line"},
        {"key": "max_recommendations", "label": "Maximum recommendations", "type": "number", "min": 1, "max": 10, "default": 5},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {"timezone": timezone, "daily_time": "09:00", "favorite_teams": [], "favorite_leagues": ["Premier League", "LaLiga", "UEFA Champions League"], "max_recommendations": 5}

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return "⚽ Football Pro is ready. Use /matches or /football for today's match picks. Set favourite teams and leagues in the XROB Community app."
        if command in {"matches", "football", "fixtures", "report", "status"}:
            return await self.report()
        return await super().handle_command(command, argument, chat_id)

    async def report(self) -> str:
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        today = datetime.now(ZoneInfo(timezone)).date().isoformat()
        matches = await self._api_football(today) if settings.api_football_key else await self._football_data(today)
        if not matches:
            return "⚽ FOOTBALL PRO\nNo matching fixtures were returned for today. I will check again at the next scheduled update."

        favorite_teams = [str(x).casefold() for x in self.config.get("favorite_teams", []) if str(x).strip()]
        favorite_leagues = [str(x).casefold() for x in self.config.get("favorite_leagues", []) if str(x).strip()]
        scored: list[tuple[int, dict[str, str]]] = []
        for match in matches:
            home = match.get("home", "")
            away = match.get("away", "")
            league = match.get("league", "")
            score = 0
            if any(team in f"{home} {away}".casefold() for team in favorite_teams):
                score += 5
            if any(item in league.casefold() for item in favorite_leagues):
                score += 2
            scored.append((score, match))
        scored.sort(key=lambda item: (-item[0], item[1].get("kickoff", "")))
        limit = max(1, min(int(self.config.get("max_recommendations", 5)), 10))
        selected = scored[:limit]

        lines = ["⚽ FOOTBALL PRO · TODAY'S PICKS"]
        if not favorite_teams and not favorite_leagues:
            lines.append("Set favourite teams or leagues in the XROB Community app to personalize these picks.")
        for score, match in selected:
            kickoff = match.get("kickoff", "Time TBC")
            if "T" in kickoff:
                try:
                    local = datetime.fromisoformat(kickoff.replace("Z", "+00:00")).astimezone(ZoneInfo(timezone))
                    kickoff = local.strftime("%H:%M")
                except ValueError:
                    kickoff = kickoff[11:16]
            marker = "⭐ Favourite match" if score >= 5 else ("☆ Preferred league" if score >= 2 else "Recommended")
            lines.append(f"\n{match.get('home','Home')} vs {match.get('away','Away')}\n{match.get('league','Competition')} · {kickoff} · {marker}")
        lines.append("\nFixture data: API-Football" if settings.api_football_key else "\nFixture data: football-data.org")
        return "\n".join(lines)

    async def _api_football(self, day: str) -> list[dict[str, str]]:
        headers = {"x-apisports-key": settings.api_football_key}
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get(
                    "https://v3.football.api-sports.io/fixtures",
                    params={"date": day, "timezone": self.config.get("timezone", "Africa/Casablanca")},
                    headers=headers,
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AgentError(f"API-Football unavailable: {exc}") from exc
        if payload.get("errors"):
            raise AgentError(f"API-Football returned an error: {payload['errors']}")
        result = []
        for row in payload.get("response", []):
            fixture = row.get("fixture", {})
            teams = row.get("teams", {})
            league = row.get("league", {})
            result.append({
                "home": str((teams.get("home") or {}).get("name", "Home")),
                "away": str((teams.get("away") or {}).get("name", "Away")),
                "league": str(league.get("name", "Competition")),
                "kickoff": str(fixture.get("date", "")),
            })
        return result

    async def _football_data(self, day: str) -> list[dict[str, str]]:
        if not settings.football_data_token:
            raise AgentError("Football Pro needs an API key. Add an API-Football key or football-data.org token in the Home Assistant app Configuration, then restart the app.")
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get(
                    "https://api.football-data.org/v4/matches",
                    params={"dateFrom": day, "dateTo": day},
                    headers={"X-Auth-Token": settings.football_data_token},
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AgentError(f"football-data.org unavailable: {exc}") from exc
        result = []
        for row in payload.get("matches", []):
            result.append({
                "home": str((row.get("homeTeam") or {}).get("name", "Home")),
                "away": str((row.get("awayTeam") or {}).get("name", "Away")),
                "league": str((row.get("competition") or {}).get("name", "Competition")),
                "kickoff": str(row.get("utcDate", "")),
            })
        return result
