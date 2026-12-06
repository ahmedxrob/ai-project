from __future__ import annotations

import asyncio
import csv
import difflib
import io
import time
import unicodedata
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from main import AgentError, BaseAgent


# Open-Matchday publishes daily, no-key fixture/result CSVs for 75 competitions.
OPEN_MATCHDAY_BASE = "https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data"
# Public 2026 team-logo manifest; its source_logo entries point to ESPN's PNG CDN.
BADGE_MANIFEST_URL = "https://raw.githubusercontent.com/frertommy/team-logos/main/manifest.json"
COMPETITIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "Premier League": ("ENG_1_premier-league", ("premier league", "english premier league", "epl")),
    "LaLiga": ("ESP_1_la-liga", ("laliga", "la liga", "primera division", "spanish primera")),
    "UEFA Champions League": ("UEFA_1_champions-league", ("champions league", "uefa champions league", "ucl")),
    "Bundesliga": ("GER_1_bundesliga", ("bundesliga", "german bundesliga")),
    "Serie A": ("ITA_1_serie-a", ("serie a", "italian serie a")),
    "Ligue 1": ("FRA_1_ligue-1", ("ligue 1", "french ligue 1")),
    "Eredivisie": ("NED_1_eredivisie", ("eredivisie",)),
    "Primeira Liga": ("POR_1_primeira-liga", ("primeira liga", "liga portugal")),
    "Botola Pro": ("MAR_1_botola-pro", ("botola", "botola pro", "moroccan league")),
}
DEFAULT_COMPETITIONS = ("Premier League", "LaLiga", "UEFA Champions League")
_CACHE_SECONDS = 20 * 60
_BADGE_CACHE_SECONDS = 7 * 24 * 60 * 60
_BADGE_MISS_CACHE_SECONDS = 8 * 60 * 60
_BADGE_MANIFEST_CACHE_SECONDS = 12 * 60 * 60
_dataset_cache: dict[str, tuple[float, str]] = {}
_badge_cache: dict[str, tuple[float, str | None]] = {}
_badge_manifest_cache: tuple[float, list[dict[str, Any]]] | None = None
_TEAM_SEARCH_ALIASES = {
    "spurs": "Tottenham",
    "tottenham hotspur": "Tottenham",
    "athletic bilbao": "Athletic Club",
    "athletic club bilbao": "Athletic Club",
    "atletico de madrid": "Atletico Madrid",
    "atletico madrid": "Atletico Madrid",
    "ca osasuna": "Osasuna",
    "elche cf": "Elche",
    "newcastle united": "Newcastle",
    "sunderland afc": "Sunderland",
    "man utd": "Manchester United",
    "man city": "Manchester City",
    "inter": "Inter Milan",
    "ac milan": "AC Milan",
    "psg": "Paris Saint-Germain",
}


def season_code(day: date) -> str:
    """Return Open-Matchday's July-to-June season code (e.g. 2627)."""
    start = day.year if day.month >= 7 else day.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


def _competition_names(preferences: list[Any]) -> list[str]:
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
    return selected or list(DEFAULT_COMPETITIONS)


def _team_key(value: str) -> str:
    # Ignore accents/punctuation so Atlético/Atletico and club aliases match.
    normalized = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in normalized if not unicodedata.combining(char))
    return " ".join("".join(char if char.isalnum() else " " for char in plain).split())


def _safe_badge_url(value: Any) -> str:
    """Accept only ESPN-hosted soccer PNGs from the published team manifest."""
    candidate = str(value or "").strip()
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return ""
    if (
        parsed.scheme != "https"
        or (parsed.hostname or "").casefold() != "a.espncdn.com"
        or parsed.username
        or parsed.password
        or not parsed.path.startswith("/i/teamlogos/soccer/")
        or not parsed.path.lower().endswith(".png")
    ):
        return ""
    return candidate


