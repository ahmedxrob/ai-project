from __future__ import annotations

import asyncio
import csv
import difflib
import io
import re
import time
import unicodedata
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

try:
    from main import AgentError, AgentReply, BaseAgent
except ImportError:
    # Allow a bot-only update to remain compatible with the previous core.
    # Until the app is rebuilt with AgentReply support, fixtures still work as text.
    from main import AgentError, BaseAgent
    AgentReply = None  # type: ignore[assignment,misc]


# Open-Matchday publishes daily, no-key fixture/result CSVs for 75 competitions.
# Its terms describe free use for informational, non-commercial purposes.
OPEN_MATCHDAY_BASE = "https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data"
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
_dataset_cache: dict[str, tuple[float, str]] = {}
# ESPN's public soccer team catalog returns team names and their current crest URLs.
# Cache each competition catalog for a week: one request can serve every match in it.
ESPN_TEAM_API = "https://site.web.api.espn.com/apis/site/v2/sports/soccer/{league}/teams"
ESPN_COMPETITIONS = {
    "Premier League": "eng.1",
    "LaLiga": "esp.1",
    "UEFA Champions League": "uefa.champions",
    "Bundesliga": "ger.1",
    "Serie A": "ita.1",
    "Ligue 1": "fra.1",
    "Eredivisie": "ned.1",
    "Primeira Liga": "por.1",
}
_TEAM_CATALOG_TTL = 7 * 24 * 60 * 60
_TEAM_CATALOG_MISS_TTL = 60 * 60
_TEAM_CATALOG_CACHE: dict[str, tuple[float, tuple[tuple[str, str], ...]]] = {}
_MAX_BADGE_MATCHES = 5
_TEAM_ALIASES = {
    "man utd": "Manchester United",
    "man united": "Manchester United",
    "man city": "Manchester City",
    "spurs": "Tottenham Hotspur",
    "wolves": "Wolverhampton Wanderers",
    "nottm forest": "Nottingham Forest",
    "nott'm forest": "Nottingham Forest",
    "west ham": "West Ham United",
    "brighton": "Brighton and Hove Albion",
    "ath bilbao": "Athletic Club",
    "athletic bilbao": "Athletic Club",
    "atletico": "Atletico Madrid",
    "inter": "Inter Milan",
    "ac milan": "Milan",
    "psg": "Paris Saint-Germain",
}


def season_code(day: date) -> str:
    """Return Open-Matchday's two-digit July-to-June season code (e.g. 2627)."""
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


