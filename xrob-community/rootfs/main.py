from __future__ import annotations

import asyncio
import ast
import csv
import hashlib
import io
import re
import tempfile
import importlib.util
import json
import logging
import os
import secrets
import sqlite3
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field
from urllib.parse import quote, urlsplit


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

# Public, read-only football news context. It is fetched only when a fan asks
# for banter or a manual debate starts; it never creates automatic group posts.
FOOTBALL_NEWS_FEED_URL = "https://feeds.bbci.co.uk/sport/football/rss.xml"
_FOOTBALL_NEWS_CACHE: dict[str, Any] = {"expires_at": 0.0, "items": []}
_FOOTBALL_NEWS_LOCK = asyncio.Lock()


async def fetch_football_headlines(max_items: int = 20) -> list[dict[str, str]]:
    """Fetch recent dated football headlines with a short shared cache.

    If the network is down or the feed changes shape, return an empty list so
    debate remains available without inventing news or delaying Telegram.
    """
    now = time.monotonic()
    cached = _FOOTBALL_NEWS_CACHE
    if now < float(cached.get("expires_at", 0.0)):
        return list(cached.get("items") or [])[:max(1, min(max_items, 20))]

    async with _FOOTBALL_NEWS_LOCK:
        now = time.monotonic()
        if now < float(_FOOTBALL_NEWS_CACHE.get("expires_at", 0.0)):
            return list(_FOOTBALL_NEWS_CACHE.get("items") or [])[:max(1, min(max_items, 20))]
        items: list[dict[str, str]] = []
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0), follow_redirects=True) as client:
                response = await client.get(
                    FOOTBALL_NEWS_FEED_URL,
                    headers={"User-Agent": f"XROB-Community/{APP_VERSION} (football conversation context)"},
                )
                response.raise_for_status()
            root = ET.fromstring(response.content)
            current = datetime.now(timezone.utc)
            for node in root.findall(".//item"):
                title = " ".join((node.findtext("title") or "").split())
                link = (node.findtext("link") or "").strip()
                published_raw = (node.findtext("pubDate") or "").strip()
                if not title or len(title) > 260:
                    continue
                try:
                    published = parsedate_to_datetime(published_raw)
                    if published.tzinfo is None:
                        published = published.replace(tzinfo=timezone.utc)
                    published = published.astimezone(timezone.utc)
                    age = current - published
                    if age < timedelta(hours=-6) or age > timedelta(days=4):
                        continue
                    published_text = published.isoformat(timespec="minutes")
                except (TypeError, ValueError, OverflowError):
                    # Undated entries are excluded: freshness must be verifiable.
                    continue
                if link:
                    parsed_link = urlsplit(link)
                    if parsed_link.scheme != "https" or parsed_link.hostname not in {"bbc.co.uk", "www.bbc.co.uk", "bbc.com", "www.bbc.com"}:
                        link = ""
                items.append({"title": title, "link": link, "published_at": published_text, "source": "BBC Sport"})
                if len(items) >= 20:
                    break
            _FOOTBALL_NEWS_CACHE.update({"expires_at": time.monotonic() + 900, "items": items})
        except Exception as exc:
            log.warning("Football news feed unavailable (%s); continuing without web context", type(exc).__name__)
            # Cache failure briefly too, preventing a request storm during an outage.
            _FOOTBALL_NEWS_CACHE.update({"expires_at": time.monotonic() + 180, "items": []})
        return list(_FOOTBALL_NEWS_CACHE.get("items") or [])[:max(1, min(max_items, 20))]


