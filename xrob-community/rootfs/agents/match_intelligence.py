from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from main import AgentError, db
from agents._virtual_base import DEFAULT_TRACKED_TEAMS, VirtualAgent, normalize_name


class Agent(VirtualAgent):
    sort_order = 40
    kind = "match_intelligence"
    plugin_version = "1.3.0"
    display_name = "Match Intelligence Scout"
    description = "Builds compact previews from upcoming fixtures and recent verified results, then invites prediction and fantasy specialists to contribute."
    icon = "🔎"
    default_id = "match-intelligence"
    autonomous_interval_minutes = 30
    natural_language_triggers = ("match preview", "preview the match", "match analysis", "who has better form", "head to head", "h2h", "pre match", "pre-match")
    natural_language_command = "preview"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id", "preview_hours", "favorite_teams"}
    telegram_commands = [
        {"command": "preview", "description": "Preview an upcoming football match"},
        {"command": "matchintel", "description": "Show the next useful match preview"},
        {"command": "help", "description": "Show Match Intelligence Scout commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Publish new match previews automatically", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Check for new fixtures every (minutes)", "type": "number", "min": 5, "max": 1440, "default": 30},
        {"key": "preview_hours", "label": "Preview matches within (hours)", "type": "number", "min": 6, "max": 72, "default": 30},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value.update({"preview_hours": 30, "favorite_teams": list(DEFAULT_TRACKED_TEAMS)})
        return value

    async def _fixture(self, query: str = "") -> dict[str, str] | None:
        now = self.now(str(self.config.get("timezone") or "Africa/Casablanca"))
        matches = await self.matches(now.date(), 3)
        timezone_name = str(self.config.get("timezone") or "Africa/Casablanca")
        upcoming = [
            m for m in matches
            if not str(m.get("score") or "").strip() and self.is_future_fixture(m, timezone_name)
        ]
        query_key = normalize_name(query)
        if query_key:
            upcoming = [m for m in upcoming if query_key in normalize_name(f"{m.get('home')} {m.get('away')}")]
        if not upcoming:
            return None
        upcoming.sort(key=lambda m: (m.get("date", "9999"), m.get("time", "99:99"), m.get("home", "")))
        return upcoming[0]

    async def _preview(self, query: str = "") -> str:
        fixture = await self._fixture(query)
        if not fixture:
            return "🔎 I couldn't find a verified upcoming fixture matching that request in the selected competitions. Try /week in Football Pro or check its favourite leagues."
        now = self.now(str(self.config.get("timezone") or "Africa/Casablanca"))
        home, away = fixture.get("home", "Home"), fixture.get("away", "Away")
        recent = await self.matches(now.date() - timedelta(days=24), 24)
        def form(team: str) -> str:
            rows = []
            for match in recent:
                score = re.fullmatch(r"\s*(\d+)\s*[-–:]\s*(\d+)\s*", str(match.get("score") or ""))
                if not score:
                    continue
                is_home = normalize_name(str(match.get("home"))) == normalize_name(team)
                is_away = normalize_name(str(match.get("away"))) == normalize_name(team)
                if not (is_home or is_away):
                    continue
                gf, ga = (int(score.group(1)), int(score.group(2))) if is_home else (int(score.group(2)), int(score.group(1)))
                rows.append((str(match.get("date") or ""), "W" if gf > ga else "L" if gf < ga else "D"))
            rows.sort(reverse=True)
            return "".join(v for _, v in rows[:5]) or "not enough recent results in this feed"
        # Add only very recent, directly related headlines. These are context,
        # not confirmation of lineups, injuries or transfers.
        related_news: list[str] = []
        try:
            headlines = await self.news(20)
            team_tokens = [normalize_name(home), normalize_name(away)]
            for item in headlines:
                age = self.headline_age_hours(item)
                title_key = normalize_name(item.get("title", ""))
                if age is None or age > 72:
                    continue
                if not any(token and token in title_key for token in team_tokens):
                    continue
                related_news.append(self.format_article(item))
                if len(related_news) >= 2:
                    break
        except Exception:
            # A news outage must not break a fixture preview based on results.
            related_news = []
        lines = [
            f"🔎 Match preview · {fixture.get('date')} {fixture.get('time') or 'kickoff TBC'}",
            f"{home} vs {away} · {fixture.get('league', 'Football')}",
            f"Recent form available in this results feed: {home} {form(home)} · {away} {form(away)}",
            "Form is latest-to-oldest where results are available; it is context, not a prediction.",
        ]
        if related_news:
            lines.append("Recent related reporting (not confirmed team news):")
            lines.extend(related_news)
        return "\n".join(lines)

    async def report(self) -> str:
        return await self._preview()

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🔎 Match Intelligence Scout finds a relevant upcoming fixture, checks available recent results and gives a short, source-aware preview. Try /preview [team]."
        if command in {"preview", "matchintel", "report", "status"}:
            return await self._preview(argument)
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        now = self.now(str(self.config.get("timezone") or "Africa/Casablanca"))
        matches = await self.matches(now.date(), 3)
        timezone_name = str(self.config.get("timezone") or "Africa/Casablanca")
        upcoming = [
            m for m in matches
            if not str(m.get("score") or "").strip() and self.is_future_fixture(m, timezone_name)
        ]
        upcoming.sort(key=lambda m: (m.get("date", "9999"), m.get("time", "99:99"), m.get("home", "")))
        for fixture in upcoming:
            hours = self.fixture_hours_until(fixture, timezone_name)
            if hours is None or hours > int(self.config.get("preview_hours", 30)):
                continue
            key = "|".join((fixture.get("date", ""), normalize_name(fixture.get("home", "")), normalize_name(fixture.get("away", ""))))
            dedupe_key = f"match-preview:{key}"
            if self.already_published(dedupe_key):
                continue
            message = await self._preview(f"{fixture.get('home')} {fixture.get('away')}")
            if not message or "couldn't find" in message:
                continue
            return self.envelope(
                message, dedupe_key, event_type="fixture_preview",
                payload={"fixture": fixture, "fixture_key": key},
                targets=["prediction_league", "football_historian"],
            )
        return None
