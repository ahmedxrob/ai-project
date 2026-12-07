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

from PIL import Image, ImageDraw, ImageFont, ImageOps
from zoneinfo import ZoneInfo

import httpx

from main import AgentError, BaseAgent


# Open-Matchday publishes daily, no-key fixture/result CSVs for 75 competitions.
OPEN_MATCHDAY_BASE = "https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data"
# Public 2026 team-logo manifest; its source_logo entries point to ESPN's PNG CDN.
BADGE_MANIFEST_URL = "https://raw.githubusercontent.com/frertommy/team-logos/main/manifest.json"
ESPN_SCOREBOARD_BASE = "https://site.web.api.espn.com/apis/site/v2/sports/soccer"
ESPN_LEAGUE_SLUGS = {
    "Premier League": "eng.1",
    "LaLiga": "esp.1",
    "UEFA Champions League": "uefa.champions",
    "Bundesliga": "ger.1",
    "Serie A": "ita.1",
    "Ligue 1": "fra.1",
    "Eredivisie": "ned.1",
    "Primeira Liga": "por.1",
    "Botola Pro": "mar.1",
}
LEAGUE_MARK_STYLES = {
    "Premier League": ("PL", (111, 72, 153, 255)),
    "LaLiga": ("LL", (200, 62, 89, 255)),
    "UEFA Champions League": ("UCL", (42, 75, 158, 255)),
    "Bundesliga": ("BL", (190, 45, 52, 255)),
    "Serie A": ("A", (28, 113, 190, 255)),
    "Ligue 1": ("L1", (62, 87, 171, 255)),
    "Eredivisie": ("ERE", (225, 116, 34, 255)),
    "Primeira Liga": ("LP", (145, 57, 79, 255)),
    "Botola Pro": ("BP", (42, 133, 91, 255)),
}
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
_badge_image_cache: dict[str, tuple[float, bytes]] = {}
_badge_manifest_cache: tuple[float, list[dict[str, Any]]] | None = None
_league_logo_url_cache: dict[str, tuple[float, str | None]] = {}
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


def _safe_league_logo_url(value: Any) -> str:
    """Accept only ESPN's official soccer competition-logo CDN paths."""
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
        or not parsed.path.startswith("/i/leaguelogos/soccer/")
        or not parsed.path.lower().endswith(".png")
    ):
        return ""
    return candidate