def relevant_clasico_headlines(items: list[dict[str, str]], limit: int = 4) -> list[dict[str, str]]:
    """Keep only headlines that genuinely concern the Spanish clubs/competitions."""
    terms = (
        "barcelona", "barça", "barca", "real madrid", "la liga", "laliga",
        "el clasico", "el clásico", "vinicius", "mbappe", "bellingham", "yamal",
        "raphinha", "pedri", "lewandowski", "courtois", "champions league",
    )
    selected: list[dict[str, str]] = []
    for item in items:
        title = str(item.get("title") or "").casefold()
        if title and any(term in title for term in terms):
            selected.append(item)
        if len(selected) >= max(1, min(limit, 4)):
            break
    return selected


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
            CREATE TABLE IF NOT EXISTS group_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                message_id INTEGER,
                direction TEXT NOT NULL CHECK(direction IN ('incoming','outgoing')),
                agent_id TEXT,
                sender_id TEXT,
                sender_name TEXT NOT NULL DEFAULT '',
                sender_username TEXT NOT NULL DEFAULT '',
                message_type TEXT NOT NULL DEFAULT 'text',
                message_text TEXT NOT NULL DEFAULT '',
                telegram_date TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                FOREIGN KEY(agent_id) REFERENCES agents(id) ON DELETE SET NULL,
                UNIQUE(chat_id, message_id, direction)
            );
            CREATE INDEX IF NOT EXISTS idx_group_messages_date ON group_messages(telegram_date DESC, id DESC);
            CREATE TABLE IF NOT EXISTS handled_group_triggers (
                chat_id TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                trigger_type TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(chat_id, message_id, trigger_type)
            );
            CREATE TABLE IF NOT EXISTS response_cooldowns (
                chat_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                response_type TEXT NOT NULL,
                last_sent_at TEXT NOT NULL,
                PRIMARY KEY(chat_id, agent_id, response_type)
            );
            CREATE TABLE IF NOT EXISTS agent_reply_memory (
                agent_kind TEXT NOT NULL,
                reply_hash TEXT NOT NULL,
                reply_text TEXT NOT NULL,
                last_used_at TEXT NOT NULL,
                PRIMARY KEY(agent_kind, reply_hash)
            );
            CREATE INDEX IF NOT EXISTS idx_agent_reply_memory_used ON agent_reply_memory(agent_kind, last_used_at DESC);
            CREATE TABLE IF NOT EXISTS club_match_reactions (
                fixture_key TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                winner_sent INTEGER NOT NULL DEFAULT 0,
                loser_sent INTEGER NOT NULL DEFAULT 0,
                complete INTEGER NOT NULL DEFAULT 0,
                lease_until TEXT
            );
            """
        )
        # Migrate v1.0.6's one-column result-deduplication table without
        # replaying older results that were already claimed by that release.
        result_columns = {row["name"] for row in conn.execute("PRAGMA table_info(club_match_reactions)").fetchall()}
        had_completion_state = "complete" in result_columns
        for column_name, column_type in (
            ("winner_sent", "INTEGER NOT NULL DEFAULT 0"),
            ("loser_sent", "INTEGER NOT NULL DEFAULT 0"),
            ("complete", "INTEGER NOT NULL DEFAULT 0"),
            ("lease_until", "TEXT"),
        ):
            if column_name not in result_columns:
                conn.execute(f"ALTER TABLE club_match_reactions ADD COLUMN {column_name} {column_type}")
        if not had_completion_state:
            conn.execute("UPDATE club_match_reactions SET complete=1")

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

        # Give legacy default Community profiles the new President title once.
        # Deliberately preserve custom names and every existing bot credential.
        community_migration_key = "community_president_name_v1"
        community_migrated = conn.execute(
            "SELECT 1 FROM app_settings WHERE key=?", (community_migration_key,)
        ).fetchone()
        if not community_migrated:
            community_row = conn.execute(
                "SELECT id,name FROM agents WHERE id='community' AND kind='community'"
            ).fetchone()
            if community_row and community_row["name"] in {"XROB Community", "Community"}:
                conn.execute(
                    "UPDATE agents SET name=?, updated_at=? WHERE id=?",
                    ("XROB Community President", utc_now(), community_row["id"]),
                )
            conn.execute(
                "INSERT INTO app_settings(key,value,updated_at) VALUES(?,?,?)",
                (community_migration_key, "1", utc_now()),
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
        conn.execute(
            "INSERT OR IGNORE INTO app_settings(key,value,updated_at) VALUES(?,?,?)",
            ("owner_user_id", "", utc_now()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO app_settings(key,value,updated_at) VALUES(?,?,?)",
            ("owner_display_name", "The King", utc_now()),
        )
        # Group conversation archiving is enabled by default for this requested
        # release, but remains visible and switchable from Settings.
        conn.executemany(
            "INSERT OR IGNORE INTO app_settings(key,value,updated_at) VALUES(?,?,?)",
            [
                ("record_group_messages", "1", utc_now()),
            ],
        )
        log_cutoff = (datetime.now(timezone.utc) - timedelta(days=180)).isoformat(timespec="seconds")
        conn.execute("DELETE FROM group_messages WHERE telegram_date < ?", (log_cutoff,))
        conn.execute(
            "DELETE FROM group_messages WHERE id NOT IN "
            "(SELECT id FROM group_messages ORDER BY id DESC LIMIT 50000)"
        )
        cooldown_cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds")
        conn.execute("DELETE FROM response_cooldowns WHERE last_sent_at < ?", (cooldown_cutoff,))
        conn.execute("DELETE FROM agent_reply_memory WHERE last_used_at < ?", ((datetime.now(timezone.utc) - timedelta(days=90)).isoformat(timespec="seconds"),))
        conn.execute("DELETE FROM agent_reply_memory WHERE rowid NOT IN (SELECT rowid FROM agent_reply_memory ORDER BY last_used_at DESC LIMIT 1200)")
        conn.execute("DELETE FROM handled_group_triggers WHERE created_at < ?", (cooldown_cutoff,))
        conn.execute("DELETE FROM handled_group_triggers WHERE rowid NOT IN (SELECT rowid FROM handled_group_triggers ORDER BY created_at DESC LIMIT 50000)")
        event_cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat(timespec="seconds")
        conn.execute("DELETE FROM events WHERE created_at < ?", (event_cutoff,))
        conn.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 10000)")
        conn.execute("DELETE FROM club_match_reactions WHERE created_at < ?", ((datetime.now(timezone.utc) - timedelta(days=365)).isoformat(timespec="seconds"),))

        # Renew runtime logs on each app release while preserving user settings,
        # tokens, polling offsets and last scheduled dates.
        if APP_VERSION and APP_VERSION != "0.0.0":
            installed_row = conn.execute("SELECT value FROM app_settings WHERE key='installed_app_version'").fetchone()
            installed_version = str(installed_row["value"] if installed_row else "").strip()
            # Releases before the version marker existed have no installed version
            # row. Detect a real legacy install from stored runtime history so the
            # first upgrade (not only later upgrades) renews stale group/log files.
            legacy_history = False
            if not installed_version:
                legacy_messages = int(conn.execute("SELECT COUNT(*) FROM group_messages").fetchone()[0] or 0)
                legacy_events = int(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] or 0)
                legacy_history = bool(legacy_messages or legacy_events)
            should_renew_runtime = bool(
                (installed_version and installed_version != APP_VERSION)
                or legacy_history
            )
            if should_renew_runtime:
                previous_label = installed_version or "previous release"
                conn.execute("DELETE FROM group_messages")
                conn.execute("DELETE FROM events")
                conn.execute("DELETE FROM handled_group_triggers")
                conn.execute("DELETE FROM response_cooldowns")
                # Keep club_match_reactions: it is functional deduplication state,
                # not a diagnostic log. Clearing it would replay recent full-time posts.
                conn.execute(
                    "INSERT INTO events(agent_id,level,event_type,message,created_at) VALUES(NULL,'info','upgrade',?,?)",
                    (f"Upgraded XROB Community {previous_label} → {APP_VERSION}. Runtime group archive, diagnostics and response cooldowns renewed; settings, bot credentials, polling offsets, scheduled-run dates and match-result deduplication preserved.", utc_now()),
                )
            conn.execute(
                "INSERT INTO app_settings(key,value,updated_at) VALUES('installed_app_version',?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                (APP_VERSION, utc_now()),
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
        cur = conn.execute(
            "INSERT INTO events(agent_id,level,event_type,message,created_at) VALUES(?,?,?,?,?)",
            (agent_id, level, event_type, str(message)[:2000], utc_now()),
        )
        if int(cur.lastrowid or 0) % 250 == 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat(timespec="seconds")
            conn.execute("DELETE FROM events WHERE created_at < ?", (cutoff,))
            conn.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 10000)")
            conn.execute("DELETE FROM handled_group_triggers WHERE created_at < ?", (cutoff,))
            conn.execute("DELETE FROM handled_group_triggers WHERE rowid NOT IN (SELECT rowid FROM handled_group_triggers ORDER BY created_at DESC LIMIT 50000)")


def renew_runtime_history(reason: str) -> None:
    """Clear old conversation/diagnostic history without losing functional app state.

    Match-result delivery rows are retained so upgrades never replay already
    delivered full-time reactions.
    """
    clean_reason = str(reason or "software update").strip()[:160]
    with connection() as conn:
        conn.execute("DELETE FROM group_messages")
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM handled_group_triggers")
        conn.execute("DELETE FROM response_cooldowns")
        conn.execute(
            "INSERT INTO events(agent_id,level,event_type,message,created_at) VALUES(NULL,'info','upgrade',?,?)",
            (f"Runtime group archive, diagnostics and response cooldowns renewed after {clean_reason}; settings, bot credentials, polling offsets, scheduled-run dates and match-result deduplication preserved.", utc_now()),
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


def record_group_message(
    *, chat_id: str | int, message_id: int | None, direction: str, agent_id: str | None,
    sender_id: str | int | None = None, sender_name: str = "", sender_username: str = "",
    message_type: str = "text", message_text: str = "", telegram_date: int | str | None = None,
) -> bool:
    """Store one copy of a configured-group message; never archive private chats."""
    if get_setting("record_group_messages", "1") != "1":
        return False
    target_group = str(get_setting("telegram_group_id", settings.telegram_group_id) or "").strip()
    actual_chat = str(chat_id).strip()
    if not target_group or actual_chat != target_group or direction not in {"incoming", "outgoing"}:
        return False
    try:
        if isinstance(telegram_date, (int, float)):
            stamp = datetime.fromtimestamp(float(telegram_date), timezone.utc).isoformat(timespec="seconds")
        elif isinstance(telegram_date, str) and telegram_date.strip():
            stamp = telegram_date.strip()[:64]
        else:
            stamp = utc_now()
    except (OverflowError, OSError, ValueError):
        stamp = utc_now()
    with connection() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO group_messages
               (chat_id,message_id,direction,agent_id,sender_id,sender_name,sender_username,
                message_type,message_text,telegram_date,recorded_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (actual_chat, int(message_id) if message_id is not None else None, direction, agent_id,
             str(sender_id or "")[:64], str(sender_name or "")[:160], str(sender_username or "")[:80],
             str(message_type or "text")[:32], str(message_text or "")[:12000], stamp, utc_now()),
        )
        inserted = cur.rowcount > 0
        # Keep the archive useful without allowing an unattended group to grow
        # the Home Assistant database forever. The export remains complete for
        # the retained period (180 days, at most 50,000 records).
        if inserted and int(cur.lastrowid or 0) % 500 == 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=180)).isoformat(timespec="seconds")
            conn.execute("DELETE FROM group_messages WHERE telegram_date < ?", (cutoff,))
            conn.execute(
                "DELETE FROM group_messages WHERE id NOT IN "
                "(SELECT id FROM group_messages ORDER BY id DESC LIMIT 50000)"
            )
        return inserted


def group_log_stats() -> dict[str, Any]:
    with connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total, MAX(telegram_date) AS latest FROM group_messages"
        ).fetchone()
    return {
        "enabled": get_setting("record_group_messages", "1") == "1",
        "total": int(row["total"] or 0),
        "latest": row["latest"] or "",
        "group_id": get_setting("telegram_group_id", settings.telegram_group_id),
    }


def _group_message_rows():
    with connection() as conn:
        cursor = conn.execute(
            """SELECT gm.*, CASE WHEN gm.agent_id IS NULL THEN 'Group member' ELSE COALESCE(a.name, 'Removed bot') END AS agent_name
               FROM group_messages gm LEFT JOIN agents a ON a.id=gm.agent_id
               ORDER BY gm.id ASC"""
        )
        while True:
            batch = cursor.fetchmany(500)
            if not batch:
                break
            for row in batch:
                yield dict(row)


def claim_first_human_owner(chat_id: str | int, sender: dict[str, Any]) -> tuple[str, str]:
    """In a private bot-only community, claim the first human speaker as owner once.

    The group owner can still explicitly change this in dashboard Settings. This
    bootstrap is safe for the requested single-human group and avoids a silent
    no-greeting state on a fresh installation.
    """
    sender_id = str((sender or {}).get("id", "") or "").strip()
    if not sender_id or (sender or {}).get("is_bot") is True:
        return str(get_setting("owner_user_id", "") or "").strip(), str(get_setting("telegram_group_id", settings.telegram_group_id) or "").strip()
    with connection() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key='owner_user_id'").fetchone()
        owner_id = str(row["value"] if row else "").strip()
        group_row = conn.execute("SELECT value FROM app_settings WHERE key='telegram_group_id'").fetchone()
        group_id = str(group_row["value"] if group_row else settings.telegram_group_id).strip()
        now = utc_now()
        if not owner_id:
            conn.execute("INSERT INTO app_settings(key,value,updated_at) VALUES('owner_user_id',?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at", (sender_id, now))
            owner_id = sender_id
            full_name = " ".join(str((sender or {}).get(k) or "").strip() for k in ("first_name", "last_name")).strip()
            if full_name:
                conn.execute("INSERT INTO app_settings(key,value,updated_at) VALUES('owner_display_name',?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at", (full_name[:48], now))
        if not group_id:
            group_id = str(chat_id).strip()
            conn.execute("INSERT INTO app_settings(key,value,updated_at) VALUES('telegram_group_id',?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at", (group_id, now))
    return owner_id, group_id


def claim_group_trigger(chat_id: str | int, message_id: int | None, trigger_type: str) -> bool:
    """Atomically ensure all independent bot pollers handle an owner message once."""
    if message_id is None:
        return False
    with connection() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO handled_group_triggers(chat_id,message_id,trigger_type,created_at) VALUES(?,?,?,?)",
            (str(chat_id), int(message_id), str(trigger_type), utc_now()),
        )
        return cur.rowcount > 0


def claim_response_cooldown(
    chat_id: str | int, agent_id: str, response_type: str, cooldown_seconds: int,
) -> bool:
    """Atomically rate-limit chat replies across every independent Telegram poller."""
    safe_seconds = max(0, min(int(cooldown_seconds), 86400))
    now = datetime.now(timezone.utc)
    now_text = now.isoformat(timespec="seconds")
    eligible_after = (now - timedelta(seconds=safe_seconds)).isoformat(timespec="seconds")
    with connection() as conn:
        cur = conn.execute(
            """INSERT INTO response_cooldowns(chat_id,agent_id,response_type,last_sent_at)
               VALUES(?,?,?,?)
               ON CONFLICT(chat_id,agent_id,response_type) DO UPDATE
               SET last_sent_at=excluded.last_sent_at
               WHERE response_cooldowns.last_sent_at <= ?""",
            (str(chat_id), str(agent_id), str(response_type), now_text, eligible_after),
        )
        return cur.rowcount > 0


def remember_agent_reply(agent_id: str, reply_text: str) -> None:
    """Retain recent bot wording for variety, independently of the user archive."""
    value = " ".join(str(reply_text or "").split()).strip()
    if not value or len(value) > 4096:
        return
    agent = get_agent(agent_id)
    kind = str((agent or {}).get("kind") or "").strip()
    if not kind:
        return
    normalized = re.sub(r"[^\w]+", " ", value.casefold(), flags=re.UNICODE).strip()
    if not normalized:
        return
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    with connection() as conn:
        conn.execute(
            """INSERT INTO agent_reply_memory(agent_kind,reply_hash,reply_text,last_used_at)
               VALUES(?,?,?,?)
               ON CONFLICT(agent_kind,reply_hash) DO UPDATE SET
                 reply_text=excluded.reply_text,last_used_at=excluded.last_used_at""",
            (kind, digest, value[:1000], utc_now()),
        )
        conn.execute(
            "DELETE FROM agent_reply_memory WHERE agent_kind=? AND rowid NOT IN "
            "(SELECT rowid FROM agent_reply_memory WHERE agent_kind=? ORDER BY last_used_at DESC LIMIT 160)",
            (kind, kind),
        )


def recent_agent_reply_texts(agent_kind: str, limit: int = 80) -> list[str]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT reply_text FROM agent_reply_memory WHERE agent_kind=? ORDER BY last_used_at DESC LIMIT ?",
            (str(agent_kind), max(1, min(int(limit), 200))),
        ).fetchall()
    return [str(row["reply_text"] or "") for row in rows]


def claim_club_result(fixture_key: str) -> bool:
    """Acquire a short lease for a result reaction, including retryable partial sends."""
    key = str(fixture_key or "")[:500]
    if not key:
        return False
    now = datetime.now(timezone.utc)
    now_text = now.isoformat(timespec="seconds")
    lease_text = (now + timedelta(minutes=3)).isoformat(timespec="seconds")
    with connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO club_match_reactions(fixture_key,created_at) VALUES(?,?)",
            (key, now_text),
        )
        cur = conn.execute(
            """UPDATE club_match_reactions SET lease_until=?
               WHERE fixture_key=? AND complete=0
                 AND (lease_until IS NULL OR lease_until < ?)""",
            (lease_text, key, now_text),
        )
        return cur.rowcount > 0


def club_result_delivery_state(fixture_key: str) -> dict[str, bool]:
    with connection() as conn:
        row = conn.execute(
            "SELECT winner_sent,loser_sent,complete FROM club_match_reactions WHERE fixture_key=?",
            (str(fixture_key or "")[:500],),
        ).fetchone()
    if not row:
        return {"winner_sent": False, "loser_sent": False, "complete": False}
    return {
        "winner_sent": bool(row["winner_sent"]),
        "loser_sent": bool(row["loser_sent"]),
        "complete": bool(row["complete"]),
    }


def mark_club_result_stage_sent(fixture_key: str, stage: str) -> None:
    columns = {"winner": "winner_sent", "loser": "loser_sent"}
    column = columns.get(str(stage))
    if not column:
        raise ValueError("Unknown club-result delivery stage")
    with connection() as conn:
        conn.execute(
            f"UPDATE club_match_reactions SET {column}=1 WHERE fixture_key=?",
            (str(fixture_key or "")[:500],),
        )


def finish_club_result(fixture_key: str) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE club_match_reactions SET complete=1,lease_until=NULL WHERE fixture_key=?",
            (str(fixture_key or "")[:500],),
        )


def release_club_result_lease(fixture_key: str) -> None:
    """Allow the next monitor pass to resume only the undelivered result post(s)."""
    with connection() as conn:
        conn.execute(
            "UPDATE club_match_reactions SET lease_until=NULL WHERE fixture_key=? AND complete=0",
            (str(fixture_key or "")[:500],),
        )

def recent_group_context(chat_id: str | int, limit: int = 12) -> list[dict[str, Any]]:
    """Return recent retained messages so specialist plugins can share group context."""
    target = str(chat_id).strip()
    safe_limit = max(1, min(int(limit), 30))
    with connection() as conn:
        rows = conn.execute(
            """SELECT direction,agent_id,sender_name,message_type,message_text,telegram_date
               FROM group_messages WHERE chat_id=? ORDER BY id DESC LIMIT ?""",
            (target, safe_limit),
        ).fetchall()
    return [dict(row) for row in reversed(rows)]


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
        self.agent_revisions: dict[str, str] = {}
        self._monitor_task: asyncio.Task | None = None
        self._club_results_task: asyncio.Task | None = None
        self._started = False
        self.poll_errors: dict[str, str] = {}
        self.last_poll_success: dict[str, str] = {}
        self.group_access: dict[str, str] = {}
        self._duplicate_token_warnings: set[tuple[str, str]] = set()

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        await self.sync()
        self._monitor_task = asyncio.create_task(self._monitor(), name="telegram-hub-monitor")
        self._club_results_task = asyncio.create_task(self._club_results_loop(), name="club-results-monitor")

    async def stop(self) -> None:
        self._started = False
        for background in (self._monitor_task, self._club_results_task):
            if background:
                background.cancel()
                await asyncio.gather(background, return_exceptions=True)
        self._monitor_task = None
        self._club_results_task = None
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        self.token_fingerprints.clear()
        self.agent_revisions.clear()
        self.poll_errors.clear()
        self._duplicate_token_warnings.clear()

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

    async def _club_results_loop(self) -> None:
        # Poll the verified results source independently of King messages so
        # completed matches trigger reactions even when the group is quiet.
        while self._started:
            try:
                group_id = str(db.get_setting("telegram_group_id", settings.telegram_group_id) or "").strip()
                if group_id:
                    await self.react_to_verified_club_results(group_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("Automatic club-result monitor failed")
                db.add_event(None, "club-rivalry", f"Result monitor will retry ({type(exc).__name__}).", "warning")
            await asyncio.sleep(15 * 60)

    async def sync(self) -> None:
        desired: dict[str, tuple[str, dict[str, Any], str]] = {}
        token_owners: dict[str, str] = {}
        duplicate_issues: set[tuple[str, str]] = set()
        for agent in db.list_agents():
            if not agent["enabled"] or not agent["token_enc"]:
                continue
            try:
                agent_class = get_agent_class(agent["kind"])
                plugin_revision = str(getattr(agent_class, "plugin_version", "0.0.0"))
            except ValueError:
                db.add_event(agent["id"], "telegram", f"Agent plugin '{agent['kind']}' is unavailable; bot polling is paused.", "warning")
                continue
            try:
                token = decrypt_secret(agent["token_enc"])
            except Exception as exc:
                db.add_event(agent["id"], "telegram", f"Bot token could not be decrypted: {type(exc).__name__}", "error")
                continue
            fingerprint = hashlib.sha256(token.encode("utf-8")).hexdigest()
            previous_owner = token_owners.get(fingerprint)
            if previous_owner:
                issue = (agent["id"], fingerprint)
                duplicate_issues.add(issue)
                if issue not in self._duplicate_token_warnings:
                    db.add_event(
                        agent["id"], "telegram",
                        f"Polling paused: this Telegram token is already assigned to agent '{previous_owner}'. Each agent needs its own bot token to avoid Telegram 409 polling conflicts.",
                        "warning",
                    )
                continue
            token_owners[fingerprint] = agent["id"]
            desired[agent["id"]] = (token, agent, plugin_revision)
        self._duplicate_token_warnings = duplicate_issues

        for agent_id in list(self.tasks):
            current = desired.get(agent_id)
            current_fingerprint = hashlib.sha256(current[0].encode("utf-8")).hexdigest() if current else ""
            current_revision = current[2] if current else ""
            if (
                current
                and self.token_fingerprints.get(agent_id) == current_fingerprint
                and self.agent_revisions.get(agent_id) == current_revision
            ):
                continue
            task = self.tasks.pop(agent_id)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.token_fingerprints.pop(agent_id, None)
            self.agent_revisions.pop(agent_id, None)
            self.poll_errors.pop(agent_id, None)

        for agent_id, (token, agent, plugin_revision) in desired.items():
            task = self.tasks.get(agent_id)
            if task and not task.done():
                continue
            self.token_fingerprints[agent_id] = hashlib.sha256(token.encode("utf-8")).hexdigest()
            self.agent_revisions[agent_id] = plugin_revision
            self.poll_errors.pop(agent_id, None)
            self.tasks[agent_id] = asyncio.create_task(
                self._poll_agent(agent_id, token, agent["name"], plugin_revision),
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
        return {
            "id": result.get("id"),
            "username": result.get("username"),
            "first_name": result.get("first_name"),
            "can_read_all_group_messages": result.get("can_read_all_group_messages"),
            "can_join_groups": result.get("can_join_groups"),
        }

    async def _check_group_access(self, client: httpx.AsyncClient, token: str, agent_id: str) -> None:
        """Check whether Telegram will deliver ordinary group messages to this bot."""
        try:
            group_id = resolve_group_chat_id()
            if not group_id:
                self.group_access[agent_id] = "no_group"
                return
            me_response = await client.get(f"https://api.telegram.org/bot{token}/getMe")
            me_payload = self._telegram_payload(me_response, token)
            me = me_payload.get("result") or {}
            can_read_all = me.get("can_read_all_group_messages") is True
            member_status = ""
            if me.get("id"):
                try:
                    member_response = await client.get(
                        f"https://api.telegram.org/bot{token}/getChatMember",
                        params={"chat_id": group_id, "user_id": me["id"]},
                    )
                    member_payload = self._telegram_payload(member_response, token)
                    member = member_payload.get("result") or {}
                    member_status = str(member.get("status") or "")
                    if member_status in {"left", "kicked"} or (member_status == "restricted" and member.get("is_member") is False):
                        self.group_access[agent_id] = "not_in_group"
                        return
                    if member_status in {"administrator", "creator"}:
                        self.group_access[agent_id] = "admin"
                        return
                    if member_status == "member" or (member_status == "restricted" and member.get("is_member") is True):
                        self.group_access[agent_id] = "all_messages" if can_read_all else "send_only"
                        return
                except Exception:
                    # Telegram may limit getChatMember for non-admin bots.
                    # The getMe privacy capability still provides useful data.
                    pass
            if can_read_all:
                self.group_access[agent_id] = "all_messages"
                return
            self.group_access[agent_id] = "privacy_mode"
            if agent_id == "community":
                db.add_event(
                    agent_id, "telegram",
                    "Community President is not yet able to hear ordinary group messages. Make this bot a group admin or disable its Group Privacy, then remove and re-add it. Other bots can be send-only.",
                    "warning",
                )
        except Exception as exc:
            self.group_access[agent_id] = "unknown"
            db.add_event(agent_id, "telegram", f"Could not verify group-message access ({type(exc).__name__}).", "warning")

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

    async def send_message(
        self, agent_id: str, chat_id: str | int, text: str, reply_to: int | None = None,
        *, allow_peer_reaction: bool = True,
    ) -> int | None:
        agent = db.get_agent(agent_id)
        if not agent or not agent["token_enc"]:
            raise RuntimeError("This agent has no Telegram bot token configured.")
        token = decrypt_secret(agent["token_enc"])
        chunks = self._split_telegram_text(text)
        if not chunks:
            raise RuntimeError("There is no message text to send.")
        last_message_id: int | None = None
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                for index, chunk in enumerate(chunks):
                    payload: dict[str, Any] = {"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True}
                    if reply_to and index == 0:
                        payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
                    response = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)
                    telegram_result = self._telegram_payload(response, token).get("result") or {}
                    if telegram_result.get("message_id") is not None:
                        last_message_id = int(telegram_result["message_id"])
                    db.record_group_message(
                        chat_id=chat_id, message_id=telegram_result.get("message_id"), direction="outgoing",
                        agent_id=agent_id, sender_id=(telegram_result.get("from") or {}).get("id"),
                        sender_name=agent.get("name", "XROB bot"),
                        sender_username=agent.get("telegram_username") or "", message_type="text",
                        message_text=chunk, telegram_date=telegram_result.get("date"),
                    )
        except httpx.HTTPError as exc:
            # Never persist raw request URLs: they contain the bot token.
            raise RuntimeError(f"Telegram network request failed ({type(exc).__name__}).") from None
        # Keep a small per-agent wording memory even when the optional group
        # archive is disabled; agents use it to avoid repeating stock phrases.
        try:
            db.remember_agent_reply(agent_id, text)
        except Exception as exc:
            db.add_event(agent_id, "conversation", f"Reply-variation memory could not be updated ({type(exc).__name__}).", "warning")
        if allow_peer_reaction and last_message_id is not None and str(chat_id) == str(db.get_setting("telegram_group_id", settings.telegram_group_id) or ""):
            await self.react_to_peer_message(agent_id, chat_id, last_message_id, text)
        return last_message_id

    async def react_to_peer_message(self, source_agent_id: str, chat_id: str | int, message_id: int, text: str) -> None:
        """Let relevant agents react once to a peer post without recursive reply chains."""
        source = db.get_agent(source_agent_id)
        if not source:
            return
        source_kind = source.get("kind")
        target_kind = {"barca_fan": "madrid_fan", "madrid_fan": "barca_fan"}.get(source_kind)
        if not target_kind or "your majesty" in str(text).casefold():
            return
        if not any(term in str(text).casefold() for term in ("barça", "barca", "barcelona", "madrid", "clásico", "clasico", "match", "football", "trophy")):
            return
        target = next((x for x in db.list_agents() if x.get("kind") == target_kind and x.get("enabled") and x.get("token_enc")), None)
        if (
            not target
            or not claim_group_trigger(chat_id, message_id, f"peer-reaction-{target_kind}")
            or not claim_response_cooldown(chat_id, target["id"], "peer-reaction", 240)
        ):
            return
        try:
            responder = create_agent(target_kind, target.get("config") or {})
            responder.sender = {"is_bot": True, "id": source_agent_id, "first_name": source.get("name", "Rival fan")}
            reaction_method = getattr(responder, "react_to_peer_message", None)
            response = reaction_method(text, message_id) if callable(reaction_method) else ""
            if response:
                await self.send_message(target["id"], chat_id, response, message_id, allow_peer_reaction=False)
                db.add_event(target["id"], "peer-chat", f"Reacted once to {source.get('name', source_agent_id)} without opening a reply loop.")
        except Exception as exc:
            db.add_event(target["id"], "peer-chat", f"Peer reaction failed ({type(exc).__name__}).", "warning")

    async def send_agent_report(
        self, agent_id: str, chat_id: str | int, text: str, specialist: BaseAgent | None = None,
        reply_to: int | None = None,
    ) -> int:
        """Deliver a specialist report. Football Pro can replace text with one composed match card."""
        if specialist and callable(getattr(specialist, "telegram_report_card", None)):
            try:
                card = await specialist.telegram_report_card()
            except Exception as exc:
                card = None
                db.add_event(agent_id, "media", f"Match-card rendering failed ({type(exc).__name__}); using text-only delivery.", "warning")
            if card:
                agent = db.get_agent(agent_id)
                if not agent or not agent.get("token_enc"):
                    raise RuntimeError("This agent has no Telegram bot token configured.")
                token = decrypt_secret(agent["token_enc"])
                caption_builder = getattr(specialist, "telegram_report_caption", None)
                caption = caption_builder() if callable(caption_builder) else ""
                data: dict[str, str] = {"chat_id": str(chat_id), "caption": str(caption or "")[:1024]}
                if reply_to:
                    data["reply_parameters"] = json.dumps({"message_id": reply_to, "allow_sending_without_reply": True})
                try:
                    async with httpx.AsyncClient(timeout=30) as client:
                        response = await client.post(
                            f"https://api.telegram.org/bot{token}/sendPhoto",
                            data=data,
                            files={"photo": ("football-pro-matchday.png", card, "image/png")},
                        )
                        telegram_result = self._telegram_payload(response, token).get("result") or {}
                    db.record_group_message(
                        chat_id=chat_id, message_id=telegram_result.get("message_id"), direction="outgoing",
                        agent_id=agent_id, sender_id=(telegram_result.get("from") or {}).get("id"),
                        sender_name=agent.get("name", "Football Pro"),
                        sender_username=agent.get("telegram_username") or "", message_type="photo",
                        message_text=(str(caption or "") + " [Football Pro match card]").strip(),
                        telegram_date=telegram_result.get("date"),
                    )
                    db.add_event(agent_id, "media", "Delivered one combined Football Pro match card with each club crest beside its team name.")
                    return 1
                except RuntimeError as exc:
                    # A clear Telegram API rejection (not a timeout) may be recoverable as text.
                    if not str(exc).startswith("Telegram API error 400:"):
                        raise
                    db.add_event(agent_id, "media", "Telegram rejected the match card; sent the fixture report as text instead.", "warning")
                except httpx.HTTPError as exc:
                    # A timeout is ambiguous: do not send a second message that could duplicate a successful upload.
                    raise RuntimeError(f"Telegram match-card upload failed ({type(exc).__name__}).") from None
        await self.send_message(agent_id, chat_id, text, reply_to)
        return 0

    async def _poll_agent(self, agent_id: str, token: str, agent_name: str, agent_version: str = "0.0.0") -> None:
        offset = (db.get_agent(agent_id) or {}).get("poll_offset", 0)
        db.add_event(agent_id, "telegram", f"Polling started for {agent_name}.")
        timeout = httpx.Timeout(connect=10, read=40, write=15, pool=10)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                await self._check_group_access(client, token, agent_id)
                # Do not consume Telegram updates until the app/plugin revision's
                # one-time backlog reset has succeeded. Otherwise a stale command
                # could be processed by the newly installed code.
                while self._started:
                    try:
                        await self._prepare_polling(client, token, agent_id, agent_version)
                        self.poll_errors.pop(agent_id, None)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                        self.poll_errors[agent_id] = f"Could not prepare Telegram long polling: {safe_error}"[:400]
                        db.add_event(
                            agent_id, "telegram",
                            f"Polling is paused until stale-update cleanup succeeds ({safe_error}); retrying.",
                            "warning",
                        )
                        await asyncio.sleep(20)
                if not self._started:
                    return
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


    async def _prepare_polling(
        self, client: httpx.AsyncClient, token: str, agent_id: str, agent_version: str = "0.0.0",
    ) -> None:
        """Discard queued updates once per app or individual plugin revision.

        Normal restarts preserve pending messages. A new app or bot-plugin
        revision drops old queued commands so the prior version cannot reply.
        """
        reset_key = f"telegram_backlog_reset_{agent_id}"
        revision_marker = f"{APP_VERSION}:{agent_version}" if agent_version and agent_version != "0.0.0" else APP_VERSION
        drop_pending = bool(APP_VERSION and db.get_setting(reset_key, "") != revision_marker)
        response = await client.post(
            f"https://api.telegram.org/bot{token}/deleteWebhook",
            json={"drop_pending_updates": drop_pending},
        )
        self._telegram_payload(response, token)
        if drop_pending:
            db.set_setting(reset_key, revision_marker)
            db.add_event(agent_id, "telegram", f"Discarded queued Telegram updates once for app/plugin revision {revision_marker}; future restarts preserve pending messages.")

    @staticmethod
    def _command_menu(commands: list[dict[str, str]]) -> list[dict[str, str]]:
        menu = list(commands or [])
        existing = {str(item.get("command", "")).casefold() for item in menu}
        for item in (
            {"command": "whoami", "description": "Show your Telegram user ID"},
            {"command": "king", "description": "Greet the community King"},
        ):
            if item["command"] not in existing:
                menu.append(item)
        return menu[:100]

    async def _set_command_menu(self, client: httpx.AsyncClient, token: str, agent_id: str) -> None:
        agent = db.get_agent(agent_id)
        if not agent:
            return
        try:
            response = await client.post(
                f"https://api.telegram.org/bot{token}/setMyCommands",
                json={"commands": self._command_menu(get_agent_class(agent["kind"]).telegram_commands)},
            )
            self._telegram_payload(response, token)
        except Exception as exc:
            safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            db.add_event(agent_id, "telegram", f"Could not configure Telegram command menu: {safe_error}", "warning")

    async def _manual_debate_context(self) -> dict[str, Any]:
        """Load each club's latest verified completed result plus any next Clásico fixture."""
        result: dict[str, Any] = {"barcelona": None, "real_madrid": None, "upcoming_fixture": None}
        try:
            FootballAgent = get_agent_class("football")
            football = next((item for item in db.list_agents() if item.get("kind") == "football"), None)
            config = (football or {}).get("config") or {}
            timezone_name = str(
                config.get("timezone")
                or db.get_setting("timezone", settings.timezone)
                or settings.timezone
            )
            today = datetime.now(ZoneInfo(timezone_name)).date()
            worker = FootballAgent(config or FootballAgent.default_config(timezone_name))
            # One feed read covers the previous 30 days and the next 7 days.
            matches = await worker._fixtures_for_range(today - timedelta(days=30), 38)
            latest: dict[str, tuple[date, dict[str, str]]] = {}
            for raw in matches:
                if not isinstance(raw, dict):
                    continue
                try:
                    match_day = datetime.fromisoformat(str(raw.get("date") or "")).date()
                except (TypeError, ValueError):
                    continue
                home = str(raw.get("home") or "").strip()
                away = str(raw.get("away") or "").strip()
                if not home or not away:
                    continue
                home_key = home.casefold()
                away_key = away.casefold()
                is_barca = lambda name: any(term in name for term in ("barcelona", "barça", "barca"))
                is_madrid = lambda name: "real madrid" in name
                score = str(raw.get("score") or "").strip()
                if score:
                    score_match = re.fullmatch(r"\s*(\d+)\s*[-–:]\s*(\d+)\s*", score)
                    if not score_match or match_day > today:
                        continue
                    home_goals, away_goals = int(score_match.group(1)), int(score_match.group(2))
                    for team, found in (
                        ("barcelona", is_barca(home_key) or is_barca(away_key)),
                        ("real_madrid", is_madrid(home_key) or is_madrid(away_key)),
                    ):
                        if not found:
                            continue
                        team_is_home = is_barca(home_key) if team == "barcelona" else is_madrid(home_key)
                        goals_for, goals_against = (home_goals, away_goals) if team_is_home else (away_goals, home_goals)
                        opponent = away if team_is_home else home
                        outcome = "win" if goals_for > goals_against else "loss" if goals_for < goals_against else "draw"
                        candidate = {
                            "date": match_day.isoformat(), "opponent": opponent,
                            "home": home, "away": away, "score": f"{home_goals}-{away_goals}",
                            "goals_for": str(goals_for), "goals_against": str(goals_against),
                            "outcome": outcome, "league": str(raw.get("league") or "Football")[:80],
                        }
                        if team not in latest or match_day >= latest[team][0]:
                            latest[team] = (match_day, candidate)
                elif today <= match_day <= today + timedelta(days=7):
                    if (is_barca(home_key) and is_madrid(away_key)) or (is_madrid(home_key) and is_barca(away_key)):
                        candidate = {
                            "date": match_day.isoformat(), "home": home, "away": away,
                            "league": str(raw.get("league") or "Football")[:80], "score": "",
                        }
                        existing = result.get("upcoming_fixture")
                        if not existing or match_day < datetime.fromisoformat(existing["date"]).date():
                            result["upcoming_fixture"] = candidate
            result["barcelona"] = latest.get("barcelona", (None, None))[1]
            result["real_madrid"] = latest.get("real_madrid", (None, None))[1]
        except Exception as exc:
            db.add_event(
                None, "club-rivalry",
                f"Manual debate could not load recent result context ({type(exc).__name__}); starting without current-form claims.",
                "warning",
            )
        try:
            result["news_headlines"] = relevant_clasico_headlines(await fetch_football_headlines())
        except Exception as exc:
            result["news_headlines"] = []
            db.add_event(None, "club-rivalry", f"Football news context unavailable ({type(exc).__name__}); debate will use match data only.", "warning")
        return result

    async def _manual_debate_fixture(self) -> dict[str, str] | None:
        """Compatibility helper returning only the next listed El Clásico fixture."""
        context = await self._manual_debate_context()
        return context.get("upcoming_fixture")

    async def start_manual_debate(
        self, request_agent_id: str, chat_id: str | int, message_id: int | None,
    ) -> None:
        """Run a short, result-aware, owner-triggered exchange between the two fan identities."""
        if not claim_group_trigger(chat_id, message_id, "manual-barca-madrid-debate"):
            return

        configured = {
            item.get("kind"): item
            for item in db.list_agents()
            if item.get("enabled") and item.get("token_enc")
        }
        barca = configured.get("barca_fan")
        madrid = configured.get("madrid_fan")
        if not barca or not madrid:
            missing = []
            if not barca:
                missing.append("Barça Fan")
            if not madrid:
                missing.append("Real Madrid Fan")
            note = (
                "⚠️ I can't start the debate yet. Connect a Telegram token and enable both fan bots: "
                + " and ".join(missing)
                + ". Their bots must also be members of this group and allowed to send messages."
            )
            try:
                await self.send_message(request_agent_id, chat_id, note, message_id, allow_peer_reaction=False)
            except Exception as exc:
                db.add_event(request_agent_id, "club-rivalry", f"Could not report missing fan setup ({type(exc).__name__}).", "warning")
            db.add_event(None, "club-rivalry", "Manual debate was not started because both enabled fan bot tokens are required.", "warning")
            return

        if not claim_response_cooldown(chat_id, "community", "manual-debate-start", 300):
            if claim_response_cooldown(chat_id, "community", "manual-debate-cooldown-notice", 120):
                try:
                    await self.send_message(
                        request_agent_id, chat_id,
                        "😄 We just had a debate. Give the fans a few minutes to cool off, then call them back with /debate.",
                        message_id, allow_peer_reaction=False,
                    )
                except Exception as exc:
                    db.add_event(request_agent_id, "club-rivalry", f"Could not send debate cooldown notice ({type(exc).__name__}).", "warning")
            db.add_event(None, "club-rivalry", "A repeated /debate request was suppressed by the five-minute group cooldown.", "info")
            return

        context = await self._manual_debate_context()
        barca_result = context.get("barcelona")
        madrid_result = context.get("real_madrid")
        fixture = context.get("upcoming_fixture")

        def result_label(club: str, latest: dict[str, str] | None) -> str:
            if not latest:
                return f"{club}: no verified result found in the selected competitions in the last 30 days"
            date_label = datetime.fromisoformat(latest["date"]).strftime("%d %b")
            oriented_score = f"{latest.get('goals_for', '?')}-{latest.get('goals_against', '?')}"
            return f"{club} {oriented_score} {latest['opponent']} ({date_label}; {latest['outcome']})"

        if barca_result or madrid_result:
            topic = "who is handling the pressure better after the latest results?"
        else:
            topic = "style, results and which team handles the big moments better"
        header_lines = [
            "🔥 Barça vs Real Madrid — fan debate",
            result_label("Barcelona", barca_result),
            result_label("Real Madrid", madrid_result),
        ]
        if fixture:
            fixture_day = datetime.fromisoformat(fixture["date"]).strftime("%d %b")
            header_lines.append(f"Next listed Clásico: {fixture['home']} vs {fixture['away']} · {fixture_day}")
        news_headlines = context.get("news_headlines") or []
        if news_headlines:
            news_item = news_headlines[0]
            headline = " ".join(str(news_item.get("title") or "").split()[:20])
            published_raw = str(news_item.get("published_at") or "")
            published_label = ""
            try:
                published_label = datetime.fromisoformat(published_raw).strftime("%d %b")
            except ValueError:
                pass
            if headline:
                date_note = f" · {published_label}" if published_label else ""
                header_lines.append(f"📰 BBC Sport{date_note}: {headline}")
                if news_item.get("link"):
                    header_lines.append(f"Source: {news_item['link']}")
        header_lines.append("Two fans, three turns each. Short replies, real football banter.")
        header = "\n".join(header_lines)
        header_message_id: int | None = None
        try:
            header_message_id = await self.send_message(
                request_agent_id, chat_id, header, message_id, allow_peer_reaction=False,
            )
        except Exception as exc:
            db.add_event(request_agent_id, "club-rivalry", f"Debate header delivery failed ({type(exc).__name__}); continuing with the fan posts.", "warning")

        try:
            barca_agent = create_agent("barca_fan", barca.get("config") or {})
            madrid_agent = create_agent("madrid_fan", madrid.get("config") or {})
        except Exception as exc:
            db.add_event(None, "club-rivalry", f"Could not prepare both debate agents ({type(exc).__name__}).", "error")
            return

        delivered = 0
        failed = 0
        previous_line = ""
        for turn in range(3):
            for target, specialist, team_result in (
                (barca, barca_agent, barca_result),
                (madrid, madrid_agent, madrid_result),
            ):
                try:
                    opponent_result = madrid_result if target.get("kind") == "barca_fan" else barca_result
                    news_for_turn = ""
                    if turn == 2 and news_headlines:
                        headline_index = 0 if target.get("kind") == "barca_fan" else 1
                        if headline_index < len(news_headlines):
                            news_for_turn = str(news_headlines[headline_index].get("title") or "")
                    line = specialist.debate_statement(
                        turn, topic, int(message_id or 1), previous_line,
                        match_context=team_result, opponent_context=opponent_result,
                        news_headline=news_for_turn,
                    )
                    if not isinstance(line, str) or not line.strip():
                        raise RuntimeError("Fan agent returned an empty debate line")
                    await self.send_message(
                        target["id"], chat_id, line.strip()[:650],
                        header_message_id or message_id,
                        allow_peer_reaction=False,
                    )
                    delivered += 1
                    previous_line = line
                except Exception as exc:
                    failed += 1
                    db.add_event(
                        target.get("id"), "club-rivalry",
                        f"Manual debate post failed ({type(exc).__name__}); the other fan turns will continue.",
                        "warning",
                    )
                await asyncio.sleep(1.0)

        db.add_event(
            None, "club-rivalry",
            f"Manual Barça vs Real debate completed: {delivered}/6 fan posts delivered, {failed} failed."
            + (" Latest completed results were included." if barca_result or madrid_result else " No recent verified results were available; current-form claims were avoided."),
            "warning" if failed else "info",
        )

    async def react_to_verified_club_results(self, chat_id: str | int) -> None:
        """Publish one automatic, playful reaction to verified completed Barça/Real results."""
        try:
            FootballAgent = get_agent_class("football")
            football = next((x for x in db.list_agents() if x.get("kind") == "football" and x.get("enabled") and x.get("token_enc")), None)
            if not football:
                return
            from datetime import date, timedelta
            from zoneinfo import ZoneInfo
            tz = str(football.get("config", {}).get("timezone") or db.get_setting("timezone", settings.timezone))
            today = datetime.now(ZoneInfo(tz)).date()
            worker = FootballAgent(football.get("config") or {})
            matches = await worker._fixtures_for_range(today - timedelta(days=2), 3)
        except Exception as exc:
            db.add_event(None, "club-rivalry", f"Could not check verified club results ({type(exc).__name__}).", "warning")
            return
        barca_names = ("barcelona", "barça", "barca")
        madrid_names = ("real madrid",)
        for match in matches:
            home = str(match.get("home") or "")
            away = str(match.get("away") or "")
            score = str(match.get("score") or "").strip()
            home_is_barca = any(x in home.casefold() for x in barca_names)
            away_is_barca = any(x in away.casefold() for x in barca_names)
            home_is_madrid = any(x in home.casefold() for x in madrid_names)
            away_is_madrid = any(x in away.casefold() for x in madrid_names)
            if not score or not (home_is_barca or away_is_barca or home_is_madrid or away_is_madrid):
                continue
            try:
                left, right = [int(x.strip()) for x in re.split(r"[-–:]", score, maxsplit=1)]
            except (ValueError, TypeError):
                continue
            barca = next((x for x in db.list_agents() if x.get("kind") == "barca_fan" and x.get("enabled") and x.get("token_enc")), None)
            madrid = next((x for x in db.list_agents() if x.get("kind") == "madrid_fan" and x.get("enabled") and x.get("token_enc")), None)
            if not barca or not madrid:
                continue
            key = "|".join((str(match.get("date") or ""), home.casefold(), away.casefold(), score))
            if not db.claim_club_result(key):
                continue
            if home_is_barca and away_is_madrid:
                barca_goals, madrid_goals = left, right
            elif home_is_madrid and away_is_barca:
                barca_goals, madrid_goals = right, left
            elif home_is_barca or away_is_barca:
                barca_goals = left if home_is_barca else right
                madrid_goals = -1
            else:
                madrid_goals = left if home_is_madrid else right
                barca_goals = -1
            barca_won = barca_goals >= 0 and barca_goals > (madrid_goals if madrid_goals >= 0 else (right if home_is_barca else left))
            madrid_won = madrid_goals >= 0 and madrid_goals > (barca_goals if barca_goals >= 0 else (right if home_is_madrid else left))
            if barca_won:
                winner, loser = "barca_fan", "madrid_fan"
                lines = ("🔵🔴 FULL-TIME! Barça got the result. Madrid, enjoy the view from behind us. Visca el Barça!", "⚪ Fair enough, they won this one. But one result doesn't change who we are. We'll be back — Hala Madrid.")
            elif madrid_won:
                winner, loser = "madrid_fan", "barca_fan"
                lines = ("⚪ Another night, another reminder: Madrid know how to finish the job. Hala Madrid!", "🔵🔴 Take your victory lap. We know our standards, and we'll answer on the pitch next time.")
            else:
                winner, loser = "barca_fan", "madrid_fan"
                lines = ("🔵🔴 A draw? We'll take the footballing argument — there was plenty of Barça quality out there.", "⚪ A point each, but Madrid fans know how to turn the next chapter. No victory parade for you today.")

            delivery = db.club_result_delivery_state(key)
            try:
                if not delivery["winner_sent"]:
                    await self.send_message(
                        winner, chat_id,
                        f"🏁 Verified full-time: {home} {score} {away}\n{lines[0]}",
                        allow_peer_reaction=False,
                    )
                    db.mark_club_result_stage_sent(key, "winner")
                await asyncio.sleep(1)
                if not delivery["loser_sent"]:
                    await self.send_message(loser, chat_id, lines[1], allow_peer_reaction=False)
                    db.mark_club_result_stage_sent(key, "loser")
                db.finish_club_result(key)
                db.add_event(None, "club-rivalry", f"Automatic fan reactions sent for {home} {score} {away}.")
            except Exception as exc:
                db.release_club_result_lease(key)
                db.add_event(
                    None, "club-rivalry",
                    f"Automatic reaction for {home} {score} {away} was incomplete ({type(exc).__name__}); the next monitor pass will resume missing posts.",
                    "warning",
                )

    @staticmethod
    def _is_simple_greeting(text: str) -> bool:
        """Recognize standalone greetings only; do not mistake a real request for hello."""
        value = re.sub(r"[\W_]+", " ", str(text or "").casefold(), flags=re.UNICODE).strip()
        return value in {
            "hi", "hello", "hey", "hiya", "yo", "sup", "morning", "good morning",
            "good afternoon", "good evening", "whats up", "what s up", "salam",
            "assalamu alaikum", "salaam", "hey everyone", "hello everyone", "hey team",
            "hello team", "good morning guys", "morning everyone", "salam everyone",
        }

    @staticmethod
    def _is_simple_thanks(text: str) -> bool:
        value = re.sub(r"[\W_]+", " ", str(text or "").casefold(), flags=re.UNICODE).strip()
        return value in {"thanks", "thank you", "thx", "cheers"}

    async def route_owner_message(self, chat_id: str | int, message_id: int | None, text: str, sender: dict[str, Any]) -> None:
        """Route owner messages once, with one relevant reply and no generic chatter."""
        if not claim_group_trigger(chat_id, message_id, "owner-natural-route"):
            return

        if self._is_simple_greeting(text):
            available = [item for item in db.list_agents() if item.get("enabled") and item.get("token_enc")]
            community = next((item for item in available if item.get("kind") == "community"), None)
            greeter = community or next((
                item for item in available if item.get("kind") in {"football", "weather", "solar"}
            ), None)
            if not greeter:
                db.add_event("community", "recognition", "Recognized a King greeting, but no enabled Telegram bot is available to reply.", "warning")
                return
            if not claim_response_cooldown(chat_id, "community", "owner-greeting", 45):
                return
            first_name = str((sender or {}).get("first_name") or "").strip().split(" ", 1)[0]
            name_prefix = f"{first_name}, " if first_name else ""
            greetings = (
                f"👑 Welcome back, {name_prefix}Your Majesty. Good to see you — what shall we tackle?",
                f"At your service, {name_prefix}My King 👑 What's first on the agenda?",
                f"Your Majesty {first_name}! The community is here. What do you need today?" if first_name else "Your Majesty! The community is here. What do you need today?",
                f"👑 My King {first_name}, I'm here. Shall we get something done or just have a chat?" if first_name else "👑 My King, I'm here. Shall we get something done or just have a chat?",
                f"Welcome back, {name_prefix}Your Majesty 😄 The specialists are ready when you are.",
            )
            try:
                greeter_agent = create_agent("community", community.get("config") if community else {})
                greeting = greeter_agent.choose_fresh_reply(greetings, int(message_id or 0))
            except Exception:
                greeting = greetings[int(message_id or 0) % len(greetings)]
            try:
                await self.send_message(greeter["id"], chat_id, greeting, message_id, allow_peer_reaction=False)
                db.add_event(greeter["id"], "recognition", "Replied once to a standalone King greeting.")
            except Exception as exc:
                db.add_event(greeter["id"], "routing", f"Greeting delivery failed ({type(exc).__name__}).", "warning")
            return

        if self._is_simple_thanks(text):
            community = db.get_agent("community")
            greeter = community if community and community.get("enabled") and community.get("token_enc") else None
            if greeter and claim_response_cooldown(chat_id, "community", "owner-thanks", 45):
                try:
                    await self.send_message(greeter["id"], chat_id, "Anytime 😄", message_id, allow_peer_reaction=False)
                except Exception as exc:
                    db.add_event("community", "routing", f"President thank-you reply failed ({type(exc).__name__}).", "warning")
            return

        matches: list[tuple[int, dict[str, Any], str, str]] = []
        for item in db.list_agents():
            if not item.get("enabled") or not item.get("token_enc") or item.get("kind") == "community":
                continue
            try:
                cls = get_agent_class(item["kind"])
            except ValueError:
                continue
            command, argument, _ = self._parse_message(text, item.get("telegram_username") or "", item["kind"])
            if command:
                lowered = text.casefold()
                if item["kind"] == "weather":
                    if "tomorrow" in lowered:
                        command = "tomorrow"
                    elif "rain" in lowered or "umbrella" in lowered:
                        command = "rain"
                    elif "uv" in lowered:
                        command = "uv"
                    elif "forecast" in lowered or "next few days" in lowered:
                        command = "forecast"
                score = max((len(str(term)) for term in cls.natural_language_triggers if self._contains_trigger(lowered, str(term))), default=1)
                mentions_barca = any(self._contains_trigger(lowered, term) for term in ("barcelona", "barça", "barca"))
                mentions_madrid = any(self._contains_trigger(lowered, term) for term in ("real madrid", "madrid", "madridista"))
                if mentions_barca != mentions_madrid:
                    if item["kind"] == "barca_fan":
                        score += 100 if mentions_barca else -100
                    elif item["kind"] == "madrid_fan":
                        score += 100 if mentions_madrid else -100
                matches.append((score, item, command, argument))

        if not matches:
            # Keep useful diagnostics without turning ordinary chat into an
            # event-log flood. A sample is retained at most once per group
            # every three minutes; the group archive still stores each message.
            if claim_response_cooldown(chat_id, "community", "unrecognized-message-log", 180):
                db.add_event("community", "unrecognized", f"Unrecognized King message (no automatic reply to avoid group spam): {text[:500]}", "warning")
            return

        # Stable priority means a clear direct match goes to one bot, not a chorus.
        matches.sort(key=lambda entry: entry[0], reverse=True)
        _, item, command, argument = matches[0]
        if not claim_response_cooldown(chat_id, item["id"], "natural-language", 8):
            return
        try:
            response, specialist = await self._dispatch(item, command, argument, chat_id, sender)
            if response:
                await self.send_agent_report(item["id"], chat_id, response, specialist, message_id)
        except Exception as exc:
            db.add_event(item["id"], "routing", f"Natural-language specialist reply failed ({type(exc).__name__}).", "warning")

    async def _handle_update(self, agent_id: str, token: str, update: dict[str, Any]) -> None:
        message = update.get("message")
        if not message or not isinstance(message, dict):
            return
        text = str(message.get("text") or message.get("caption") or "").strip()
        sender = message.get("from") or {}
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

        is_group = chat_type in {"group", "supergroup"}
        configured_group = str(db.get_setting("telegram_group_id", settings.telegram_group_id) or "").strip()
        owner_id = str(db.get_setting("owner_user_id", "") or "").strip()
        sender_id = str(sender.get("id", "") or "").strip()
        # This deployment is a single-human, bot-only group. Bootstrap the first
        # human speaker as King and bind this group, avoiding an unconfigured
        # identity that silently ignores the first "hey".
        if is_group and text and sender.get("is_bot") is not True and (not owner_id or not configured_group):
            previous_owner, previous_group = db.claim_first_human_owner(chat_id, sender)
            owner_id = previous_owner
            configured_group = previous_group
            if owner_id == sender_id:
                db.add_event(None, "settings", "The first human group member was recognized as King and the community group was linked.")

        if is_group and sender.get("is_bot") is not True:
            media_keys = ("photo", "video", "voice", "video_note", "document", "sticker", "animation", "audio", "location", "contact", "poll", "venue")
            message_type = next((key for key in media_keys if message.get(key)), "text" if text else "service")
            display_name = " ".join(str(sender.get(key) or "").strip() for key in ("first_name", "last_name")).strip()
            db.record_group_message(
                chat_id=chat_id, message_id=message_id, direction="incoming", agent_id=None,
                sender_id=sender_id, sender_name=display_name or str(sender.get("username") or "Group member"),
                sender_username=str(sender.get("username") or ""), message_type=message_type,
                message_text=text or (f"[{message_type}]" if message_type != "service" else "[group service event]"),
                telegram_date=message.get("date"),
            )

        # Service messages can be delivered to every bot poller. Welcome real
        # people once, ignore bot joins, then stop: never route empty service
        # updates as if the group owner had sent a chat message.
        joined = message.get("new_chat_members") or []
        if (
            agent.get("kind") == "community"
            and chat_type in {"group", "supergroup"}
            and joined
            and claim_group_trigger(chat_id, int(message_id) if message_id is not None else None, "community-member-welcome")
        ):
            try:
                president = create_agent("community", agent["config"])
                welcome = president.welcome_members(joined)
                if welcome:
                    await self.send_message(agent_id, chat_id, welcome, allow_peer_reaction=False)
                    db.add_event(agent_id, "community", f"Welcomed {len(welcome.splitlines())} new human group member(s).")
            except Exception as exc:
                db.add_event(agent_id, "community", f"Could not welcome new members ({type(exc).__name__}).", "warning")
        if sender.get("is_bot") or not text:
            return

        me = str(agent.get("telegram_username") or "").lstrip("@").casefold()
        parsed_target = self._command_target(text)
        if parsed_target and parsed_target[1] and parsed_target[1] != me:
            # A command explicitly addressed to another bot belongs only to it.
            return
        command, argument, addressed = self._parse_message(text, me, agent["kind"])
        king_speaking = bool(
            is_group and configured_group and str(chat_id).strip() == configured_group
            and owner_id and sender_id and secrets.compare_digest(owner_id, sender_id)
        )

        if is_group and text.startswith("/") and parsed_target and parsed_target[1] is None:
            if self._unaddressed_command_owner(command) != agent_id:
                return

        # Only plain human text can trigger a greeting or natural-language route.
        # Slash commands and Telegram service events never enter this path.
        is_plain_chat = bool(text and not text.lstrip().startswith("/"))
        if king_speaking and is_plain_chat:
            self.group_access[agent_id] = "observed"
            await self.route_owner_message(chat_id, int(message_id) if message_id else None, text, sender)
            return

        # /debate is centrally coordinated, but only one fan poller owns a bare
        # command; an explicitly addressed command is handled by its target bot.
        if command == "debate":
            if king_speaking:
                await self.start_manual_debate(
                    agent_id, chat_id, int(message_id) if message_id is not None else None,
                )
            elif claim_group_trigger(chat_id, message_id, "manual-barca-madrid-debate-denied"):
                reason = (
                    "🔐 Only the configured King can start the fan debate in the linked community group."
                    if is_group and configured_group and str(chat_id).strip() == configured_group
                    else "ℹ️ Start /debate in the linked XROB Community group, using the configured King account."
                )
                try:
                    await self.send_message(agent_id, chat_id, reason, int(message_id) if message_id is not None else None, allow_peer_reaction=False)
                except Exception as exc:
                    db.add_event(agent_id, "club-rivalry", f"Could not send /debate access guidance ({type(exc).__name__}).", "warning")
            return

        if is_group and not addressed and not text.startswith("/"):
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

        # /banter is a deliberate one-shot prompt. Keep a short shared cooldown
        # across every poller so repeated taps cannot produce the same fan line.
        if command == "banter" and not claim_response_cooldown(chat_id, agent_id, "manual-banter", 45):
            return

        specialist: BaseAgent | None = None
        try:
            response, specialist = await self._dispatch(agent, command, argument, chat_id, message.get("from") or {})
        except Exception as exc:
            log.exception("Command %s failed for agent %s", command, agent_id)
            db.add_event(agent_id, "telegram", f"Command {command} failed: {type(exc).__name__}", "error")
            response = "Sorry, I couldn't do that just now. Please try again in a moment."
        if response:
            try:
                await self.send_agent_report(agent_id, chat_id, response, specialist, int(message_id) if message_id else None)
                db.add_event(agent_id, "telegram", f"Replied to {command} in {chat_type}.")
            except Exception as exc:
                db.add_event(agent_id, "telegram", f"Could not send reply: {exc}", "error")

    @staticmethod
    def _command_target(text: str) -> tuple[str, str | None] | None:
        """Return (command, target username) for a Telegram slash command."""
        value = str(text or "").strip()
        if not value.startswith("/"):
            return None
        first = value.split(None, 1)[0][1:]
        if not first:
            return None
        command, separator, target = first.partition("@")
        return command.casefold(), target.casefold() if separator and target else None

    def _unaddressed_command_owner(self, command: str) -> str | None:
        """Choose exactly one configured agent for a bare group command."""
        available = [
            item for item in db.list_agents()
            if item.get("enabled") and item.get("token_enc")
        ]
        if not available:
            return None
        by_kind = {item.get("kind"): item for item in available}
        if command in {"start", "help", "id", "chatid", "whoami", "myid", "king", "hail", "welcome", "privacy"}:
            return (by_kind.get("community") or sorted(available, key=lambda row: row.get("id", ""))[0])["id"]
        if command == "debate":
            # A bare /debate is coordinated by one poller only. Prefer the
            # President because it owns community commands; fall back to a fan
            # when no President bot is configured. Explicit @username commands
            # are routed separately to the addressed bot.
            chosen = by_kind.get("community") or by_kind.get("barca_fan") or by_kind.get("madrid_fan")
            return chosen.get("id") if chosen else None
        matches: list[tuple[int, str]] = []
        for item in available:
            try:
                cls = get_agent_class(item["kind"])
            except ValueError:
                continue
            names = {str(entry.get("command", "")).casefold() for entry in cls.telegram_commands}
            if command in names:
                matches.append((int(getattr(cls, "sort_order", 100)), str(item["id"])))
        if matches:
            matches.sort()
            return matches[0][1]
        # One calm fallback for unknown commands; never let all pollers answer.
        president = by_kind.get("community")
        return president.get("id") if president else None

    @staticmethod
    def _contains_trigger(text: str, trigger: str) -> bool:
        """Match whole words/phrases so short triggers do not fire inside other words."""
        normalized_text = " ".join(re.findall(r"[\w]+", str(text or "").casefold(), flags=re.UNICODE))
        normalized_trigger = " ".join(re.findall(r"[\w]+", str(trigger or "").casefold(), flags=re.UNICODE))
        if not normalized_text or not normalized_trigger:
            return False
        return f" {normalized_trigger} " in f" {normalized_text} "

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
            if any(TelegramHub._contains_trigger(lowered, word) for word in agent_class.natural_language_triggers):
                return agent_class.natural_language_command, value, addressed
        return "", "", addressed

    async def _dispatch(
        self, agent: dict[str, Any], command: str, argument: str, chat_id: int | str,
        sender: dict[str, Any] | None = None,
    ) -> tuple[str, BaseAgent]:
        specialist = create_agent(agent["kind"], agent["config"])
        specialist.sender = dict(sender or {})
        specialist.sender["group_context"] = db.recent_group_context(chat_id, 12)
        response = await specialist.handle_command(command, argument, chat_id)
        return response, specialist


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
            # Scheduled posts are opt-in. A missing legacy flag must not turn
            # on a daily group broadcast after migration or a partial config save.
            if not bool(config.get("send_daily_summary", False)):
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
                report = await specialist.report()
            except Exception as exc:
                self._retry_after[agent["id"]] = asyncio.get_running_loop().time() + 300
                db.add_event(agent["id"], "scheduler", f"Could not prepare the daily report ({type(exc).__name__}). I’ll try again in about 5 minutes.", "error")
                log.exception("Scheduled report generation failed for %s", agent["id"])
                continue

            db.mark_scheduled(agent["id"], day)
            self._retry_after.pop(agent["id"], None)
            try:
                await self.hub.send_agent_report(agent["id"], group_id, report, specialist)
            except Exception as exc:
                db.add_event(agent["id"], "scheduler", f"Could not confirm delivery ({type(exc).__name__}). I won’t resend automatically to avoid duplicate messages.", "error")
                log.exception("Scheduled Telegram delivery failed for %s", agent["id"])
                continue
            db.add_event(agent["id"], "scheduler", f"Daily {agent['name']} update sent.")