class Agent(BaseAgent):
    sort_order = 20
    kind = "football"
    plugin_version = "1.3.0"
    display_name = "Football Pro"
    description = "Favourite-team fixtures and results, with club crests attached to Telegram reports when available."
    icon = "⚽"
    default_id = "football-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("football", "soccer", "matches", "match", "fixtures", "game", "games", "champions league", "premier league", "laliga")
    natural_language_command = "matches"
    telegram_commands = [
        {"command": "start", "description": "Start Football Pro"},
        {"command": "matches", "description": "Get today's favourite fixtures"},
        {"command": "week", "description": "Show your teams' next fixtures"},
        {"command": "teams", "description": "Show your favourite teams"},
        {"command": "leagues", "description": "Show your selected competitions"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show Football Pro commands"},
    ]
    config_fields = {"timezone", "daily_time", "send_daily_summary", "favorite_teams", "favorite_leagues", "max_recommendations", "group_id", "club_badges_enabled"}
    settings_fields = [
        {"key": "daily_time", "label": "Daily match picks time", "type": "time", "default": "09:00"},
        {"key": "send_daily_summary", "label": "Send one daily match update", "type": "checkbox", "default": True},
        {"key": "favorite_teams", "label": "Favourite teams (one per line)", "type": "list", "placeholder": "e.g. Real Madrid, Barcelona, Arsenal, Liverpool"},
        {"key": "favorite_leagues", "label": "Favourite leagues / competitions (one per line)", "type": "list", "default": list(DEFAULT_COMPETITIONS), "placeholder": "Premier League\nLaLiga\nUEFA Champions League"},
        {"key": "max_recommendations", "label": "Maximum recommendations", "type": "number", "min": 1, "max": 10, "default": 7},
        {"key": "club_badges_enabled", "label": "Attach club crests to Telegram reports", "type": "checkbox", "default": True},
    ]

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        self._last_selected: list[dict[str, str]] = []
        self._today: date | None = None

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {
            "timezone": timezone,
            "daily_time": "09:00",
            "send_daily_summary": True,
            "favorite_teams": [],
            "favorite_leagues": list(DEFAULT_COMPETITIONS),
            "max_recommendations": 7,
            "club_badges_enabled": True,
        }

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return "⚽ Football Pro is ready. Use /matches for today, /week for the next 7 days, /teams or /leagues. Club crests are attached to Telegram reports when available."
        if command in {"matches", "football", "fixtures", "report", "status"}:
            return await self.report()
        if command == "week":
            return await self.report(days=7)
        if command == "teams":
            teams = [str(value).strip() for value in self.config.get("favorite_teams", []) if str(value).strip()]
            return "⭐ Your favourite teams:\n" + ("\n".join(f"• {team}" for team in teams) if teams else "No favourites yet. Add your teams in Configure and I'll put them first.")
        if command in {"leagues", "competitions"}:
            leagues = _competition_names(self.config.get("favorite_leagues", []))
            return "🏆 Your competitions:\n" + "\n".join(f"• {league}" for league in leagues)
        return await super().handle_command(command, argument, chat_id)

    async def report(self, days: int = 1) -> str:
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        try:
            today = datetime.now(ZoneInfo(timezone)).date()
        except Exception as exc:
            raise AgentError(f"Football Pro has an invalid timezone: {timezone}") from exc
        matches = await self._fixtures_for_range(today, max(1, min(days, 7)))
        if not matches:
            self._last_selected = []
            self._today = today
            return "⚽ No matches found in your selected competitions today. Try /week to look a little further ahead."

        favorite_teams = [str(x).strip().casefold() for x in self.config.get("favorite_teams", []) if str(x).strip()]
        favorite_leagues = {label.casefold() for label in _competition_names(self.config.get("favorite_leagues", []))}
        scored: list[tuple[int, dict[str, str]]] = []
        for match in matches:
            teams = f"{match['home']} {match['away']}".casefold()
            league = match["league"].casefold()
            score = 0
            matching_team = next((team for team in favorite_teams if team in teams), "")
            if matching_team:
                score += 10
            if league in favorite_leagues:
                score += 3
            match["favourite_team"] = matching_team
            scored.append((score, match))
        scored.sort(key=lambda item: (-item[0], item[1].get("date", ""), item[1].get("time", ""), item[1].get("home", "")))
        limit = max(1, min(int(self.config.get("max_recommendations", 7)), 10))
        self._last_selected = [dict(match) for _, match in scored[:limit]]
        self._today = today

        period = "Today's matches" if days <= 1 else "Matches over the next 7 days"
        lines = [f"⚽ {period} · {today.day} {today.strftime('%b')}"]
        if not favorite_teams:
            lines.append("Add your favourite teams in Configure to put them first.")
        for match in self._last_selected:
            match_date = match.get("date", "")
            date_label = "Today" if match_date == today.isoformat() else match_date or "Date TBC"
            time_label = f" · {match['time']}" if match.get("time") else " · time to be confirmed"
            status = f" · final score {match['score']}" if match.get("score") else ""
            if match.get("favourite_team"):
                status += " · your team"
            lines.append(f"\n{date_label}: {match['home']} vs {match['away']}\n{match['league']}{time_label}{status}")
        if self.config.get("club_badges_enabled", True):
            lines.append("\n🛡️ Club crests are attached below when the badge source has them.")
        lines.append("\nFixture data refreshes daily; this is not a live-score feed.")
        return "\n".join(lines)

    async def _load_badge_manifest(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        """Load the compact current-team catalogue once, retaining stale data on outages."""
        global _badge_manifest_cache
        now = time.monotonic()
        if _badge_manifest_cache and now - _badge_manifest_cache[0] < _BADGE_MANIFEST_CACHE_SECONDS:
            return _badge_manifest_cache[1]
        try:
            response = await client.get(BADGE_MANIFEST_URL)
            response.raise_for_status()
            payload = response.json()
            teams = payload.get("teams") if isinstance(payload, dict) else None
            if not isinstance(teams, list):
                raise ValueError("The club-logo manifest has an unexpected format.")
            safe_entries = [
                item for item in teams
                if isinstance(item, dict) and _safe_badge_url(item.get("source_logo"))
            ]
            if not safe_entries:
                raise ValueError("The club-logo manifest contained no usable images.")
            _badge_manifest_cache = (now, safe_entries)
            return safe_entries
        except (httpx.HTTPError, ValueError, TypeError):
            # Preserve the last successful snapshot if the provider is temporarily down.
            return _badge_manifest_cache[1] if _badge_manifest_cache else []

    async def _team_badge(self, client: httpx.AsyncClient, team_name: str) -> str:
        key = _team_key(team_name)
        now = time.monotonic()
        cached = _badge_cache.get(key)
        if cached and now - cached[0] < (_BADGE_CACHE_SECONDS if cached[1] else _BADGE_MISS_CACHE_SECONDS):
            return cached[1] or ""
        query = _TEAM_SEARCH_ALIASES.get(key, team_name)
        target = _team_key(query)
        try:
            entries = await self._load_badge_manifest(client)
            best_url = ""
            best_score = 0.0
            for candidate in entries:
                names = (
                    _team_key(str(candidate.get("team") or "")),
                    _team_key(str(candidate.get("matched_as") or "")),
                )
                score = max(
                    1.0 if name == target else difflib.SequenceMatcher(None, target, name).ratio()
                    for name in names if name
                ) if any(names) else 0.0
                # The manifest can list several competition variants. Prefer the
                # latest MSI2026 entry when scores tie, then exact name matches.
                if score > best_score:
                    best_score = score
                    best_url = _safe_badge_url(candidate.get("source_logo"))
                elif score == best_score and str(candidate.get("competition", "")) == "MSI2026":
                    best_url = _safe_badge_url(candidate.get("source_logo")) or best_url
            if best_score < 0.78 or not best_url:
                _badge_cache[key] = (now, None)
                return ""
            _badge_cache[key] = (now, best_url)
            return best_url
        except (httpx.HTTPError, ValueError, TypeError):
            # Badge failures never block match data or Telegram text delivery.
            return ""

    async def telegram_media(self) -> list[dict[str, Any]]:
        """Build Telegram photo-album entries from cached fixtures and verified badge URLs."""
        if not self.config.get("club_badges_enabled", True) or not self._last_selected:
            return []
        team_names = list(dict.fromkeys(
            name for match in self._last_selected for name in (match.get("home", ""), match.get("away", "")) if name
        ))
        semaphore = asyncio.Semaphore(4)

        async with httpx.AsyncClient(timeout=12, follow_redirects=True, headers={"User-Agent": "XROB-Community-FootballPro/1.0"}) as client:
            await self._load_badge_manifest(client)
            async def lookup(name: str) -> tuple[str, str]:
                async with semaphore:
                    return name, await self._team_badge(client, name)
            badge_pairs = await asyncio.gather(*(lookup(name) for name in team_names), return_exceptions=True)
        badges: dict[str, str] = {}
        for result in badge_pairs:
            if isinstance(result, tuple):
                badges[result[0]] = result[1]

        media: list[dict[str, Any]] = []
        for match in self._last_selected:
            home, away = match.get("home", "Home"), match.get("away", "Away")
            match_date = match.get("date", "")
            date_label = "Today" if self._today and match_date == self._today.isoformat() else match_date
            time_label = match.get("time") or "TBC"
            score = f" · FT {match['score']}" if match.get("score") else ""
            base_caption = f"⚽ {home} vs {away}\n🏆 {match.get('league', 'Football')} · {date_label} · {time_label}{score}"
            home_badge, away_badge = badges.get(home, ""), badges.get(away, "")
            if home_badge:
                media.append({"type": "photo", "media": home_badge, "caption": f"🏠 HOME CREST\n{base_caption}"[:1024]})
            if away_badge:
                media.append({"type": "photo", "media": away_badge, "caption": f"🚌 AWAY CREST\n{base_caption}"[:1024]})
        return media

    async def _fixtures_for_range(self, start: date, days: int) -> list[dict[str, str]]:
        end = start.fromordinal(start.toordinal() + days - 1)
        season = season_code(start)
        competitions = _competition_names(self.config.get("favorite_leagues", []))
        now = time.monotonic()

        async def fetch_csv(client: httpx.AsyncClient, url: str) -> str | None:
            cached = _dataset_cache.get(url)
            if cached and now - cached[0] < _CACHE_SECONDS:
                return cached[1]
            try:
                response = await client.get(url)
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                text = response.text
                if not text.strip():
                    return None
                _dataset_cache[url] = (now, text)
                return text
            except httpx.HTTPError as exc:
                raise AgentError(f"Free football data source unavailable ({type(exc).__name__}).") from None

        async def fetch_competition(client: httpx.AsyncClient, label: str, folder: str) -> list[dict[str, str]]:
            base = f"{OPEN_MATCHDAY_BASE}/{folder}"
            fixture_url = f"{base}/fixtures_{season}.csv"
            result_url = f"{base}/results_{season}.csv"
            fixture_csv, result_csv = await asyncio.gather(fetch_csv(client, fixture_url), fetch_csv(client, result_url))
            items: list[dict[str, str]] = []
            if fixture_csv:
                items.extend(self.parse_csv(fixture_csv, label, start, end, completed=False))
            if result_csv:
                items.extend(self.parse_csv(result_csv, label, start, end, completed=True))
            return items

        try:
            async with httpx.AsyncClient(timeout=18, follow_redirects=True) as client:
                batches = await asyncio.gather(*(
                    fetch_competition(client, label, COMPETITIONS[label][0]) for label in competitions
                ), return_exceptions=True)
        except Exception as exc:
            raise AgentError(f"Could not read free football fixtures: {type(exc).__name__}") from None

        errors = [item for item in batches if isinstance(item, Exception)]
        available = [item for item in batches if isinstance(item, list)]
        if not available and errors:
            raise AgentError(str(errors[0])) from None
        merged: dict[tuple[str, str, str], dict[str, str]] = {}
        for batch in available:
            for match in batch:
                key = (match["date"], match["league"], match["home"] + "|" + match["away"])
                if key not in merged or match.get("score"):
                    merged[key] = match
        return list(merged.values())

    @staticmethod
    def parse_csv(
        text: str,
        league: str,
        start: date,
        end: date,
        completed: bool = False,
    ) -> list[dict[str, str]]:
        """Normalize Open-Matchday fixtures/results CSV rows for a requested date range."""
        output: list[dict[str, str]] = []
        try:
            rows = csv.DictReader(io.StringIO(text))
            for row in rows:
                raw_date = str(row.get("date") or "").strip()
                try:
                    match_day = date.fromisoformat(raw_date)
                except ValueError:
                    continue
                if not start <= match_day <= end:
                    continue
                home = str(row.get("home") or "").strip()
                away = str(row.get("away") or "").strip()
                if not home or not away:
                    continue
                match = {
                    "date": raw_date,
                    "home": home,
                    "away": away,
                    "league": league,
                    "time": str(row.get("time") or "").strip(),
                    "score": "",
                }
                if completed:
                    home_score = str(row.get("ft_home") or "").strip()
                    away_score = str(row.get("ft_away") or "").strip()
                    if home_score.isdigit() and away_score.isdigit():
                        match["score"] = f"{home_score}-{away_score}"
                output.append(match)
        except csv.Error as exc:
            raise AgentError(f"Football CSV could not be parsed for {league}.") from exc
        return output
