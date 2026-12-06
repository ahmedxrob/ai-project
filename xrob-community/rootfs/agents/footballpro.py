from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo
import asyncio
import time

import httpx

from main import AgentError, BaseAgent


# OpenFootball publishes public-domain JSON fixture data and requires no token.
# Season files are regenerated daily; this is fixtures data, not a live-score API.
OPENFOOTBALL_BASE = "https://raw.githubusercontent.com/openfootball/football.json/master"
COMPETITIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "Premier League": ("en.1", ("premier league", "english premier league", "epl")),
    "Championship": ("en.2", ("championship", "english championship")),
    "League One": ("en.3", ("league one", "english league one")),
    "League Two": ("en.4", ("league two", "english league two")),
    "Bundesliga": ("de.1", ("bundesliga", "german bundesliga")),
    "2. Bundesliga": ("de.2", ("2. bundesliga", "2 bundesliga")),
    "3. Liga": ("de.3", ("3. liga", "3 liga")),
    "LaLiga": ("es.1", ("laliga", "la liga", "primera division", "spanish primera")),
    "Serie A": ("it.1", ("serie a", "italian serie a")),
    "Serie B": ("it.2", ("serie b", "italian serie b")),
    "Ligue 1": ("fr.1", ("ligue 1", "french ligue 1")),
    "Ligue 2": ("fr.2", ("ligue 2", "french ligue 2")),
    "Eredivisie": ("nl.1", ("eredivisie", "dutch eredivisie")),
    "Primeira Liga": ("pt.1", ("primeira liga", "liga portugal", "portuguese league")),
    "Scottish Premiership": ("sco.1", ("scottish premiership", "scottish premier league")),
}
DEFAULT_COMPETITIONS = ("Premier League", "LaLiga", "Bundesliga", "Serie A", "Ligue 1")
_CACHE_SECONDS = 20 * 60
_dataset_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def season_for(day: date) -> str:
    """Return the common July-to-June football season folder."""
    start = day.year if day.month >= 7 else day.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def _competition_names(preferences: list[Any]) -> list[str]:
    if not isinstance(preferences, list):
        preferences = []
    values = [str(item).strip() for item in preferences if str(item).strip()]
    if not values:
        return list(DEFAULT_COMPETITIONS)
    selected: list[str] = []
    for raw in values:
        lowered = raw.casefold()
        for label, (_, aliases) in COMPETITIONS.items():
            if lowered == label.casefold() or any(alias in lowered or lowered in alias for alias in aliases):
                if label not in selected:
                    selected.append(label)
                break
    # A typo or unsupported competition must not make the whole bot unusable.
    return selected or list(DEFAULT_COMPETITIONS)