# --- Independent specialist plugin registry ---
log = logging.getLogger("xrob-community.agents")

class AgentError(RuntimeError):
    """An expected error from an agent's external service or business logic."""


class BaseAgent:
    kind = "base"
    plugin_version = "1.0.0"
    sort_order = 100
    display_name = "Specialist"
    description = "A specialist in your XROB Community."
    icon = "✧"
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
        self.sender: dict[str, Any] = {}

    def is_king(self) -> bool:
        configured_id = str(db.get_setting("owner_user_id", "")).strip()
        sender_id = str((self.sender or {}).get("id", "")).strip()
        return bool(configured_id and sender_id and secrets.compare_digest(configured_id, sender_id))

    def king_name(self) -> str:
        return db.get_setting("owner_display_name", "The King") or "The King"

    def king_greeting(self) -> str:
        """A short, agent-specific greeting used only for the verified King account."""
        if not self.is_king():
            return ""
        return f"👑 At your service, {self.king_name()}. {self.display_name} is ready, Your Majesty."

    def conversation_context(self, chat_id: str | int, limit: int = 12) -> list[dict[str, Any]]:
        """Recent shared group transcript for plugins that need conversational context."""
        return db.recent_group_context(chat_id, limit)

    def choose_fresh_reply(self, options: tuple[str, ...] | list[str], seed: int = 0) -> str:
        """Choose a recent-memory-safe reply, including a fresh natural suffix on exhaustion."""
        candidates: list[str] = []
        seen_candidates: set[str] = set()
        for option in options:
            value = " ".join(str(option or "").split()).strip()
            if not value:
                continue
            normalized = re.sub(r"[^\w]+", " ", value.casefold(), flags=re.UNICODE).strip()
            if normalized and normalized not in seen_candidates:
                candidates.append(value)
                seen_candidates.add(normalized)
        if not candidates:
            return ""
        try:
            previous = db.recent_agent_reply_texts(self.kind, 160)
        except Exception:
            previous = []
        normalize = lambda value: re.sub(r"[^\w]+", " ", str(value or "").casefold(), flags=re.UNICODE).strip()
        used = {normalize(item) for item in previous if normalize(item)}
        start = abs(int(seed)) % len(candidates)
        for offset in range(len(candidates)):
            candidate = candidates[(start + offset) % len(candidates)]
            if normalize(candidate) not in used:
                return candidate

        # A finite phrase bank eventually exhausts. Keep the agent conversational
        # by varying a short follow-up rather than repeating an identical post.
        follow_ups = (
            "That's my take, anyway.",
            "That's where I stand on it right now.",
            "I'd still say that after watching the full match.",
            "What would you say is the strongest counter-example?",
            "I'll give you that point if the next game proves me wrong 😄",
            "Anyway, let's see what happens on the pitch.",
            "I can see the other side, but I'm sticking with my view.",
            "That's football — the next match can change the whole conversation.",
            "You can disagree, but at least bring me a match example 😂",
            "That's the honest answer from my side.",
            "Let's pick this up after the next result.",
            "I'm not changing my mind just yet 😄",
        )
        base = candidates[start]
        suffix_start = abs(int(seed)) % len(follow_ups)
        for offset in range(len(follow_ups)):
            suffix = follow_ups[(suffix_start + offset) % len(follow_ups)]
            composed = f"{base} {suffix}"
            if normalize(composed) not in used:
                return composed
        # Very unlikely, but still avoid dropping the reply if the store is full.
        return f"{base} {follow_ups[suffix_start]}"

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
            return f"{self.icon} {self.display_name} is ready. Use /whoami to see your Telegram user ID and /king for the community greeting."
        if command in {"id", "chatid"}:
            return f"This chat's ID is {chat_id}."
        if command in {"whoami", "myid"}:
            sender_id = str((self.sender or {}).get("id", "")).strip()
            if not sender_id:
                return "I could not read your Telegram user ID from this message."
            return f"Your Telegram user ID is: {sender_id}\nUse this numeric ID in XROB Community → Settings → King identity."
        if command in {"king", "hail"}:
            name = self.king_name()
            if self.is_king():
                return f"👑 Welcome, {name}! Your community is at your service."
            return f"👑 Our community is led by {name}. Send /whoami to identify your Telegram account."
        if command in {"report", "status"}:
            return await self.report()
        return "I’m not sure what you mean. Send /help to see what I can do."