class Agent(BaseAgent):
    sort_order = 20
    kind = "football"
    plugin_version = "2.1.0"
    display_name = "Football Pro"
    description = "Football fixtures in one matchday card with club crests, league badges and prominent kickoff times."
    icon = "⚽"
    default_id = "football-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("football", "soccer", "matches", "match", "matches today", "who plays today", "next game", "upcoming games", "fixtures", "game", "games", "champions league", "premier league", "laliga", "la liga", "score", "scores", "kickoff", "kick off", "standings", "league table", "table")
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
        {"key": "send_daily_summary", "label": "Send one daily match update", "type": "checkbox", "default": False},
        {"key": "favorite_teams", "label": "Favourite teams (one per line)", "type": "list", "placeholder": "e.g. Real Madrid, Barcelona, Arsenal, Liverpool"},
        {"key": "favorite_leagues", "label": "Favourite leagues / competitions (one per line)", "type": "list", "default": list(DEFAULT_COMPETITIONS), "placeholder": "Premier League\nLaLiga\nUEFA Champions League"},
        {"key": "max_recommendations", "label": "Maximum recommendations", "type": "number", "min": 1, "max": 10, "default": 7},
        {"key": "club_badges_enabled", "label": "Show club crests on the match card", "type": "checkbox", "default": True, "help": "When enabled, Telegram receives one combined match card with both teams and their crests together. It does not send a text report followed by separate logo images."},
    ]

    def king_greeting(self) -> str:
        return "👑 At your service, Your Majesty. Shall we check today's fixtures, a team's latest result or the week ahead?" if self.is_king() else ""

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        self._last_selected: list[dict[str, str]] = []
        self._today: date | None = None

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {
            "timezone": timezone,
            "daily_time": "09:00",
            "send_daily_summary": False,
            "favorite_teams": ["Real Madrid", "Barcelona", "Arsenal", "Manchester City", "Chelsea", "Liverpool", "Manchester United", "Tottenham Hotspur"],
            "favorite_leagues": list(DEFAULT_COMPETITIONS),
            "max_recommendations": 7,
            "club_badges_enabled": True,
        }

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return "⚽ Football Pro here. Want today's fixtures, a look at the week ahead or your favourite teams? Try /matches, /week or /teams."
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

        period = "Here are today's matches" if days <= 1 else "Here are the matches over the next 7 days"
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

    async def _league_logo(self, client: httpx.AsyncClient, league_name: str) -> str:
        now = time.monotonic()
        cached = _league_logo_url_cache.get(league_name)
        if cached and now - cached[0] < _BADGE_MANIFEST_CACHE_SECONDS:
            return cached[1] or ""
        slug = ESPN_LEAGUE_SLUGS.get(league_name)
        if not slug:
            _league_logo_url_cache[league_name] = (now, None)
            return ""
        try:
            response = await client.get(f"{ESPN_SCOREBOARD_BASE}/{slug}/scoreboard")
            response.raise_for_status()
            payload = response.json()
            leagues = payload.get("leagues") if isinstance(payload, dict) else None
            logos = leagues[0].get("logos", []) if isinstance(leagues, list) and leagues and isinstance(leagues[0], dict) else []
            choices = [
                _safe_league_logo_url(item.get("href"))
                for item in logos if isinstance(item, dict)
            ]
            logo_url = next((url for url in choices if url and "-dark" not in url), "") or next((url for url in choices if url), "")
            _league_logo_url_cache[league_name] = (now, logo_url or None)
            return logo_url
        except (httpx.HTTPError, ValueError, TypeError, IndexError):
            if cached and cached[1]:
                return cached[1]
            return ""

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

    @staticmethod
    def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
        candidates = (
            "/usr/share/fonts/ttf-dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/ttf-dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/TTF/DejaVuSans.ttf",
        )
        for path in candidates:
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
        return ImageFont.load_default()

    @staticmethod
    def _fit_text(draw: ImageDraw.ImageDraw, text: str, max_width: int, size: int, bold: bool = True) -> tuple[str, ImageFont.ImageFont]:
        candidate = str(text or "").strip()
        font = Agent._font(size, bold)
        while candidate and draw.textbbox((0, 0), candidate, font=font)[2] > max_width and len(candidate) > 5:
            candidate = candidate[:-2].rstrip() + "…"
        return candidate or "Unknown team", font

    @staticmethod
    def _paste_badge(canvas: Image.Image, draw: ImageDraw.ImageDraw, image_bytes: bytes | None, name: str, x: int, y: int, size: int) -> None:
        if image_bytes:
            try:
                with Image.open(io.BytesIO(image_bytes)) as source:
                    badge = ImageOps.contain(source.convert("RGBA"), (size, size), method=Image.Resampling.LANCZOS)
                canvas.alpha_composite(badge, (x + (size - badge.width) // 2, y + (size - badge.height) // 2))
                return
            except (OSError, ValueError, Image.DecompressionBombError):
                pass
        initials = "".join(part[0] for part in str(name).replace("&", " ").split()[:2]).upper() or "FC"
        draw.ellipse((x + 4, y + 4, x + size - 4, y + size - 4), fill=(43, 57, 82, 255), outline=(100, 126, 165, 255), width=2)
        font = Agent._font(20, True)
        box = draw.textbbox((0, 0), initials, font=font)
        draw.text((x + (size - (box[2] - box[0])) // 2, y + (size - (box[3] - box[1])) // 2 - box[1]), initials, font=font, fill=(231, 239, 255, 255))

    @staticmethod
    def _paste_league_mark(
        canvas: Image.Image, draw: ImageDraw.ImageDraw, image_bytes: bytes | None, league: str, x: int, y: int, size: int
    ) -> None:
        if image_bytes:
            try:
                with Image.open(io.BytesIO(image_bytes)) as source:
                    mark = ImageOps.contain(source.convert("RGBA"), (size, size), method=Image.Resampling.LANCZOS)
                canvas.alpha_composite(mark, (x + (size - mark.width) // 2, y + (size - mark.height) // 2))
                return
            except (OSError, ValueError, Image.DecompressionBombError):
                pass
        initials, color = LEAGUE_MARK_STYLES.get(league, ("⚽", (77, 94, 128, 255)))
        draw.rounded_rectangle((x + 2, y + 2, x + size - 2, y + size - 2), radius=13, fill=color, outline=(226, 235, 250, 210), width=2)
        font = Agent._font(17 if len(initials) > 2 else 22, True)
        box = draw.textbbox((0, 0), initials, font=font)
        draw.text((x + (size - (box[2] - box[0])) // 2, y + (size - (box[3] - box[1])) // 2 - box[1]), initials, font=font, fill=(255, 255, 255, 255))

    def _render_match_card(
        self, badge_images: dict[str, bytes], league_images: dict[str, bytes] | None = None
    ) -> bytes:
        league_images = league_images or {}
        matches = self._last_selected[:10]
        # Keep the Telegram image at a readable 1280 px width, and give kickoff
        # times their own prominent line instead of tiny metadata text.
        width, header_height, row_height, footer_height = 1280, 190, 146, 70
        height = header_height + row_height * len(matches) + footer_height
        canvas = Image.new("RGBA", (width, height), (10, 16, 29, 255))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((18, 18, width - 18, height - 18), radius=28, fill=(16, 26, 45, 255), outline=(54, 72, 103, 255), width=2)
        draw.text((48, 38), "XROB  /  FOOTBALL PRO", font=self._font(19, True), fill=(150, 174, 214, 255))
        title = "TODAY'S MATCHES" if len(matches) and all(m.get("date") == (self._today.isoformat() if self._today else "") for m in matches) else "MATCHDAY FIXTURES"
        draw.text((48, 72), title, font=self._font(38, True), fill=(245, 248, 255, 255))
        date_label = self._today.strftime("%A, %d %B %Y").replace(" 0", " ") if self._today else "Matchday"
        draw.text((48, 128), date_label, font=self._font(19), fill=(145, 164, 194, 255))
        draw.rounded_rectangle((965, 54, 1225, 116), radius=18, fill=(36, 55, 85, 255), outline=(66, 92, 131, 255), width=1)
        count_label = f"{len(matches)} MATCH" if len(matches) == 1 else f"{len(matches)} MATCHES"
        box = draw.textbbox((0, 0), count_label, font=self._font(18, True))
        draw.text((1095 - (box[2] - box[0]) // 2, 76), count_label, font=self._font(18, True), fill=(196, 216, 247, 255))

        for index, match in enumerate(matches):
            top = header_height + index * row_height
            bottom = top + row_height - 8
            fill = (23, 36, 59, 255) if index % 2 == 0 else (19, 31, 52, 255)
            draw.rounded_rectangle((34, top, width - 34, bottom), radius=18, fill=fill, outline=(42, 60, 88, 255), width=1)
            league = str(match.get("league", "Football"))
            self._paste_league_mark(canvas, draw, league_images.get(league), league, 52, top + 7, 64)
            league_text, league_font = self._fit_text(draw, league.upper(), 570, 18, True)
            draw.text((126, top + 27), league_text, font=league_font, fill=(194, 210, 237, 255))
            raw_date = str(match.get("date", ""))
            if self._today and raw_date == self._today.isoformat():
                date_text = "TODAY"
            else:
                try:
                    date_text = datetime.strptime(raw_date, "%Y-%m-%d").strftime("%a, %d %b").replace(" 0", " ").upper()
                except ValueError:
                    date_text = (raw_date or "DATE TBC").upper()
            date_font = self._font(14, True)
            date_box = draw.textbbox((0, 0), date_text, font=date_font)
            draw.text((1216 - (date_box[2] - date_box[0]), top + 9), date_text, font=date_font, fill=(143, 165, 200, 255))
            time_text = str(match.get("time") or "TIME TBC")
            time_font = self._font(46 if time_text != "TIME TBC" else 30, True)
            time_box = draw.textbbox((0, 0), time_text, font=time_font)
            draw.text((1216 - (time_box[2] - time_box[0]), top + 29), time_text, font=time_font, fill=(255, 221, 145, 255))

            home, away = str(match.get("home") or "Home"), str(match.get("away") or "Away")
            badge_size, badge_y = 72, top + 68
            self._paste_badge(canvas, draw, badge_images.get(home), home, 56, badge_y, badge_size)
            self._paste_badge(canvas, draw, badge_images.get(away), away, 1152, badge_y, badge_size)
            home_text, home_font = self._fit_text(draw, home, 390, 27, True)
            away_text, away_font = self._fit_text(draw, away, 390, 27, True)
            draw.text((145, top + 91), home_text, font=home_font, fill=(242, 246, 255, 255))
            away_box = draw.textbbox((0, 0), away_text, font=away_font)
            draw.text((1134 - (away_box[2] - away_box[0]), top + 91), away_text, font=away_font, fill=(242, 246, 255, 255))
            center_text = f"FT  {match['score']}" if match.get("score") else "VS"
            center_font = self._font(29, True)
            center_box = draw.textbbox((0, 0), center_text, font=center_font)
            draw.text((640 - (center_box[2] - center_box[0]) // 2, top + 88), center_text, font=center_font, fill=(177, 157, 255, 255))
            if match.get("favourite_team"):
                draw.rounded_rectangle((550, top + 121, 730, top + 141), radius=8, fill=(77, 60, 31, 255))
                fav_font = self._font(10, True)
                fav_text = "YOUR TEAM"
                fav_box = draw.textbbox((0, 0), fav_text, font=fav_font)
                draw.text((640 - (fav_box[2] - fav_box[0]) // 2, top + 125), fav_text, font=fav_font, fill=(255, 211, 126, 255))

        footer_y = height - 51
        draw.text((48, footer_y), "Fixture data refreshes daily  |  Not a live-score feed", font=self._font(14), fill=(119, 141, 174, 255))
        output = io.BytesIO()
        canvas.convert("RGB").save(output, format="PNG", optimize=True)
        return output.getvalue()

    async def _download_badge(self, client: httpx.AsyncClient, url: str) -> bytes | None:
        now = time.monotonic()
        cached = _badge_image_cache.get(url)
        if cached and now - cached[0] < _BADGE_CACHE_SECONDS:
            return cached[1]
        try:
            response = await client.get(url)
            response.raise_for_status()
            content = response.content
            if not content or len(content) > 2_000_000:
                return None
            with Image.open(io.BytesIO(content)) as image:
                image.verify()
            _badge_image_cache[url] = (now, content)
            return content
        except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError):
            return None

    async def telegram_report_card(self) -> bytes | None:
        """Return one image containing fixtures, club crests and league logos inline."""
        if not self.config.get("club_badges_enabled", True) or not self._last_selected:
            return None
        team_names = list(dict.fromkeys(
            name for match in self._last_selected for name in (match.get("home", ""), match.get("away", "")) if name
        ))
        leagues = list(dict.fromkeys(str(match.get("league") or "Football") for match in self._last_selected))
        async with httpx.AsyncClient(timeout=12, follow_redirects=True, headers={"User-Agent": "XROB-Community-FootballPro/1.6"}) as client:
            await self._load_badge_manifest(client)
            semaphore = asyncio.Semaphore(5)
            async def get_team_badge(team: str) -> tuple[str, bytes | None]:
                async with semaphore:
                    url = await self._team_badge(client, team)
                    return team, await self._download_badge(client, url) if url else None
            async def get_league_badge(league: str) -> tuple[str, bytes | None]:
                async with semaphore:
                    url = await self._league_logo(client, league)
                    return league, await self._download_badge(client, url) if url else None
            results = await asyncio.gather(
                *(get_team_badge(name) for name in team_names),
                *(get_league_badge(name) for name in leagues),
                return_exceptions=True,
            )
        badge_images: dict[str, bytes] = {}
        league_images: dict[str, bytes] = {}
        for result in results:
            if isinstance(result, tuple) and len(result) == 2 and result[1]:
                key, image_bytes = result
                if key in team_names:
                    badge_images[key] = image_bytes
                else:
                    league_images[key] = image_bytes
        return self._render_match_card(badge_images, league_images)

    def telegram_report_caption(self) -> str:
        count = len(self._last_selected)
        if self.is_king():
            return f"{self.king_greeting()} Your matchday board is ready."
        return f"⚽ Football Pro · {count} matchday fixture{'s' if count != 1 else ''}."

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
