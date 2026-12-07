from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from main import AgentError, db, resolve_predictions, save_prediction, prediction_leaderboard, list_predictions
from agents._virtual_base import VirtualAgent, normalize_name


class Agent(VirtualAgent):
    sort_order = 44
    kind = "prediction_league"
    plugin_version = "1.3.0"
    display_name = "Prediction League Manager"
    description = "Runs a persistent community score-prediction competition, resolves fixtures and maintains member rankings."
    icon = "🎯"
    default_id = "prediction-league"
    autonomous_interval_minutes = 30
    natural_language_triggers = ("prediction league", "my predictions", "prediction points", "leaderboard", "predict the score", "score prediction", "who is leading")
    natural_language_command = "leaderboard"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id", "prediction_window_hours"}
    telegram_commands = [
        {"command": "predict", "description": "Predict the next match score: /predict 2-1"},
        {"command": "leaderboard", "description": "Show community prediction rankings"},
        {"command": "mypoints", "description": "Show your prediction history and points"},
        {"command": "help", "description": "Show prediction commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Open prediction challenges automatically", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Check prediction fixtures every (minutes)", "type": "number", "min": 5, "max": 1440, "default": 30},
        {"key": "prediction_window_hours", "label": "Open challenges this many hours before kickoff", "type": "number", "min": 2, "max": 72, "default": 36},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value["prediction_window_hours"] = 36
        return value

    async def _upcoming(self, days: int = 8) -> list[dict[str, str]]:
        now = self.now(str(self.config.get("timezone") or "Africa/Casablanca"))
        matches = await self.matches(now.date(), days)
        upcoming: list[dict[str, str]] = []
        for match in matches:
            if str(match.get("score") or "").strip():
                continue
            try:
                match_day = datetime.strptime(str(match.get("date") or ""), "%Y-%m-%d").date()
            except ValueError:
                continue
            if match_day < now.date():
                continue
            kickoff_text = str(match.get("time") or "").strip()
            if match_day == now.date():
                # A same-day fixture without a reliable kickoff time is not
                # safe for prediction locking; skip it rather than accept a
                # late prediction after the match may have started.
                if not re.fullmatch(r"\d{1,2}:\d{2}", kickoff_text):
                    continue
                try:
                    kickoff = datetime.combine(
                        match_day, datetime.strptime(kickoff_text, "%H:%M").time(),
                        tzinfo=now.tzinfo,
                    )
                except (ValueError, KeyError):
                    continue
                if kickoff <= now:
                    continue
            upcoming.append(match)
        return upcoming

    async def _select_fixture(self, argument: str) -> dict[str, str] | None:
        matches = await self._upcoming()
        explicit = re.fullmatch(r"\s*(.+?)\s+(\d{1,2})\s*[-–:]\s*(\d{1,2})\s+(.+?)\s*", argument or "")
        if explicit:
            home_query, away_query = normalize_name(explicit.group(1)), normalize_name(explicit.group(4))
            return next((m for m in matches if home_query in normalize_name(m["home"]) and away_query in normalize_name(m["away"])), None)
        favorite = [normalize_name(x) for x in self.config.get("favorite_teams", []) if str(x).strip()]
        if not favorite:
            football = self.football_config()
            favorite = [normalize_name(x) for x in football.get("favorite_teams", []) if str(x).strip()]
        matches.sort(key=lambda m: (m.get("date", "9999"), m.get("time", "99:99")))
        if favorite:
            preferred = [m for m in matches if any(team in normalize_name(m.get("home", "") + " " + m.get("away", "")) for team in favorite)]
            if preferred:
                return preferred[0]
        return matches[0] if matches else None

    async def report(self) -> str:
        return self._leaderboard()

    def _leaderboard(self) -> str:
        group_id = self.sender.get("chat_id") or db.get_setting("telegram_group_id", "")
        if not group_id:
            return "🎯 The prediction league needs the configured community group first."
        rows = prediction_leaderboard(group_id, 10)
        if not rows:
            return "🎯 No predictions have been scored yet. Use /predict 2-1 when a match challenge is open. Exact score = 3 points; correct outcome = 1 point."
        lines = ["🏆 Community prediction leaderboard"]
        for rank, row in enumerate(rows, 1):
            name = row.get("username") or f"Member {str(row.get('user_id'))[-4:]}"
            lines.append(f"{rank}. {name} · {int(row.get('points') or 0)} pts · {int(row.get('resolved') or 0)} scored")
        return "\n".join(lines)

    def _my_points(self) -> str:
        group_id = self.sender.get("chat_id") or db.get_setting("telegram_group_id", "")
        user_id = str((self.sender or {}).get("id") or "").strip()
        if not group_id or not user_id:
            return "🎯 I couldn't identify your member account in this group."
        rows = list_predictions(group_id, user_id, 10)
        if not rows:
            return "You haven't entered a prediction yet. Try /predict 2-1 when a challenge is open."
        total = sum(int(row.get("points") or 0) for row in rows)
        lines = [f"🎯 Your prediction record · {total} points in the latest {len(rows)} entries"]
        for row in rows:
            result = f" · got {row['actual_home']}-{row['actual_away']} (+{row['points']})" if row.get("resolved") else " · waiting for full-time"
            lines.append(f"{row['home_team']} vs {row['away_team']} · you said {row['predicted_home']}-{row['predicted_away']}{result}")
        return "\n".join(lines)

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🎯 Prediction League: /predict 2-1 for the next selected match, /leaderboard for rankings, /mypoints for your record. Exact score earns 3 points; correct outcome earns 1. Predictions lock when the result is published."
        if command == "predict":
            user_id = str((self.sender or {}).get("id") or "").strip()
            if not user_id:
                return "I need your Telegram user ID to save a prediction."
            score_match = re.search(r"(\d{1,2})\s*[-–:]\s*(\d{1,2})", argument or "")
            if not score_match:
                return "Use /predict 2-1 for the next selected match, or /predict Barcelona 2-1 Real Madrid for a specific fixture."
            fixture = await self._select_fixture(argument or "")
            if not fixture:
                return "I can't find a matching upcoming fixture in the connected football feed. I won't save a prediction against an invented match."
            home_goals, away_goals = int(score_match.group(1)), int(score_match.group(2))
            if home_goals > 20 or away_goals > 20:
                return "Please use a realistic score from 0 to 20 goals per team."
            username = str((self.sender or {}).get("username") or (self.sender or {}).get("first_name") or f"Member {user_id[-4:]}")
            updated = db.save_prediction(
                chat_id=chat_id, user_id=user_id, username=username,
                fixture=fixture, predicted_home=home_goals, predicted_away=away_goals,
            )
            if updated is None:
                return "🔒 Predictions for this fixture are already locked because its result has been recorded. You can enter a prediction for another upcoming match."
            action = "Updated your prediction" if updated else "Saved your prediction"
            return f"🎯 {action}: {fixture['home']} vs {fixture['away']} · {home_goals}-{away_goals}. Exact score earns 3 points; correct match outcome earns 1."
        if command == "leaderboard":
            self.sender["chat_id"] = str(chat_id)
            return self._leaderboard()
        if command == "mypoints":
            self.sender["chat_id"] = str(chat_id)
            return self._my_points()
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        now = self.now(str(self.config.get("timezone") or "Africa/Casablanca"))
        recent = await self.matches(now.date() - timedelta(days=30), 31)
        resolved = db.resolve_predictions(recent, context.get("group_id"))
        if resolved:
            group_id = str(context.get("group_id") or "")
            rows = prediction_leaderboard(group_id, 3)
            leaders = "\n".join(
                f"{index}. {row.get('username') or 'Member'} · {int(row.get('points') or 0)} pts"
                for index, row in enumerate(rows, 1)
            )
            resolved_fixtures = [
                f"{item.get('date')}:{item.get('home')}:{item.get('away')}:{item.get('score')}"
                for item in recent if str(item.get("score") or "").strip()
            ]
            result_key = "|".join(sorted(resolved_fixtures))[-350:]
            db.add_event(self.default_id, "predictions", f"Scored {resolved} community prediction(s) using completed football results.")
            return self.envelope(
                f"🏆 Prediction League · {resolved} member prediction(s) scored from verified full-time results.\n\nCurrent leaders:\n{leaders or 'No scored entries yet.'}\n\nExact score = 3 points · Correct result = 1 point.",
                f"prediction-results:{result_key}:{resolved}",
                event_type="prediction_results",
                payload={"resolved": resolved, "leaders": rows},
                targets=["intelligence_keeper"],
            )

        # Open a new challenge proactively when a verified fixture enters the
        # configured prediction window. This still works if Match Intelligence
        # is disabled; its fixture event only enriches local context.
        timezone_name = str(self.config.get("timezone") or "Africa/Casablanca")
        window_hours = max(2, min(72, int(self.config.get("prediction_window_hours", 36))))
        for fixture in await self._upcoming(days=8):
            hours_left = self.fixture_hours_until(fixture, timezone_name)
            if hours_left is None or not (0 < hours_left <= window_hours):
                continue
            fixture_key = "|".join((
                str(fixture.get("date") or ""),
                normalize_name(str(fixture.get("home") or "")),
                normalize_name(str(fixture.get("away") or "")),
            ))
            dedupe_key = f"prediction-challenge:{fixture_key}"
            if self.already_published(dedupe_key):
                continue
            return self.envelope(
                f"🎯 Prediction challenge is open!\n{fixture['home']} vs {fixture['away']} · {fixture.get('date', 'date TBC')} {fixture.get('time', '')}\nReply with /predict 2-1 (home-away score). Exact score = 3 points; correct outcome = 1. Entries lock when the match starts or its result is recorded.",
                dedupe_key,
                event_type="prediction_challenge_open",
                payload={"fixture": fixture, "fixture_key": fixture_key, "hours_until_kickoff": round(hours_left, 1)},
                targets=["intelligence_keeper"],
            )
        return None

    async def on_agent_event(self, event_type: str, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
        if event_type == "fixture_preview":
            fixture = payload.get("fixture") or {}
            if fixture.get("home") and fixture.get("away"):
                fixture_key = str(payload.get("fixture_key") or "")
                from main import set_agent_state
                set_agent_state(self.default_id, "last_previewed_fixture", fixture_key)
            # The autonomous check owns the public challenge so an event and a
            # timer cannot race to send duplicate copies.
            return None
        if event_type == "league_race_update":
            from main import set_agent_state
            set_agent_state(self.default_id, "last_league_race_event", str((payload.get("league") or "League"))[:80])
        return None