_AGENT_TYPES: dict[str, type[BaseAgent]] = {}
_DISCOVERED = False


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
            log.warning("Agent plugin %s has no Agent(BaseAgent) class", source.name)
            continue
        kind = str(getattr(agent_class, "kind", "")).strip()
        if not kind or kind == "base":
            log.warning("Agent plugin %s has an empty or reserved kind", source.name)
            continue
        if kind in discovered:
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


class CapabilityTestRequest(BaseModel):
    send_test_message: bool = False


class SettingsUpdate(BaseModel):
    telegram_group_id: str = Field(default="", max_length=80)
    timezone: str = Field(default="Africa/Casablanca", min_length=3, max_length=64)
    owner_user_id: str = Field(default="", max_length=40)
    owner_display_name: str = Field(default="The King", min_length=1, max_length=48)
    record_group_messages: bool = True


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
        "group_access": hub.group_access.get(agent["id"], "unknown"),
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
        "king_configured": bool(db.get_setting("owner_user_id", "").strip()),
        "owner_display_name": db.get_setting("owner_display_name", "The King"),
        "group_logs": db.group_log_stats(),
        "providers": {
            "weather": {"name": "Open-Meteo", "configured": True},
            "football": {"name": "Open-Matchday fixtures rendered in a combined club-crest match card", "configured": True},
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
async def test_agent_capabilities(
    agent_id: str, payload: CapabilityTestRequest = CapabilityTestRequest(), _: str = Depends(require_admin),
):
    """Run real feature/auth checks quietly; send one short Telegram ping only on explicit request."""
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    if not agent.get("token_enc"):
        raise HTTPException(409, "Connect this agent's Telegram bot token before running a capability test.")
    group_id = resolve_group_chat_id(agent["config"])
    if payload.send_test_message and not group_id:
        raise HTTPException(409, "Set the Telegram group chat ID before sending a test message.")

    stage = "Telegram bot authentication"
    try:
        token = decrypt_secret(agent["token_enc"])
        identity = await hub.validate_token(token)
        username = str(identity.get("username") or agent.get("telegram_username") or "connected bot")

        stage = "core feature"
        specialist = create_agent(agent["kind"], agent["config"])
        report = str(await specialist.report() or "").strip()
        if not report:
            raise AgentError("The agent returned an empty result.")

        feature_labels = {
            "weather": "Open-Meteo current conditions, rain probability, wind and short forecast",
            "football": "Football fixtures/results data and match-card generation",
            "community": "Specialist directory, owner identity and group coordination",
            "solar": "Solar estimate plus configured Home Assistant inverter/battery sensor readings",
            "barca_fan": "Result-aware Barcelona fan personality and debate replies",
            "madrid_fan": "Result-aware Real Madrid fan personality and debate replies",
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
            polling_detail = "Feature works, but the Telegram listener is not running. Press Start bot to receive commands."

        checks = [
            {"name": "Telegram bot authentication", "status": "pass", "detail": f"Telegram verified @{username} with getMe."},
            {"name": "Core feature", "status": "pass", "detail": feature},
            {"name": "Command listener", "status": polling_status, "detail": polling_detail},
        ]
        posted = False
        if payload.send_test_message:
            stage = "Telegram group delivery"
            await hub.send_message(
                agent_id, group_id,
                f"✅ {agent['name']} delivery test passed. This was requested from the XROB dashboard.",
                allow_peer_reaction=False,
            )
            posted = True
            checks.append({"name": "Telegram group delivery", "status": "pass", "detail": f"One short test message was sent to chat {group_id}."})
        else:
            checks.append({
                "name": "Telegram group delivery", "status": "warning",
                "detail": "Not sent to avoid group spam. Use the separate Send test message action to verify delivery.",
            })

    except Exception as exc:
        safe_error = str(exc) if isinstance(exc, (RuntimeError, ValueError, AgentError)) else type(exc).__name__
        db.add_event(agent_id, "agent", f"Capability test failed during {stage}: {safe_error}", "error")
        raise HTTPException(502, f"Capability test failed during {stage}: {safe_error}") from None

    event_level = "warning" if polling_status != "pass" or not posted else "info"
    db.add_event(
        agent_id, "agent",
        f"Quiet capability check completed: Telegram authentication and {agent['kind']} feature passed; command listener {polling_status}; test message {'sent' if posted else 'not sent'}.",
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
        "posted": posted,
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
        report = await specialist.report()
    except Exception as exc:
        db.add_event(agent_id, "agent", f"Manual run failed: {exc}", "error")
        raise HTTPException(502, str(exc)) from exc
    group_id = resolve_group_chat_id(agent["config"])
    posted = False
    not_posted_reason = ""
    if group_id and agent["token_enc"]:
        try:
            await hub.send_agent_report(agent_id, group_id, report, specialist)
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
    return {"ok": True, "report": report, "posted": posted, "not_posted_reason": not_posted_reason}



# --- Embedded GitHub bot/app updater (kept in the single main runtime file) ---
GITHUB_OWNER = "ahmedxrob"
GITHUB_REPOSITORY = "ai-project"
GITHUB_BRANCH = "main"
APP_DIRECTORY = "xrob-community"
GITHUB_API_TREE_URL = (
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPOSITORY}"
    f"/git/trees/{GITHUB_BRANCH}?recursive=1"
)
GITHUB_RAW_ROOT = (
    f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPOSITORY}"
    f"/{GITHUB_BRANCH}/{APP_DIRECTORY}/"
)
_VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_KIND_RE = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
_MAX_TREE_BYTES = 7 * 1024 * 1024
_MAX_SOURCE_BYTES = 512 * 1024
_MAX_APP_FILE_BYTES = 2 * 1024 * 1024


class AgentUpdateError(RuntimeError):
    """An update source, metadata, or plugin validation error."""


def version_tuple(value: str) -> tuple[int, int, int]:
    match = _VERSION_RE.fullmatch(str(value or "").strip())
    if not match:
        raise AgentUpdateError("Versions must use stable semantic format, for example 1.2.3.")
    return tuple(int(part) for part in match.groups())


def git_blob_sha(content: bytes) -> str:
    """Return the SHA-1 Git uses for a blob; this matches GitHub tree entries."""
    header = b"blob " + str(len(content)).encode("ascii") + b"\0"
    return hashlib.sha1(header + content).hexdigest()


def _class_metadata(source: bytes, filename: str) -> dict[str, str]:
    try:
        text = source.decode("utf-8")
        tree = ast.parse(text, filename=filename)
        compile(tree, filename, "exec")
    except (UnicodeDecodeError, SyntaxError):
        raise AgentUpdateError(f"{filename} is not valid UTF-8 Python source.") from None

    cls = next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Agent"), None)
    if cls is None:
        raise AgentUpdateError(f"{filename} does not define an Agent class.")
    values: dict[str, str] = {}
    for statement in cls.body:
        if isinstance(statement, ast.Assign):
            targets, value = statement.targets, statement.value
        elif isinstance(statement, ast.AnnAssign):
            targets, value = [statement.target], statement.value
        else:
            continue
        if value is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id in {
                "kind", "plugin_version", "display_name", "description", "icon"
            }:
                try:
                    literal = ast.literal_eval(value)
                except (ValueError, TypeError):
                    continue
                if isinstance(literal, (str, int, float)):
                    values[target.id] = str(literal)
    kind = values.get("kind", "").strip()
    version = values.get("plugin_version", "").strip()
    if not _KIND_RE.fullmatch(kind) or kind == "base":
        raise AgentUpdateError(f"{filename} has an invalid Agent.kind value.")
    version_tuple(version)
    values["kind"] = kind
    values["plugin_version"] = version
    values.setdefault("display_name", kind.replace("_", " ").title())
    values.setdefault("description", "A specialist in your XROB Community.")
    values.setdefault("icon", "✧")
    return values


class AgentUpdateManager:
    """Read the repository tree and update one bot without a static manifest."""

    def __init__(self, app_dir: Path, app_version: str) -> None:
        self.app_dir = Path(app_dir).resolve()
        self.app_version = str(app_version or "0.0.0").strip()
        version_tuple(self.app_version)
        self._tree_cache: dict[str, dict[str, Any]] | None = None

    async def _get_json(self, url: str) -> dict[str, Any]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "XROB-Community-Updater",
        }
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=False, headers=headers) as client:
                response = await client.get(url)
                response.raise_for_status()
                if len(response.content) > _MAX_TREE_BYTES:
                    raise AgentUpdateError("GitHub returned an unexpectedly large repository tree.")
                payload = response.json()
        except AgentUpdateError:
            raise
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise AgentUpdateError("The configured GitHub repository or branch was not found.") from None
            if exc.response.status_code == 403:
                raise AgentUpdateError("GitHub rate limit or access restriction reached. Try again later.") from None
            raise AgentUpdateError(f"GitHub returned HTTP {exc.response.status_code}.") from None
        except (httpx.HTTPError, ValueError) as exc:
            raise AgentUpdateError(f"Could not read the GitHub repository ({type(exc).__name__}).") from None
        if not isinstance(payload, dict):
            raise AgentUpdateError("GitHub returned an unexpected repository response.")
        return payload

    async def _tree(self, refresh: bool = True) -> dict[str, dict[str, Any]]:
        if not refresh and self._tree_cache is not None:
            return self._tree_cache
        payload = await self._get_json(GITHUB_API_TREE_URL)
        if payload.get("truncated"):
            raise AgentUpdateError("GitHub's repository tree was truncated; no update was attempted.")
        raw_tree = payload.get("tree")
        if not isinstance(raw_tree, list):
            raise AgentUpdateError("GitHub's repository tree is missing its file list.")
        prefix = APP_DIRECTORY + "/"
        tree: dict[str, dict[str, Any]] = {}
        for item in raw_tree:
            if not isinstance(item, dict) or item.get("type") != "blob":
                continue
            path = str(item.get("path") or "")
            if path.startswith(prefix) and isinstance(item.get("sha"), str):
                tree[path[len(prefix):]] = item
        if not tree:
            raise AgentUpdateError(f"The GitHub repository does not contain {APP_DIRECTORY}/.")
        self._tree_cache = tree
        return tree

    async def _raw_file(self, relative_path: str, expected_sha: str, limit: int = _MAX_SOURCE_BYTES) -> bytes:
        pure = PurePosixPath(relative_path)
        if (
            not relative_path
            or relative_path.startswith("/")
            or "\\" in relative_path
            or any(part in {"", ".", ".."} for part in pure.parts)
        ):
            raise AgentUpdateError("GitHub returned an unsafe repository file path.")
        url = GITHUB_RAW_ROOT + quote(relative_path, safe="/")
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": "XROB-Community-Updater"}) as client:
                response = await client.get(url)
                response.raise_for_status()
                final = urlsplit(str(response.url))
                if final.scheme != "https" or final.hostname != "raw.githubusercontent.com" or final.username or final.password:
                    raise AgentUpdateError("GitHub redirected the download to an untrusted host. The file was blocked.")
                content = response.content
        except AgentUpdateError:
            raise
        except httpx.HTTPStatusError as exc:
            raise AgentUpdateError(f"GitHub could not download {relative_path} (HTTP {exc.response.status_code}).") from None
        except httpx.HTTPError as exc:
            raise AgentUpdateError(f"Could not download {relative_path} ({type(exc).__name__}).") from None
        if len(content) > limit:
            raise AgentUpdateError(f"{relative_path} is larger than the allowed download size.")
        if git_blob_sha(content) != expected_sha:
            raise AgentUpdateError(f"GitHub content verification failed for {relative_path}. Nothing was installed.")
        return content

    async def _remote_bots(self, tree: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        prefix = "rootfs/agents/"
        candidates = [
            (path, item) for path, item in tree.items()
            if path.startswith(prefix) and path.count("/") == 2 and path.endswith(".py")
            and PurePosixPath(path).name != "__init__.py"
            and not PurePosixPath(path).stem.startswith("_")
        ]
        result: dict[str, dict[str, Any]] = {}
        for path, item in candidates:
            content = await self._raw_file(path, str(item["sha"]), _MAX_SOURCE_BYTES)
            meta = _class_metadata(content, path)
            kind = meta["kind"]
            if kind in result:
                raise AgentUpdateError(f"The GitHub repository contains duplicate bot kind '{kind}'.")
            result[kind] = {
                **meta,
                "repo_path": path,
                "filename": PurePosixPath(path).name,
                "git_sha": str(item["sha"]),
                "content": content,
            }
        return result

    async def check_all(self, local_agents: dict[str, dict[str, Any]]) -> dict[str, Any]:
        tree = await self._tree(refresh=True)
        remote_bots = await self._remote_bots(tree)
        local_kinds = set(local_agents)
        remote_kinds = set(remote_bots)
        bot_results: list[dict[str, Any]] = []

        for kind in sorted(local_kinds | remote_kinds):
            local = local_agents.get(kind)
            remote = remote_bots.get(kind)
            if local and remote:
                local_path = Path(local["path"]).resolve()
                try:
                    local_sha = git_blob_sha(local_path.read_bytes())
                except OSError:
                    local_sha = ""
                changed = bool(local_sha and local_sha != remote["git_sha"])
                local_version = str(local.get("version") or "0.0.0")
                remote_version = remote["plugin_version"]
                newer = version_tuple(remote_version) > version_tuple(local_version)
                older = version_tuple(remote_version) < version_tuple(local_version)
                available = changed and newer
                status = (
                    "update_available" if available else
                    "remote_older" if older else
                    "version_not_increased" if changed else
                    "up_to_date"
                )
                note = (
                    "Bot code and plugin version have changed in GitHub." if available else
                    "GitHub code differs, but plugin_version was not increased. Updating is blocked until the version is bumped." if status == "version_not_increased" else
                    "GitHub version is older; automatic downgrade is blocked." if older else
                    "This bot is up to date."
                )
                bot_results.append({
                    "kind": kind, "name": remote["display_name"], "icon": remote["icon"],
                    "installed": True, "installed_version": local_version,
                    "latest_version": remote_version, "available": available,
                    "code_changed": changed, "status": status, "message": note,
                    "repo_path": remote["repo_path"],
                })
            elif remote:
                bot_results.append({
                    "kind": kind, "name": remote["display_name"], "icon": remote["icon"],
                    "installed": False, "installed_version": None,
                    "latest_version": remote["plugin_version"], "available": True,
                    "code_changed": True, "status": "new_bot", "message": "A new bot is available in the repository.",
                    "repo_path": remote["repo_path"],
                })
            else:
                bot_results.append({
                    "kind": kind, "name": str(local.get("name") or kind), "icon": str(local.get("icon") or "✧"),
                    "installed": True, "installed_version": str(local.get("version") or "0.0.0"),
                    "latest_version": None, "available": False,
                    "code_changed": False, "status": "removed_upstream",
                    "message": "This bot is no longer in GitHub. The local bot and its data were kept safe.",
                    "repo_path": None,
                })

        app_file_changes = await self._compare_app_files(tree)
        remote_app_version = await self._remote_app_version(tree)
        local_app_version = self.app_version
        version_newer = version_tuple(remote_app_version) > version_tuple(local_app_version)
        version_older = version_tuple(remote_app_version) < version_tuple(local_app_version)
        app_available = version_newer or bool(app_file_changes and not version_older)
        app_message = (
            f"XROB Community v{remote_app_version} is available. Rebuild the Home Assistant app to apply it."
            if version_newer else
            "App files differ in GitHub, but the app version was not increased. Review the release before rebuilding."
            if app_file_changes and not version_older else
            "The GitHub branch is older than this installation; no app downgrade will be offered."
            if version_older else
            "The app is up to date."
        )
        return {
            "ok": True,
            "source": {
                "repository": f"{GITHUB_OWNER}/{GITHUB_REPOSITORY}",
                "branch": GITHUB_BRANCH,
                "directory": APP_DIRECTORY,
            },
            "checked_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds"),
            "app": {
                "installed_version": local_app_version,
                "latest_version": remote_app_version,
                "available": app_available,
                "requires_rebuild": app_available,
                "files_changed": app_file_changes,
                "message": app_message,
            },
            "bots": bot_results,
            "summary": {
                "bot_updates": sum(1 for x in bot_results if x["status"] == "update_available"),
                "new_bots": sum(1 for x in bot_results if x["status"] == "new_bot"),
                "removed_bots": sum(1 for x in bot_results if x["status"] == "removed_upstream"),
                "app_update": app_available,
            },
        }

    async def _compare_app_files(self, tree: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
        remote_paths = {
            path for path in tree
            if path.startswith("rootfs/") and not path.startswith("rootfs/agents/")
        }
        local_paths: set[str] = set()
        for item in self.app_dir.rglob("*"):
            if not item.is_file() or "__pycache__" in item.parts:
                continue
            relative = item.relative_to(self.app_dir).as_posix()
            if relative.startswith("agents/") or relative.startswith("."):
                continue
            local_paths.add("rootfs/" + relative)
        changes: list[dict[str, str]] = []
        for path in sorted(remote_paths | local_paths):
            remote = tree.get(path)
            local_path = self.app_dir / path[len("rootfs/"):] if path.startswith("rootfs/") else None
            if remote is None:
                changes.append({"path": path, "status": "removed_upstream"})
            elif local_path is None or not local_path.is_file():
                changes.append({"path": path, "status": "new_in_repository"})
            else:
                try:
                    local_content = local_path.read_bytes()
                except OSError:
                    local_content = b""
                if len(local_content) > _MAX_APP_FILE_BYTES:
                    raise AgentUpdateError(f"Local app file {path} is unexpectedly large; update scan stopped.")
                if git_blob_sha(local_content) != str(remote["sha"]):
                    changes.append({"path": path, "status": "changed"})
        return changes

    async def _remote_app_version(self, tree: dict[str, dict[str, Any]]) -> str:
        item = tree.get("config.yaml")
        if not item:
            raise AgentUpdateError(f"The GitHub {APP_DIRECTORY}/config.yaml file is missing.")
        content = await self._raw_file("config.yaml", str(item["sha"]), 128 * 1024)
        match = re.search(rb"(?m)^version\s*:\s*['\"]?([0-9]+\.[0-9]+\.[0-9]+)['\"]?\s*$", content)
        if not match:
            raise AgentUpdateError("Could not read a semantic version from GitHub config.yaml.")
        version = match.group(1).decode("ascii")
        version_tuple(version)
        return version

    async def download_bot(self, kind: str) -> dict[str, Any]:
        if not _KIND_RE.fullmatch(kind):
            raise AgentUpdateError("Invalid bot type.")
        tree = await self._tree(refresh=True)
        remote_bots = await self._remote_bots(tree)
        remote = remote_bots.get(kind)
        if not remote:
            raise AgentUpdateError(f"The {kind} bot is not present in the GitHub repository.")
        return remote

    async def install(
        self,
        kind: str,
        installed_version: str,
        target_file: Path,
        reload_plugin: Callable[[str], tuple[str, str]],
    ) -> dict[str, Any]:
        remote = await self.download_bot(kind)
        remote_version = version_tuple(remote["plugin_version"])
        local_version = version_tuple(installed_version)
        if remote_version < local_version:
            raise AgentUpdateError("The GitHub bot version is older than the installed version. Downgrade blocked.")
        if remote_version == local_version:
            raise AgentUpdateError("GitHub bot code changed without a plugin_version increase. Update blocked so poller revisions and stale-message cleanup remain reliable; increase plugin_version and try again.")
        target_file = Path(target_file).resolve()
        agents_dir = (self.app_dir / "agents").resolve()
        if target_file.parent != agents_dir or target_file.suffix != ".py" or not target_file.is_file():
            raise AgentUpdateError("The target is not an installed bot source file.")
        if git_blob_sha(target_file.read_bytes()) == remote["git_sha"]:
            raise AgentUpdateError("This bot is already up to date.")
        return await self._write_and_reload(remote, target_file, installed_version, reload_plugin)

    async def install_new(
        self,
        kind: str,
        target_dir: Path,
        reload_new_plugin: Callable[[Path, str], tuple[str, str]],
    ) -> dict[str, Any]:
        remote = await self.download_bot(kind)
        agents_dir = Path(target_dir).resolve()
        filename = remote["filename"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.py", filename):
            raise AgentUpdateError("The new bot has an unsafe Python filename. Installation blocked.")
        target_file = (agents_dir / filename).resolve()
        if target_file.parent != agents_dir or target_file.exists():
            raise AgentUpdateError("A local bot file already uses this filename. Resolve the conflict before installing.")
        metadata = _class_metadata(remote["content"], filename)
        if metadata["kind"] != kind:
            raise AgentUpdateError("The downloaded bot's identity did not match the requested bot.")
        return await self._write_new_and_load(remote, target_file, reload_new_plugin)

    async def _write_and_reload(
        self,
        remote: dict[str, Any],
        target_file: Path,
        previous_version: str,
        reload_plugin: Callable[[str], tuple[str, str]],
    ) -> dict[str, Any]:
        content = remote["content"]
        original = target_file.read_bytes()
        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target_file.stem}-", suffix=".tmp", dir=target_file.parent, delete=False) as temp:
                temp.write(content)
                temp.flush()
                os.fsync(temp.fileno())
                temp_name = temp.name
            os.replace(temp_name, target_file)
            temp_name = None
            actual_kind, actual_version = reload_plugin(remote["kind"])
            if actual_kind != remote["kind"] or actual_version != remote["plugin_version"]:
                raise AgentUpdateError("The updated bot did not reload with the expected identity and version.")
        except Exception as exc:
            self._restore(target_file, original)
            try:
                reload_plugin(remote["kind"])
            except Exception:
                pass
            if isinstance(exc, AgentUpdateError):
                raise
            raise AgentUpdateError(f"The bot update failed and was rolled back ({type(exc).__name__}).") from None
        finally:
            if temp_name:
                Path(temp_name).unlink(missing_ok=True)
        return {
            "ok": True,
            "kind": remote["kind"],
            "previous_version": previous_version,
            "installed_version": remote["plugin_version"],
            "message": "Bot updated successfully. Other bot modules were left untouched.",
        }

    async def _write_new_and_load(
        self,
        remote: dict[str, Any],
        target_file: Path,
        reload_new_plugin: Callable[[Path, str], tuple[str, str]],
    ) -> dict[str, Any]:
        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target_file.stem}-", suffix=".tmp", dir=target_file.parent, delete=False) as temp:
                temp.write(remote["content"])
                temp.flush()
                os.fsync(temp.fileno())
                temp_name = temp.name
            os.replace(temp_name, target_file)
            temp_name = None
            actual_kind, actual_version = reload_new_plugin(target_file, remote["kind"])
            if actual_kind != remote["kind"] or actual_version != remote["plugin_version"]:
                raise AgentUpdateError("The new bot did not load with the expected identity and version.")
        except Exception as exc:
            target_file.unlink(missing_ok=True)
            if isinstance(exc, AgentUpdateError):
                raise
            raise AgentUpdateError(f"The new bot could not be loaded; its file was removed ({type(exc).__name__}).") from None
        finally:
            if temp_name:
                Path(temp_name).unlink(missing_ok=True)
        return {
            "ok": True,
            "kind": remote["kind"],
            "installed_version": remote["plugin_version"],
            "filename": target_file.name,
            "message": "New bot installed. Configure its Telegram token to bring it online.",
        }

    @staticmethod
    def _restore(target_file: Path, original: bytes) -> None:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target_file.stem}-rollback-", suffix=".tmp", dir=target_file.parent, delete=False) as temp:
            temp.write(original)
            temp.flush()
            os.fsync(temp.fileno())
            rollback_name = temp.name
        os.replace(rollback_name, target_file)


