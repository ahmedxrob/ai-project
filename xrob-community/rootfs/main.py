from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import uuid
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from agent_update_manager import AgentUpdateError, AgentUpdateManager

# Allow independent agent files to import the shared contract even when this
# add-on launches the file as __main__.
sys.modules.setdefault("main", sys.modules[__name__])

# --- Configuration and secret storage ---
APP_VERSION = os.getenv("APP_VERSION", "0.0.0").strip() or "0.0.0"
@dataclass(frozen=True)
class Settings:
    admin_username: str = os.getenv("ADMIN_USERNAME", "admin")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "change-this-password")
    encryption_key: str = os.getenv("ENCRYPTION_KEY", "")
    timezone: str = os.getenv("APP_TIMEZONE", "Africa/Casablanca")
    telegram_group_id: str = os.getenv("TELEGRAM_GROUP_ID", "")
    database_path: str = os.getenv("DATABASE_PATH", "/data/community.db")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")


settings = Settings()


class SecretStoreError(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = settings.encryption_key.strip()
    if not key or key == "PASTE_GENERATED_FERNET_KEY_HERE":
        raise SecretStoreError(
            "Encryption key is missing. Keep the add-on encryption_key option or the persistent /config/encryption.key file available before saving bot tokens."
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

        # In earlier releases Weather Pro's daily summary was enabled by a hidden
        # config value. Disable it once so merely starting the bot never sends a
        # surprise forecast; users can explicitly enable it in Configure.
        migration_key = "weather_daily_summary_opt_in_v037"
        migrated = conn.execute("SELECT 1 FROM app_settings WHERE key=?", (migration_key,)).fetchone()
        if not migrated:
            weather_row = conn.execute("SELECT id, config_json FROM agents WHERE kind='weather' ORDER BY id LIMIT 1").fetchone()
            if weather_row:
                try:
                    weather_config = json.loads(weather_row["config_json"] or "{}")
                except (TypeError, ValueError):
                    weather_config = {}
                if weather_config.get("send_daily_summary") is not False:
                    weather_config["send_daily_summary"] = False
                    conn.execute(
                        "UPDATE agents SET config_json=?, updated_at=? WHERE id=?",
                        (json.dumps(weather_config), utc_now(), weather_row["id"]),
                    )
            conn.execute(
                "INSERT INTO app_settings(key,value,updated_at) VALUES(?,?,?)",
                (migration_key, "1", utc_now()),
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
    try:
        config = json.loads(row["config_json"] or "{}")
        if not isinstance(config, dict):
            config = {}
    except (TypeError, ValueError, json.JSONDecodeError):
        config = {}
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "enabled": bool(row["enabled"]),
        "token_enc": row["token_enc"],
        "telegram_username": row["telegram_username"],
        "config": config,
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


def resolve_group_chat_id(agent_config: dict[str, Any] | None = None) -> str:
    """Prefer the shared destination saved in Settings over legacy per-agent overrides."""
    shared = str(db.get_setting("telegram_group_id", settings.telegram_group_id) or "").strip()
    if shared:
        return shared
    individual = str((agent_config or {}).get("group_id") or "").strip()
    return individual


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
        self.poll_errors: dict[str, str] = {}
        self.last_poll_success: dict[str, str] = {}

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
        self.poll_errors.clear()

    async def _monitor(self) -> None:
        while self._started:
            await asyncio.sleep(15)
            try:
                await self.sync()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Telegram bot monitor failed")
                db.add_event(None, "telegram", "Bot monitor hit an internal error; it will retry.", "error")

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
            self.poll_errors.pop(agent_id, None)

        for agent_id, (token, agent) in desired.items():
            task = self.tasks.get(agent_id)
            if task and not task.done():
                continue
            self.token_fingerprints[agent_id] = token
            self.poll_errors.pop(agent_id, None)
            self.tasks[agent_id] = asyncio.create_task(
                self._poll_agent(agent_id, token, agent["name"]),
                name=f"telegram-poll-{agent_id}",
            )

    @staticmethod
    def _telegram_payload(response: httpx.Response, token: str = "") -> dict[str, Any]:
        """Decode Bot API results before checking HTTP status so Telegram's useful error survives."""
        try:
            payload = response.json()
        except ValueError:
            raise RuntimeError(f"Telegram returned HTTP {response.status_code} with a non-JSON response.") from None
        if not isinstance(payload, dict):
            raise RuntimeError(f"Telegram returned an invalid response (HTTP {response.status_code}).")
        if not response.is_success or not payload.get("ok"):
            code = payload.get("error_code") or response.status_code
            description = str(payload.get("description") or "Request rejected")
            if token:
                description = description.replace(token, "[hidden token]")
            description = description[:350]
            lowered = description.casefold()
            if "chat not found" in lowered:
                description += " Check the group ID and make sure this bot is a member of that group."
            elif "not enough rights" in lowered or "not a member" in lowered or "forbidden" in lowered:
                description += " Add the bot to the group and allow it to send messages and photos."
            elif "webhook" in lowered and "getupdates" in lowered:
                description += " Telegram polling cannot run while a webhook is active; restart the bot in XROB Community after clearing the webhook."
            elif str(code).strip() == "409" and "getupdates" in lowered:
                description += " This token is being polled by another app or another XROB Community instance; use it in only one place."
            raise RuntimeError(f"Telegram API error {code}: {description}")
        return payload

    async def validate_token(self, token: str) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                response = await client.get(f"https://api.telegram.org/bot{token}/getMe")
                payload = self._telegram_payload(response, token)
        except httpx.HTTPError as exc:
            # The token is part of the Bot API URL. Do not echo the exception URL.
            raise ValueError(f"Telegram could not validate this token ({type(exc).__name__}).") from None
        except RuntimeError as exc:
            raise ValueError(str(exc)) from None
        result = payload.get("result") or {}
        return {"id": result.get("id"), "username": result.get("username"), "first_name": result.get("first_name")}

    @staticmethod
    def _split_telegram_text(text: str, limit: int = 4096) -> list[str]:
        """Split long plain-text messages without silently dropping the tail."""
        remaining = str(text or "").strip()
        if not remaining:
            return []
        chunks: list[str] = []
        while len(remaining) > limit:
            split_at = remaining.rfind("\n", 0, limit + 1)
            if split_at < limit // 2:
                split_at = limit
            chunks.append(remaining[:split_at].rstrip())
            remaining = remaining[split_at:].lstrip()
        if remaining:
            chunks.append(remaining)
        return chunks

    async def send_message(self, agent_id: str, chat_id: str | int, text: str, reply_to: int | None = None) -> None:
        agent = db.get_agent(agent_id)
        if not agent or not agent["token_enc"]:
            raise RuntimeError("This agent has no Telegram bot token configured.")
        token = decrypt_secret(agent["token_enc"])
        chunks = self._split_telegram_text(text)
        if not chunks:
            raise RuntimeError("There is no message text to send.")
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                for index, chunk in enumerate(chunks):
                    payload: dict[str, Any] = {"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True}
                    if reply_to and index == 0:
                        payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
                    response = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)
                    self._telegram_payload(response, token)
        except httpx.HTTPError as exc:
            # Never persist raw request URLs: they contain the bot token.
            raise RuntimeError(f"Telegram network request failed ({type(exc).__name__}).") from None

    async def _download_agent_photo(
        self, client: httpx.AsyncClient, url: str, allowed_hosts: set[str]
    ) -> tuple[bytes, str, str] | None:
        """Download a plugin-approved image so Telegram receives bytes, not a remote URL."""
        try:
            parsed = urlsplit(str(url or "").strip())
        except ValueError:
            return None
        if (
            parsed.scheme != "https"
            or parsed.hostname not in allowed_hosts
            or parsed.username
            or parsed.password
        ):
            return None
        try:
            response = await client.get(url)
            response.raise_for_status()
            final = urlsplit(str(response.url))
            if final.scheme != "https" or final.hostname not in allowed_hosts or final.username or final.password:
                return None
            content = response.content
            if not content or len(content) > 2 * 1024 * 1024:
                return None
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            signatures = (
                ("image/png", content.startswith(b"\x89PNG\r\n\x1a\n"), "png"),
                ("image/jpeg", content.startswith(b"\xff\xd8\xff"), "jpg"),
                ("image/webp", content.startswith(b"RIFF") and content[8:12] == b"WEBP", "webp"),
            )
            for mime, valid, extension in signatures:
                if valid and (not content_type.startswith("image/") or content_type == mime):
                    return content, mime, extension
        except (httpx.HTTPError, ValueError):
            return None
        return None

    async def send_agent_reply(
        self,
        agent_id: str,
        chat_id: str | int,
        reply: "AgentReply",
        reply_to: int | None = None,
    ) -> None:
        """Send text plus real uploaded team crests in Telegram photo albums."""
        if reply.text.strip():
            await self.send_message(agent_id, chat_id, reply.text, reply_to)
        if not reply.photos:
            return

        agent = db.get_agent(agent_id)
        if not agent or not agent["token_enc"]:
            raise RuntimeError("This agent has no Telegram bot token configured.")
        token = decrypt_secret(agent["token_enc"])
        try:
            allowed_hosts = set(get_agent_class(agent["kind"]).photo_hosts)
        except ValueError:
            allowed_hosts = set()
        if not allowed_hosts:
            db.add_event(agent_id, "telegram", "This bot returned images but has not declared any trusted photo hosts.", "warning")
            return

        semaphore = asyncio.Semaphore(4)
        requested_photos = tuple(item for item in reply.photos[:20] if isinstance(item, dict))
        image_timeout = httpx.Timeout(connect=8, read=15, write=10, pool=8)
        image_headers = {
            "User-Agent": "Mozilla/5.0 XROB-Community/0.4.7",
            "Accept": "image/png,image/jpeg,image/webp,*/*;q=0.5",
        }
        try:
            async with httpx.AsyncClient(
                timeout=image_timeout, follow_redirects=True, headers=image_headers
            ) as image_client:
                async def fetch(item: dict[str, str]):
                    async with semaphore:
                        image = await self._download_agent_photo(
                            image_client, str(item.get("url") or ""), allowed_hosts
                        )
                    if not image:
                        return None
                    content, mime, extension = image
                    return {
                        "content": content, "mime": mime, "extension": extension,
                        "caption": str(item.get("caption") or "").strip()[:1024],
                    }
                downloaded = [item for item in await asyncio.gather(*(fetch(item) for item in requested_photos)) if item]
        except Exception as exc:
            db.add_event(agent_id, "telegram", f"Match report sent, but team crest download failed ({type(exc).__name__}).", "warning")
            return
        if not downloaded:
            db.add_event(agent_id, "telegram", "Match report sent, but no team crests could be downloaded from ESPN.", "warning")
            return

        timeout = httpx.Timeout(connect=10, read=30, write=25, pool=10)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                for offset in range(0, len(downloaded), 10):
                    batch = downloaded[offset:offset + 10]
                    first = offset == 0
                    if len(batch) == 1:
                        photo = batch[0]
                        data: dict[str, str] = {"chat_id": str(chat_id)}
                        if photo["caption"]:
                            data["caption"] = photo["caption"]
                        if reply_to and first:
                            data["reply_parameters"] = json.dumps({
                                "message_id": reply_to, "allow_sending_without_reply": True,
                            })
                        files = {
                            "photo": (f"team-crest.{photo['extension']}", photo["content"], photo["mime"])
                        }
                        response = await client.post(
                            f"https://api.telegram.org/bot{token}/sendPhoto", data=data, files=files
                        )
                    else:
                        media: list[dict[str, str]] = []
                        files: dict[str, tuple[str, bytes, str]] = {}
                        for index, photo in enumerate(batch):
                            attachment = f"crest{index}"
                            media_item = {"type": "photo", "media": f"attach://{attachment}"}
                            if photo["caption"]:
                                media_item["caption"] = photo["caption"]
                            media.append(media_item)
                            files[attachment] = (
                                f"team-crest-{index}.{photo['extension']}", photo["content"], photo["mime"]
                            )
                        data = {"chat_id": str(chat_id), "media": json.dumps(media, ensure_ascii=False)}
                        if reply_to and first:
                            data["reply_parameters"] = json.dumps({
                                "message_id": reply_to, "allow_sending_without_reply": True,
                            })
                        response = await client.post(
                            f"https://api.telegram.org/bot{token}/sendMediaGroup", data=data, files=files
                        )
                    self._telegram_payload(response, token)
        except (httpx.HTTPError, RuntimeError) as exc:
            error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            db.add_event(agent_id, "telegram", f"Match report sent; team crests could not be delivered: {error[:220]}", "warning")

    async def _poll_agent(self, agent_id: str, token: str, agent_name: str) -> None:
        offset = (db.get_agent(agent_id) or {}).get("poll_offset", 0)
        db.add_event(agent_id, "telegram", f"Polling started for {agent_name}.")
        timeout = httpx.Timeout(connect=10, read=40, write=15, pool=10)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                try:
                    await self._discard_pending_updates(client, token)
                except Exception as exc:
                    safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                    self.poll_errors[agent_id] = f"Could not prepare Telegram long polling: {safe_error}"[:400]
                    db.add_event(agent_id, "telegram", f"Could not clear an existing webhook: {safe_error}", "warning")
                await self._set_command_menu(client, token, agent_id)
                while self._started:
                    try:
                        response = await client.post(
                            f"https://api.telegram.org/bot{token}/getUpdates",
                            json={"offset": offset, "timeout": 30, "allowed_updates": ["message"]},
                        )
                        payload = self._telegram_payload(response, token)
                        self.poll_errors.pop(agent_id, None)
                        self.last_poll_success[agent_id] = utc_now()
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
                        self.poll_errors[agent_id] = safe_error[:400]
                        db.add_event(agent_id, "telegram", f"Polling error: {safe_error}; retrying.", "warning")
                        await asyncio.sleep(12 if "409" in safe_error else 5)
        except asyncio.CancelledError:
            raise
        finally:
            db.add_event(agent_id, "telegram", f"Polling stopped for {agent_name}.", "warning")


    async def _discard_pending_updates(self, client: httpx.AsyncClient, token: str) -> None:
        """Clear stale messages left while the bot was stopped before listening again."""
        response = await client.post(
            f"https://api.telegram.org/bot{token}/deleteWebhook",
            json={"drop_pending_updates": True},
        )
        self._telegram_payload(response, token)

    async def _set_command_menu(self, client: httpx.AsyncClient, token: str, agent_id: str) -> None:
        agent = db.get_agent(agent_id)
        if not agent:
            return
        try:
            response = await client.post(
                f"https://api.telegram.org/bot{token}/setMyCommands",
                json={"commands": get_agent_class(agent["kind"]).telegram_commands},
            )
            self._telegram_payload(response, token)
        except Exception as exc:
            safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            db.add_event(agent_id, "telegram", f"Could not configure Telegram command menu: {safe_error}", "warning")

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

        # An addressed /id command is an explicit confirmation of the intended
        # Telegram destination. Save the actual chat ID from Telegram's update
        # so a stale dashboard value cannot keep sending tests to an old chat.
        if command in {"id", "chatid"} and chat_type in {"group", "supergroup"}:
            confirmed_chat_id = str(chat_id).strip()
            if confirmed_chat_id:
                db.set_setting("telegram_group_id", confirmed_chat_id)
                db.add_event(
                    agent_id,
                    "settings",
                    f"Saved Telegram group destination {confirmed_chat_id} from an addressed /{command} command.",
                )

        try:
            response = await self._dispatch(agent, command, argument, chat_id)
        except Exception as exc:
            log.exception("Command %s failed for agent %s", command, agent_id)
            db.add_event(agent_id, "telegram", f"Command {command} failed: {type(exc).__name__}", "error")
            response = "Sorry, I couldn't do that just now. Please try again in a moment."
        if response:
            try:
                reply_to = int(message_id) if message_id else None
                if isinstance(response, AgentReply):
                    await self.send_agent_reply(agent_id, chat_id, response, reply_to)
                else:
                    await self.send_message(agent_id, chat_id, str(response), reply_to)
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

    async def _dispatch(self, agent: dict[str, Any], command: str, argument: str, chat_id: int | str) -> str | AgentReply:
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
        self._warned_schedule_issues: set[tuple[str, str]] = set()
        self._retry_after: dict[str, float] = {}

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

    @staticmethod
    def _within_schedule_window(now: datetime, schedule_time: str, grace_seconds: int = 120) -> bool:
        """Run near the configured time, not hours later when a bot is enabled/restarted."""
        hour, minute = (int(part) for part in schedule_time.split(":", 1))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("daily_time must use HH:MM (24-hour) format")
        scheduled_at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        delay = (now - scheduled_at).total_seconds()
        return 0 <= delay <= grace_seconds

    async def tick(self) -> None:
        loop_time = asyncio.get_running_loop().time()
        for agent in db.list_agents():
            if not agent["enabled"]:
                continue
            try:
                agent_class = get_agent_class(agent["kind"])
            except ValueError:
                issue = (agent["id"], "plugin")
                if issue not in self._warned_schedule_issues:
                    db.add_event(agent["id"], "scheduler", f"Agent plugin '{agent['kind']}' is unavailable; schedule skipped.", "warning")
                    self._warned_schedule_issues.add(issue)
                continue
            if not agent_class.scheduled or not agent["token_enc"]:
                continue

            config = agent["config"]
            if not bool(config.get("send_daily_summary", True)):
                continue

            timezone = str(config.get("timezone") or db.get_setting("timezone", "Africa/Casablanca"))
            try:
                now = datetime.now(ZoneInfo(timezone))
            except Exception:
                issue = (agent["id"], f"timezone:{timezone}")
                if issue not in self._warned_schedule_issues:
                    db.add_event(agent["id"], "scheduler", f"Invalid timezone {timezone}; using Africa/Casablanca.", "warning")
                    self._warned_schedule_issues.add(issue)
                now = datetime.now(ZoneInfo("Africa/Casablanca"))

            schedule_time = str(config.get("daily_time", "07:00"))
            try:
                due_now = self._within_schedule_window(now, schedule_time)
            except ValueError:
                issue = (agent["id"], f"daily_time:{schedule_time}")
                if issue not in self._warned_schedule_issues:
                    db.add_event(agent["id"], "scheduler", f"Invalid daily time: {schedule_time}", "error")
                    self._warned_schedule_issues.add(issue)
                continue

            day = now.date().isoformat()
            if agent.get("last_scheduled_date") == day:
                continue
            retry_pending = agent["id"] in self._retry_after
            if not due_now and not retry_pending:
                continue
            if loop_time < self._retry_after.get(agent["id"], 0):
                continue

            group_id = resolve_group_chat_id(config)
            if not group_id:
                key = (agent["id"], day)
                if key not in self._warned_missing_group:
                    db.add_event(agent["id"], "scheduler", "Daily report is paused until a Telegram group is set. Use /id in the group and save it in Settings.", "warning")
                    self._warned_missing_group.add(key)
                continue

            # Retry report-generation failures, but never resend after an ambiguous
            # Telegram delivery error (Telegram may have accepted the message before
            # the network timed out). Claim the day before attempting delivery.
            try:
                specialist = create_agent(agent["kind"], config)
                if agent["kind"] == "football" and hasattr(specialist, "match_reply"):
                    report = await specialist.match_reply()
                else:
                    report = await specialist.report()
            except Exception as exc:
                self._retry_after[agent["id"]] = asyncio.get_running_loop().time() + 300
                db.add_event(agent["id"], "scheduler", f"Could not prepare the daily report ({type(exc).__name__}). I’ll try again in about 5 minutes.", "error")
                log.exception("Scheduled report generation failed for %s", agent["id"])
                continue

            db.mark_scheduled(agent["id"], day)
            self._retry_after.pop(agent["id"], None)
            try:
                if isinstance(report, AgentReply):
                    await self.hub.send_agent_reply(agent["id"], group_id, report)
                else:
                    await self.hub.send_message(agent["id"], group_id, str(report))
            except Exception as exc:
                db.add_event(agent["id"], "scheduler", f"Could not confirm delivery ({type(exc).__name__}). I won’t resend automatically to avoid duplicate messages.", "error")
                log.exception("Scheduled Telegram delivery failed for %s", agent["id"])
                continue
            db.add_event(agent["id"], "scheduler", f"Daily {agent['name']} update sent.")

# --- Independent specialist plugin registry ---
log = logging.getLogger("xrob-community.agents")

class AgentError(RuntimeError):
    """An expected error from an agent's external service or business logic."""


@dataclass(frozen=True)
class AgentReply:
    """A normal text reply with optional Telegram photo attachments."""

    text: str = ""
    photos: tuple[dict[str, str], ...] = ()


class BaseAgent:
    kind = "base"
    plugin_version = "1.0.0"
    sort_order = 100
    display_name = "Specialist"
    description = "A specialist in your XROB Community."
    icon = "✧"
    photo_hosts: tuple[str, ...] = ()
    default_id = ""
    protected = False
    scheduled = True
    telegram_commands: list[dict[str, str]] = [
        {"command": "help", "description": "Show commands and capabilities"},
        {"command": "id", "description": "Show this chat ID"},
    ]
    natural_language_triggers: tuple[str, ...] = ()
    natural_language_command = "help"
    settings_fields: list[dict[str, Any]] = []
    config_fields: set[str] = set()

    def __init__(self, config: dict[str, Any]):
        self.config = dict(config or {})

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {"timezone": timezone}

    @classmethod
    def validate_config(cls, incoming: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
        """Shared config validation; each plugin declares only its own keys."""
        if not isinstance(incoming, dict):
            raise ValueError("Agent config must be an object")
        result = dict(existing or {})
        for key, value in incoming.items():
            if key not in cls.config_fields:
                continue
            if key in {"favorite_teams", "favorite_leagues"}:
                if not isinstance(value, list) or len(value) > 40 or any(not isinstance(x, str) or len(x) > 80 for x in value):
                    raise ValueError(f"{key} must be a list of up to 40 short text values")
                result[key] = [x.strip() for x in value if x.strip()]
            elif key in {"latitude", "longitude"}:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be a number") from None
                low, high = (-90, 90) if key == "latitude" else (-180, 180)
                if not low <= number <= high:
                    raise ValueError(f"{key} must be between {low} and {high}")
                result[key] = number
            elif key == "daily_time":
                import re
                if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                    raise ValueError("daily_time must use HH:MM (24-hour) format")
                result[key] = value
            elif key in {"rain_alert_percent", "max_recommendations"}:
                try:
                    number = int(value)
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be an integer") from None
                result[key] = max(0, min(100 if key == "rain_alert_percent" else 10, number))
                if key == "max_recommendations":
                    result[key] = max(1, result[key])
            elif key in {"pv_capacity_kw", "panel_tilt", "panel_azimuth", "performance_ratio"}:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be a number") from None
                bounds = {
                    "pv_capacity_kw": (0.0, 100.0),
                    "panel_tilt": (0.0, 90.0),
                    "panel_azimuth": (-180.0, 180.0),
                    "performance_ratio": (0.5, 1.0),
                }
                low, high = bounds[key]
                if not low <= number <= high:
                    raise ValueError(f"{key} must be between {low} and {high}")
                result[key] = number
            elif key == "send_daily_summary":
                if not isinstance(value, bool):
                    raise ValueError("send_daily_summary must be true or false")
                result[key] = value
            elif isinstance(value, bool):
                result[key] = value
            elif isinstance(value, (int, float)):
                result[key] = value
            elif isinstance(value, str):
                if len(value) > 100:
                    raise ValueError(f"{key} must be short text")
                if key == "timezone":
                    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
                    try:
                        ZoneInfo(value.strip())
                    except (ZoneInfoNotFoundError, ValueError):
                        raise ValueError("Unknown timezone. Use an IANA timezone such as Africa/Casablanca.") from None
                result[key] = value.strip()
            else:
                result[key] = value
        return result

    async def report(self) -> str:
        raise NotImplementedError

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return f"{self.icon} {self.display_name} is ready."
        if command in {"id", "chatid"}:
            return f"This chat's ID is {chat_id}."
        if command in {"report", "status"}:
            return await self.report()
        return "I’m not sure what you mean. Send /help to see what I can do."


_AGENT_TYPES: dict[str, type[BaseAgent]] = {}
_DISCOVERED = False


def _plugin_class_error(agent_class: type[BaseAgent]) -> str | None:
    """Validate the stable plugin contract before exposing a bot to the app."""
    kind = str(getattr(agent_class, "kind", "")).strip()
    version = str(getattr(agent_class, "plugin_version", "")).strip()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{1,39}", kind) or kind == "base":
        return "Agent.kind must be a stable lowercase identifier (2–40 characters)."
    if not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", version):
        return "Agent.plugin_version must use semantic versioning (for example 1.0.0)."
    if not str(getattr(agent_class, "display_name", "")).strip() or len(str(agent_class.display_name)) > 64:
        return "Agent.display_name must contain 1–64 characters."
    if not str(getattr(agent_class, "icon", "")).strip() or len(str(agent_class.icon)) > 16:
        return "Agent.icon must contain 1–16 characters."
    sort_order = getattr(agent_class, "sort_order", 100)
    if isinstance(sort_order, bool) or not isinstance(sort_order, int) or not -10000 <= sort_order <= 10000:
        return "Agent.sort_order must be an integer between -10000 and 10000."
    if agent_class.report is BaseAgent.report:
        return "Every specialist must implement report()."
    photo_hosts = getattr(agent_class, "photo_hosts", ())
    if not isinstance(photo_hosts, (tuple, list)) or any(
        not isinstance(host, str) or not re.fullmatch(r"[a-z0-9.-]+", host) or ".." in host
        for host in photo_hosts
    ):
        return "Agent.photo_hosts must be a list of trusted HTTPS hostnames."
    commands = getattr(agent_class, "telegram_commands", None)
    if not isinstance(commands, list) or len(commands) > 100:
        return "Agent.telegram_commands must be a list of at most 100 commands."
    seen: set[str] = set()
    for command in commands:
        if not isinstance(command, dict):
            return "Every Telegram command must be an object."
        name = str(command.get("command", "")).strip()
        description = str(command.get("description", "")).strip()
        if not re.fullmatch(r"[a-z0-9_]{1,32}", name) or name in seen:
            return "Telegram command names must be unique lowercase letters, numbers or underscores."
        if len(description) > 256:
            return f"Telegram command /{name} has a description longer than 256 characters."
        seen.add(name)
    fields = getattr(agent_class, "config_fields", set())
    if not isinstance(fields, (set, frozenset, list, tuple)) or any(not isinstance(key, str) for key in fields):
        return "Agent.config_fields must be a collection of string keys."
    settings = getattr(agent_class, "settings_fields", [])
    if not isinstance(settings, list) or len(settings) > 100:
        return "Agent.settings_fields must be a list of at most 100 fields."
    setting_keys: set[str] = set()
    for field in settings:
        if not isinstance(field, dict):
            return "Every agent setting must be an object."
        key = str(field.get("key", "")).strip()
        if not key or key in setting_keys:
            return "Agent setting keys must be non-empty and unique."
        setting_keys.add(key)
    if not setting_keys.issubset(set(fields)):
        return "Every visible setting key must also be declared in Agent.config_fields."
    try:
        defaults = agent_class.default_config("Africa/Casablanca")
    except Exception as exc:
        return f"Agent.default_config() failed ({type(exc).__name__})."
    if not isinstance(defaults, dict):
        return "Agent.default_config() must return a dictionary."
    if not set(defaults).issubset(set(fields)):
        return "Every default config key must be declared in Agent.config_fields."
    return None


def discover_agents(force: bool = False, plugin_root: Path | None = None) -> dict[str, type[BaseAgent]]:
    """Load one ``Agent`` class from every direct ``*.py`` file in agents/.

    Filenames are for humans (``weatherpro.py``); each class's ``kind`` is the
    stable database/API identifier (``weather``). These intentionally differ.
    """
    global _AGENT_TYPES, _DISCOVERED
    if _DISCOVERED and not force and plugin_root is None:
        return dict(_AGENT_TYPES)

    discovered: dict[str, type[BaseAgent]] = {}
    folder = plugin_root or (Path(__file__).resolve().parent / "agents")
    for source in sorted(folder.glob("*.py")):
        if source.name == "__init__.py" or source.stem.startswith("_"):
            continue
        module_name = f"xrob_community_agent_{source.stem}"
        spec = importlib.util.spec_from_file_location(module_name, source)
        if spec is None or spec.loader is None:
            log.warning("Skipping agent plugin with invalid import spec: %s", source.name)
            continue
        module = importlib.util.module_from_spec(spec)
        import sys
        sys.modules[module_name] = module
        try:
            # Execute directly from source so a just-installed plugin cannot be
            # shadowed by a stale timestamp-based .pyc after a bot-only update.
            source_text = source.read_text(encoding="utf-8")
            exec(compile(source_text, str(source), "exec"), module.__dict__)
        except Exception:
            sys.modules.pop(module_name, None)
            log.exception("Could not load agent plugin %s", source.name)
            continue
        agent_class = getattr(module, "Agent", None)
        if not isinstance(agent_class, type) or not issubclass(agent_class, BaseAgent):
            sys.modules.pop(module_name, None)
            log.warning("Agent plugin %s has no Agent(BaseAgent) class", source.name)
            continue
        contract_error = _plugin_class_error(agent_class)
        if contract_error:
            sys.modules.pop(module_name, None)
            log.warning("Skipping invalid agent plugin %s: %s", source.name, contract_error)
            continue
        kind = str(getattr(agent_class, "kind", "")).strip()
        if not kind or kind == "base":
            log.warning("Agent plugin %s has an empty or reserved kind", source.name)
            continue
        if kind in discovered:
            sys.modules.pop(module_name, None)
            log.error("Duplicate agent kind '%s' in %s; keeping the first plugin", kind, source.name)
            continue
        discovered[kind] = agent_class

    _AGENT_TYPES = dict(sorted(discovered.items(), key=lambda item: (item[1].sort_order, item[0])))
    _DISCOVERED = plugin_root is None
    return dict(_AGENT_TYPES)


def available_agent_types() -> dict[str, type[BaseAgent]]:
    return discover_agents()


def get_agent_class(kind: str) -> type[BaseAgent]:
    agent_class = available_agent_types().get(kind)
    if agent_class is None:
        raise ValueError(f"Unsupported agent type: {kind}")
    return agent_class


def create_agent(kind: str, config: dict[str, Any]) -> BaseAgent:
    return get_agent_class(kind)(config)


# --- FastAPI application and dashboard API ---
logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
log = logging.getLogger("xrob-community")

BASE_DIR = Path(__file__).resolve().parent
security = HTTPBasic(auto_error=False)
hub = TelegramHub()
scheduler = DailyScheduler(hub)


class AgentCreate(BaseModel):
    kind: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=2, max_length=48)


class AgentUpdate(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None
    name: str | None = Field(default=None, min_length=2, max_length=48)


class TokenUpdate(BaseModel):
    token: str = Field(min_length=20, max_length=256)


class SettingsUpdate(BaseModel):
    telegram_group_id: str = Field(default="", max_length=80)
    timezone: str = Field(default="Africa/Casablanca", min_length=3, max_length=64)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.admin_password in {"change-this-password", "replace-with-a-long-unique-password", ""}:
        raise RuntimeError("Set a strong admin_password in the Home Assistant app Configuration before starting XROB Community.")
    db.init_db()
    await hub.start()
    await scheduler.start()
    db.add_event(None, "system", "XROB Community started.")
    try:
        yield
    finally:
        await scheduler.stop()
        await hub.stop()
        db.add_event(None, "system", "XROB Community stopped.", "warning")


app = FastAPI(
    title="XROB Community",
    version=APP_VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


def _is_trusted_ingress_request(request: Request) -> bool:
    """Trust Home Assistant's authenticated ingress proxy, never a client header alone."""
    peer = request.client.host if request.client else ""
    return peer == "172.30.32.2" and bool(request.headers.get("x-ingress-path"))


def require_admin(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(security),
) -> str:
    # Home Assistant Ingress already authenticates the user. The direct Web UI
    # port remains protected by HTTP Basic so LAN access is not anonymous.
    if _is_trusted_ingress_request(request):
        return request.headers.get("x-remote-user-name", "home-assistant")
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Dashboard credentials required",
            headers={"WWW-Authenticate": "Basic"},
        )
    username_ok = secrets.compare_digest(credentials.username.encode(), settings.admin_username.encode())
    password_ok = secrets.compare_digest(credentials.password.encode(), settings.admin_password.encode())
    if not (username_ok and password_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect dashboard credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


def _safe_agent(agent: dict[str, Any]) -> dict[str, Any]:
    task = hub.tasks.get(agent["id"])
    return {
        "id": agent["id"],
        "name": agent["name"],
        "kind": agent["kind"],
        "plugin_version": get_agent_class(agent["kind"]).plugin_version,
        "enabled": agent["enabled"],
        "configured": bool(agent["token_enc"]),
        "online": bool(task and not task.done()) and not bool(hub.poll_errors.get(agent["id"])),
        "poll_error": hub.poll_errors.get(agent["id"], ""),
        "last_poll_success": hub.last_poll_success.get(agent["id"], ""),
        "telegram_username": agent["telegram_username"],
        "config": agent["config"],
        "last_scheduled_date": agent["last_scheduled_date"],
        "last_seen_at": agent["last_seen_at"],
    }


def _default_config(kind: str) -> dict[str, Any]:
    agent_class = get_agent_class(kind)
    return agent_class.default_config(db.get_setting("timezone", settings.timezone))


def _validate_config(kind: str, incoming: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
    try:
        return get_agent_class(kind).validate_config(incoming, existing)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/healthz")
async def healthz():
    return {"ok": True, "service": "xrob-community", "version": APP_VERSION}


@app.get("/")
async def dashboard(_: str = Depends(require_admin)):
    html = (BASE_DIR / "www" / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("__APP_VERSION__", APP_VERSION))


@app.get("/logo.png")
async def dashboard_logo(_: str = Depends(require_admin)):
    return FileResponse(BASE_DIR / "www" / "logo.png", media_type="image/png")


@app.get("/api/homeassistant/solar-entities")
async def discover_homeassistant_solar_entities(_: str = Depends(require_admin)):
    """Return likely inverter/battery sensor entities for the SolarBot setup helper."""
    token = os.getenv("SUPERVISOR_TOKEN", "").strip()
    if not token:
        raise HTTPException(503, "Home Assistant API access is unavailable. Confirm homeassistant_api: true and restart the app.")
    try:
        async with httpx.AsyncClient(
            timeout=18,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        ) as client:
            response = await client.get("http://supervisor/core/api/states")
            response.raise_for_status()
            states = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Could not read Home Assistant sensor states. Check Core API access and try again.") from None
    if not isinstance(states, list):
        raise HTTPException(502, "Home Assistant returned an unexpected sensor list.")

    candidates: list[dict[str, str]] = []
    for item in states:
        if not isinstance(item, dict) or not str(item.get("entity_id", "")).startswith("sensor."):
            continue
        entity_id = str(item.get("entity_id", ""))
        attrs = item.get("attributes") or {}
        name = str(attrs.get("friendly_name") or entity_id)
        unit = str(attrs.get("unit_of_measurement") or "")
        searchable = f"{entity_id} {name}".casefold()
        unit_key = unit.casefold().replace(" ", "")
        role = ""
        if ("battery" in searchable or "batt" in searchable) and ("soc" in searchable or "state of charge" in searchable or unit_key in {"%", "％"}):
            role = "battery_soc_entity"
        elif ("battery" in searchable or "batt" in searchable) and ("power" in searchable or unit_key in {"w", "kw"}):
            role = "battery_power_entity"
        elif any(word in searchable for word in ("solar", "photovoltaic", " pv ", "pv_", "_pv")) and any(word in searchable for word in ("today", "daily", "yield", "energy", "production")) and unit_key in {"wh", "kwh", "mwh"}:
            role = "pv_energy_today_entity"
        elif any(word in searchable for word in ("solar", "photovoltaic", " pv ", "pv_", "_pv")) and ("power" in searchable or unit_key in {"w", "kw"}):
            role = "pv_power_entity"
        elif any(word in searchable for word in ("load", "consumption", "house power", "home power")) and ("power" in searchable or unit_key in {"w", "kw"}):
            role = "load_power_entity"
        if role:
            candidates.append({
                "entity_id": entity_id,
                "name": name[:120],
                "unit": unit[:20],
                "state": str(item.get("state", ""))[:50],
                "role": role,
            })
    candidates.sort(key=lambda x: (x["role"], x["name"].casefold()))
    return {"ok": True, "count": len(candidates), "entities": candidates[:100]}


@app.get("/api/agent-types")
async def agent_types(_: str = Depends(require_admin)):
    return [
        {
            "kind": kind,
            "name": cls.display_name,
            "description": cls.description,
            "icon": cls.icon,
            "plugin_version": cls.plugin_version,
            "scheduled": cls.scheduled,
            "protected": cls.protected,
            "settings_fields": cls.settings_fields,
        }
        for kind, cls in available_agent_types().items()
    ]


@app.get("/api/overview")
async def overview(_: str = Depends(require_admin)):
    agents = [_safe_agent(agent) for agent in db.list_agents()]
    enabled = sum(1 for x in agents if x["enabled"])
    online = sum(1 for x in agents if x["online"])
    group_id = resolve_group_chat_id()
    events = db.list_events(8)
    return {
        "agents_total": len(agents),
        "agents_enabled": enabled,
        "agents_online": online,
        "group_configured": bool(group_id),
        "group_chat_id": group_id,
        "timezone": db.get_setting("timezone", settings.timezone),
        "providers": {
            "weather": {"name": "Open-Meteo", "configured": True},
            "football": {"name": "Open-Matchday daily football datasets", "configured": True},
        },
        "agents": agents,
        "events": events,
    }


@app.get("/api/agents")
async def agents(_: str = Depends(require_admin)):
    return [_safe_agent(agent) for agent in db.list_agents()]


@app.post("/api/agents")
async def create_agent_route(payload: AgentCreate, _: str = Depends(require_admin)):
    try:
        agent_class = get_agent_class(payload.kind)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    name = payload.name.strip()
    if len(name) < 2:
        raise HTTPException(422, "Agent name must contain at least 2 non-space characters.")
    agent_id = f"{payload.kind}-{uuid.uuid4().hex[:8]}"
    config = _default_config(payload.kind)
    try:
        db.add_agent(agent_id, name, payload.kind, config)
    except Exception as exc:
        raise HTTPException(409, f"Could not create agent: {exc}") from exc
    db.add_event(agent_id, "agent", f"Created {payload.name} from {payload.kind} template.")
    return _safe_agent(db.get_agent(agent_id))


@app.patch("/api/agents/{agent_id}")
async def update_agent_route(agent_id: str, payload: AgentUpdate, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    fields: dict[str, Any] = {}
    if payload.enabled is not None:
        fields["enabled"] = int(payload.enabled)
    if payload.name is not None:
        name = payload.name.strip()
        if len(name) < 2:
            raise HTTPException(422, "Agent name must contain at least 2 non-space characters.")
        fields["name"] = name
    if payload.config is not None:
        config = _validate_config(agent["kind"], payload.config, agent["config"])
        fields["config_json"] = __import__("json").dumps(config)
    db.update_agent(agent_id, **fields)
    await hub.sync()
    db.add_event(agent_id, "agent", "Agent settings updated.")
    return _safe_agent(db.get_agent(agent_id))


@app.post("/api/agents/{agent_id}/start")
async def start_agent_route(agent_id: str, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    if not agent["token_enc"]:
        raise HTTPException(409, "Connect this agent's Telegram bot token first, then press Start bot.")
    db.update_agent(agent_id, enabled=1)
    await hub.sync()
    db.add_event(agent_id, "agent", "Bot started; Telegram polling is enabled.")
    return _safe_agent(db.get_agent(agent_id))


@app.post("/api/agents/{agent_id}/stop")
async def stop_agent_route(agent_id: str, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    db.update_agent(agent_id, enabled=0)
    await hub.sync()
    db.add_event(agent_id, "agent", "Bot stopped; Telegram polling is disabled.", "warning")
    return _safe_agent(db.get_agent(agent_id))


@app.post("/api/agents/{agent_id}/capability-test")
async def test_agent_capabilities(agent_id: str, _: str = Depends(require_admin)):
    """Exercise the agent's real feature and publish its result as plain text."""
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    if not agent.get("token_enc"):
        raise HTTPException(409, "Connect this agent's Telegram bot token before running a capability test.")
    group_id = resolve_group_chat_id(agent["config"])
    if not group_id:
        raise HTTPException(409, "Set the Telegram group chat ID in Settings before running a capability test.")

    stage = "Telegram bot authentication"
    try:
        token = decrypt_secret(agent["token_enc"])
        identity = await hub.validate_token(token)
        username = str(identity.get("username") or agent.get("telegram_username") or "connected bot")

        stage = "core feature"
        report = await create_agent(agent["kind"], agent["config"]).report()
        report = str(report or "").strip()
        if not report:
            raise AgentError("The agent returned an empty result.")

        feature_labels = {
            "weather": "Live weather conditions, rain probability, wind and two-day forecast (Open-Meteo)",
            "football": "Today's football fixtures and favourite-team/league picks (Open-Matchday)",
            "community": "Specialist directory and bot connection overview",
            "solar": "Today’s PV generation estimate from panel-tilted solar irradiance plus configured Home Assistant inverter/battery sensor readings",
        }
        feature = feature_labels.get(agent["kind"], "Agent report generation")

        task = hub.tasks.get(agent_id)
        poll_error = hub.poll_errors.get(agent_id, "")
        if poll_error:
            polling_status = "fail"
            polling_detail = poll_error
        elif agent.get("enabled") and task is not None and not task.done():
            polling_status = "pass"
            polling_detail = "Telegram command listener is running."
        else:
            polling_status = "warning"
            polling_detail = "The report can be generated and sent, but command listening is not running. Press Start bot to receive Telegram commands."

        report_limit = 3000
        preview = report if len(report) <= report_limit else report[:report_limit].rstrip() + "\n… report shortened for Telegram."
        message = (
            f"🧪 CAPABILITY TEST · {agent['name']}\n"
            f"✅ Telegram identity: @{username}\n"
            f"✅ Core feature: {feature}\n"
            f"{'✅' if polling_status == 'pass' else '⚠️'} Command listener: "
            f"{'running' if polling_status == 'pass' else 'not confirmed'}\n\n"
            f"LIVE FEATURE OUTPUT\n{preview}"
        )

        stage = "Telegram group delivery"
        await hub.send_message(agent_id, group_id, message)
    except Exception as exc:
        safe_error = str(exc) if isinstance(exc, (RuntimeError, ValueError, AgentError)) else type(exc).__name__
        db.add_event(agent_id, "agent", f"Capability test failed during {stage}: {safe_error}", "error")
        raise HTTPException(502, f"Capability test failed during {stage}: {safe_error}") from None

    checks = [
        {"name": "Telegram bot authentication", "status": "pass", "detail": f"Telegram verified @{username} with getMe."},
        {"name": "Core feature", "status": "pass", "detail": feature},
        {"name": "Telegram group delivery", "status": "pass", "detail": f"A plain-text capability report was sent to chat {group_id}."},
        {"name": "Command listener", "status": polling_status, "detail": polling_detail},
    ]
    event_level = "warning" if polling_status != "pass" else "info"
    db.add_event(
        agent_id,
        "agent",
        f"Capability test completed: Telegram authentication, {agent['kind']} feature and group delivery passed; command listener {polling_status}.",
        event_level,
    )
    return {
        "ok": True,
        "agent_id": agent_id,
        "agent_name": agent["name"],
        "telegram_username": username,
        "chat_id": group_id,
        "checks": checks,
        "report": report,
        "posted": True,
    }


@app.post("/api/agents/{agent_id}/token")
async def update_agent_token(agent_id: str, payload: TokenUpdate, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    submitted_token = payload.token.strip()
    for existing in db.list_agents():
        if existing["id"] == agent_id or not existing.get("token_enc"):
            continue
        try:
            if decrypt_secret(existing["token_enc"]) == submitted_token:
                raise HTTPException(409, "Each specialist must use its own unique Telegram bot token. Create a separate bot with @BotFather.")
        except SecretStoreError:
            # A damaged legacy token should not prevent reconnecting another bot.
            continue
    try:
        bot_info = await hub.validate_token(submitted_token)
        encrypted = encrypt_secret(submitted_token)
    except SecretStoreError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except Exception as exc:
        # Never echo the Bot API URL: it contains the submitted token.
        raise HTTPException(400, f"Telegram token validation failed ({type(exc).__name__}).") from None
    db.update_agent(agent_id, token_enc=encrypted, telegram_username=bot_info.get("username"))
    await hub.sync()
    db.add_event(agent_id, "telegram", f"Connected Telegram bot @{bot_info.get('username') or 'unknown'}.")
    return {"ok": True, "telegram_username": bot_info.get("username"), "first_name": bot_info.get("first_name")}


@app.delete("/api/agents/{agent_id}")
async def remove_agent(agent_id: str, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    try:
        protected = get_agent_class(agent["kind"]).protected
    except ValueError:
        protected = False  # Allow removal of records whose plugin folder was intentionally removed.
    if protected:
        raise HTTPException(400, "This core agent is protected. Disable it instead of deleting it.")
    deleted = db.delete_agent(agent_id)
    await hub.sync()
    db.add_event(None, "agent", f"Removed agent {agent['name']}.", "warning")
    return {"ok": deleted}


@app.post("/api/agents/{agent_id}/run")
async def run_agent_now(agent_id: str, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    try:
        agent_class = get_agent_class(agent["kind"])
    except ValueError as exc:
        raise HTTPException(409, f"Agent plugin is not installed: {agent['kind']}") from exc
    try:
        specialist = create_agent(agent["kind"], agent["config"])
        if agent["kind"] == "football" and hasattr(specialist, "match_reply"):
            report_result = await specialist.match_reply()
        else:
            report_result = await specialist.report()
        report_text = report_result.text if isinstance(report_result, AgentReply) else str(report_result or "")
    except Exception as exc:
        db.add_event(agent_id, "agent", f"Manual run failed: {type(exc).__name__}", "error")
        raise HTTPException(502, f"The report could not be generated ({type(exc).__name__}).") from None
    group_id = resolve_group_chat_id(agent["config"])
    posted = False
    not_posted_reason = ""
    if group_id and agent["token_enc"]:
        try:
            if isinstance(report_result, AgentReply):
                await hub.send_agent_reply(agent_id, group_id, report_result)
            else:
                await hub.send_message(agent_id, group_id, report_text)
            posted = True
        except Exception as exc:
            safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            db.add_event(agent_id, "telegram", f"Manual report could not be posted: {safe_error}", "error")
            raise HTTPException(502, f"Report was generated, but Telegram rejected delivery: {safe_error}") from None
    elif not agent["token_enc"]:
        not_posted_reason = "Connect this agent's Telegram bot token to publish the report."
    elif not group_id:
        not_posted_reason = "Set the Telegram group chat ID in Settings to publish the report."
    db.add_event(agent_id, "agent", "Manual report generated" + (" and posted to the group." if posted else f" (not posted: {not_posted_reason})."))
    return {"ok": True, "report": report_text, "posted": posted, "not_posted_reason": not_posted_reason}


_agent_update_locks: dict[str, asyncio.Lock] = {}


def _agent_update_manager() -> AgentUpdateManager:
    """Use the repository identity embedded in the updater, not a sidecar URL."""
    return AgentUpdateManager(BASE_DIR, APP_VERSION)


def _local_agent_update_state(only_kind: str | None = None) -> dict[str, dict[str, Any]]:
    local: dict[str, dict[str, Any]] = {}
    profiles = db.list_agents()
    profiles_by_kind: dict[str, list[dict[str, Any]]] = {}
    for profile in profiles:
        profiles_by_kind.setdefault(profile["kind"], []).append(profile)
    for kind, agent_class in available_agent_types().items():
        if only_kind and kind != only_kind:
            continue
        module = sys.modules.get(agent_class.__module__)
        source_file = getattr(module, "__file__", "") if module else ""
        source = Path(source_file).resolve() if source_file else Path()
        if source.parent != (BASE_DIR / "agents").resolve() or source.suffix != ".py":
            continue
        records = profiles_by_kind.get(kind, [])
        local[kind] = {
            "version": agent_class.plugin_version,
            "path": source,
            "name": agent_class.display_name,
            "icon": agent_class.icon,
            "agent_id": records[0]["id"] if records else None,
        }
    return local


def _load_agent_plugin_file(source: Path, expected_kind: str, allow_new: bool = False) -> tuple[str, str]:
    """Load exactly one bot module and publish it only after its class validates."""
    global _AGENT_TYPES
    source = Path(source).resolve()
    agents_dir = (BASE_DIR / "agents").resolve()
    if source.parent != agents_dir or source.suffix != ".py" or not source.is_file():
        raise AgentUpdateError("The bot source file is outside the installed agents directory.")
    if not allow_new and expected_kind not in _AGENT_TYPES:
        raise AgentUpdateError("The selected bot is not currently installed.")
    if allow_new and expected_kind in _AGENT_TYPES:
        raise AgentUpdateError("This bot is already installed.")

    module_name = f"xrob_community_agent_{source.stem}"
    spec = importlib.util.spec_from_file_location(module_name, source)
    if spec is None or spec.loader is None:
        raise AgentUpdateError("Could not prepare the bot module for loading.")
    module = importlib.util.module_from_spec(spec)
    try:
        source_text = source.read_text(encoding="utf-8")
        exec(compile(source_text, str(source), "exec"), module.__dict__)
        replacement = getattr(module, "Agent", None)
        if not isinstance(replacement, type) or not issubclass(replacement, BaseAgent) or replacement.kind != expected_kind:
            raise AgentUpdateError("The downloaded module did not expose the expected Agent(BaseAgent) class.")
        contract_error = _plugin_class_error(replacement)
        if contract_error:
            raise AgentUpdateError(f"The downloaded bot does not meet the plugin contract: {contract_error}")
    except AgentUpdateError:
        raise
    except Exception as exc:
        raise AgentUpdateError(f"The bot module could not be loaded ({type(exc).__name__}).") from None

    sys.modules[module_name] = module
    _AGENT_TYPES[expected_kind] = replacement
    _AGENT_TYPES = dict(sorted(_AGENT_TYPES.items(), key=lambda item: (item[1].sort_order, item[0])))
    return replacement.kind, replacement.plugin_version


def _reload_agent_plugin(kind: str) -> tuple[str, str]:
    """Reload only one installed specialist; leave other modules untouched."""
    current_class = get_agent_class(kind)
    module = sys.modules.get(current_class.__module__)
    source_file = getattr(module, "__file__", "") if module else ""
    source = Path(source_file).resolve() if source_file else Path()
    return _load_agent_plugin_file(source, kind, allow_new=False)


def _agent_plugin_path(agent_class: type[BaseAgent]) -> Path:
    module = sys.modules.get(agent_class.__module__)
    source_file = getattr(module, "__file__", "") if module else ""
    path = Path(source_file).resolve() if source_file else Path()
    agents_dir = (BASE_DIR / "agents").resolve()
    if path.parent != agents_dir or path.suffix != ".py":
        raise HTTPException(500, "This bot is not installed as a local agent plugin; update blocked.")
    return path


@app.post("/api/agents/{agent_id}/update-check")
async def check_agent_plugin_update(agent_id: str, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    local = _local_agent_update_state(agent["kind"]).get(agent["kind"])
    if not local:
        raise HTTPException(409, "The selected bot has no canonical local plugin file.")
    try:
        selected = await _agent_update_manager().check_one(agent["kind"], local)
    except AgentUpdateError as exc:
        db.add_event(agent_id, "updates", f"Bot update check failed: {exc}", "warning")
        raise HTTPException(502, str(exc)) from None
    db.add_event(agent_id, "updates", f"Checked GitHub for {agent['name']} only.")
    return {
        "ok": True, "bot": selected,
        "source": {"repository": "ahmedxrob/ai-project", "branch": "main", "directory": "xrob-community"},
        "checked_at": utc_now(),
    }


@app.post("/api/agents/{agent_id}/update")
async def update_agent_plugin(agent_id: str, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    kind = agent["kind"]
    lock = _agent_update_locks.setdefault(kind, asyncio.Lock())
    async with lock:
        current_class = get_agent_class(kind)
        try:
            result = await _agent_update_manager().install(
                kind,
                current_class.plugin_version,
                _agent_plugin_path(current_class),
                _reload_agent_plugin,
            )
        except AgentUpdateError as exc:
            db.add_event(agent_id, "updates", f"Bot update failed: {exc}", "error")
            raise HTTPException(502, str(exc)) from None
        await hub.sync()
        current = db.get_agent(agent_id)
        task = hub.tasks.get(agent_id)
        if current and current.get("token_enc") and task and not task.done():
            try:
                token = decrypt_secret(current["token_enc"])
                async with httpx.AsyncClient(timeout=12) as client:
                    await hub._set_command_menu(client, token, agent_id)
            except Exception as exc:
                db.add_event(agent_id, "updates", f"Bot updated, but its Telegram command menu could not be refreshed ({type(exc).__name__}).", "warning")
        db.add_event(agent_id, "updates", f"Updated {kind} bot from {result['previous_version']} to {result['installed_version']} without rebuilding the app.")
        return result


@app.post("/api/updates/bots/{kind}/install")
async def install_new_repository_bot(kind: str, _: str = Depends(require_admin)):
    if kind in available_agent_types():
        raise HTTPException(409, "This bot is already installed.")
    lock = _agent_update_locks.setdefault(kind, asyncio.Lock())
    async with lock:
        result: dict[str, Any] | None = None
        agent_id: str | None = None
        agent_module = ""
        try:
            result = await _agent_update_manager().install_new(
                kind, BASE_DIR / "agents", lambda path, expected: _load_agent_plugin_file(path, expected, allow_new=True)
            )
            agent_module = f"xrob_community_agent_{Path(result['filename']).stem}"
            agent_class = get_agent_class(kind)
            agent_id = f"{kind}-{uuid.uuid4().hex[:8]}"
            db.add_agent(agent_id, agent_class.display_name, kind, agent_class.default_config(db.get_setting("timezone", settings.timezone)))
            await hub.sync()
        except AgentUpdateError as exc:
            raise HTTPException(502, str(exc)) from None
        except Exception as exc:
            # If the profile cannot be committed, undo the plugin registration and file.
            if agent_id:
                db.delete_agent(agent_id)
            _AGENT_TYPES.pop(kind, None)
            if agent_module:
                sys.modules.pop(agent_module, None)
            if result and result.get("filename"):
                (BASE_DIR / "agents" / result["filename"]).unlink(missing_ok=True)
            raise HTTPException(500, f"The new bot could not be added cleanly ({type(exc).__name__}); no partial bot was kept.") from None
        db.add_event(agent_id, "updates", f"Installed new specialist {agent_class.display_name} from GitHub. Connect its Telegram token to activate it.")
        return {**result, "agent": _safe_agent(db.get_agent(agent_id))}


@app.get("/api/settings")
async def read_settings(_: str = Depends(require_admin)):
    return {
        "telegram_group_id": db.get_setting("telegram_group_id", settings.telegram_group_id),
        "timezone": db.get_setting("timezone", settings.timezone),
        "football_provider_configured": True,
        "football_provider": "Open-Matchday daily football datasets",
    }


@app.put("/api/settings")
async def write_settings(payload: SettingsUpdate, _: str = Depends(require_admin)):
    # Validate the requested timezone before persisting it.
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    timezone_name = payload.timezone.strip()
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(400, "Unknown timezone. Use an IANA timezone such as Africa/Casablanca.") from exc
    previous_timezone = db.get_setting("timezone", settings.timezone)
    db.set_setting("telegram_group_id", payload.telegram_group_id.strip())
    db.set_setting("timezone", timezone_name)
    # Keep agents on the global timezone unless an individual agent already has a custom override.
    for agent in db.list_agents():
        config = dict(agent["config"])
        if config.get("timezone") == previous_timezone or not config.get("timezone"):
            config["timezone"] = timezone_name
            db.update_agent(agent["id"], config_json=__import__("json").dumps(config))
    db.add_event(None, "settings", "Community settings updated.")
    return {"ok": True}


@app.get("/api/events")
async def events(limit: int = 30, _: str = Depends(require_admin)):
    return db.list_events(limit)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8088")),
        proxy_headers=False,
    )
