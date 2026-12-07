from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from main import db, connection, get_agent_class, hub
from agents._virtual_base import VirtualAgent


class Agent(VirtualAgent):
    sort_order = 49
    kind = "quality_guardian"
    plugin_version = "1.2.0"
    display_name = "XROB Quality Guardian"
    description = "Monitors database integrity, agent registration, Telegram poller failures and recurring errors; alerts only when a problem changes."
    icon = "🛡️"
    default_id = "xrob-quality-guardian"
    autonomous_interval_minutes = 5
    natural_language_triggers = ("healthcheck", "health check", "agent health", "app health", "system errors", "check xrob", "is everything working")
    natural_language_command = "healthcheck"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id"}
    telegram_commands = [
        {"command": "healthcheck", "description": "Check XROB Community agent and database health"},
        {"command": "agent_report", "description": "Show bot and application health"},
        {"command": "help", "description": "Show Quality Guardian commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Send alerts when health problems appear or change", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Health check interval (minutes)", "type": "number", "min": 5, "max": 60, "default": 5},
    ]

    def checks(self) -> tuple[list[str], list[str]]:
        problems: list[str] = []
        notes: list[str] = []
        try:
            with connection() as conn:
                result = conn.execute("PRAGMA quick_check").fetchone()
                if not result or str(result[0]).casefold() != "ok":
                    problems.append("SQLite quick_check did not return ok")
        except sqlite3.Error as exc:
            problems.append(f"SQLite error: {type(exc).__name__}")
        # Verify that both background coordination loops are alive; a healthy
        # database alone is not enough if scheduled/autonomous work stopped.
        try:
            import main as application
            for label, manager in (("autonomous agent scheduler", application.autonomy), ("daily report scheduler", application.scheduler)):
                task = getattr(manager, "task", None)
                if task is None or task.done():
                    problems.append(f"{label} is not running")
        except Exception as exc:
            problems.append(f"Background scheduler status unavailable ({type(exc).__name__})")
        for item in db.list_agents():
            try:
                cls = get_agent_class(item["kind"])
            except ValueError:
                problems.append(f"Missing plugin: {item['kind']}")
                continue
            if not item["enabled"]:
                continue
            if getattr(cls, "virtual", False):
                if not hub.can_deliver_agent(item):
                    notes.append(f"{item['name']}: waiting for an enabled shared Telegram sender")
            elif not item.get("token_enc"):
                problems.append(f"{item['name']}: enabled physical agent has no Telegram token")
            else:
                if item["id"] in hub.poll_errors:
                    problems.append(f"{item['name']}: Telegram polling error ({hub.poll_errors[item['id']]})")
                elif item["id"] not in hub.tasks or hub.tasks[item["id"]].done():
                    problems.append(f"{item['name']}: polling task is not running")
        try:
            with connection() as conn:
                stale_event_count = int(conn.execute(
                    "SELECT COUNT(*) FROM agent_events WHERE processed_at IS NULL AND created_at < ?",
                    ((datetime.now(timezone.utc) - timedelta(hours=6)).isoformat(timespec="seconds"),),
                ).fetchone()[0] or 0)
                pending_publications = int(conn.execute(
                    "SELECT COUNT(*) FROM autonomous_publications WHERE status='pending' AND created_at < ?",
                    ((datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds"),),
                ).fetchone()[0] or 0)
            if stale_event_count:
                notes.append(f"{stale_event_count} cross-agent event(s) have waited more than six hours")
            if pending_publications:
                problems.append(f"{pending_publications} autonomous Telegram publication reservation(s) remain pending for over two hours")
        except sqlite3.Error as exc:
            problems.append(f"Coordination state database check failed ({type(exc).__name__})")
        return problems, notes

    def health_report(self) -> str:
        problems, notes = self.checks()
        lines = ["🛡️ XROB Quality Guardian", f"Registered agent modules: {len(__import__('main').available_agent_types())}", f"Enabled profiles: {sum(1 for x in db.list_agents() if x.get('enabled'))}"]
        if problems:
            lines.append("Problems:\n" + "\n".join(f"• {x}" for x in problems[:8]))
        else:
            lines.append("✅ No active application or Telegram poller errors detected.")
        if notes:
            lines.append("Notes:\n" + "\n".join(f"• {x}" for x in notes[:5]))
        return "\n".join(lines)

    async def report(self) -> str:
        return self.health_report()

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🛡️ Quality Guardian checks SQLite, agent modules and Telegram pollers. Try /healthcheck. It only announces a newly detected problem, not repeated healthy heartbeats."
        if command in {"healthcheck", "agent_report", "report", "status"}:
            return self.health_report()
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        problems, _notes = self.checks()
        signature = hashlib.sha256("\n".join(sorted(problems)).encode("utf-8")).hexdigest()
        previous = db.get_agent_state(self.default_id, "health_signature", "")
        if signature == previous:
            return None
        if not problems:
            if previous:
                return self.envelope(
                    "🛡️ XROB health update: the previously reported application/Telegram issue is no longer detected.",
                    f"quality-resolved:{signature}:{datetime.now(timezone.utc).date()}",
                    payload={},
                ) | {"state_update": {"health_signature": signature}}
            db.set_agent_state(self.default_id, "health_signature", signature)
            return None
        details = "\n".join(f"• {item}" for item in problems[:8])
        return self.envelope(
            f"🚨 XROB Quality Guardian detected a new issue:\n{details}\nUse /healthcheck for the current full status.",
            f"quality-issue:{signature}",
        ) | {"state_update": {"health_signature": signature}}