_agent_update_locks: dict[str, asyncio.Lock] = {}


def _agent_update_manager() -> AgentUpdateManager:
    """Use the repository identity embedded in the updater, not a sidecar URL."""
    return AgentUpdateManager(BASE_DIR, APP_VERSION)


def _local_agent_update_state() -> dict[str, dict[str, Any]]:
    local: dict[str, dict[str, Any]] = {}
    for kind, agent_class in available_agent_types().items():
        module = sys.modules.get(agent_class.__module__)
        source_file = getattr(module, "__file__", "") if module else ""
        source = Path(source_file).resolve() if source_file else Path()
        if source.parent != (BASE_DIR / "agents").resolve() or source.suffix != ".py":
            continue
        records = [item for item in db.list_agents() if item["kind"] == kind]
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
        if not isinstance(replacement.plugin_version, str):
            raise AgentUpdateError("The downloaded bot has no valid plugin version.")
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
    try:
        result = await _agent_update_manager().check_all(_local_agent_update_state())
    except AgentUpdateError as exc:
        db.add_event(agent_id, "updates", f"Repository update check failed: {exc}", "warning")
        raise HTTPException(502, str(exc)) from None
    selected = next((item for item in result["bots"] if item["kind"] == agent["kind"]), None)
    result["selected_bot"] = selected
    db.add_event(agent_id, "updates", "Checked the GitHub repository for app and bot changes.")
    return result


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
        if result.get("installed_version") != result.get("previous_version"):
            db.renew_runtime_history(
                f"{kind} bot plugin update {result['previous_version']} → {result['installed_version']}"
            )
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
        "owner_user_id": db.get_setting("owner_user_id", ""),
        "owner_display_name": db.get_setting("owner_display_name", "The King"),
        "record_group_messages": db.get_setting("record_group_messages", "1") == "1",
        "group_log_stats": db.group_log_stats(),
        "group_message_access": {item["id"]: hub.group_access.get(item["id"], "unknown") for item in db.list_agents()},
        "football_provider_configured": True,
        "football_provider": "Open-Matchday fixtures with one composed match card, inline club crests and league marks",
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
    owner_user_id = payload.owner_user_id.strip()
    if owner_user_id and (not owner_user_id.isdigit() or int(owner_user_id) <= 0):
        raise HTTPException(400, "Telegram user ID must be a positive number. Get it with /whoami in your group.")
    owner_display_name = payload.owner_display_name.strip() or "The King"
    db.set_setting("telegram_group_id", payload.telegram_group_id.strip())
    db.set_setting("timezone", timezone_name)
    db.set_setting("owner_user_id", owner_user_id)
    db.set_setting("owner_display_name", owner_display_name[:48])
    db.set_setting("record_group_messages", "1" if payload.record_group_messages else "0")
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


