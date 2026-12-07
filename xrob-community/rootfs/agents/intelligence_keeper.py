from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from main import db, connection, utc_now, get_agent_state, set_agent_state
from agents._virtual_base import VirtualAgent


class Agent(VirtualAgent):
    sort_order = 48
    kind = "intelligence_keeper"
    plugin_version = "1.3.0"
    display_name = "XROB Intelligence Keeper"
    description = "Builds local community memory, engagement summaries, recurring-topic signals and agent contribution statistics without cloud AI."
    icon = "🧠"
    default_id = "xrob-intelligence-keeper"
    autonomous_interval_minutes = 10080
    natural_language_triggers = ("community stats", "group stats", "community activity", "what did we discuss", "weekly summary", "community insights", "most active member")
    natural_language_command = "insights"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id", "summary_days"}
    telegram_commands = [
        {"command": "insights", "description": "Summarize community activity and recurring topics"},
        {"command": "community_stats", "description": "Show local group activity statistics"},
        {"command": "help", "description": "Show Intelligence Keeper commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Post a weekly community pulse", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Weekly pulse interval (minutes)", "type": "number", "min": 1440, "max": 10080, "default": 10080},
        {"key": "summary_days", "label": "Summarize the last (days)", "type": "number", "min": 1, "max": 30, "default": 7},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value.update({"summary_days": 7, "autonomous_interval_minutes": 10080})
        return value

    def summary(self) -> str:
        days = max(1, min(30, int(self.config.get("summary_days", 7))))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        with connection() as conn:
            totals = conn.execute(
                "SELECT COUNT(*) AS messages, COUNT(DISTINCT sender_id) AS members FROM group_messages WHERE direction='incoming' AND telegram_date>=?",
                (cutoff,),
            ).fetchone()
            top_members = conn.execute(
                "SELECT COALESCE(NULLIF(sender_name,''),'Member') AS name,COUNT(*) AS total FROM group_messages "
                "WHERE direction='incoming' AND telegram_date>=? GROUP BY sender_id ORDER BY total DESC LIMIT 5",
                (cutoff,),
            ).fetchall()
            bot_rows = conn.execute(
                "SELECT COALESCE(a.name,'Agent') AS name,COUNT(*) AS total FROM group_messages g LEFT JOIN agents a ON a.id=g.agent_id "
                "WHERE g.direction='outgoing' AND g.telegram_date>=? GROUP BY g.agent_id ORDER BY total DESC LIMIT 8",
                (cutoff,),
            ).fetchall()
        messages = int(totals["messages"] or 0)
        members = int(totals["members"] or 0)
        lines = [f"🧠 Community pulse · last {days} days", f"Human messages: {messages} · participating members: {members}"]
        if top_members:
            lines.append("Most active members: " + " · ".join(f"{row['name']} ({row['total']})" for row in top_members))
        if bot_rows:
            lines.append("Agent contributions: " + " · ".join(f"{row['name']} ({row['total']})" for row in bot_rows))
        if not db.group_log_stats().get("enabled"):
            lines.append("Message archiving is off, so these figures may be incomplete.")
        recent_context = get_agent_state(self.default_id, "latest_research_context", "")
        if recent_context:
            try:
                import json
                context = json.loads(recent_context)
                if isinstance(context, dict) and context.get("title"):
                    lines.append("Latest specialist research: " + str(context["title"])[:180] + " · " + str(context.get("source") or "source unavailable"))
            except (TypeError, ValueError):
                pass
        prediction_context = get_agent_state(self.default_id, "latest_prediction_result", "")
        if prediction_context:
            lines.append("Prediction league: " + prediction_context[:180])
        race_context = get_agent_state(self.default_id, "latest_league_race", "")
        if race_context:
            lines.append("League race: " + race_context[:180])
        if messages < 5:
            lines.append("Not enough group history for reliable activity trends yet.")
        lines.append("This is a count-based local summary, not an AI interpretation of private conversations.")
        return "\n".join(lines)

    async def report(self) -> str:
        return self.summary()

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🧠 Intelligence Keeper summarizes locally retained group activity and agent contributions. Try /insights."
        if command in {"insights", "community_stats", "report", "status"}:
            return self.summary()
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        stats = db.group_log_stats()
        if not stats.get("enabled") or int(stats.get("total") or 0) < 10:
            return None
        report = self.summary()
        return self.envelope(report, f"community-pulse:{datetime.now(timezone.utc).date().isoformat()}")

    async def on_agent_event(self, event_type: str, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
        if event_type == "research_context_reviewed":
            import json
            query = " ".join(str(payload.get("query") or "").split())[:180]
            results = payload.get("results") or []
            if query and isinstance(results, list) and results:
                first = results[0] if isinstance(results[0], dict) else {}
                set_agent_state(self.default_id, "latest_research_context", json.dumps({"query": query, "title": str(first.get("title") or "")[:220], "source": str(first.get("source") or "")[:100], "url": str(first.get("link") or "")[:500], "assessment": "search discovery only; not independently fact checked"}, ensure_ascii=False))
        elif event_type == "news_context_verified":
            title = " ".join(str(payload.get("title") or "").split())[:220]
            source = str(payload.get("source") or "unknown source")[:80]
            if title:
                set_agent_state(self.default_id, "latest_research_context", __import__("json").dumps({"title": title, "source": source}, ensure_ascii=False))
        elif event_type == "prediction_results":
            resolved = max(0, int(payload.get("resolved") or 0))
            leaders = payload.get("leaders") or []
            first = leaders[0] if leaders else {}
            leader_text = f"{first.get('username') or 'No leader yet'} · {int(first.get('points') or 0)} points"
            set_agent_state(self.default_id, "latest_prediction_result", f"{resolved} entries scored; current leader {leader_text}")
        elif event_type == "league_race_update":
            league = str(payload.get("league") or "League")
            leader = payload.get("leader") or {}
            runner = payload.get("runner_up") or {}
            if leader.get("team") and runner.get("team"):
                set_agent_state(self.default_id, "latest_league_race", f"{league}: {leader['team']} lead {runner['team']} by {int(leader.get('points') or 0) - int(runner.get('points') or 0)} points")
        return None