class Agent(BaseAgent):
    sort_order = 20
    kind = "football"
    display_name = "Football Pro"
    description = "Personalized fixtures from free, public-domain football data."
    icon = "⚽"
    default_id = "football-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("football", "soccer", "matches", "match", "fixtures", "game", "games")
    natural_language_command = "matches"
    telegram_commands = [
        {"command": "start", "description": "Start Football Pro"},
        {"command": "matches", "description": "Get today's football fixtures"},
        {"command": "football", "description": "Show today's football fixtures"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show Football Pro commands"},
    ]
    config_fields = {"timezone", "daily_time", "favorite_teams", "favorite_leagues", "max_recommendations", "group_id"}
    settings_fields = [
        {"key": "daily_time", "label": "Daily match picks time", "type": "time", "default": "09:00"},
        {"key": "favorite_teams", "label": "Favourite teams", "type": "list", "placeholder": "One team per line"},
        {"key": "favorite_leagues", "label": "Favourite leagues / competitions", "type": "list", "placeholder": "Premier League, LaLiga, Bundesliga, Serie A, Ligue 1"},
        {"key": "max_recommendations", "label": "Maximum recommendations", "type": "number", "min": 1, "max": 10, "default": 5},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {
            "timezone": timezone,
            "daily_time": "09:00",
            "favorite_teams": [],
            "favorite_leagues": list(DEFAULT_COMPETITIONS),
            "max_recommendations": 5,
        }

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return (
                "⚽ Football Pro is ready. Use /matches for today's fixtures. "
                "Fixture data is free and does not need an API key. Set favourite teams and leagues in XROB Community."
            )
        if command in {"matches", "football", "fixtures", "report", "status"}:
            return await self.report()
        return await super().handle_command(command, argument, chat_id)

    async def report(self) -> str:
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        try:
            today = datetime.now(ZoneInfo(timezone)).date()
        except Exception as exc:
            raise AgentError("Football Pro's timezone setting is invalid. Check the timezone in Settings and try again.") from exc
        matches = await self._fixtures_for_date(today)
        if not matches:
            if getattr(self, "_source_warnings", []):
                return (
                    "⚽ FOOTBALL PRO\nI couldn't check all selected leagues just now, so I can't confirm "
                    "whether there are fixtures today. Please try again shortly."
                )
            return (
                "⚽ FOOTBALL PRO\nNo fixtures were found for today in the selected competitions. "
                "The source is updated daily; check again later or expand your favourite leagues."
            )

        favorite_teams_config = self.config.get("favorite_teams", [])
        favorite_leagues_config = self.config.get("favorite_leagues", [])
        favorite_teams = [str(x).strip().casefold() for x in favorite_teams_config if str(x).strip()] if isinstance(favorite_teams_config, list) else []
        favorite_leagues = [str(x).strip().casefold() for x in favorite_leagues_config if str(x).strip()] if isinstance(favorite_leagues_config, list) else []
        scored: list[tuple[int, dict[str, str]]] = []
        for match in matches:
            teams = f"{match['home']} {match['away']}".casefold()
            league = match["league"].casefold()
            score = 0
            if any(team in teams for team in favorite_teams):
                score += 5
            if any(pref in league or league in pref for pref in favorite_leagues):
                score += 2
            scored.append((score, match))
        scored.sort(key=lambda item: (-item[0], item[1].get("time", ""), item[1].get("home", "")))
        try:
            limit = max(1, min(int(self.config.get("max_recommendations", 5)), 10))
        except (TypeError, ValueError):
            limit = 5
        selected = scored[:limit]

        lines = [f"⚽ FOOTBALL PRO · {today.isoformat()}"]
        if not favorite_teams and not favorite_leagues:
            lines.append("Set favourite teams or leagues in XROB Community to personalize these picks.")
        for score, match in selected:
            time_label = f" · {match['time']} (listed time)" if match.get("time") else " · time TBC"
            if score >= 5:
                marker = "⭐ Favourite team"
            elif score >= 2:
                marker = "☆ Preferred league"
            else:
                marker = "Recommended"
            lines.append(
                f"\n{match['home']} vs {match['away']}\n"
                f"{match['league']}{time_label} · {marker}"
            )
        lines.append("\nFixture source: OpenFootball public-domain datasets · refreshed daily, not live scores")
        if getattr(self, "_source_warnings", []):
            lines.append("Note: Some selected leagues could not be checked, so this list may be incomplete.")
        return "\n".join(lines)

    async def _fixtures_for_date(self, day: date) -> list[dict[str, str]]:
        self._source_warnings: list[str] = []
        season = season_for(day)
        competitions = _competition_names(self.config.get("favorite_leagues", []))
        now = time.monotonic()

        async def fetch_one(client: httpx.AsyncClient, label: str, code: str) -> list[dict[str, str]]:
            url = f"{OPENFOOTBALL_BASE}/{season}/{code}.json"
            cached = _dataset_cache.get(url)
            if cached and now - cached[0] < _CACHE_SECONDS:
                payload = cached[1]
            else:
                try:
                    response = await client.get(url)
                    if response.status_code == 404:
                        raise AgentError(f"No {season} fixture dataset is published yet for {label}.")
                    response.raise_for_status()
                    payload = response.json()
                except (httpx.HTTPError, ValueError) as exc:
                    raise AgentError(f"Free football fixture source unavailable for {label}: {type(exc).__name__}") from None
                if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
                    raise AgentError(f"Free football fixture source returned invalid data for {label}.")
                _dataset_cache[url] = (now, payload)

            normalized: list[dict[str, str]] = []
            for item in payload["matches"]:
                if not isinstance(item, dict):
                    continue
                if str(item.get("date", "")) != day.isoformat():
                    continue
                home = str(item.get("team1") or "").strip()
                away = str(item.get("team2") or "").strip()
                if not home or not away:
                    continue
                normalized.append({
                    "home": home,
                    "away": away,
                    "league": label,
                    "time": str(item.get("time") or "").strip(),
                })
            return normalized

        try:
            async with httpx.AsyncClient(timeout=18, follow_redirects=True) as client:
                batches = await asyncio.gather(*(
                    fetch_one(client, label, COMPETITIONS[label][0]) for label in competitions
                ), return_exceptions=True)
        except Exception as exc:
            raise AgentError(f"Could not read the free football fixture source: {type(exc).__name__}") from None

        errors = [item for item in batches if isinstance(item, Exception)]
        self._source_warnings = [str(item)[:250] for item in errors]
        available = [item for item in batches if isinstance(item, list)]
        if not available and errors:
            raise AgentError("Football fixture data is temporarily unavailable. Please try again shortly.") from None
        result = [match for batch in available for match in batch]
        # De-duplicate if a competition alias maps to the same source code.
        unique: dict[tuple[str, str, str, str], dict[str, str]] = {}
        for match in result:
            key = (match["league"], match["home"], match["away"], match["time"])
            unique[key] = match
        return list(unique.values())

    @staticmethod
    def parse_dataset(payload: dict[str, Any], league: str, day: date) -> list[dict[str, str]]:
        """Pure normalizer for fixture parsing and regression tests."""
        results: list[dict[str, str]] = []
        for item in payload.get("matches", []):
            if not isinstance(item, dict):
                continue
            if str(item.get("date", "")) != day.isoformat():
                continue
            home = str(item.get("team1") or "").strip()
            away = str(item.get("team2") or "").strip()
            if home and away:
                results.append({"home": home, "away": away, "league": league, "time": str(item.get("time") or "").strip()})
        return results