@app.get("/api/group-logs")
async def group_logs(_: str = Depends(require_admin)):
    return db.group_log_stats()


@app.get("/api/group-logs/export.csv")
async def export_group_logs_csv(_: str = Depends(require_admin)):
    def generate():
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=[
            "telegram_date", "direction", "sender_name", "sender_username", "sender_id",
            "agent_name", "message_type", "message_text", "chat_id", "message_id",
        ])
        writer.writeheader()
        yield buffer.getvalue()
        for row in db._group_message_rows():
            buffer.seek(0); buffer.truncate(0)
            values = {}
            for key in writer.fieldnames:
                value = str(row.get(key, "") or "")
                first_content = value.lstrip(" \t\r\n")[:1]
                if first_content in {"=", "+", "-", "@"}:
                    value = "'" + value
                values[key] = value
            writer.writerow(values)
            yield buffer.getvalue()
    return StreamingResponse(
        generate(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="xrob-telegram-group-log.csv"'},
    )


@app.get("/api/group-logs/export.jsonl")
async def export_group_logs_jsonl(_: str = Depends(require_admin)):
    def generate():
        for row in db._group_message_rows():
            yield json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
    return StreamingResponse(
        generate(), media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="xrob-telegram-group-log.jsonl"'},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8088")),
        proxy_headers=False,
    )
