from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet, InvalidToken

from .agents import create_agent, get_agent_class

log = logging.getLogger("xrob-community.core")


# --- Configuration and secret storage ---
@dataclass(frozen=True)
class Settings:
    admin_username: str = os.getenv("ADMIN_USERNAME", "admin")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "change-this-password")
    encryption_key: str = os.getenv("ENCRYPTION_KEY", "")
    timezone: str = os.getenv("APP_TIMEZONE", "Africa/Casablanca")
    telegram_group_id: str = os.getenv("TELEGRAM_GROUP_ID", "")
    api_football_key: str = os.getenv("API_FOOTBALL_KEY", "")
    football_data_token: str = os.getenv("FOOTBALL_DATA_TOKEN", "")
    database_path: str = os.getenv("DATABASE_PATH", "/data/community.db")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")


settings = Settings()


class SecretStoreError(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = settings.encryption_key.strip()
    if not key or key == "PASTE_GENERATED_FERNET_KEY_HERE":
        raise SecretStoreError(
            "ENCRYPTION_KEY is missing. Generate a Fernet key and put it in .env before saving bot tokens."
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError) as exc:
        raise SecretStoreError("ENCRYPTION_KEY is invalid. Generate a new Fernet key.") from exc


def encrypt_secret(value: str) -> str:
    if not value or not value.strip():
        raise SecretStoreError("A non-empty secret is required.")
    return _fernet().encrypt(value.strip().encode("utf-8")).decode("ascii")


def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretStoreError("The saved secret cannot be decrypted. Check whether ENCRYPTION_KEY changed.") from exc

# --- SQLite persistence ---
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _db_path() -> str:
    path = Path(settings.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


@contextmanager
def connection():
    conn = sqlite3.connect(_db_path(), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS agents (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                token_enc TEXT,
                telegram_username TEXT,
                config_json TEXT NOT NULL DEFAULT '{}',
                poll_offset INTEGER NOT NULL DEFAULT 0,
                last_scheduled_date TEXT,
                last_seen_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT,
                level TEXT NOT NULL DEFAULT 'info',
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(agent_id) REFERENCES agents(id) ON DELETE SET NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at DESC);
            """
        )
        from .agents import available_agent_types
        defaults = [
            (agent_class.default_id, agent_class.display_name, kind, agent_class.default_config(settings.timezone))
            for kind, agent_class in available_agent_types().items()
            if agent_class.default_id
        ]
        for agent_id, name, kind, config in defaults:
            conn.execute(
                """INSERT OR IGNORE INTO agents
                   (id,name,kind,enabled,config_json,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (agent_id, name, kind, 0, json.dumps(config), utc_now(), utc_now()),
            )
        if settings.telegram_group_id:
            conn.execute(
                "INSERT OR IGNORE INTO app_settings(key,value,updated_at) VALUES(?,?,?)",
                ("telegram_group_id", settings.telegram_group_id, utc_now()),
            )
        conn.execute(
            "INSERT OR IGNORE INTO app_settings(key,value,updated_at) VALUES(?,?,?)",
            ("timezone", settings.timezone, utc_now()),
        )


def row_to_agent(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "enabled": bool(row["enabled"]),
        "token_enc": row["token_enc"],
        "telegram_username": row["telegram_username"],
        "config": json.loads(row["config_json"] or "{}"),
        "poll_offset": int(row["poll_offset"] or 0),
        "last_scheduled_date": row["last_scheduled_date"],
        "last_seen_at": row["last_seen_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_agents() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM agents ORDER BY CASE kind WHEN 'community' THEN 0 WHEN 'weather' THEN 1 WHEN 'football' THEN 2 ELSE 3 END, name").fetchall()
    return [row_to_agent(r) for r in rows]


def get_agent(agent_id: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    return row_to_agent(row) if row else None


def add_agent(agent_id: str, name: str, kind: str, config: dict[str, Any]) -> None:
    now = utc_now()
    with connection() as conn:
        conn.execute(
            "INSERT INTO agents(id,name,kind,enabled,config_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (agent_id, name, kind, 0, json.dumps(config), now, now),
        )


def update_agent(agent_id: str, **fields: Any) -> bool:
    allowed = {"name", "enabled", "token_enc", "telegram_username", "config_json", "poll_offset", "last_scheduled_date", "last_seen_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    updates["updated_at"] = utc_now()
    assignments = ",".join(f"{key}=?" for key in updates)
    with connection() as conn:
        cur = conn.execute(f"UPDATE agents SET {assignments} WHERE id=?", (*updates.values(), agent_id))
    return cur.rowcount > 0


def delete_agent(agent_id: str) -> bool:
    with connection() as conn:
        cur = conn.execute("DELETE FROM agents WHERE id=?", (agent_id,))
    return cur.rowcount > 0


def get_setting(key: str, default: str = "") -> str:
    with connection() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return str(row["value"]) if row else default


def set_setting(key: str, value: str) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO app_settings(key,value,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, value, utc_now()),
        )


def add_event(agent_id: str | None, event_type: str, message: str, level: str = "info") -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO events(agent_id,level,event_type,message,created_at) VALUES(?,?,?,?,?)",
            (agent_id, level, event_type, message[:2000], utc_now()),
        )


def list_events(limit: int = 30) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            """SELECT e.*, a.name AS agent_name FROM events e
               LEFT JOIN agents a ON a.id=e.agent_id
               ORDER BY e.id DESC LIMIT ?""",
            (max(1, min(limit, 100)),),
        ).fetchall()
    return [dict(r) for r in rows]


def update_offset(agent_id: str, offset: int) -> None:
    update_agent(agent_id, poll_offset=offset)


def mark_scheduled(agent_id: str, day: str) -> None:
    update_agent(agent_id, last_scheduled_date=day)


def mark_seen(agent_id: str) -> None:
    update_agent(agent_id, last_seen_at=utc_now())

# ``db`` keeps the familiar concise name used by the transport and scheduler.
db = sys.modules[__name__]

# --- Telegram transport and per-agent polling ---
class TelegramHub:
    """Runs one long-polling client per configured specialist bot token."""

    def __init__(self) -> None:
        self.tasks: dict[str, asyncio.Task] = {}
        self.token_fingerprints: dict[str, str] = {}
        self._monitor_task: asyncio.Task | None = None
        self._started = False

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        await self.sync()
        self._monitor_task = asyncio.create_task(self._monitor(), name="telegram-hub-monitor")

    async def stop(self) -> None:
        self._started = False
        if self._monitor_task:
            self._monitor_task.cancel()
            await asyncio.gather(self._monitor_task, return_exceptions=True)
            self._monitor_task = None
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        self.token_fingerprints.clear()

    async def _monitor(self) -> None:
        while self._started:
            await asyncio.sleep(20)
            await self.sync()

    async def sync(self) -> None:
        desired: dict[str, tuple[str, dict[str, Any]]] = {}
        for agent in db.list_agents():
            if not agent["enabled"] or not agent["token_enc"]:
                continue
            try:
                get_agent_class(agent["kind"])
            except ValueError:
                db.add_event(agent["id"], "telegram", f"Agent plugin '{agent['kind']}' is unavailable; bot polling is paused.", "warning")
                continue
            try:
                token = decrypt_secret(agent["token_enc"])
            except Exception as exc:
                db.add_event(agent["id"], "telegram", f"Bot token could not be decrypted: {exc}", "error")
                continue
            desired[agent["id"]] = (token, agent)

        for agent_id in list(self.tasks):
            current = desired.get(agent_id)
            if current and self.token_fingerprints.get(agent_id) == current[0]:
                continue
            task = self.tasks.pop(agent_id)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.token_fingerprints.pop(agent_id, None)

        for agent_id, (token, agent) in desired.items():
            task = self.tasks.get(agent_id)
            if task and not task.done():
                continue
            self.token_fingerprints[agent_id] = token
            self.tasks[agent_id] = asyncio.create_task(
                self._poll_agent(agent_id, token, agent["name"]),
                name=f"telegram-poll-{agent_id}",
            )

    async def validate_token(self, token: str) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                response = await client.get(f"https://api.telegram.org/bot{token}/getMe")
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as exc:
            # The token is part of the Bot API URL. Do not echo the exception URL.
            raise ValueError(f"Telegram could not validate this token ({type(exc).__name__}).") from None
        if not payload.get("ok"):
            raise ValueError("Telegram rejected this bot token.")
        result = payload.get("result") or {}
        return {"id": result.get("id"), "username": result.get("username"), "first_name": result.get("first_name")}

    async def send_message(self, agent_id: str, chat_id: str | int, text: str, reply_to: int | None = None) -> None:
        agent = db.get_agent(agent_id)
        if not agent or not agent["token_enc"]:
            raise RuntimeError("This agent has no Telegram bot token configured.")
        token = decrypt_secret(agent["token_enc"])
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4096], "disable_web_page_preview": True}
        if reply_to:
            payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)
                response.raise_for_status()
                result = response.json()
        except httpx.HTTPError as exc:
            # The token is part of the Bot API URL. Never persist the raw exception text.
            raise RuntimeError(f"Telegram send request failed ({type(exc).__name__}).") from None
        if not result.get("ok"):
            raise RuntimeError(str(result.get("description", "Telegram sendMessage failed")))

    async def _poll_agent(self, agent_id: str, token: str, agent_name: str) -> None:
        offset = (db.get_agent(agent_id) or {}).get("poll_offset", 0)
        db.add_event(agent_id, "telegram", f"Polling started for {agent_name}.")
        timeout = httpx.Timeout(connect=10, read=40, write=15, pool=10)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                await self._set_command_menu(client, token, agent_id)
                while self._started:
                    try:
                        response = await client.post(
                            f"https://api.telegram.org/bot{token}/getUpdates",
                            json={"offset": offset, "timeout": 30, "allowed_updates": ["message"]},
                        )
                        response.raise_for_status()
                        payload = response.json()
                        if not payload.get("ok"):
                            raise RuntimeError(str(payload.get("description", "getUpdates failed")))
                        for update in payload.get("result", []):
                            update_id = int(update.get("update_id", 0))
                            offset = max(offset, update_id + 1)
                            db.update_offset(agent_id, offset)
                            try:
                                await self._handle_update(agent_id, token, update)
                            except asyncio.CancelledError:
                                raise
                            except Exception as exc:
                                log.exception("Error handling Telegram update for %s", agent_id)
                                db.add_event(agent_id, "telegram", f"Update handler error: {exc}", "error")
                    except asyncio.CancelledError:
                        raise
                    except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                        # Never include httpx's exception text here: its request URL contains the bot token.
                        safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                        db.add_event(agent_id, "telegram", f"Polling error: {safe_error}; retrying.", "warning")
                        await asyncio.sleep(5)
        except asyncio.CancelledError:
            raise
        finally:
            db.add_event(agent_id, "telegram", f"Polling stopped for {agent_name}.", "warning")


    async def _set_command_menu(self, client: httpx.AsyncClient, token: str, agent_id: str) -> None:
        agent = db.get_agent(agent_id)
        if not agent:
            return
        try:
            response = await client.post(
                f"https://api.telegram.org/bot{token}/setMyCommands",
                json={"commands": get_agent_class(agent["kind"]).telegram_commands},
            )
            response.raise_for_status()
            if not response.json().get("ok"):
                db.add_event(agent_id, "telegram", "Telegram command menu could not be configured.", "warning")
        except Exception as exc:
            safe_error = type(exc).__name__
            db.add_event(agent_id, "telegram", f"Could not configure Telegram command menu ({safe_error}).", "warning")

    async def _handle_update(self, agent_id: str, token: str, update: dict[str, Any]) -> None:
        message = update.get("message")
        if not message or not isinstance(message, dict):
            return
        text = str(message.get("text") or "").strip()
        if not text:
            return
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return
        chat_type = str(chat.get("type", "private"))
        message_id = message.get("message_id")
        agent = db.get_agent(agent_id)
        if not agent:
            return
        db.mark_seen(agent_id)

        me = agent.get("telegram_username") or ""
        command, argument, addressed = self._parse_message(text, me, agent["kind"])
        if chat_type in {"group", "supergroup"} and not addressed:
            return
        if not command:
            return

        try:
            response = await self._dispatch(agent, command, argument, chat_id)
        except Exception as exc:
            db.add_event(agent_id, "telegram", f"Command {command} failed: {exc}", "error")
            response = f"I could not complete that request: {exc}"
        if response:
            try:
                await self.send_message(agent_id, chat_id, response, int(message_id) if message_id else None)
                db.add_event(agent_id, "telegram", f"Replied to {command} in {chat_type}.")
            except Exception as exc:
                db.add_event(agent_id, "telegram", f"Could not send reply: {exc}", "error")

    @staticmethod
    def _parse_message(text: str, username: str, agent_kind: str | None = None) -> tuple[str, str, bool]:
        value = text.strip()
        if not value:
            return "", "", False
        addressed = False
        if value.startswith("/"):
            first, _, rest = value.partition(" ")
            raw = first[1:]
            if "@" in raw:
                command, target = raw.split("@", 1)
                if username and target.casefold() != username.casefold():
                    return "", "", False
                addressed = True
            else:
                command = raw
                addressed = False
            return command.casefold(), rest.strip(), addressed
        if username:
            marker = "@" + username
            index = value.casefold().find(marker.casefold())
            if index >= 0:
                addressed = True
                value = (value[:index] + value[index + len(marker):]).strip(" ,:;\n")
        if agent_kind:
            try:
                agent_class = get_agent_class(agent_kind)
            except ValueError:
                return "", "", addressed
            lowered = value.casefold()
            if any(word in lowered for word in agent_class.natural_language_triggers):
                return agent_class.natural_language_command, value, addressed
        return "", "", addressed

    async def _dispatch(self, agent: dict[str, Any], command: str, argument: str, chat_id: int | str) -> str:
        specialist = create_agent(agent["kind"], agent["config"])
        return await specialist.handle_command(command, argument, chat_id)