class Agent(BaseAgent):
    sort_order = 20
    kind = "football"
    plugin_version = "1.3.0"
    display_name = "Football Pro"
    description = "Personalized Premier League, LaLiga and Champions League fixtures using free daily data."
    icon = "⚽"
    default_id = "football-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("football", "soccer", "matches", "match", "fixtures", "game", "games", "champions league", "premier league", "laliga")
    natural_language_command = "matches"
    telegram_commands = [
        {"command": "start", "description": "Start Football Pro"},
        {"command": "matches", "description": "Get today's favourite fixtures"},
        {"command": "week", "description": "Show your teams' next fixtures with club badges"},
        {"command": "team", "description": "Find a team's next match: /team Arsenal"},
        {"command": "teams", "description": "Show your favourite teams"},
        {"command": "leagues", "description": "Show your selected competitions"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show Football Pro commands"},
    ]
    config_fields = {"timezone", "daily_time", "send_daily_summary", "favorite_teams", "favorite_leagues", "max_recommendations", "group_id"}
    settings_fields = [
        {"key": "daily_time", "label": "Daily match picks time", "type": "time", "default": "09:00"},
        {"key": "send_daily_summary", "label": "Send one daily match update", "type": "checkbox", "default": True},
        {"key": "favorite_teams", "label": "Favourite teams (one per line)", "type": "list", "placeholder": "e.g. Real Madrid, Barcelona, Arsenal, Liverpool"},
        {"key": "favorite_leagues", "label": "Favourite leagues / competitions (one per line)", "type": "list", "default": list(DEFAULT_COMPETITIONS), "placeholder": "Premier League\nLaLiga\nUEFA Champions League"},
        {"key": "max_recommendations", "label": "Maximum recommendations", "type": "number", "min": 1, "max": 10, "default": 7},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {
            "timezone": timezone,
            "daily_time": "09:00",
            "send_daily_summary": True,
            "favorite_teams": [],
            "favorite_leagues": list(DEFAULT_COMPETITIONS),
            "max_recommendations": 7,
        }

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str | AgentReply:
        if command in {"start", "help"}:
            return (
                "⚽ Football Pro\n"
                "/matches — today's fixtures\n"
                "/week — next 7 days\n"
                "/team Arsenal — find one team's next match\n"
                "/teams — your favourites\n"
                "/leagues — your competitions"
            )
        if command in {"matches", "football", "fixtures", "report", "status"}:
            return await self.match_reply(team_query=argument.strip() or None)
        if command == "week":
            return await self.match_reply(days=7, team_query=argument.strip() or None)
        if command == "team":
            if not argument.strip():
                return "⚽ Tell me a team name, for example: /team Arsenal"
            return await self.match_reply(days=7, team_query=argument.strip())
        if command == "teams":
            teams = [str(value).strip() for value in self.config.get("favorite_teams", []) if str(value).strip()]
            return "⭐ Your favourite teams:\n" + ("\n".join(f"• {team}" for team in teams) if teams else "No favourites yet. Add your teams in Configure and I'll put them first.")
        if command in {"leagues", "competitions"}:
            leagues = _competition_names(self.config.get("favorite_leagues", []))
            return "🏆 Your competitions:\n" + "\n".join(f"• {league}" for league in leagues)
        return await super().handle_command(command, argument, chat_id)

    def _today(self) -> date:
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        try:
            return datetime.now(ZoneInfo(timezone)).date()
        except Exception as exc:
            raise AgentError(f"Football Pro has an invalid timezone: {timezone}") from exc

    async def _rank_matches(self, today: date, days: int, team_query: str | None = None) -> list[dict[str, str]]:
        matches = await self._fixtures_for_range(today, max(1, min(days, 7)))
        favorite_teams = [str(x).strip().casefold() for x in self.config.get("favorite_teams", []) if str(x).strip()]
        favorite_leagues = {label.casefold() for label in _competition_names(self.config.get("favorite_leagues", []))}
        query = self._normalize_team(team_query or "")
        scored: list[tuple[int, dict[str, str]]] = []
        for original in matches:
            match = dict(original)
            home_norm = self._normalize_team(match["home"])
            away_norm = self._normalize_team(match["away"])
            if query and query not in home_norm and query not in away_norm:
                # Also allow a fuzzy search for names such as "Man Utd".
                home_score = difflib.SequenceMatcher(None, query, home_norm).ratio()
                away_score = difflib.SequenceMatcher(None, query, away_norm).ratio()
                if max(home_score, away_score) < 0.72:
                    continue
            teams = f"{match['home']} {match['away']}".casefold()
            score = 0
            matching_team = next((team for team in favorite_teams if team in teams), "")
            if matching_team:
                score += 10
            if match["league"].casefold() in favorite_leagues:
                score += 3
            match["favourite_team"] = matching_team
            scored.append((score, match))
        scored.sort(key=lambda item: (-item[0], item[1].get("date", ""), item[1].get("time", ""), item[1].get("home", "")))
        limit = max(1, min(int(self.config.get("max_recommendations", 7)), 10))
        return [match for _, match in scored[:limit]]

    @staticmethod
    def _normalize_team(value: str) -> str:
        value = str(value or "").casefold().strip()
        value = _TEAM_ALIASES.get(value, value).casefold()
        value = unicodedata.normalize("NFKD", value)
        value = "".join(char for char in value if not unicodedata.combining(char))
        value = re.sub(r"\b(fc|cf|afc|sc|club)\b", "", value)
        return re.sub(r"[^a-z0-9]+", "", value)

    @classmethod
    def _badge_candidate_score(cls, requested: str, candidate: str) -> float:
        left = cls._normalize_team(requested)
        right = cls._normalize_team(candidate)
        if not left or not right:
            return 0.0
        if left == right:
            return 1.0
        if left in right or right in left:
            return 0.88
        return difflib.SequenceMatcher(None, left, right).ratio()

    @staticmethod
    def _safe_espn_badge(value: Any) -> str | None:
        badge = str(value or "").strip()
        if not badge:
            return None
        try:
            parsed = urlsplit(badge)
        except ValueError:
            return None
        if (
            parsed.scheme == "https"
            and parsed.hostname == "a.espncdn.com"
            and parsed.path.startswith("/i/teamlogos/soccer/")
            and parsed.path.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
            and not parsed.username
            and not parsed.password
        ):
            return badge
        return None

    async def _league_badges(
        self,
        client: httpx.AsyncClient,
        competition: str,
        semaphore: asyncio.Semaphore,
    ) -> tuple[tuple[str, str], ...]:
        league_id = ESPN_COMPETITIONS.get(competition)
        if not league_id:
            return ()
        now = time.monotonic()
        cached = _TEAM_CATALOG_CACHE.get(league_id)
        if cached:
            age = now - cached[0]
            ttl = _TEAM_CATALOG_TTL if cached[1] else _TEAM_CATALOG_MISS_TTL
            if age < ttl:
                return cached[1]
        try:
            async with semaphore:
                response = await client.get(
                    ESPN_TEAM_API.format(league=league_id),
                    params={"limit": 500},
                )
                response.raise_for_status()
                payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Unexpected ESPN team catalog")
            entries: list[tuple[str, str]] = []
            for sport in payload.get("sports") or []:
                if not isinstance(sport, dict):
                    continue
                for league in sport.get("leagues") or []:
                    if not isinstance(league, dict):
                        continue
                    for entry in league.get("teams") or []:
                        if not isinstance(entry, dict):
                            continue
                        team = entry.get("team") if isinstance(entry.get("team"), dict) else entry
                        name = str(team.get("displayName") or team.get("name") or team.get("shortDisplayName") or "").strip()
                        if not name:
                            continue
                        logo_items = team.get("logos") or []
                        urls = []
                        if isinstance(logo_items, list):
                            # Prefer the default image when ESPN marks one.
                            def logo_priority(item: dict[str, Any]) -> int:
                                rel = item.get("rel") or []
                                is_default = "default" in rel if isinstance(rel, (list, tuple, str)) else False
                                return 0 if is_default else 1

                            sorted_items = sorted(
                                (item for item in logo_items if isinstance(item, dict)),
                                key=logo_priority,
                            )
                            urls.extend(item.get("href") for item in sorted_items)
                        urls.append(team.get("logo"))
                        badge = next((safe for raw in urls if (safe := self._safe_espn_badge(raw))), None)
                        if badge:
                            entries.append((name, badge))
            # De-duplicate normalized team names without discarding the first official entry.
            unique: dict[str, tuple[str, str]] = {}
            for name, badge in entries:
                unique.setdefault(self._normalize_team(name), (name, badge))
            result = tuple(unique.values())
            _TEAM_CATALOG_CACHE[league_id] = (now, result)
            return result
        except (httpx.HTTPError, ValueError):
            # A badge is an enhancement, never a reason to fail fixture lookup.
            _TEAM_CATALOG_CACHE[league_id] = (now, ())
            return ()

    def _find_team_badge(self, catalog: tuple[tuple[str, str], ...], team_name: str) -> str | None:
        best: tuple[float, str] | None = None
        for candidate_name, badge in catalog:
            score = self._badge_candidate_score(team_name, candidate_name)
            if score >= 0.76 and (best is None or score > best[0]):
                best = (score, badge)
        return best[1] if best else None

    async def _match_badge_photos(self, matches: list[dict[str, str]], today: date) -> tuple[dict[str, str], ...]:
        candidates = matches[:_MAX_BADGE_MATCHES]
        competitions = list(dict.fromkeys(str(match.get("league") or "") for match in candidates))
        semaphore = asyncio.Semaphore(3)
        try:
            async with httpx.AsyncClient(
                timeout=12,
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": "XROB-Community/0.4.6"},
            ) as client:
                catalogs = await asyncio.gather(*(
                    self._league_badges(client, competition, semaphore) for competition in competitions
                ))
        except Exception:
            return ()
        catalog_by_competition = dict(zip(competitions, catalogs))
        photos: list[dict[str, str]] = []
        for match in candidates:
            catalog = catalog_by_competition.get(str(match.get("league") or ""), ())
            home_badge = self._find_team_badge(catalog, match["home"])
            away_badge = self._find_team_badge(catalog, match["away"])
            if not home_badge or not away_badge:
                continue
            match_date = match.get("date", "")
            day_label = "Today" if match_date == today.isoformat() else match_date
            time_label = match.get("time") or "Time TBC"
            final_score = f"\n🏁 {match['score']}" if match.get("score") else ""
            favourite = "\n⭐ Your team" if match.get("favourite_team") else ""
            photos.append({
                "url": home_badge,
                "caption": f"⚽ {match['home']} vs {match['away']}\n🏆 {match['league']}\n🗓️ {day_label} · 🕒 {time_label}{final_score}{favourite}",
            })
            photos.append({
                "url": away_badge,
                "caption": f"🆚 {match['away']}\n⚽ {match['home']} vs {match['away']}",
            })
        return tuple(photos)

    def _format_report(self, today: date, matches: list[dict[str, str]], days: int, team_query: str | None = None) -> str:
        if not matches:
            if team_query:
                return f"⚽ I couldn't find {team_query} in your selected competitions over the next 7 days. Check /leagues or try another team name."
            return "⚽ No matches found in your selected competitions today. Try /week to look a little further ahead."
        period = "Today's matches" if days <= 1 else "Next 7 days"
        if team_query:
            period = f"{team_query} · next 7 days"
        lines = [f"⚽ {period} · {today.strftime('%-d %b')}"]
        for match in matches:
            match_date = match.get("date", "")
            date_label = "Today" if match_date == today.isoformat() else match_date
            time_label = match.get("time") or "time TBC"
            status = f"\n🏁 {match['score']}" if match.get("score") else ""
            favourite = " · ⭐ Favourite" if match.get("favourite_team") else ""
            lines.append(
                f"\n🆚 {match['home']} vs {match['away']}\n"
                f"🏆 {match['league']} · 🗓️ {date_label} · 🕒 {time_label}{favourite}{status}"
            )
        if not team_query and not self.config.get("favorite_teams"):
            lines.append("\nAdd favourite teams in Configure to put them first.")
        lines.append("\n🛡️ Club crests are attached when available.")
        return "\n".join(lines)

    async def match_reply(self, days: int = 1, team_query: str | None = None) -> str | AgentReply:
        today = self._today()
        matches = await self._rank_matches(today, days, team_query)
        text = self._format_report(today, matches, days, team_query)
        if not matches:
            return text
        photos = await self._match_badge_photos(matches, today)
        return AgentReply(text=text, photos=photos) if photos and AgentReply is not None else text

    async def report(self, days: int = 1) -> str:
        today = self._today()
        matches = await self._rank_matches(today, days)
        return self._format_report(today, matches, days)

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