# --- Persistent daily scheduler ---
class DailyScheduler:
    """Small persistent daily scheduler; last-run dates live in SQLite."""

    def __init__(self, hub: TelegramHub) -> None:
        self.hub = hub
        self.task: asyncio.Task | None = None
        self.running = False
        self._warned_missing_group: set[tuple[str, str]] = set()

    async def start(self) -> None:
        if self.task and not self.task.done():
            return
        self.running = True
        self.task = asyncio.create_task(self._loop(), name="community-daily-scheduler")

    async def stop(self) -> None:
        self.running = False
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def _loop(self) -> None:
        while self.running:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Daily scheduler tick failed")
                db.add_event(None, "scheduler", "Scheduler tick failed. Check application logs.", "error")
            await asyncio.sleep(20)

    async def tick(self) -> None:
        for agent in db.list_agents():
            if not agent["enabled"]:
                continue
            try:
                agent_class = get_agent_class(agent["kind"])
            except ValueError:
                db.add_event(agent["id"], "scheduler", f"Agent plugin '{agent['kind']}' is unavailable; schedule skipped.", "warning")
                continue
            if not agent_class.scheduled:
                continue
            if not agent["token_enc"]:
                continue
            config = agent["config"]
            timezone = str(config.get("timezone", db.get_setting("timezone", "Africa/Casablanca")))
            try:
                now = datetime.now(ZoneInfo(timezone))
            except Exception:
                now = datetime.now(ZoneInfo("Africa/Casablanca"))
                db.add_event(agent["id"], "scheduler", f"Invalid timezone {timezone}; using Africa/Casablanca.", "warning")
            schedule_time = str(config.get("daily_time", "07:00"))
            try:
                hour, minute = (int(x) for x in schedule_time.split(":", 1))
                if not (0 <= hour <= 23 and 0 <= minute <= 59):
                    raise ValueError
            except ValueError:
                db.add_event(agent["id"], "scheduler", f"Invalid daily time: {schedule_time}", "error")
                continue
            if (now.hour, now.minute) < (hour, minute):
                continue
            day = now.date().isoformat()
            if agent.get("last_scheduled_date") == day:
                continue
            group_id = str(config.get("group_id") or db.get_setting("telegram_group_id", "")).strip()
            if not group_id:
                key = (agent["id"], day)
                if key not in self._warned_missing_group:
                    db.add_event(agent["id"], "scheduler", "Daily run is waiting for a Telegram group ID. Use /id in the group and save it in Settings.", "warning")
                    self._warned_missing_group.add(key)
                continue
            # Mark before sending to prevent duplicate posts after a temporary network error.
            db.mark_scheduled(agent["id"], day)
            try:
                report = await create_agent(agent["kind"], config).report()
                await self.hub.send_message(agent["id"], group_id, report)
                db.add_event(agent["id"], "scheduler", f"Daily {agent['name']} report posted to Telegram.")
            except Exception as exc:
                db.add_event(agent["id"], "scheduler", f"Daily run failed: {exc}. Use Run now to retry.", "error")
                log.exception("Scheduled run failed for %s", agent["id"])
