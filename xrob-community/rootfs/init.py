from __future__ import annotations

import asyncio
import csv
import difflib
import hashlib
import io
import json
import logging
import math
import os
import re
import secrets
import shutil
import sqlite3
import sys
import time
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel, Field

# --- Configuration and secret storage ---
APP_VERSION = os.getenv("APP_VERSION", "2.3.1").strip() or "2.3.1"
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

# Public, read-only football news context. Multiple dated RSS sources reduce
# dependence on one publisher. Results are cached, de-duplicated and never used
# to create unsolicited posts by the feed fetcher itself.
FOOTBALL_NEWS_FEEDS = (
    ("BBC Sport", "https://feeds.bbci.co.uk/sport/football/rss.xml", {"bbc.co.uk", "www.bbc.co.uk", "bbc.com", "www.bbc.com"}),
    ("The Guardian", "https://www.theguardian.com/football/rss", {"theguardian.com", "www.theguardian.com"}),
)
FOOTBALL_NEWS_FEED_URL = FOOTBALL_NEWS_FEEDS[0][1]  # Backwards-compatible test/extension alias.
_FOOTBALL_NEWS_CACHE: dict[str, Any] = {"expires_at": 0.0, "items": []}
_FOOTBALL_NEWS_LOCK = asyncio.Lock()


async def fetch_football_headlines(max_items: int = 30) -> list[dict[str, str]]:
    """Fetch recent dated football headlines from BBC and The Guardian.

    Only entries with a verifiable publication date within four days are used.
    Publisher domains are allow-listed, duplicate stories are collapsed, and
    network/parser failures fall back quietly to cached or empty data.
    """
    safe_limit = max(1, min(int(max_items), 40))
    now = time.monotonic()
    if now < float(_FOOTBALL_NEWS_CACHE.get("expires_at", 0.0)):
        return list(_FOOTBALL_NEWS_CACHE.get("items") or [])[:safe_limit]

    async with _FOOTBALL_NEWS_LOCK:
        now = time.monotonic()
        if now < float(_FOOTBALL_NEWS_CACHE.get("expires_at", 0.0)):
            return list(_FOOTBALL_NEWS_CACHE.get("items") or [])[:safe_limit]
        current = datetime.now(timezone.utc)
        items: list[dict[str, str]] = []
        seen: set[str] = set()
        failures = 0
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0), follow_redirects=True) as client:
                for source, feed_url, allowed_hosts in FOOTBALL_NEWS_FEEDS:
                    try:
                        response = await client.get(
                            feed_url,
                            headers={"User-Agent": f"XROB-Community/{APP_VERSION} (football conversation context)"},
                        )
                        response.raise_for_status()
                        root = ET.fromstring(response.content)
                    except Exception as exc:
                        failures += 1
                        log.warning("Football news source %s unavailable (%s)", source, type(exc).__name__)
                        continue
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
                        except (TypeError, ValueError, OverflowError):
                            continue
                        if link:
                            try:
                                parsed_link = urlsplit(link)
                            except ValueError:
                                link = ""
                            else:
                                if parsed_link.scheme != "https" or parsed_link.hostname not in allowed_hosts or parsed_link.username or parsed_link.password:
                                    link = ""
                        normalized = re.sub(r"[^\w]+", " ", title.casefold(), flags=re.UNICODE).strip()
                        digest = hashlib.sha256((link or normalized).encode("utf-8")).hexdigest()
                        if digest in seen:
                            continue
                        seen.add(digest)
                        items.append({
                            "title": title, "link": link,
                            "published_at": published.isoformat(timespec="minutes"), "source": source,
                        })
            items.sort(key=lambda item: item.get("published_at", ""), reverse=True)
            _FOOTBALL_NEWS_CACHE.update({"expires_at": time.monotonic() + (900 if items else 180), "items": items[:40]})
            if not items and failures == len(FOOTBALL_NEWS_FEEDS):
                log.warning("All football news feeds are unavailable; continuing without web context")
        except Exception as exc:
            log.warning("Football news feed processing failed (%s); continuing without web context", type(exc).__name__)
            _FOOTBALL_NEWS_CACHE.update({"expires_at": time.monotonic() + 180, "items": []})
        return list(_FOOTBALL_NEWS_CACHE.get("items") or [])[:safe_limit]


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


def provider_completed_flag(value: Any) -> bool:
    """Parse provider completion flags without treating the string 'false' as true."""
    if value is True:
        return True
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 1
    if isinstance(value, str):
        return value.strip().casefold() in {"1", "true", "yes", "completed", "finished"}
    return False


class TelegramAPIError(RuntimeError):
    """Safe Telegram API failure metadata for deliberate polling backoff."""

    def __init__(self, message: str, code: int | str = 0, retry_after: int | None = None):
        super().__init__(message)
        self.code = int(code) if str(code).isdigit() else 0
        try:
            self.retry_after = max(1, min(int(retry_after), 3600)) if retry_after is not None else None
        except (TypeError, ValueError, OverflowError):
            self.retry_after = None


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


def purge_retired_agent_profiles(conn: sqlite3.Connection | None = None) -> int:
    """Remove retired agent rows and their private runtime state idempotently.

    If no connection is supplied, this function owns its transaction. General
    conversation and diagnostic history is deliberately retained; foreign keys
    set historical events/group-message agent references to NULL on deletion.
    """
    owns_connection = conn is None
    if owns_connection:
        manager = connection()
        conn = manager.__enter__()
    assert conn is not None
    try:
        retired = tuple(sorted(RETIRED_AGENT_KINDS))
        placeholders = ",".join("?" for _ in retired)
        rows = conn.execute(
            f"SELECT id FROM agents WHERE lower(trim(kind)) IN ({placeholders})", retired
        ).fetchall()
        retired_ids = [str(row[0]) for row in rows]

        conn.execute(
            f"DELETE FROM agent_events WHERE lower(trim(target_kind)) IN ({placeholders}) "
            "OR event_type='prediction_results'", retired,
        )
        conn.execute(
            f"DELETE FROM agent_reply_memory WHERE lower(trim(agent_kind)) IN ({placeholders})", retired
        )
        if retired_ids:
            id_placeholders = ",".join("?" for _ in retired_ids)
            conn.execute(f"DELETE FROM agent_runtime_state WHERE agent_id IN ({id_placeholders})", retired_ids)
            conn.execute(f"DELETE FROM autonomous_publications WHERE agent_id IN ({id_placeholders})", retired_ids)
            conn.execute(f"DELETE FROM response_cooldowns WHERE agent_id IN ({id_placeholders})", retired_ids)
            conn.execute(f"DELETE FROM agents WHERE id IN ({id_placeholders})", retired_ids)
        # Prediction-only rows are obsolete even if their old agent profile was
        # manually deleted before this migration ran.
        conn.execute("DROP TABLE IF EXISTS prediction_entries")
        if owns_connection:
            manager.__exit__(None, None, None)
        return len(retired_ids)
    except Exception as exc:
        if owns_connection:
            manager.__exit__(type(exc), exc, exc.__traceback__)
        raise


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
            CREATE TABLE IF NOT EXISTS agent_runtime_state (
                agent_id TEXT NOT NULL,
                state_key TEXT NOT NULL,
                state_value TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY(agent_id, state_key)
            );
            CREATE TABLE IF NOT EXISTS autonomous_publications (
                dedupe_key TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                sent_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_autonomous_publications_sent ON autonomous_publications(sent_at DESC);
            CREATE TABLE IF NOT EXISTS agent_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_key TEXT NOT NULL,
                event_type TEXT NOT NULL,
                target_kind TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                processed_at TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                UNIQUE(event_key, target_kind)
            );
            CREATE INDEX IF NOT EXISTS idx_agent_events_pending ON agent_events(processed_at, id);
            CREATE TABLE IF NOT EXISTS club_match_reactions (
                fixture_key TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                winner_sent INTEGER NOT NULL DEFAULT 0,
                loser_sent INTEGER NOT NULL DEFAULT 0,
                complete INTEGER NOT NULL DEFAULT 0,
                lease_until TEXT
            );
            CREATE TABLE IF NOT EXISTS club_fan_updates (
                agent_kind TEXT NOT NULL,
                fixture_key TEXT NOT NULL,
                morning_sent INTEGER NOT NULL DEFAULT 0,
                reminder_sent INTEGER NOT NULL DEFAULT 0,
                lineup_sent INTEGER NOT NULL DEFAULT 0,
                live_sent INTEGER NOT NULL DEFAULT 0,
                result_sent INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(agent_kind, fixture_key)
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
        fan_update_columns = {row["name"] for row in conn.execute("PRAGMA table_info(club_fan_updates)").fetchall()}
        for column_name in ("morning_sent", "reminder_sent", "lineup_sent", "live_sent", "result_sent", "updated_at"):
            if column_name not in fan_update_columns:
                column_type = "TEXT NOT NULL DEFAULT ''" if column_name == "updated_at" else "INTEGER NOT NULL DEFAULT 0"
                conn.execute(f"ALTER TABLE club_fan_updates ADD COLUMN {column_name} {column_type}")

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

        # Consolidate former specialist profiles into their real Telegram host bots.
        # Their settings move under host.config.internal_skills; runtime state and
        # dedupe history remain keyed by each skill's stable default_id.
        for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items():
            skill_rows = conn.execute("SELECT * FROM agents WHERE lower(trim(kind))=? ORDER BY enabled DESC, updated_at DESC", (skill_kind,)).fetchall()
            if not skill_rows:
                continue
            host_row = conn.execute("SELECT id,config_json FROM agents WHERE kind=? ORDER BY id LIMIT 1", (host_kind,)).fetchone()
            if not host_row:
                host_class = available_agent_types().get(host_kind)
                if not host_class:
                    continue
                host_id = host_class.default_id
                host_config = host_class.default_config(settings.timezone)
                conn.execute(
                    "INSERT OR IGNORE INTO agents(id,name,kind,enabled,config_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (host_id, host_class.display_name, host_kind, 0, json.dumps(host_config), utc_now(), utc_now()),
                )
                host_row = conn.execute("SELECT id,config_json FROM agents WHERE id=?", (host_id,)).fetchone()
            try:
                host_config = json.loads(host_row["config_json"] or "{}")
            except (TypeError, ValueError):
                host_config = {}
            if not isinstance(host_config, dict):
                host_config = {}
            internal = host_config.setdefault("internal_skills", {})
            skill_class = _INTERNAL_SKILL_TYPES[skill_kind]
            canonical_skill_id = str(skill_class.default_id or skill_kind)
            for skill_row in skill_rows:
                try:
                    skill_config = json.loads(skill_row["config_json"] or "{}")
                except (TypeError, ValueError):
                    skill_config = {}
                if isinstance(skill_config, dict):
                    skill_config.pop("transport_agent_id", None)
                    if skill_kind not in {"transfer_radar", "squad_scout"}:
                        skill_config.pop("favorite_teams", None)
                    if not bool(skill_row["enabled"]):
                        skill_config["autonomous_enabled"] = False
                    internal.setdefault(skill_kind, skill_config)
                old_skill_id = str(skill_row["id"] or "")
                if old_skill_id and old_skill_id != canonical_skill_id:
                    conn.execute(
                        "INSERT OR IGNORE INTO agent_runtime_state(agent_id,state_key,state_value,updated_at) "
                        "SELECT ?,state_key,state_value,updated_at FROM agent_runtime_state WHERE agent_id=?",
                        (canonical_skill_id, old_skill_id),
                    )
            conn.execute("UPDATE agents SET config_json=?,updated_at=? WHERE id=?", (json.dumps(host_config), utc_now(), host_row["id"]))
            conn.execute("DELETE FROM agents WHERE lower(trim(kind))=?", (skill_kind,))

        # v1.7.0+ retires four specialist roles and the score-prediction feature.
        # Use case/whitespace normalization because old/custom installs may have
        # stored kind values with inconsistent casing or padding.
        purge_retired_agent_profiles(conn)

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

        # Restore the user's requested 08:00 daily Telegram briefings after the
        # earlier opt-in migration silently disabled Weather Pro. Existing agent
        # credentials/group settings are untouched; delivery still requires an enabled
        # agent, a configured group and a valid Telegram token.
        schedule_migration_key = "daily_briefings_0800_v2_1_1"
        if not conn.execute("SELECT 1 FROM app_settings WHERE key=?", (schedule_migration_key,)).fetchone():
            for kind in ("weather", "solar", "football"):
                row = conn.execute("SELECT id,config_json FROM agents WHERE kind=? ORDER BY id LIMIT 1", (kind,)).fetchone()
                if not row:
                    continue
                try:
                    cfg = json.loads(row["config_json"] or "{}")
                except (TypeError, ValueError):
                    cfg = {}
                cfg["send_daily_summary"] = True
                cfg["daily_time"] = "08:00"
                conn.execute("UPDATE agents SET config_json=?,updated_at=? WHERE id=?", (json.dumps(cfg), utc_now(), row["id"]))
            conn.execute("INSERT INTO app_settings(key,value,updated_at) VALUES(?,?,?)", (schedule_migration_key, "1", utc_now()))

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
        # Remove obsolete model-server settings from v1.8.x. The new App Brain
        # runs inside this process and never reads or sends prompts to a model.
        conn.execute("DELETE FROM app_settings WHERE key LIKE 'local_ai_%'")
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
        conn.execute("DELETE FROM agent_events WHERE created_at < ? AND processed_at IS NOT NULL", (event_cutoff,))
        conn.execute("DELETE FROM autonomous_publications WHERE created_at < ?", ((datetime.now(timezone.utc) - timedelta(days=180)).isoformat(timespec="seconds"),))
        conn.execute("DELETE FROM events WHERE created_at < ?", (event_cutoff,))
        conn.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 10000)")
        conn.execute("DELETE FROM club_match_reactions WHERE created_at < ?", ((datetime.now(timezone.utc) - timedelta(days=365)).isoformat(timespec="seconds"),))
        conn.execute("DELETE FROM club_fan_updates WHERE updated_at < ?", ((datetime.now(timezone.utc) - timedelta(days=120)).isoformat(timespec="seconds"),))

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
                # Keep the local conversation archive and diagnostics across app
                # releases. They are bounded by the retention policy above and
                # are needed for continuity and in-app context retrieval.
                # Only close queued work created by the old coordinator so stale
                # event payloads cannot trigger obsolete agent behavior.
                conn.execute(
                    "UPDATE agent_events SET processed_at=?, attempts=attempts+1 WHERE processed_at IS NULL",
                    (utc_now(),),
                )
                conn.execute(
                    "INSERT INTO events(agent_id,level,event_type,message,created_at) VALUES(NULL,'info','upgrade',?,?)",
                    (f"Upgraded XROB Community {previous_label} → {APP_VERSION}. Local group archive, diagnostics, response cooldowns, saved settings, bot credentials, polling offsets, scheduled-run dates, match-result deduplication preserved, and per-club match-stage deduplication also preserved; pending old-version agent events closed.", utc_now()),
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
    # Retired profiles can survive a partial add-on replacement or an older
    # database migration. Never let those rows enter active runtime code.
    retired = tuple(sorted(HIDDEN_AGENT_KINDS))
    placeholders = ",".join("?" for _ in retired)
    with connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM agents WHERE lower(trim(kind)) NOT IN ({placeholders}) "
            "ORDER BY CASE kind WHEN 'community' THEN 0 WHEN 'weather' THEN 1 WHEN 'football' THEN 2 ELSE 3 END, name",
            retired,
        ).fetchall()
    return [row_to_agent(r) for r in rows]


def get_agent(agent_id: str) -> dict[str, Any] | None:
    retired = tuple(sorted(HIDDEN_AGENT_KINDS))
    placeholders = ",".join("?" for _ in retired)
    with connection() as conn:
        row = conn.execute(
            f"SELECT * FROM agents WHERE id=? AND lower(trim(kind)) NOT IN ({placeholders})",
            (agent_id, *retired),
        ).fetchone()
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


def get_agent_state(agent_id: str, state_key: str, default: str = "") -> str:
    with connection() as conn:
        row = conn.execute(
            "SELECT state_value FROM agent_runtime_state WHERE agent_id=? AND state_key=?",
            (str(agent_id), str(state_key)),
        ).fetchone()
    return str(row["state_value"]) if row else default


def set_agent_state(agent_id: str, state_key: str, value: str) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO agent_runtime_state(agent_id,state_key,state_value,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(agent_id,state_key) DO UPDATE SET state_value=excluded.state_value,updated_at=excluded.updated_at",
            (str(agent_id), str(state_key), str(value)[:4000], utc_now()),
        )


def enqueue_agent_event(event_key: str, event_type: str, payload: dict[str, Any], targets: list[str]) -> None:
    key = str(event_key or "").strip()[:500]
    if not key:
        return
    serialized = json.dumps(payload if isinstance(payload, dict) else {}, ensure_ascii=False)[:12000]
    now = utc_now()
    with connection() as conn:
        for target in dict.fromkeys(str(x).strip() for x in targets if str(x).strip()):
            conn.execute(
                "INSERT OR IGNORE INTO agent_events(event_key,event_type,target_kind,payload_json,created_at) VALUES(?,?,?,?,?)",
                (key, str(event_type)[:80], target[:80], serialized, now),
            )


def pending_agent_events(limit: int = 20) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM agent_events WHERE processed_at IS NULL ORDER BY id LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        try:
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
        except (TypeError, ValueError):
            item["payload"] = {}
        results.append(item)
    return results


def finish_agent_event(event_id: int, *, failed: bool = False) -> None:
    with connection() as conn:
        if failed:
            conn.execute("UPDATE agent_events SET attempts=attempts+1 WHERE id=?", (int(event_id),))
        else:
            conn.execute("UPDATE agent_events SET processed_at=?,attempts=attempts+1 WHERE id=?", (utc_now(), int(event_id)))


def claim_autonomous_publication(agent_id: str, chat_id: str | int, dedupe_key: str, *, min_gap_seconds: int = 1200, daily_limit: int = 6) -> bool:
    """Reserve an autonomous post atomically across embedded skills and bots.

    A failed/ambiguous Telegram attempt remains reserved to avoid duplicate posts.
    """
    key = str(dedupe_key or "").strip()[:500]
    if not key:
        return False
    now = datetime.now(timezone.utc)
    now_text = now.isoformat(timespec="seconds")
    eligible_after = (now - timedelta(seconds=max(0, min(int(min_gap_seconds), 86400)))).isoformat(timespec="seconds")
    cutoff = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    with connection() as conn:
        if conn.execute("SELECT 1 FROM autonomous_publications WHERE dedupe_key=?", (key,)).fetchone():
            return False
        sent_count = conn.execute(
            "SELECT COUNT(*) FROM autonomous_publications WHERE status IN ('sent','uncertain') AND sent_at>=?",
            (cutoff,),
        ).fetchone()[0]
        if int(sent_count or 0) >= max(1, min(int(daily_limit), 20)):
            return False
        row = conn.execute(
            "SELECT last_sent_at FROM response_cooldowns WHERE chat_id=? AND agent_id='__autonomous__' AND response_type='global-publish'",
            (str(chat_id),),
        ).fetchone()
        if row and str(row["last_sent_at"] or "") > eligible_after:
            return False
        conn.execute(
            "INSERT INTO response_cooldowns(chat_id,agent_id,response_type,last_sent_at) VALUES(?,'__autonomous__','global-publish',?) "
            "ON CONFLICT(chat_id,agent_id,response_type) DO UPDATE SET last_sent_at=excluded.last_sent_at",
            (str(chat_id), now_text),
        )
        conn.execute(
            "INSERT INTO autonomous_publications(dedupe_key,agent_id,chat_id,status,created_at) VALUES(?,?,?,'pending',?)",
            (key, str(agent_id), str(chat_id), now_text),
        )
        return True


def autonomous_publication_exists(dedupe_key: str) -> bool:
    with connection() as conn:
        row = conn.execute("SELECT status FROM autonomous_publications WHERE dedupe_key=?", (str(dedupe_key)[:500],)).fetchone()
    return bool(row and row["status"] in {"pending", "sent", "uncertain"})


def mark_autonomous_publication(dedupe_key: str, status: str) -> None:
    safe_status = status if status in {"sent", "uncertain", "failed"} else "failed"
    with connection() as conn:
        conn.execute(
            "UPDATE autonomous_publications SET status=?,sent_at=? WHERE dedupe_key=?",
            (safe_status, utc_now() if safe_status in {"sent", "uncertain"} else None, str(dedupe_key)[:500]),
        )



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


def claim_club_fan_stage(agent_kind: str, fixture_key: str, stage: str) -> bool:
    """Atomically claim a one-time per-club fixture notification.

    A value of -1 means delivery was attempted but could not be confirmed. We
    intentionally do not retry that ambiguous Telegram send, avoiding duplicate
    match alerts or lineup cards after a timeout.
    """
    columns = {"morning": "morning_sent", "reminder": "reminder_sent", "lineup": "lineup_sent", "live": "live_sent", "result": "result_sent"}
    column = columns.get(str(stage))
    kind = str(agent_kind or "").strip()
    key = str(fixture_key or "").strip()[:500]
    if not column or kind not in {"barca_fan", "madrid_fan"} or not key:
        return False
    now = utc_now()
    with connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO club_fan_updates(agent_kind,fixture_key,updated_at) VALUES(?,?,?)",
            (kind, key, now),
        )
        cur = conn.execute(
            f"UPDATE club_fan_updates SET {column}=-1,updated_at=? WHERE agent_kind=? AND fixture_key=? AND {column}=0",
            (now, kind, key),
        )
        return cur.rowcount > 0


def finish_club_fan_stage(agent_kind: str, fixture_key: str, stage: str) -> None:
    columns = {"morning": "morning_sent", "reminder": "reminder_sent", "lineup": "lineup_sent", "live": "live_sent", "result": "result_sent"}
    column = columns.get(str(stage))
    if not column:
        raise ValueError("Unknown club fan update stage")
    with connection() as conn:
        conn.execute(
            f"UPDATE club_fan_updates SET {column}=1,updated_at=? WHERE agent_kind=? AND fixture_key=?",
            (utc_now(), str(agent_kind), str(fixture_key)[:500]),
        )

def recent_group_context(chat_id: str | int, limit: int = 12) -> list[dict[str, Any]]:
    """Return recent retained messages so embedded skills can share group context."""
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
    """Runs one long-polling client per configured real Telegram bot token."""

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
        self._poll_failure_counts: dict[str, int] = {}
        self._poll_error_logged_at: dict[str, float] = {}

    def resolve_transport_agent(self, agent: dict[str, Any] | str) -> dict[str, Any] | None:
        """Return a real Telegram bot only when it owns an encrypted token."""
        source = db.get_agent(agent) if isinstance(agent, str) else agent
        if not source or not source.get("token_enc"):
            return None
        return source

    def can_deliver_agent(self, agent: dict[str, Any] | str) -> bool:
        return bool(self.resolve_transport_agent(agent))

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
        self._poll_failure_counts.clear()
        self._poll_error_logged_at.clear()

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
        global _club_lineup_poll_active
        # Match reminders, official lineups and full-time reactions are driven
        # from fixture state, independently of King messages or group activity.
        while self._started:
            try:
                group_id = str(db.get_setting("telegram_group_id", settings.telegram_group_id) or "").strip()
                if group_id:
                    await self.monitor_club_fan_matches(group_id)
                else:
                    _club_lineup_poll_active = False
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("Automatic club match monitor failed")
                db.add_event(None, "club-rivalry", f"Match monitor will retry ({type(exc).__name__}).", "warning")
            # Once a match enters the team-sheet window, switch to a short
            # polling cadence. Outside that window, keep the low-cost 5-minute
            # cadence used for ordinary reminders and full-time checks.
            await asyncio.sleep(30 if _club_lineup_poll_active else 5 * 60)

    async def sync(self) -> None:
        desired: dict[str, tuple[str, dict[str, Any], str]] = {}
        token_owners: dict[str, str] = {}
        duplicate_issues: set[tuple[str, str]] = set()
        for agent in db.list_agents():
            if not agent["enabled"]:
                continue
            try:
                agent_class = get_agent_class(agent["kind"])
                if not agent["token_enc"]:
                    continue
                agent_revision = str(getattr(agent_class, "agent_version", "0.0.0"))
            except ValueError:
                db.add_event(agent["id"], "telegram", f"Agent type '{agent['kind']}' is unavailable; bot polling is paused.", "warning")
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
            desired[agent["id"]] = (token, agent, agent_revision)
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

        for agent_id, (token, agent, agent_revision) in desired.items():
            task = self.tasks.get(agent_id)
            if task and not task.done():
                continue
            self.token_fingerprints[agent_id] = hashlib.sha256(token.encode("utf-8")).hexdigest()
            self.agent_revisions[agent_id] = agent_revision
            self.poll_errors.pop(agent_id, None)
            self.tasks[agent_id] = asyncio.create_task(
                self._poll_agent(agent_id, token, agent["name"], agent_revision),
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
            parameters = payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {}
            raise TelegramAPIError(
                f"Telegram API error {code}: {description}",
                code=code, retry_after=parameters.get("retry_after"),
            )
        return payload

    async def validate_token(self, token: str) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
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
    def polling_retry_delay(agent_id: str, failure_count: int, error: Exception | str = "") -> float:
        """Back off predictably, respecting Telegram 429 retry_after instructions."""
        if isinstance(error, TelegramAPIError):
            if error.code == 429 and error.retry_after is not None:
                return float(min(3600, error.retry_after + 1))
            if error.code == 409:
                return 15.0
        if isinstance(error, str) and "409" in error:
            return 15.0
        exponent = max(0, min(int(failure_count) - 1, 4))
        base = min(5 * (2 ** exponent), 60)
        # Stable per-bot jitter avoids all six pollers reconnecting together.
        jitter = int(hashlib.sha256(str(agent_id).encode("utf-8")).hexdigest()[:2], 16) / 255 * 2
        return float(base + jitter)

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
        transport = self.resolve_transport_agent(agent)
        if not agent or not transport or not transport.get("token_enc"):
            raise RuntimeError("No enabled Telegram delivery bot is available. Connect and start Community President or another existing bot.")
        token = decrypt_secret(transport["token_enc"])
        text = clean_telegram_text(text)
        chunks = self._split_telegram_text(text)
        if not chunks:
            raise RuntimeError("There is no message text to send.")
        last_message_id: int | None = None
        try:
            async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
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
                        sender_username=transport.get("telegram_username") or "", message_type="text",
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
        """Deliver a specialist report; Football Pro can attach a combined fixture or results card."""
        delivery_specialist = getattr(specialist, "_delivery_specialist", None) or specialist
        if specialist is not None and hasattr(specialist, "_delivery_specialist"):
            specialist._delivery_specialist = None
        if specialist and specialist.is_king():
            text = specialist.address_king(text)
        text = clean_telegram_text(text)
        if delivery_specialist and callable(getattr(delivery_specialist, "telegram_report_card", None)):
            try:
                card = await delivery_specialist.telegram_report_card()
            except Exception as exc:
                card = None
                db.add_event(agent_id, "media", f"Football report-card rendering failed ({type(exc).__name__}); using text-only delivery.", "warning")
            if card:
                agent = db.get_agent(agent_id)
                if not agent or not agent.get("token_enc"):
                    raise RuntimeError("This agent has no Telegram bot token configured.")
                token = decrypt_secret(agent["token_enc"])
                caption_builder = getattr(delivery_specialist, "telegram_report_caption", None)
                caption = caption_builder() if callable(caption_builder) else ""
                if delivery_specialist and delivery_specialist.is_king():
                    caption = delivery_specialist.address_king(caption)
                caption = clean_telegram_text(caption)
                try:
                    await self.send_agent_photo(agent_id, chat_id, card, caption, reply_to=reply_to,
                                                filename="football-pro-report.png")
                    db.add_event(agent_id, "media", "Delivered one combined Football Pro visual report card.")
                    return 1
                except RuntimeError as exc:
                    # A clear Telegram API rejection (not a timeout) may be recoverable as text.
                    if not str(exc).startswith("Telegram API error 400:"):
                        raise
                    db.add_event(agent_id, "media", "Telegram rejected the football report card; sent the report as text instead.", "warning")
                except httpx.HTTPError as exc:
                    # A timeout is ambiguous: do not send a second message that could duplicate a successful upload.
                    raise RuntimeError(f"Telegram match-card upload failed ({type(exc).__name__}).") from None
        await self.send_message(agent_id, chat_id, text, reply_to)
        return 0

    async def send_agent_photo(
        self, agent_id: str, chat_id: str | int, image_bytes: bytes, caption: str = "",
        *, reply_to: int | None = None, filename: str = "xrob-community.png",
    ) -> int:
        """Send one generated PNG through a real bot token and archive its caption."""
        agent = db.get_agent(agent_id)
        if not agent or not agent.get("token_enc"):
            raise RuntimeError("This agent has no Telegram bot token configured.")
        token = decrypt_secret(agent["token_enc"])
        data: dict[str, str] = {"chat_id": str(chat_id), "caption": clean_telegram_text(caption)[:1024]}
        if reply_to:
            data["reply_parameters"] = json.dumps({"message_id": reply_to, "allow_sending_without_reply": True})
        try:
            async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
                response = await client.post(
                    f"https://api.telegram.org/bot{token}/sendPhoto",
                    data=data,
                    files={"photo": (filename, image_bytes, "image/png")},
                )
                telegram_result = self._telegram_payload(response, token).get("result") or {}
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Telegram photo upload failed ({type(exc).__name__}).") from None
        db.record_group_message(
            chat_id=chat_id, message_id=telegram_result.get("message_id"), direction="outgoing",
            agent_id=agent_id, sender_id=(telegram_result.get("from") or {}).get("id"),
            sender_name=agent.get("name", "XROB Community"),
            sender_username=agent.get("telegram_username") or "", message_type="photo",
            message_text=(str(caption or "") + f" [{filename}]").strip(),
            telegram_date=telegram_result.get("date"),
        )
        return int(telegram_result.get("message_id") or 0)

    async def _poll_agent(self, agent_id: str, token: str, agent_name: str, agent_version: str = "0.0.0") -> None:
        offset = (db.get_agent(agent_id) or {}).get("poll_offset", 0)
        consecutive_failures = 0
        last_error_signature = ""
        db.add_event(agent_id, "telegram", f"Polling started for {agent_name}.")
        timeout = httpx.Timeout(connect=10, read=40, write=15, pool=10)
        try:
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                await self._check_group_access(client, token, agent_id)
                # Do not consume Telegram updates until the app/agent-code revision's
                # one-time backlog reset has succeeded. Otherwise a stale command
                # could be processed by the newly installed code.
                prepare_failures = 0
                last_prepare_signature = ""
                while self._started:
                    try:
                        await self._prepare_polling(client, token, agent_id, agent_version)
                        self.poll_errors.pop(agent_id, None)
                        self._poll_failure_counts.pop(agent_id, None)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        # Setup calls can be rate-limited too. Honour Telegram's
                        # retry_after and avoid writing the same warning every 20s.
                        safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                        self.poll_errors[agent_id] = f"Could not prepare Telegram long polling: {safe_error}"[:400]
                        prepare_failures += 1
                        self._poll_failure_counts[agent_id] = prepare_failures
                        signature = f"{type(exc).__name__}:{safe_error[:160]}"
                        now = time.monotonic()
                        last_logged = self._poll_error_logged_at.get(agent_id, 0.0)
                        if signature != last_prepare_signature or now - last_logged >= 300:
                            db.add_event(
                                agent_id, "telegram",
                                f"Polling is paused until Telegram setup succeeds ({safe_error}); retrying.",
                                "warning",
                            )
                            self._poll_error_logged_at[agent_id] = now
                            last_prepare_signature = signature
                        await asyncio.sleep(self.polling_retry_delay(agent_id, prepare_failures, exc))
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
                        previous_error = self.poll_errors.pop(agent_id, None)
                        consecutive_failures = 0
                        self._poll_failure_counts.pop(agent_id, None)
                        self.last_poll_success[agent_id] = utc_now()
                        if previous_error:
                            db.add_event(agent_id, "telegram", "Telegram polling recovered; updates are being received again.")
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
                        consecutive_failures += 1
                        self._poll_failure_counts[agent_id] = consecutive_failures
                        signature = f"{type(exc).__name__}:{safe_error[:160]}"
                        now = time.monotonic()
                        last_logged = self._poll_error_logged_at.get(agent_id, 0.0)
                        if signature != last_error_signature or now - last_logged >= 300:
                            db.add_event(agent_id, "telegram", f"Polling error: {safe_error}; retrying.", "warning")
                            self._poll_error_logged_at[agent_id] = now
                            last_error_signature = signature
                        await asyncio.sleep(self.polling_retry_delay(agent_id, consecutive_failures, exc))
        except asyncio.CancelledError:
            raise
        finally:
            db.add_event(agent_id, "telegram", f"Polling stopped for {agent_name}.", "warning")


    async def _prepare_polling(
        self, client: httpx.AsyncClient, token: str, agent_id: str, agent_version: str = "0.0.0",
    ) -> None:
        """Discard queued updates once per app or individual bot-code revision.

        Normal restarts preserve pending messages. A new app or bot-code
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
            db.add_event(agent_id, "telegram", f"Discarded queued Telegram updates once for app/agent-code revision {revision_marker}; future restarts preserve pending messages.")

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
                status = str(raw.get("status") or raw.get("match_status") or "").strip().upper()
                score_match = re.fullmatch(r"\s*(\d+)\s*[-–:]\s*(\d+)\s*", score)
                # A score-shaped value is not proof of a completed match: some
                # providers send 0-0 for fixtures before kick-off. Only accept
                # explicit completed states, or legacy status-less scores for
                # dates strictly before today. Today's games require FT/AET/PEN.
                completed_flag = raw.get("completed", raw.get("is_completed", False))
                explicit_completed = status in COMPLETED_MATCH_STATUSES or provider_completed_flag(completed_flag)
                legacy_completed = not status and match_day < today and bool(score_match)
                if score_match and match_day <= today and (explicit_completed or legacy_completed):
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
            publisher = " ".join(str(news_item.get("source") or "Football news desk").split())[:80]
            published_raw = str(news_item.get("published_at") or "")
            published_label = ""
            try:
                published_label = datetime.fromisoformat(published_raw.replace("Z", "+00:00")).strftime("%d %b %Y")
            except ValueError:
                pass
            if headline:
                date_note = f" · {published_label}" if published_label else ""
                header_lines.append(f"📰 {publisher}{date_note}: {headline}")
                header_lines.append("News is attributed to its publisher; a headline is not treated as official club confirmation.")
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
                    news_item_for_turn = news_headlines[min(0 if target.get("kind") == "barca_fan" else 1, len(news_headlines) - 1)] if turn == 2 and news_headlines else {}
                    line = specialist.debate_statement(
                        turn, topic, int(message_id or 1), previous_line,
                        match_context=team_result, opponent_context=opponent_result,
                        news_headline=news_for_turn,
                        news_source=str(news_item_for_turn.get("source") or ""),
                        news_date=str(news_item_for_turn.get("published_at") or ""),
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

    @staticmethod
    def _fan_match_kind(match: dict[str, str], kind: str) -> tuple[str, str] | None:
        home = str(match.get("home") or "")
        away = str(match.get("away") or "")
        home_key, away_key = canonical_team_key(home), canonical_team_key(away)
        if kind == "barca_fan":
            if home_key == "barcelona":
                return home, away
            if away_key == "barcelona":
                return away, home
        elif kind == "madrid_fan":
            if home_key == "real madrid":
                return home, away
            if away_key == "real madrid":
                return away, home
        return None

    @staticmethod
    def _fixture_hours(match: dict[str, str], timezone_name: str) -> float | None:
        raw = str(match.get("kickoff_utc") or "").strip()
        try:
            kickoff = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if kickoff.tzinfo is None:
                kickoff = kickoff.replace(tzinfo=timezone.utc)
            now = datetime.now(ZoneInfo(timezone_name))
            return (kickoff.astimezone(now.tzinfo) - now).total_seconds() / 3600.0
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            return None

    @staticmethod
    def _fan_full_time_reaction(kind: str, club: str, opponent: str, score: str, club_goals: int, opponent_goals: int) -> str:
        """Write a short, score-aware supporter reaction without inventing match events."""
        goal_difference = abs(int(club_goals) - int(opponent_goals))
        if club_goals > opponent_goals:
            result = "won"
            if goal_difference >= 3:
                energy = "That is a statement result. Enjoy the three points — now back it up in the next game."
            elif goal_difference == 2:
                energy = "A convincing win. The team did the job and gave us something to enjoy tonight."
            else:
                energy = "A tight one, but three points are three points. I was holding my breath near the end."
        elif club_goals < opponent_goals:
            result = "lost"
            if goal_difference >= 3:
                energy = "That scoreline is painful. No excuses — serious questions need answers before the next match."
            elif goal_difference == 2:
                energy = "A rough night and not good enough. The response next match matters now."
            else:
                energy = "That one got away. It hurts more when the margin is so small, but we have to respond."
        else:
            result = "drew"
            energy = (
                "A point each. I wanted the win, but at least the team kept fighting."
                if int(club_goals) > 0 else
                "A goalless night. The defence did its part, but we needed much more going forward."
            )
        if kind == "barca_fan":
            signoff = "Visca Barça! 🔵🔴"
        else:
            signoff = "Hala Madrid! ⚪"
        return f"🏁 FULL TIME · {club} {score} {opponent}\n{club} {result}. {energy} {signoff}"

    async def monitor_club_fan_matches(self, chat_id: str | int) -> None:
        """Monitor Barça/Real fixtures, official lineups, kickoff and full-time.

        ESPN's public scoreboard provides event IDs and current match status; its
        match-summary endpoint is queried near kickoff until both official XIs
        are published. Each stage is independently deduplicated in SQLite.
        """
        global _club_lineup_poll_active
        profiles = {
            str(row.get("kind")): row for row in db.list_agents()
            if row.get("kind") in {"barca_fan", "madrid_fan"}
            and row.get("enabled") and row.get("token_enc")
            and bool((row.get("config") or {}).get("match_updates_enabled", True))
        }
        if not profiles:
            _club_lineup_poll_active = False
            return
        timezone_name = str(db.get_setting("timezone", settings.timezone) or "Africa/Casablanca")
        try:
            local_now = datetime.now(ZoneInfo(timezone_name))
        except (ValueError, ZoneInfoNotFoundError):
            timezone_name = "Africa/Casablanca"
            local_now = datetime.now(ZoneInfo(timezone_name))
        worker = FootballAgent({"timezone": timezone_name, "favorite_leagues": ["LaLiga", "UEFA Champions League"]})
        competitions = ["LaLiga", "UEFA Champions League"]
        days = [local_now.date() + timedelta(days=offset) for offset in (-1, 0, 1, 2)]
        batches = await asyncio.gather(
            *(worker._espn_current_day(day, competitions) for day in days),
            return_exceptions=True,
        )
        matches_by_id: dict[str, dict[str, str]] = {}
        _club_lineup_poll_active = False
        for batch in batches:
            if isinstance(batch, list):
                for match in batch:
                    event_id = str(match.get("event_id") or "").strip()
                    if event_id:
                        matches_by_id[event_id] = match
        for match in matches_by_id.values():
            event_id = str(match.get("event_id") or "")
            key = event_id or "|".join((str(match.get("date") or ""), str(match.get("home") or ""), str(match.get("away") or "")))
            status_value = str(match.get("status") or "SCHEDULED").upper()
            hours_until = self._fixture_hours(match, timezone_name)
            for kind, profile in profiles.items():
                club_pair = self._fan_match_kind(match, kind)
                if not club_pair:
                    continue
                club, opponent = club_pair
                config = profile.get("config") if isinstance(profile.get("config"), dict) else {}
                try:
                    reminder_hours = max(1, min(24, int(config.get("match_reminder_hours", 2))))
                except (TypeError, ValueError, OverflowError):
                    reminder_hours = 2
                local_time = str(match.get("time") or "time TBC")
                # A matchday morning note is sent once, at the configured local
                # time, only if the match is still far enough away that it will
                # not duplicate the short pre-kickoff reminder.
                morning_enabled = bool(config.get("match_morning_updates_enabled", True))
                morning_time = str(config.get("match_morning_time") or "08:00")
                if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", morning_time):
                    morning_time = "08:00"
                match_is_today = str(match.get("date") or "") == local_now.date().isoformat()
                if (
                    morning_enabled and match_is_today and status_value == "SCHEDULED"
                    and hours_until is not None and hours_until > reminder_hours
                    and local_now.strftime("%H:%M") >= morning_time
                    and claim_club_fan_stage(kind, key, "morning")
                ):
                    try:
                        emoji = "🔵🔴" if kind == "barca_fan" else "⚪"
                        signoff = "Visca Barça!" if kind == "barca_fan" else "Hala Madrid!"
                        await self.send_message(
                            profile["id"], chat_id,
                            f"{emoji} MATCHDAY · {club} play today vs {opponent} at {local_time} {signoff}",
                            allow_peer_reaction=False,
                        )
                        finish_club_fan_stage(kind, key, "morning")
                        db.add_event(profile["id"], "club-match", f"Sent the matchday morning note for {club} vs {opponent}.")
                    except Exception as exc:
                        db.add_event(profile["id"], "club-match", f"Matchday morning note failed ({type(exc).__name__}); duplicate delivery suppressed.", "warning")
                if status_value == "SCHEDULED" and hours_until is not None and 0 < hours_until <= reminder_hours:
                    if claim_club_fan_stage(kind, key, "reminder"):
                        try:
                            emoji = "🔵🔴" if kind == "barca_fan" else "⚪"
                            club_line = "Visca Barça!" if kind == "barca_fan" else "Hala Madrid!"
                            await self.send_message(
                                profile["id"], chat_id,
                                f"{emoji} MATCH REMINDER\n{club} vs {opponent}\nKick-off: {local_time} · {timezone_name}\nI'm ready for this one. {club_line}",
                                allow_peer_reaction=False,
                            )
                            finish_club_fan_stage(kind, key, "reminder")
                            db.add_event(profile["id"], "club-match", f"Sent the pre-match reminder for {club} vs {opponent}.")
                        except Exception as exc:
                            db.add_event(profile["id"], "club-match", f"Pre-match reminder delivery failed ({type(exc).__name__}).", "warning")
                # Begin watching earlier than the usual publication window and
                # continue for up to one hour after kickoff if the provider lags.
                if status_value in {"SCHEDULED", "LIVE"} and hours_until is not None and -1.0 <= hours_until <= 3.5:
                    _club_lineup_poll_active = True
                    lineups = await worker._espn_official_lineups(match)
                    expected = {canonical_team_key(str(match.get("home") or "")), canonical_team_key(str(match.get("away") or ""))}
                    found = {canonical_team_key(str(item.get("team") or "")) for item in lineups}
                    if lineups and expected.issubset(found):
                        try:
                            # Render before claiming the irreversible delivery
                            # marker. A local image-generation failure can then
                            # be retried on the next five-minute monitor cycle.
                            card = await worker._lineup_card_for_match(match, lineups)
                        except Exception as exc:
                            db.add_event(profile["id"], "club-match", f"Official lineup image could not be rendered ({type(exc).__name__}); it will be retried.", "warning")
                        else:
                            if claim_club_fan_stage(kind, key, "lineup"):
                                try:
                                    emoji = "🔵🔴" if kind == "barca_fan" else "⚪"
                                    caption = f"{emoji} OFFICIAL LINEUPS · {club} vs {opponent}\nThe starting XIs are confirmed. Let's see how this one is set up."
                                    await self.send_agent_photo(
                                        profile["id"], chat_id, card, caption,
                                        filename=f"{kind}-official-lineups.png",
                                    )
                                    finish_club_fan_stage(kind, key, "lineup")
                                    db.add_event(profile["id"], "club-match", f"Published official starting lineups for {club} vs {opponent}.")
                                except Exception as exc:
                                    db.add_event(profile["id"], "club-match", f"Official lineup image delivery failed ({type(exc).__name__}); duplicate delivery suppressed.", "warning")
                if status_value == "LIVE" and claim_club_fan_stage(kind, key, "live"):
                    try:
                        emoji = "🔵🔴" if kind == "barca_fan" else "⚪"
                        await self.send_message(
                            profile["id"], chat_id,
                            f"{emoji} KICK-OFF · {club} vs {opponent} is underway. I'm watching this one — full-time reaction coming when the result is final.",
                            allow_peer_reaction=False,
                        )
                        finish_club_fan_stage(kind, key, "live")
                        db.add_event(profile["id"], "club-match", f"Sent kickoff update for {club} vs {opponent}.")
                    except Exception as exc:
                        db.add_event(profile["id"], "club-match", f"Kickoff update failed ({type(exc).__name__}); duplicate delivery suppressed.", "warning")
                score = str(match.get("score") or "").strip()
                if status_value in COMPLETED_MATCH_STATUSES and score:
                    try:
                        left, right = [int(part.strip()) for part in re.split(r"[-–:]", score, maxsplit=1)]
                        home_is_club = canonical_team_key(str(match.get("home") or "")) == canonical_team_key(club)
                        club_goals, opponent_goals = (left, right) if home_is_club else (right, left)
                        club_score = f"{club_goals}-{opponent_goals}"
                        reaction = self._fan_full_time_reaction(kind, club, opponent, club_score, club_goals, opponent_goals)
                    except (ValueError, TypeError):
                        db.add_event(profile["id"], "club-match", f"Ignored malformed final score for {club} vs {opponent}.", "warning")
                    else:
                        if claim_club_fan_stage(kind, key, "result"):
                            try:
                                await self.send_message(profile["id"], chat_id, reaction, allow_peer_reaction=False)
                                finish_club_fan_stage(kind, key, "result")
                                db.add_event(profile["id"], "club-match", f"Sent full-time reaction for {club} vs {opponent} ({club_score}).")
                            except Exception as exc:
                                db.add_event(profile["id"], "club-match", f"Full-time reaction delivery failed ({type(exc).__name__}); duplicate delivery suppressed.", "warning")

    async def react_to_verified_club_results(self, chat_id: str | int) -> None:
        """Backward-compatible entrypoint; the match watcher now owns all fan stages."""
        await self.monitor_club_fan_matches(chat_id)

    @staticmethod
    def _web_search_query(text: str) -> str:
        """Extract an explicit natural-language request for public web search."""
        value = " ".join(str(text or "").split()).strip()
        patterns = (
            r"\bsearch (?:the )?(?:web|internet|online) for\s+(.+)$",
            r"\blook up online\s+(.+)$",
            r"\bfind online\s+(.+)$",
            r"\bgoogle\s+(.+)$",
        )
        for pattern in patterns:
            match = re.search(pattern, value, flags=re.IGNORECASE)
            if match:
                query = match.group(1).strip(" .?!\t")[:180]
                if len(query) >= 3:
                    return query
        return ""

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

    async def route_owner_message(
        self, chat_id: str | int, message_id: int | None, text: str,
        sender: dict[str, Any], *, is_owner: bool = True,
    ) -> None:
        """Route one group message through the built-in app intelligence layer."""
        if not claim_group_trigger(chat_id, message_id, "owner-natural-route"):
            return

        search_query = self._web_search_query(text)
        if search_query:
            president = next((item for item in db.list_agents() if item.get("kind") == "community" and item.get("enabled") and self.can_deliver_agent(item)), None)
            if president:
                try:
                    specialist = create_agent("community", president.get("config") or {})
                    specialist.sender = dict(sender or {})
                    response = await specialist.handle_command("search", search_query, chat_id)
                    if response:
                        await self.send_agent_report(president["id"], chat_id, response, specialist, message_id)
                        db.add_event(president["id"], "web-search", f"Handled natural-language web search: {search_query[:120]}")
                except Exception as exc:
                    db.add_event(president["id"], "web-search", f"Natural-language web search failed ({type(exc).__name__}).", "warning")
                    try:
                        await self.send_message(president["id"], chat_id, "The search service is unavailable right now. Try /search again shortly.", message_id, allow_peer_reaction=False)
                    except Exception:
                        pass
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
            if is_owner:
                name_prefix = f"{first_name}, " if first_name else ""
                greetings = (
                    f"👑 Welcome back, {name_prefix}Your Majesty. Good to see you — what shall we tackle?",
                    f"At your service, {name_prefix}My King 👑 What's first on the agenda?",
                    f"Your Majesty {first_name}! The community is here. What do you need today?" if first_name else "Your Majesty! The community is here. What do you need today?",
                    f"👑 My King {first_name}, I'm here. Shall we get something done or just have a chat?" if first_name else "👑 My King, I'm here. Shall we get something done or just have a chat?",
                    f"Welcome back, {name_prefix}Your Majesty 😄 The specialists are ready when you are.",
                )
            else:
                greetings = (
                    f"Hey {first_name}! Welcome in 😄 What are we talking about?" if first_name else "Hey everyone! Good to see you 😄",
                    f"Welcome, {first_name}! Pull up a chair — what's happening?" if first_name else "Welcome in, everyone! What's happening?",
                    f"Hey {first_name}, glad you're here. What's on your mind?" if first_name else "Hey there! What's on your mind?",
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
            if greeter and claim_response_cooldown(chat_id, "community", "owner-thanks" if is_owner else "member-thanks", 45):
                try:
                    thanks_reply = (
                        "Anytime, My King 👑 Glad to help. What else do you need?"
                        if is_owner else "Anytime, happy to help 😄 What else is on your mind?"
                    )
                    await self.send_message(greeter["id"], chat_id, thanks_reply, message_id, allow_peer_reaction=False)
                except Exception as exc:
                    db.add_event("community", "routing", f"President thank-you reply failed ({type(exc).__name__}).", "warning")
            return

        # Match facts use the fixture/results feeds, not generic fan banter.
        # This makes "last score" and "next game" questions data-backed.
        match_data_request = CommunityBrain.football_match_data_query(text)
        if match_data_request:
            fan_kind, mode = match_data_request
            available = [row for row in db.list_agents() if row.get("enabled") and self.can_deliver_agent(row)]
            host = next((row for row in available if row.get("kind") == fan_kind), None)
            host = host or next((row for row in available if row.get("kind") == "football"), None)
            if host:
                specialist = create_agent(host["kind"], host.get("config") or {})
                specialist.sender = dict(sender or {})
                try:
                    timezone_name = str((host.get("config") or {}).get("timezone") or settings.timezone)
                    today = datetime.now(ZoneInfo(timezone_name)).date()
                    data_worker = FootballAgent({"timezone": timezone_name, "favorite_leagues": ["LaLiga", "UEFA Champions League"]})
                    if mode == "result":
                        start = today - timedelta(days=30)
                        matches = await data_worker._fixtures_for_range(start, 31)
                        candidates = [
                            item for item in matches
                            if str(item.get("status") or "").upper() in COMPLETED_MATCH_STATUSES
                            and str(item.get("score") or "").strip()
                            and self._fan_match_kind(item, fan_kind)
                        ]
                        candidates.sort(key=lambda item: (str(item.get("date") or ""), str(item.get("time") or "")), reverse=True)
                        if candidates:
                            match = candidates[0]
                            club, opponent = self._fan_match_kind(match, fan_kind)
                            left, right = [int(part) for part in re.split(r"[-–:]", match["score"], maxsplit=1)]
                            is_home = _team_key(match.get("home", "")) == _team_key(club)
                            club_goals, rival_goals = (left, right) if is_home else (right, left)
                            outcome = "won" if club_goals > rival_goals else "lost" if club_goals < rival_goals else "drew"
                            response = (
                                f"🏁 Latest verified result · {club} {club_goals}-{rival_goals} {opponent}\n"
                                f"{match.get('league') or 'Football'} · {match.get('date') or 'Date unavailable'}\n"
                                f"{club} {outcome}. That's the latest completed score in the fixture feed."
                            )
                        else:
                            response = f"I checked the recent results feed but couldn't find a verified completed score for {('Barcelona' if fan_kind == 'barca_fan' else 'Real Madrid')} in the last 30 days. I won't guess."
                    else:
                        matches = await data_worker._fixtures_for_range(today, 15)
                        candidates = [
                            item for item in matches
                            if str(item.get("status") or "").upper() not in (COMPLETED_MATCH_STATUSES | {"POSTPONED", "CANCELLED", "CANCELED", "ABD", "AWD", "WO"})
                            and str(item.get("date") or "") >= today.isoformat()
                            and self._fan_match_kind(item, fan_kind)
                        ]
                        candidates.sort(key=lambda item: (str(item.get("date") or ""), str(item.get("time") or "")))
                        if candidates:
                            match = candidates[0]
                            club, opponent = self._fan_match_kind(match, fan_kind)
                            response = (
                                f"📅 Next fixture · {club} vs {opponent}\n"
                                f"{match.get('league') or 'Football'} · {match.get('date') or 'Date TBC'} · {match.get('time') or 'time TBC'} ({timezone_name})\n"
                                "I'll watch for the official lineups when they are published."
                            )
                        else:
                            response = f"I checked the upcoming fixture feed but couldn't verify the next match for {('Barcelona' if fan_kind == 'barca_fan' else 'Real Madrid')} yet. I won't invent a fixture."
                    await self.send_agent_report(host["id"], chat_id, response, specialist, message_id)
                    db.add_event(host["id"], "football-data", f"Answered a {mode} question from the current fixture/results feed.")
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    db.add_event(host["id"], "football-data", f"Club match-data lookup failed ({type(exc).__name__}).", "warning")
                    await self.send_message(host["id"], chat_id, "I couldn't verify that match information from the football feeds just now, so I won't guess. Try again shortly.", message_id, allow_peer_reaction=False)
                return

        # Current football questions must trigger a real public-web lookup,
        # not the static fixture reply or a generic fan phrase.
        research_request = CommunityBrain.football_research_query(text)
        if research_request:
            subject, query = research_request
            available = [row for row in db.list_agents() if row.get("enabled") and self.can_deliver_agent(row)]
            preferred_kind = "barca_fan" if subject == "Barcelona" else "madrid_fan" if subject == "Real Madrid" else "football"
            host = next((row for row in available if row.get("kind") == preferred_kind), None)
            host = host or next((row for row in available if row.get("kind") == "football"), None)
            host = host or next((row for row in available if row.get("kind") == "community"), None)
            if host:
                try:
                    researcher = create_internal_skill("transfer_radar", {"timezone": settings.timezone})
                    results = await asyncio.wait_for(researcher.search_web(query, 5), timeout=22.0)
                    response = CommunityBrain.format_research_results(subject, results, owner=is_owner)
                    specialist = create_agent(host["kind"], host.get("config") or {})
                    specialist.sender = dict(sender or {})
                    await self.send_agent_report(host["id"], chat_id, response, specialist, message_id)
                    db.add_event(host["id"], "football-research", f"Searched public reporting for {subject}; {len(results)} usable result(s).")
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    db.add_event(host["id"], "football-research", f"Current football research failed ({type(exc).__name__}).", "warning")
                    try:
                        await self.send_message(host["id"], chat_id, "I couldn't reach the public football-news feeds just now, so I won't guess. Please try again shortly.", message_id, allow_peer_reaction=False)
                    except Exception:
                        pass
                return

        # Embedded skills are routed through their real host bot. They never
        # own Telegram tokens, pollers, dashboard cards or separate profiles.
        lowered_skill_text = text.casefold()
        skill_matches: list[tuple[int, str, dict[str, Any]]] = []
        available_rows = db.list_agents()
        for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items():
            skill_class = _INTERNAL_SKILL_TYPES.get(skill_kind)
            host = next((row for row in available_rows if row.get("kind") == host_kind and row.get("enabled") and self.can_deliver_agent(row)), None)
            if not skill_class or not host:
                continue
            score = max((len(str(term)) for term in skill_class.natural_language_triggers if self._contains_trigger(lowered_skill_text, str(term))), default=0)
            if score:
                skill_matches.append((score, skill_kind, host))
        if skill_matches:
            skill_matches.sort(key=lambda row: row[0], reverse=True)
            _, skill_kind, host = skill_matches[0]
            skill_config = internal_skill_config(host, skill_kind)
            if claim_response_cooldown(chat_id, host["id"], f"skill:{skill_kind}", 8):
                try:
                    specialist = create_internal_skill(skill_kind, skill_config)
                    specialist.sender = dict(sender or {})
                    response = await specialist.handle_command(specialist.natural_language_command, text.strip()[:1000], chat_id)
                    if response:
                        await self.send_agent_report(host["id"], chat_id, response, specialist, message_id)
                        db.add_event(host["id"], "internal-skill", f"{skill_kind} handled an automatic community request.")
                except Exception as exc:
                    db.add_event(host["id"], "internal-skill", f"{skill_kind} request failed ({type(exc).__name__}).", "warning")
            return

        # The built-in App Brain scores intent and records a compact diagnostic;
        # the specialist router below executes the selected app capability.
        ai_route = await community_brain.route_message(
            self, chat_id, message_id, text, sender, is_owner=is_owner,
        )
        if ai_route == "handled":
            return

        matches: list[tuple[int, dict[str, Any], str, str]] = []
        brain_analysis = (sender or {}).get("app_brain_intent") or {}
        brain_kind = str(brain_analysis.get("intent") or "")
        brain_scores = brain_analysis.get("scores") if isinstance(brain_analysis.get("scores"), dict) else {}
        for item in db.list_agents():
            if not item.get("enabled") or item.get("kind") == "community" or not self.can_deliver_agent(item):
                continue
            try:
                cls = get_agent_class(item["kind"])
            except ValueError:
                continue
            command, argument, _ = self._parse_message(text, item.get("telegram_username") or "", item["kind"])
            lowered = text.casefold()
            # Fan agents should handle supporter opinions and banter, not hijack
            # factual fixture/score questions merely because a club is mentioned.
            if item["kind"] in {"barca_fan", "madrid_fan"}:
                explicit_score = 0
            else:
                explicit_score = max((len(str(term)) for term in cls.natural_language_triggers if self._contains_trigger(lowered, str(term))), default=0)
            smart_score = self._smart_intent_score(str(item["kind"]), lowered)
            brain_score = int(brain_scores.get(str(item["kind"]), 0) or 0)
            score = max(explicit_score, smart_score, brain_score)
            if brain_kind == str(item["kind"]):
                score += 15
            if not command and smart_score:
                command = str(getattr(cls, "natural_language_command", "help") or "help")
                argument = text.strip()[:1000]
            if item["kind"] in {"barca_fan", "madrid_fan"} and command:
                normalized_fan_text = CommunityBrain.normalize_text(text)
                if any(term in normalized_fan_text for term in ("last five", "last 5", "recent form", "current form", "team form", "how is the form", "form")):
                    command = "form"
                elif any(term in normalized_fan_text for term in ("next match", "next game", "next fixture", "upcoming fixture", "next opponent", "who do they play next")):
                    command = "next"
                elif any(term in normalized_fan_text for term in ("last result", "latest result", "last match", "last game", "latest score", "what was the score")):
                    command = "last"
                elif any(term in normalized_fan_text for term in ("latest news", "news", "transfer", "injury", "injured", "squad update", "squad news")):
                    command = "news"
                elif any(term in normalized_fan_text for term in ("analyze", "analyse", "analysis", "how are they doing", "overall picture")):
                    command = "analyze"
            if command:
                if item["kind"] == "weather":
                    if any(self._contains_trigger(lowered, term) for term in ("tomorrow", "next day")) and any(self._contains_trigger(lowered, term) for term in ("weather", "forecast", "rain", "temperature")):
                        command = "tomorrow"
                    elif "rain" in lowered or "umbrella" in lowered or "shta" in lowered:
                        command = "rain"
                    elif "uv" in lowered:
                        command = "uv"
                    elif "forecast" in lowered or "next few days" in lowered:
                        command = "forecast"
                mentions_barca = any(self._contains_trigger(lowered, term) for term in ("barcelona", "barça", "barca"))
                mentions_madrid = any(self._contains_trigger(lowered, term) for term in ("real madrid", "madrid", "madridista"))
                if mentions_barca != mentions_madrid:
                    if item["kind"] == "barca_fan":
                        score += 100 if mentions_barca else -100
                    elif item["kind"] == "madrid_fan":
                        score += 100 if mentions_madrid else -100
                if score > 0:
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
            command_owner_id = self._unaddressed_command_owner(command)
            if command_owner_id != agent_id:
                return

        embedded_kind = self._internal_skill_for_command(command)
        if embedded_kind and INTERNAL_SKILL_HOSTS.get(embedded_kind) == agent.get("kind"):
            try:
                skill = create_internal_skill(embedded_kind, internal_skill_config(agent, embedded_kind))
                skill.sender = dict(sender or {})
                response = await skill.handle_command(command, argument, chat_id)
                if response:
                    await self.send_agent_report(agent_id, chat_id, response, skill, int(message_id) if message_id is not None else None)
                    db.add_event(agent_id, "internal-skill", f"Handled /{command} through embedded skill {embedded_kind}.")
            except Exception as exc:
                db.add_event(agent_id, "internal-skill", f"Command /{command} failed ({type(exc).__name__}).", "warning")
                try:
                    await self.send_message(agent_id, chat_id, "I couldn't complete that report just now. Please try again shortly.", int(message_id) if message_id is not None else None, allow_peer_reaction=False)
                except Exception:
                    pass
            return

        # Only plain human text can trigger a greeting or natural-language route.
        # Slash commands and Telegram service events never enter this path.
        is_plain_chat = bool(text and not text.lstrip().startswith("/"))
        if king_speaking and is_plain_chat:
            self.group_access[agent_id] = "observed"
            await self.route_owner_message(chat_id, int(message_id) if message_id else None, text, sender)
            return

        if (
            is_group and is_plain_chat and configured_group
            and str(chat_id).strip() == configured_group
            and community_brain.enabled and community_brain.all_members
        ):
            self.group_access[agent_id] = "observed"
            await self.route_owner_message(
                chat_id, int(message_id) if message_id else None, text, sender, is_owner=False,
            )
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

    @staticmethod
    def _internal_skill_for_command(command: str) -> str | None:
        clean = str(command or "").casefold().lstrip("/")
        if clean in {"help", "start", "id", "chatid", "report", "status"}:
            return None
        for skill_kind, skill_class in _INTERNAL_SKILL_TYPES.items():
            names = {str(entry.get("command", "")).casefold() for entry in skill_class.telegram_commands}
            if clean in names:
                return skill_kind
        return None

    def _unaddressed_command_owner(self, command: str) -> str | None:
        """Choose exactly one configured host bot for a bare group command."""
        available = [
            item for item in db.list_agents()
            if item.get("enabled") and self.can_deliver_agent(item)
        ]
        if not available:
            return None
        by_kind = {item.get("kind"): item for item in available}
        if command in {"start", "help", "id", "chatid", "whoami", "myid", "king", "hail", "welcome", "privacy", "search", "web", "websearch"}:
            return (by_kind.get("community") or sorted(available, key=lambda row: row.get("id", ""))[0])["id"]
        if command == "debate":
            # A bare /debate is coordinated by one poller only. Prefer the
            # President because it owns community commands; fall back to a fan
            # when no President bot is configured. Explicit @username commands
            # are routed separately to the addressed bot.
            chosen = by_kind.get("community") or by_kind.get("barca_fan") or by_kind.get("madrid_fan")
            return chosen.get("id") if chosen else None
        skill_kind = self._internal_skill_for_command(command)
        if skill_kind:
            host = by_kind.get(INTERNAL_SKILL_HOSTS[skill_kind])
            if host:
                return str(host["id"])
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

    @classmethod
    def _smart_intent_score(cls, kind: str, text: str) -> int:
        """Small, explainable intent classifier for command-free routing.

        It is deliberately deterministic: all routing works without a model,
        account, API key, subscription or external AI service.
        """
        patterns: dict[str, tuple[str, ...]] = {
            "weather": ("weather", "forecast", "rain", "raining", "temperature", "wind", "windy", "humidity", "humid", "uv", "sunny", "cloudy", "meteo", "ta9s", "shta", "chta"),
            "solar": ("solar", "solar panel", "pv", "battery", "battery level", "battery percentage", "state of charge", "inverter", "charging", "discharging", "electricity", "grid power", "pv output", "energy production", "power consumption"),
            "barca_fan": (
                "barcelona form", "barca form", "barça form", "form barcelona", "form barca", "form of barcelona", "form of barca",
                "barcelona current form", "barca current form", "how is barcelona doing", "how is barca doing", "how are barcelona doing",
                "barcelona last five", "barca last five", "barcelona last result", "barca last result", "barcelona next match", "barca next match",
                "barcelona next fixture", "barcelona latest news", "barca injury news", "analyze barcelona", "analyse barcelona",
                "visca barca", "barcelona should", "barca should", "barcelona need", "barca need", "what do you think of barcelona",
                "what do you think of barca", "barcelona pressing", "barca pressing", "barcelona are better", "barca are better",
                "barca fan", "barcelona fan", "cule", "cules", "el clasico opinion", "who is better barcelona",
            ),
            "madrid_fan": (
                "real madrid form", "madrid form", "form real madrid", "form madrid", "form of real madrid", "real madrid current form",
                "madrid current form", "how is real madrid doing", "how is madrid doing", "real madrid last five", "real madrid last result",
                "real madrid next match", "real madrid next fixture", "real madrid latest news", "real madrid injury news",
                "analyze real madrid", "analyse real madrid", "hala madrid", "real madrid should", "madrid should", "real madrid need",
                "madrid need", "what do you think of real madrid", "real madrid are better", "madrid are better", "real madrid fan",
                "madridista", "madrid pressing", "who is better real madrid",
            ),
            "football": ("football", "soccer", "match", "matches", "next match", "last match", "upcoming match", "fixture", "fixtures", "who won", "latest result", "score", "scoreline", "goal", "kickoff", "kick off", "what time does", "when does", "who are they playing", "champions league", "premier league", "laliga", "la liga", "standings", "lineup", "line-up", "football news", "latest football news", "latest barcelona news", "latest real madrid news", "what is happening with barcelona", "what is happening with real madrid"),
            "transfer_radar": ("transfer", "transfers", "signing", "signed", "deal agreed", "loan deal", "contract extension", "release clause", "transfer window", "bid for"),
            "squad_scout": ("injury", "injured", "injuries", "suspension", "suspended", "unavailable", "fitness", "lineup news", "squad news", "return date", "back in training"),
            "league_race": ("league table", "standings", "title race", "top four", "relegation", "points gap", "who is top", "who leads the league"),
            "intelligence_keeper": ("community stats", "group stats", "group activity", "what did we discuss", "what we discussed", "summary of what", "weekly summary", "community insights", "chat summary", "conversation summary"),
            "quality_guardian": ("healthcheck", "health check", "agent health", "app health", "app healthy", "system errors", "check xrob", "is everything working", "bots not working", "bots working", "application error", "are the bots working"),
        }
        found = [term for term in patterns.get(str(kind), ()) if cls._contains_trigger(text, term)]
        # Handle natural phrasing such as "How is Barcelona's form lately?" by
        # combining a club mention with a clearly data-oriented question term.
        if kind in {"barca_fan", "madrid_fan"}:
            club_terms = ("barcelona", "barca", "barça") if kind == "barca_fan" else ("real madrid", "madrid", "madridista")
            data_terms = ("form", "recent form", "last five", "last 5", "news", "analyze", "analyse", "analysis", "doing")
            has_club = any(cls._contains_trigger(text, term) for term in club_terms)
            matched_data = [term for term in data_terms if cls._contains_trigger(text, term)]
            if has_club and matched_data:
                return 85 + max(map(len, matched_data))
        if not found:
            return 0
        # Specific specialist terms outrank broad Football Pro topics.
        if kind in {"transfer_radar", "squad_scout", "league_race", "intelligence_keeper", "quality_guardian"}:
            return 100 + max(map(len, found))
        if kind in {"barca_fan", "madrid_fan"}:
            return 85 + max(map(len, found))
        if kind == "weather":
            return 75 + max(map(len, found))
        if kind == "solar":
            return 74 + max(map(len, found))
        if kind == "football":
            return 40 + max(map(len, found))
        return 0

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
        specialist.sender["chat_id"] = str(chat_id)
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
    def _within_schedule_window(now: datetime, schedule_time: str, grace_seconds: int = 4 * 60 * 60) -> bool:
        """Allow a bounded four-hour catch-up after a restart or brief outage."""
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
                issue = (agent["id"], "agent_type")
                if issue not in self._warned_schedule_issues:
                    db.add_event(agent["id"], "scheduler", f"Agent type '{agent['kind']}' is unavailable; schedule skipped.", "warning")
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

class AgentAutonomyManager:
    """Coordinates low-noise embedded specialist skills and cross-agent events."""

    def __init__(self, hub: TelegramHub) -> None:
        self.hub = hub
        self.task: asyncio.Task | None = None
        self.running = False
        self._tick_lock = asyncio.Lock()
        self._last_loop_error: float = 0.0

    async def start(self) -> None:
        if self.task and not self.task.done():
            return
        self.running = True
        self.task = asyncio.create_task(self._loop(), name="xrob-agent-autonomy")

    async def stop(self) -> None:
        self.running = False
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def _loop(self) -> None:
        # Give the Telegram hub a moment to establish its transport before the
        # first autonomous cycle. Thereafter, work is interval-gated in SQLite.
        await asyncio.sleep(20)
        while self.running:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("Agent autonomy tick failed")
                now = asyncio.get_running_loop().time()
                if now - self._last_loop_error > 300:
                    self._last_loop_error = now
                    db.add_event(None, "autonomy", f"Agent coordination cycle failed ({type(exc).__name__}); it will retry.", "error")
            await asyncio.sleep(60)

    async def _publish(
        self, agent: dict[str, Any], outcome: dict[str, Any], group_id: str,
        *, event_prefix: str = "",
    ) -> str:
        message = str(outcome.get("message") or "").strip()
        dedupe_key = str(outcome.get("dedupe_key") or "").strip()
        if not message or not dedupe_key:
            return "empty"
        full_key = f"{event_prefix}{dedupe_key}" if event_prefix else dedupe_key
        if not self.hub.can_deliver_agent(agent):
            return "no_transport"
        if db.autonomous_publication_exists(full_key):
            state_update = outcome.get("state_update")
            if isinstance(state_update, dict):
                for state_key, state_value in state_update.items():
                    db.set_agent_state(agent["id"], str(state_key), str(state_value))
            return "throttled_or_duplicate"
        if not db.claim_autonomous_publication(agent["id"], group_id, full_key, min_gap_seconds=900, daily_limit=6):
            return "throttled_or_duplicate"
        try:
            # An embedded skill publishes through its host bot; the report body keeps
            # the specialist identity clear without creating another bot account.
            label = f"{agent.get('name') or 'XROB specialist'}"
            icon = ""
            try:
                icon = str(get_agent_class(agent["kind"]).icon or "")
            except ValueError:
                pass
            wrapped = f"{icon} {label}\n{message}".strip()
            await self.hub.send_message(agent["id"], group_id, wrapped, allow_peer_reaction=False)
            db.mark_autonomous_publication(full_key, "sent")
            db.set_agent_state(agent["id"], "last_autonomous_publication", utc_now())
            state_update = outcome.get("state_update")
            if isinstance(state_update, dict):
                for state_key, state_value in state_update.items():
                    db.set_agent_state(agent["id"], str(state_key), str(state_value))
            db.add_event(agent["id"], "autonomy", "Published a new, deduplicated autonomous update.")
        except Exception as exc:
            # A transport timeout is ambiguous: never resend an update that
            # Telegram may already have accepted.
            db.mark_autonomous_publication(full_key, "uncertain")
            db.add_event(agent["id"], "autonomy", f"Autonomous delivery could not be confirmed ({type(exc).__name__}); duplicate retry suppressed.", "warning")
            return "failed"

        event_type = str(outcome.get("event_type") or "").strip()
        targets = outcome.get("targets") or []
        if event_type and isinstance(targets, list) and targets:
            db.enqueue_agent_event(full_key, event_type, outcome.get("payload") or {}, [str(x) for x in targets])
        return "sent"

    @staticmethod
    def _event_attempts(event: dict[str, Any]) -> int:
        try:
            return max(0, min(100, int(event.get("attempts") or 0)))
        except (TypeError, ValueError, OverflowError):
            return 100  # malformed retry count must not loop forever

    async def _process_events(self, group_id: str) -> None:
        events = db.pending_agent_events(20)
        profiles = db.list_agents()
        allowed_kinds = set(available_agent_types()) | set(INTERNAL_SKILL_KINDS)
        for event in events:
            try:
                event_id = int(event.get("id"))
            except (TypeError, ValueError, OverflowError):
                db.add_event(None, "autonomy", "Discarded a cross-agent event with an invalid identifier.", "warning")
                continue
            try:
                created = datetime.fromisoformat(str(event.get("created_at") or "").replace("Z", "+00:00"))
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - created.astimezone(timezone.utc) > timedelta(hours=48):
                    db.finish_agent_event(event_id)
                    db.add_event(None, "autonomy", f"Discarded stale cross-agent event {str(event.get('event_type') or 'unknown')[:80]} after 48 hours.", "warning")
                    continue
            except (TypeError, ValueError, OverflowError):
                db.finish_agent_event(event_id)
                db.add_event(None, "autonomy", "Discarded a malformed cross-agent event timestamp.", "warning")
                continue

            target_kind = str(event.get("target_kind") or "")
            if target_kind in INTERNAL_SKILL_HOSTS:
                host_kind = INTERNAL_SKILL_HOSTS[target_kind]
                target = next((item for item in profiles if item.get("kind") == host_kind and item.get("enabled") and self.hub.can_deliver_agent(item)), None)
                specialist = create_internal_skill(target_kind, internal_skill_config(target, target_kind)) if target else None
            else:
                target = next((item for item in profiles if item.get("kind") == target_kind and item.get("enabled")), None)
                specialist = create_agent(target_kind, target.get("config") or {}) if target else None
            if not target or not specialist:
                db.finish_agent_event(event_id)
                continue
            try:
                event_payload = event.get("payload")
                if not isinstance(event_payload, dict):
                    event_payload = {}
                if str(event.get("event_type") or "") == "community_context":
                    # One peer is invited to contribute after the lead agent;
                    # a shared cooldown keeps this from becoming a bot debate.
                    db.set_agent_state(
                        str(target.get("id") or ""), "last_community_context",
                        json.dumps(event_payload, ensure_ascii=False)[:4000],
                    )
                    try:
                        if (
                            community_brain.enabled
                            and self.hub.can_deliver_agent(target)
                            and claim_response_cooldown(group_id, "__app_brain__", "peer-followup", 900)
                        ):
                            peer_agent = target
                            if target_kind in INTERNAL_SKILL_HOSTS:
                                peer_agent = {**target, "kind": target_kind, "name": _INTERNAL_SKILL_TYPES[target_kind].display_name}
                            peer_outcome = await community_brain.colleague_followup(peer_agent, event_payload, group_id)
                            if isinstance(peer_outcome, dict) and peer_outcome:
                                await self._publish(target, peer_outcome, group_id, event_prefix="conversation:")
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        db.add_event(target.get("id"), "app-brain", f"Peer collaboration was skipped ({type(exc).__name__}).", "warning")
                    db.finish_agent_event(event_id)
                    continue
                outcome = await specialist.on_agent_event(
                    str(event.get("event_type") or ""), event_payload,
                    {"group_id": group_id, "event": event},
                )
                if isinstance(outcome, dict) and outcome.get("internal_event_type"):
                    # Specialists can enrich shared context without each
                    # generating a Telegram post. Bound depth and destinations.
                    try:
                        depth = max(0, min(10, int(event_payload.get("_xrob_depth") or 0)))
                    except (TypeError, ValueError, OverflowError):
                        depth = 2  # malformed depth fails closed
                    raw_targets = outcome.get("internal_targets") or []
                    targets = (
                        [str(value) for value in raw_targets if str(value) in allowed_kinds][:10]
                        if isinstance(raw_targets, list) else []
                    )
                    if depth < 2 and targets:
                        raw_internal_payload = outcome.get("internal_payload")
                        internal_payload = dict(raw_internal_payload) if isinstance(raw_internal_payload, dict) else {}
                        internal_payload["_xrob_depth"] = depth + 1
                        internal_type = str(outcome["internal_event_type"])[:80]
                        internal_key = f"{event.get('event_key')}:{event.get('target_kind')}:{internal_type}"
                        db.enqueue_agent_event(internal_key, internal_type, internal_payload, targets)
                    db.finish_agent_event(event_id)
                    continue

                if isinstance(outcome, dict) and outcome:
                    status_value = await self._publish(target, outcome, group_id, event_prefix="event:")
                    if status_value == "throttled_or_duplicate":
                        # A duplicate is complete; a global cooldown leaves
                        # the event pending for the next scheduler tick.
                        if db.autonomous_publication_exists("event:" + str(outcome.get("dedupe_key") or "")):
                            db.finish_agent_event(event_id)
                        else:
                            break
                        continue
                    if status_value == "no_transport":
                        db.finish_agent_event(event_id, failed=True)
                        if self._event_attempts(event) >= 12:
                            db.finish_agent_event(event_id)
                        continue
                    if status_value == "failed":
                        db.finish_agent_event(event_id, failed=True)
                        if self._event_attempts(event) >= 3:
                            db.finish_agent_event(event_id)
                        continue
                db.finish_agent_event(event_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                db.finish_agent_event(event_id, failed=True)
                db.add_event(
                    target.get("id") if isinstance(target, dict) else None,
                    "autonomy",
                    f"Cross-agent event {str(event.get('event_type') or 'unknown')[:80]} failed ({type(exc).__name__}).",
                    "warning",
                )
                if self._event_attempts(event) >= 3:
                    db.finish_agent_event(event_id)

    async def tick(self) -> None:
        if self._tick_lock.locked():
            return
        async with self._tick_lock:
            await self._tick_cycle()

    async def _tick_cycle(self) -> None:
        group_id = str(db.get_setting("telegram_group_id", settings.telegram_group_id) or "").strip()
        if not group_id:
            return
        await self._process_events(group_id)
        now_utc = datetime.now(timezone.utc)
        hosts = {row.get("kind"): row for row in db.list_agents() if row.get("enabled") and self.hub.can_deliver_agent(row)}
        for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items():
            host = hosts.get(host_kind)
            if not host:
                continue
            skill_class = _INTERNAL_SKILL_TYPES.get(skill_kind)
            if not skill_class:
                continue
            skill_config = internal_skill_config(host, skill_kind)
            if skill_config.get("autonomous_enabled", True) is False:
                continue
            skill_id = str(skill_class.default_id or skill_kind)
            try:
                interval = max(5, min(10080, int(skill_config.get("autonomous_interval_minutes") or skill_class.autonomous_interval_minutes or 60)))
            except (TypeError, ValueError, OverflowError):
                interval = int(skill_class.autonomous_interval_minutes or 60)
            previous = db.get_agent_state(skill_id, "last_autonomous_check", "")
            if previous:
                try:
                    last = datetime.fromisoformat(str(previous))
                    if last.tzinfo is None:
                        last = last.replace(tzinfo=timezone.utc)
                    if (now_utc - last.astimezone(timezone.utc)).total_seconds() < interval * 60:
                        continue
                except (TypeError, ValueError, OverflowError):
                    pass
            db.set_agent_state(skill_id, "last_autonomous_check", now_utc.isoformat(timespec="seconds"))
            try:
                specialist = create_internal_skill(skill_kind, skill_config)
                outcome = await asyncio.wait_for(
                    specialist.autonomous_update({"group_id": group_id, "now": now_utc, "state": {
                        "last_race_signature": db.get_agent_state(skill_id, "last_race_signature", ""),
                        "last_community_context": db.get_agent_state(skill_id, "last_community_context", ""),
                    }}), timeout=25.0,
                )
                db.set_agent_state(skill_id, "last_autonomous_success", now_utc.isoformat(timespec="seconds"))
                db.set_agent_state(skill_id, "autonomous_consecutive_failures", "0")
                db.set_agent_state(skill_id, "last_autonomous_error", "")
                if isinstance(outcome, dict) and outcome:
                    outcome = dict(outcome)
                    state_update = outcome.pop("state_update", None)
                    status_value = await self._publish(host, outcome, group_id)
                    if status_value == "sent" and isinstance(state_update, dict):
                        for state_key, state_value in state_update.items():
                            db.set_agent_state(skill_id, str(state_key), str(state_value))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                try:
                    failures = min(8, int(db.get_agent_state(skill_id, "autonomous_consecutive_failures", "0") or 0) + 1)
                except (TypeError, ValueError, OverflowError):
                    failures = 1
                retry_minutes = min(60, 5 * (2 ** min(failures - 1, 4)))
                next_check = now_utc + timedelta(minutes=retry_minutes - interval)
                db.set_agent_state(skill_id, "autonomous_consecutive_failures", str(failures))
                db.set_agent_state(skill_id, "last_autonomous_error", type(exc).__name__)
                db.set_agent_state(skill_id, "last_autonomous_check", next_check.isoformat(timespec="seconds"))
                if claim_response_cooldown(group_id, host["id"], f"skill-error:{skill_kind}", 3600):
                    db.add_event(host["id"], "autonomy", f"Embedded skill {skill_kind} failed ({type(exc).__name__}); retry scheduled in about {retry_minutes} minutes.", "warning")
        await self._process_events(group_id)


# --- Built-in agent base classes and runtime registry ---
log = logging.getLogger("xrob-community.agents")

class AgentError(RuntimeError):
    """An expected error from an agent's external service or business logic."""


def clean_telegram_text(value: Any) -> str:
    """Keep Telegram replies readable while removing clickable/raw URLs."""
    text_value = str(value or "")
    # Convert Markdown links to their visible labels before removing bare URLs.
    text_value = re.sub(r"\[([^\]]{1,240})\]\(https?://[^)]+\)", r"\1", text_value, flags=re.IGNORECASE)
    text_value = re.sub(r"(?i)\b(?:https?://|www\.)[^\s<>]+", "", text_value)
    # Also remove bare hostnames (for example bbc.co.uk/path or t.me/name).
    # Source names such as "BBC Sport" remain readable; only domain-shaped tokens go.
    text_value = re.sub(
        r"(?i)(?<![\w@])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
        r"(?:[a-z]{2,24}|xn--[a-z0-9-]{2,59})"
        r"(?::\d{1,5})?(?:/[^\s<>]*)?",
        "", text_value,
    )
    cleaned_lines: list[str] = []
    for line in text_value.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if not line:
            if cleaned_lines and cleaned_lines[-1] != "":
                cleaned_lines.append("")
            continue
        if re.fullmatch(r"(?i)(?:sources?|links?|read more)(?:\s*\([^)]*\))?\s*:?(?:\s*[|·—-])?", line):
            continue
        cleaned_lines.append(line)
    while cleaned_lines and not cleaned_lines[-1]:
        cleaned_lines.pop()
    return "\n".join(cleaned_lines).strip()


class BaseAgent:
    kind = "base"
    agent_version = "1.0.0"
    sort_order = 100
    autonomous_interval_minutes: int | None = None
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

    def address_king(self, text: str) -> str:
        """Address the verified owner respectfully without repeating a greeting."""
        value = str(text or "").strip()
        if not value or not self.is_king():
            return value
        if re.search(r"(?i)\b(?:my king|your majesty|his majesty)\b", value[:260]):
            return value
        return f"👑 My King,\n{value}"

    def conversation_context(self, chat_id: str | int, limit: int = 12) -> list[dict[str, Any]]:
        """Recent shared group transcript for skills that need conversational context."""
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
        """Shared config validation; each bot declares only its own keys."""
        if not isinstance(incoming, dict):
            raise ValueError("Agent config must be an object")
        result = dict(existing or {})
        for key, value in incoming.items():
            if key == "internal_skills":
                if not isinstance(value, dict) or len(value) > 8:
                    raise ValueError("internal_skills must be an object with at most eight skill configurations")
                current_skills = result.get("internal_skills") if isinstance(result.get("internal_skills"), dict) else {}
                merged_skills = dict(current_skills)
                for skill_kind, skill_values in value.items():
                    if INTERNAL_SKILL_HOSTS.get(skill_kind) != cls.kind or not isinstance(skill_values, dict):
                        raise ValueError(f"{skill_kind} is not a skill hosted by {cls.kind}")
                    skill_cls = _INTERNAL_SKILL_TYPES[skill_kind]
                    merged_skills[skill_kind] = skill_cls.validate_config(skill_values, merged_skills.get(skill_kind, skill_cls.default_config(settings.timezone)))
                result["internal_skills"] = merged_skills
                continue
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
            elif key in {"daily_time", "match_morning_time"}:
                if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                    raise ValueError(f"{key} must use HH:MM (24-hour) format")
                result[key] = value
            elif key in {"rain_alert_percent", "max_recommendations", "autonomous_interval_minutes", "match_reminder_hours"}:
                try:
                    number = int(value)
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be an integer") from None
                upper = 100 if key == "rain_alert_percent" else 10 if key == "max_recommendations" else 10080 if key == "autonomous_interval_minutes" else 24
                result[key] = max(0, min(upper, number))
                if key == "max_recommendations":
                    result[key] = max(1, result[key])
                if key == "autonomous_interval_minutes":
                    result[key] = max(5, result[key])
                if key == "match_reminder_hours":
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

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        """Return one useful autonomous publication, or None when nothing changed."""
        return None

    async def on_agent_event(self, event_type: str, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
        """React to another agent's structured event without starting reply loops."""
        return None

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


RETIRED_AGENT_KINDS = {"fact_checker", "football_historian", "match_intelligence", "prediction_league"}
INTERNAL_SKILL_HOSTS = {
    "transfer_radar": "football",
    "squad_scout": "football",
    "league_race": "football",
    "intelligence_keeper": "community",
    "quality_guardian": "community",
}
INTERNAL_SKILL_KINDS = set(INTERNAL_SKILL_HOSTS)
HIDDEN_AGENT_KINDS = RETIRED_AGENT_KINDS | INTERNAL_SKILL_KINDS
_AGENT_TYPES: dict[str, type[BaseAgent]] = {}
_INTERNAL_SKILL_TYPES: dict[str, type[BaseAgent]] = {}
_DISCOVERED = False


def available_agent_types() -> dict[str, type[BaseAgent]]:
    """Return the six built-in Telegram bots from the single-file registry."""
    return dict(_AGENT_TYPES)


def get_agent_class(kind: str) -> type[BaseAgent]:
    agent_class = available_agent_types().get(str(kind or "").strip())
    if agent_class is None:
        raise ValueError(f"Unsupported agent type: {kind}")
    return agent_class


def create_agent(kind: str, config: dict[str, Any]) -> BaseAgent:
    return get_agent_class(kind)(config)


def get_specialist_class(kind: str) -> type[BaseAgent]:
    skill_class = _INTERNAL_SKILL_TYPES.get(str(kind or "").strip())
    return skill_class or get_agent_class(kind)


def create_internal_skill(kind: str, config: dict[str, Any] | None = None) -> BaseAgent:
    skill_class = _INTERNAL_SKILL_TYPES.get(str(kind or "").strip())
    if skill_class is None:
        raise ValueError(f"Unsupported internal skill: {kind}")
    return skill_class(config or skill_class.default_config(db.get_setting("timezone", settings.timezone)))


def internal_skill_config(host: dict[str, Any], kind: str) -> dict[str, Any]:
    host_config = host.get("config") if isinstance(host.get("config"), dict) else {}
    saved = host_config.get("internal_skills") if isinstance(host_config.get("internal_skills"), dict) else {}
    skill_config = saved.get(kind) if isinstance(saved.get(kind), dict) else {}
    skill_class = _INTERNAL_SKILL_TYPES[kind]
    merged = skill_class.default_config(db.get_setting("timezone", settings.timezone))
    merged.update(skill_config)
    if kind in {"transfer_radar", "squad_scout"} and not merged.get("favorite_teams") and host_config.get("favorite_teams"):
        merged["favorite_teams"] = list(host_config["favorite_teams"])
    return merged


class CommunityBrain:
    """Built-in, lightweight intelligence for XROB's own app domains.

    This is deliberately not an LLM client. It combines explainable intent
    scoring, retained group context (when enabled), domain-specific retrieval,
    source freshness checks and evidence-based response composition. It runs
    inside this add-on and requires no model server, API key, subscription or
    external AI provider.
    """

    version = "1.4.0"
    PERSONAS = {
        "community": "Warm, attentive community host.",
        "football": "Evidence-led football analyst.",
        "weather": "Practical weather adviser.",
        "solar": "Practical solar and energy specialist.",
        "barca_fan": "Knowledgeable, passionate Barcelona supporter.",
        "madrid_fan": "Knowledgeable, passionate Real Madrid supporter.",
        "transfer_radar": "Transfer-news researcher; reports are not confirmed deals.",
        "squad_scout": "Squad and availability researcher; distinguish doubt from confirmation.",
        "league_race": "Measured league-table analyst.",
        "intelligence_keeper": "Community archivist using only retained group context.",
        "quality_guardian": "Reliability specialist who reports only checks actually performed.",
    }

    @property
    def enabled(self) -> bool:
        return True

    @property
    def all_members(self) -> bool:
        # Group access is still governed by the configured-group and Telegram
        # listener checks in TelegramHub; no transcript is sent to a model.
        return True

    @staticmethod
    def normalize_text(value: str) -> str:
        value = unicodedata.normalize("NFKD", str(value or "").casefold())
        value = "".join(char for char in value if not unicodedata.combining(char))
        return " ".join(re.findall(r"[\w]+", value, flags=re.UNICODE))

    @classmethod
    def classify_intent(cls, text: str) -> dict[str, Any]:
        """Return transparent intent scores so routing can be tested and tuned."""
        clean = cls.normalize_text(text)
        scores: dict[str, int] = {}
        for kind in ("transfer_radar", "squad_scout", "league_race", "weather", "solar", "football", "barca_fan", "madrid_fan", "intelligence_keeper", "quality_guardian"):
            score = TelegramHub._smart_intent_score(kind, clean)
            if score:
                scores[kind] = score
        ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        top_score = ordered[0][1] if ordered else 0
        runner_up = ordered[1][1] if len(ordered) > 1 else 0
        margin = top_score - runner_up
        # Bands are heuristic routing signals, not calibrated probabilities.
        confidence_band = (
            "strong" if top_score >= 95 and margin >= 12 else
            "clear" if top_score >= 60 and margin >= 8 else
            "tentative" if top_score > 0 else "none"
        )
        return {
            "intent": ordered[0][0] if ordered else "unknown",
            "confidence": top_score,
            "runner_up_score": runner_up,
            "margin": margin,
            "confidence_band": confidence_band,
            "scores": dict(ordered),
        }

    @staticmethod
    def status() -> dict[str, Any]:
        return {
            "enabled": True,
            "configured": True,
            "provider": "Built-in XROB App Brain",
            "engine": "explainable intent scoring · heuristic confidence bands · fixture-aware routing · shared evidence ranking · freshness validation · duplicate suppression · context retrieval · source-aware football research",
            "version": CommunityBrain.version,
            "external_model_required": False,
            "api_key_required": False,
            "internet_research": "RSS search and public football-data sources when a current-data request needs them",
        }

    @staticmethod
    def football_match_data_query(text: str) -> tuple[str, str] | None:
        """Recognize explicit Barça/Real next-match and latest-result questions."""
        clean = CommunityBrain.normalize_text(text)
        if any(term in clean for term in ("barcelona", "barca", "barça")):
            club_kind = "barca_fan"
        elif "real madrid" in clean or re.search(r"\bmadrid\b", clean):
            club_kind = "madrid_fan"
        else:
            return None
        upcoming_terms = (
            "next match", "next game", "next fixture", "upcoming match", "upcoming game",
            "upcoming fixture", "when do they play", "when are they playing", "when does barcelona play",
            "when does barca play", "when does madrid play", "when is barcelona playing", "when is real madrid playing",
            "play today", "play tomorrow", "playing next", "next opponent", "barcelona next", "real madrid next",
            "who are they playing", "who do they play", "who do they play next", "who is barcelona playing",
            "who is real madrid playing", "what time do they play", "fixture",
        )
        result_terms = (
            "last match", "last game", "last result", "latest result", "latest score",
            "final score", "scoreline", "what was the score", "how did they do", "how did they play",
            "did they win", "did they lose", "who won", "won yesterday", "lost yesterday", "yesterday score",
            "result", "score",
        )
        if any(term in clean for term in upcoming_terms):
            return club_kind, "upcoming"
        if any(term in clean for term in result_terms):
            return club_kind, "result"
        return None

    @staticmethod
    def football_research_query(text: str) -> tuple[str, str] | None:
        """Recognize current-data questions without hijacking ordinary banter."""
        raw = " ".join(str(text or "").split())[:700]
        clean = CommunityBrain.normalize_text(raw)
        current_terms = (
            "latest", "news", "today", "right now", "currently", "update", "updates",
            "injury", "injured", "injuries", "suspended", "suspension", "transfer",
            "signing", "rumour", "rumor", "lineup", "starting eleven", "squad news",
            "contract", "manager news", "coach news", "press conference",
        )
        # The dedicated embedded transfer/squad skills own these intents and
        # already perform filtered research; do not pre-empt them here.
        if any(term in clean for term in ("transfer", "signing", "injury", "injured", "injuries", "suspended", "suspension", "lineup", "starting eleven", "squad news", "contract")):
            return None
        if not any(re.search(r"\b" + re.escape(term) + r"\b", clean) for term in current_terms):
            return None
        club = ""
        if any(term in clean.split() for term in ("barcelona", "barca")) or "barca" in clean:
            club = "Barcelona"
        elif "real madrid" in clean or re.search(r"\bmadrid\b", clean):
            club = "Real Madrid"
        known_players = ("yamal", "raphinha", "pedri", "lewandowski", "gavi", "ferran torres", "mbappe", "vinicius", "bellingham", "courtois", "rodrygo", "valverde", "camavinga")
        player = next((name for name in known_players if name in clean), "")
        if not club and not player and not any(term in clean for term in ("football", "soccer", "premier league", "la liga", "laliga", "champions league")):
            return None
        topic = "injury and squad availability" if any(term in clean for term in ("injury", "injured", "injuries", "suspended", "suspension", "lineup", "starting eleven", "squad news")) else "transfer and club news" if any(term in clean for term in ("transfer", "signing", "rumour", "rumor", "contract")) else "latest match and club news"
        subject = club or player or "football"
        search_subject = " ".join(value for value in (club, player) if value) or subject
        return subject, f"{search_subject} {topic} latest reports"

    @staticmethod
    def _evidence_source(item: dict[str, Any]) -> tuple[int, str]:
        """Return an explainable source-quality tier; this is not a truth score."""
        raw_link = str(item.get("link") or item.get("url") or "").strip()
        host = ""
        try:
            host = (urlsplit(raw_link).hostname or "").casefold().removeprefix("www.")
        except ValueError:
            pass
        official = {
            "fcbarcelona.com", "realmadrid.com", "premierleague.com", "laliga.com",
            "uefa.com", "fifa.com", "thefa.com", "bundesliga.com", "legaseriea.it",
            "ligue1.com", "eredivisie.eu", "fpf.pt", "frmf.ma",
        }
        established = {
            "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "theguardian.com",
            "skysports.com", "espn.com", "espn.co.uk", "nytimes.com", "theathletic.com",
            "independent.co.uk", "telegraph.co.uk", "marca.com", "as.com", "goal.com",
            "lequipe.fr", "kicker.de", "gazzetta.it", "livescore.com", "the-afc.com",
        }
        if host in official or any(host.endswith("." + domain) for domain in official):
            return 100, "official site"
        if host in established or any(host.endswith("." + domain) for domain in established):
            return 82, "established publisher"
        source = " ".join(str(item.get("source") or "").split()).casefold()
        if source in {"reuters", "associated press", "bbc sport", "sky sports", "espn", "the athletic"}:
            # A feed-supplied publisher label without a matching URL is weaker
            # evidence than a domain we can actually identify.
            return 58, "publisher label supplied by feed"
        if host:
            return 48, "other publisher"
        return 30, "unrated source"

    @staticmethod
    def _canonical_evidence_link(item: dict[str, Any]) -> str:
        raw = str(item.get("link") or item.get("url") or "").strip()
        try:
            parsed = urlsplit(raw)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                return ""
            host = parsed.hostname.casefold().removeprefix("www.")
            ignored = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "referrer"}
            query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
                     if not key.casefold().startswith("utm_") and key.casefold() not in ignored]
            path = re.sub(r"/{2,}", "/", parsed.path or "/").rstrip("/") or "/"
            return urlunsplit((parsed.scheme.casefold(), host, path, urlencode(query), ""))
        except (TypeError, ValueError):
            return ""

    @classmethod
    def rank_evidence(
        cls, items: list[dict[str, Any]], *, max_age_hours: int | None = None,
        require_date: bool = False, limit: int = 12,
    ) -> list[dict[str, Any]]:
        """Deduplicate and rank sourced evidence by publisher tier and freshness.

        A stronger source is surfaced earlier, but its claims remain attributed to
        the publisher. Dated-only modes fail closed when a publication date is absent.
        """
        maximum = max(1, min(int(max_age_hours), 24 * 30)) if max_age_hours is not None else None
        prepared: list[tuple[tuple[float, int, float], dict[str, Any], str, str]] = []
        for raw in items if isinstance(items, list) else []:
            if not isinstance(raw, dict):
                continue
            item = dict(raw)
            age = EmbeddedSkill.headline_age_hours(item) if "EmbeddedSkill" in globals() else None
            if age is None and require_date:
                continue
            if age is not None and (age < -1 or (maximum is not None and age > maximum)):
                continue
            source_score, source_label = cls._evidence_source(item)
            freshness = max(0.0, 100.0 - (max(0.0, age or 0.0) / (24 * 30) * 100.0)) if age is not None else 0.0
            combined_score = source_score * 0.72 + freshness * 0.28
            item["_xrob_source_score"] = source_score
            item["_xrob_source_tier"] = source_label
            item["_xrob_age_hours"] = round(age, 1) if age is not None else None
            item["_xrob_evidence_score"] = round(combined_score, 1)
            normalized_title = CommunityBrain.normalize_text(str(item.get("title") or ""))
            canonical_link = cls._canonical_evidence_link(item)
            identity = canonical_link or normalized_title
            if not identity:
                continue
            prepared.append(((combined_score, source_score, -(age if age is not None else 1e9)), item, identity, normalized_title))

        # Prefer the strongest instance of the same article, including tracking-URL
        # variants and feeds that repeat a headline with small punctuation changes.
        chosen: list[tuple[tuple[float, int, float], dict[str, Any], str, str]] = []
        seen_links: set[str] = set()
        seen_titles: list[str] = []
        for row in sorted(prepared, key=lambda entry: entry[0], reverse=True):
            _, item, identity, title = row
            if identity in seen_links or (title and title in seen_titles):
                continue
            tokens = set(title.split())
            duplicate = False
            if len(tokens) >= 6:
                for previous in seen_titles:
                    previous_tokens = set(previous.split())
                    if len(previous_tokens) >= 6:
                        overlap = len(tokens & previous_tokens) / max(1, len(tokens | previous_tokens))
                        if overlap >= 0.90:
                            duplicate = True
                            break
            if duplicate:
                continue
            seen_links.add(identity)
            if title:
                seen_titles.append(title)
            chosen.append(row)
        chosen.sort(key=lambda entry: entry[0], reverse=True)
        return [entry[1] for entry in chosen[:max(1, min(int(limit), 40))]]

    @staticmethod
    def format_research_results(
        subject: str, results: list[dict[str, str]], *, owner: bool = False,
        max_age_hours: int | None = None,
    ) -> str:
        if not results:
            return f"I tried to check current reporting about {subject}, but the public search feeds returned no usable recent results. I won't fill the gap with guesses."
        ranked = CommunityBrain.rank_evidence(
            results, max_age_hours=max_age_hours, require_date=max_age_hours is not None, limit=4,
        )
        if not ranked:
            hours = max(1, int(max_age_hours or 1))
            return f"I found search leads about {subject}, but none had a verifiable publication date within the last {hours} hours. I won't present stale or undated items as current news."
        greeting = "My King, " if owner else ""
        lines = [f"🔎 {greeting}I checked recent reporting about {subject}. Here are the strongest results I found:"]
        for index, item in enumerate(ranked, 1):
            title = " ".join(str(item.get("title") or "").split())[:220]
            source = " ".join(str(item.get("source") or "web search").split())[:70]
            published = str(item.get("published_at") or "date not supplied")[:16]
            snippet = " ".join(str(item.get("snippet") or "").split())[:240]
            tier = str(item.get("_xrob_source_tier") or "unrated source")
            lines.append(f"{index}. {title}\n{source} · {published} · {tier}")
            if snippet:
                lines.append(snippet)
        lines.append("These are publisher reports/search leads, not independent confirmation. I’ll keep confirmed club announcements separate from speculation.")
        return "\n\n".join(lines)[:3400]

    @staticmethod
    def _history(chat_id: str | int) -> list[dict[str, str]]:
        try:
            if db.get_setting("record_group_messages", "1") != "1":
                return []
            rows = db.recent_group_context(chat_id, 10)
        except Exception:
            return []
        history = []
        for row in rows[-10:]:
            text_value = " ".join(str(row.get("message_text") or "").split())[:420]
            if not text_value or (text_value.startswith("[") and text_value.endswith("]")):
                continue
            history.append({
                "direction": str(row.get("direction") or "incoming"),
                "speaker": str(row.get("sender_name") or row.get("agent_id") or "Member")[:60],
                "text": text_value,
            })
        return history[-8:]

    async def route_message(
        self, sender_hub: TelegramHub, chat_id: str | int, message_id: int | None,
        text_value: str, sender: dict[str, Any], *, is_owner: bool,
    ) -> str:
        """Run the in-app intent pass; TelegramHub performs the selected action.

        Returning continue is intentional: the single deterministic router
        below owns delivery, rate limits and specialist dispatch, preventing
        the brain from creating a second reply or a bot chorus.
        """
        analysis = self.classify_intent(text_value)
        if isinstance(sender, dict):
            sender["app_brain_intent"] = analysis
        return "continue"

    async def colleague_followup(self, agent: dict[str, Any], payload: dict[str, Any], chat_id: str | int) -> dict[str, Any] | None:
        # No generative follow-up. Specialists collaborate only through
        # explicit data/event handoffs where a distinct capability is useful.
        return None


# --- FastAPI application and dashboard API ---
logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))


class TelegramCredentialLogFilter(logging.Filter):
    """Redact Telegram bot tokens if an HTTP client/log record contains a URL."""
    _url_pattern = re.compile(r"(?i)(https?://api\.telegram\.org/bot)[^/\s?'\"<>]+")

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            safe = self._url_pattern.sub(r"\1[REDACTED]", rendered)
            if safe != rendered:
                record.msg = safe
                record.args = ()
        except Exception:
            record.msg = "[redacted log record]"
            record.args = ()
        return True


_credential_log_filter = TelegramCredentialLogFilter()


def redact_sensitive_text(value: Any) -> str:
    text = str(value or "")
    text = TelegramCredentialLogFilter._url_pattern.sub(r"\1[REDACTED]", text)
    return re.sub(r"(?i)(?:bot)?\d{6,}:[A-Za-z0-9_-]{20,}", "[REDACTED]", text)


for _http_logger_name in ("httpx", "httpcore"):
    _http_logger = logging.getLogger(_http_logger_name)
    _http_logger.setLevel(max(_http_logger.level, logging.WARNING))
    _http_logger.addFilter(_credential_log_filter)
for _handler in logging.getLogger().handlers:
    _handler.addFilter(_credential_log_filter)
log = logging.getLogger("xrob-community")

community_brain = CommunityBrain()

BASE_DIR = Path(__file__).resolve().parent
security = HTTPBasic(auto_error=False)
hub = TelegramHub()
scheduler = DailyScheduler(hub)
autonomy = AgentAutonomyManager(hub)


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
    retired_count = db.purge_retired_agent_profiles()
    if retired_count:
        db.add_event(None, "migration", f"Removed {retired_count} retired specialist profile(s) before bot startup.")
    # v1.3 migration: retire the removed Fantasy Scout profile and seed the
    # requested club watchlist only where users have not already customized it.
    default_clubs = [
        "Real Madrid", "Barcelona", "Arsenal", "Manchester City",
        "Chelsea", "Liverpool", "Manchester United", "Tottenham Hotspur",
    ]
    for saved_agent in db.list_agents():
        if saved_agent.get("kind") == "fantasy_scout":
            db.delete_agent(saved_agent["id"])
            db.add_event(None, "migration", "Removed retired Fantasy Scout profile.")
            continue
        if saved_agent.get("kind") in {"football", "transfer_radar", "squad_scout", "league_race"}:
            saved_config = dict(saved_agent.get("config") or {})
            if not saved_config.get("favorite_teams"):
                saved_config["favorite_teams"] = list(default_clubs)
                db.update_agent(saved_agent["id"], config_json=json.dumps(saved_config))
    await hub.start()
    await scheduler.start()
    await autonomy.start()
    db.add_event(None, "system", "XROB Community started with six Telegram bots and five embedded specialist skills.")
    try:
        yield
    finally:
        await autonomy.stop()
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
    try:
        agent_class = get_agent_class(str(agent.get("kind", "")))
    except (ValueError, TypeError):
        # A damaged/partially-upgraded database must not make dashboard APIs
        # return 500. The profile is visible as inactive and can be cleaned up.
        log.warning("Ignoring unsupported stored agent profile id=%s kind=%s", agent.get("id", ""), agent.get("kind", ""))
        return {
            "id": agent.get("id", ""),
            "name": agent.get("name", "Unavailable agent"),
            "kind": agent.get("kind", ""),
            "agent_version": "unsupported",
            "enabled": False,
            "configured": False,
            "online": False,
            "poll_error": "This agent type is not available in this release; restart the add-on to run database cleanup.",
            "last_poll_success": "",
            "group_access": "unsupported",
            "transport_agent_name": "",
            "telegram_username": None,
            "config": {},
            "last_scheduled_date": agent.get("last_scheduled_date"),
            "last_seen_at": agent.get("last_seen_at"),
            "unsupported": True,
        }
    task = hub.tasks.get(agent["id"])
    online = bool(task and not task.done()) and not bool(hub.poll_errors.get(agent["id"]))
    group_access = hub.group_access.get(agent["id"], "unknown")
    return {
        "id": agent["id"],
        "name": agent["name"],
        "kind": agent["kind"],
        "agent_version": agent_class.agent_version,
        "enabled": agent["enabled"],
        "configured": bool(agent["token_enc"]),
        "online": online,
        "poll_error": hub.poll_errors.get(agent["id"], ""),
        "last_poll_success": hub.last_poll_success.get(agent["id"], ""),
        "group_access": group_access,
        "transport_agent_name": "",
        "telegram_username": agent["telegram_username"],
        "config": agent["config"],
        "last_scheduled_date": agent["last_scheduled_date"],
        "last_seen_at": agent["last_seen_at"],
        "internal_skills": [
            {"kind": skill_kind, "name": _INTERNAL_SKILL_TYPES[skill_kind].display_name,
             "enabled": internal_skill_config(agent, skill_kind).get("autonomous_enabled", True)}
            for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items() if host_kind == agent.get("kind")
        ],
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


@app.get("/api/system/diagnostics")
async def system_diagnostics(_: str = Depends(require_admin)):
    """Authenticated, read-only health snapshot; never returns credentials or message content."""
    checks: list[dict[str, Any]] = []

    def add_check(name: str, ok: bool, detail: str, severity: str = "warning") -> None:
        checks.append({"name": name, "ok": bool(ok), "status": "ok" if ok else severity, "detail": str(detail)[:240]})

    try:
        with connection() as conn:
            integrity = str(conn.execute("PRAGMA quick_check").fetchone()[0])
            table_count = int(conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0])
        add_check("database", integrity == "ok", f"SQLite quick_check={integrity}; tables={table_count}", "error")
    except Exception as exc:
        add_check("database", False, f"Database check failed ({type(exc).__name__})", "error")

    try:
        db_file = Path(_db_path())
        usage = shutil.disk_usage(db_file.parent)
        free_mb = round(usage.free / (1024 * 1024), 1)
        add_check("storage", free_mb >= 100, f"{free_mb} MiB free in persistent data directory", "error")
    except Exception as exc:
        add_check("storage", False, f"Storage check failed ({type(exc).__name__})", "error")

    try:
        ZoneInfo(db.get_setting("timezone", settings.timezone))
        add_check("timezone", True, db.get_setting("timezone", settings.timezone))
    except Exception:
        add_check("timezone", False, "Configured timezone is invalid; use an IANA timezone such as Africa/Casablanca.")

    agents = db.list_agents()
    enabled = [row for row in agents if row.get("enabled")]
    configured = [row for row in enabled if row.get("token_enc")]
    running = [row for row in configured if (hub.tasks.get(row["id"]) and not hub.tasks[row["id"]].done())]
    failed = [row for row in configured if hub.poll_errors.get(row["id"])]
    add_check("telegram_pollers", len(running) == len(configured) and not failed,
              f"{len(running)}/{len(configured)} configured enabled bots polling; {len(failed)} poll errors")
    for row in configured:
        task = hub.tasks.get(row["id"])
        if task is None or task.done():
            add_check(f"bot:{row['id']}", False, hub.poll_errors.get(row["id"]) or "No active polling task")

    group_id = resolve_group_chat_id()
    add_check("telegram_group", bool(group_id), "Group ID configured" if group_id else "No Telegram group configured")
    add_check("background_monitor", bool(hub._started and hub._monitor_task and not hub._monitor_task.done()),
              "Telegram monitor active" if hub._started and hub._monitor_task and not hub._monitor_task.done() else "Telegram monitor is not active", "error")
    add_check("match_monitor", bool(hub._club_results_task and not hub._club_results_task.done()),
              "Club match and lineup monitor active" if hub._club_results_task and not hub._club_results_task.done() else "Club match monitor is not active", "error")

    errors = sum(1 for item in checks if not item["ok"])
    return {
        "ok": errors == 0,
        "version": APP_VERSION,
        "generated_at": utc_now(),
        "summary": {"checks": len(checks), "passed": len(checks) - errors, "issues": errors,
                    "agents_total": len(agents), "agents_enabled": len(enabled),
                    "agents_configured": len(configured), "agents_polling": len(running)},
        "checks": checks,
        "privacy": "Read-only diagnostic. No bot tokens, encryption keys, chat IDs, or message content are returned.",
    }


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
            trust_env=False,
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
    result = []
    for kind, cls in available_agent_types().items():
        fields = list(cls.settings_fields)
        for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items():
            if host_kind != kind:
                continue
            skill_cls = _INTERNAL_SKILL_TYPES[skill_kind]
            defaults = skill_cls.default_config(settings.timezone)
            for field in skill_cls.settings_fields:
                nested = dict(field)
                nested["key"] = f"internal_skills.{skill_kind}.{field['key']}"
                nested["label"] = f"{skill_cls.display_name} · {field['label']}"
                nested["default"] = defaults.get(field["key"], field.get("default", ""))
                fields.append(nested)
        result.append({
            "kind": kind, "name": cls.display_name, "description": cls.description,
            "icon": cls.icon, "agent_version": cls.agent_version,
            "scheduled": cls.scheduled,
            "autonomous_interval_minutes": getattr(cls, "autonomous_interval_minutes", None),
            "protected": cls.protected, "settings_fields": fields,
            "internal_skills": [
                {"kind": skill_kind, "name": _INTERNAL_SKILL_TYPES[skill_kind].display_name}
                for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items() if host_kind == kind
            ],
        })
    return result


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
            "app_brain": community_brain.status(),
        },
        "agents": agents,
        "events": events,
    }


@app.get("/api/agents")
async def agents(_: str = Depends(require_admin)):
    return [_safe_agent(agent) for agent in db.list_agents()]


@app.get("/api/brain/report")
async def community_brain_report(_: str = Depends(require_admin)):
    """Return a shareable diagnostic snapshot without credentials or chat transcripts."""
    hosts = db.list_agents()
    host_by_kind = {str(row.get("kind") or ""): row for row in hosts}
    skills = []
    for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items():
        host = host_by_kind.get(host_kind)
        skill_config = internal_skill_config(host, skill_kind) if host else _INTERNAL_SKILL_TYPES[skill_kind].default_config(settings.timezone)
        skill_id = str(_INTERNAL_SKILL_TYPES[skill_kind].default_id or skill_kind)
        skills.append({
            "kind": skill_kind,
            "name": _INTERNAL_SKILL_TYPES[skill_kind].display_name,
            "host_bot": host_kind,
            "host_enabled": bool(host and host.get("enabled")),
            "autonomous_enabled": bool(skill_config.get("autonomous_enabled", True)),
            "interval_minutes": int(skill_config.get("autonomous_interval_minutes") or _INTERNAL_SKILL_TYPES[skill_kind].autonomous_interval_minutes or 60),
            "last_check": db.get_agent_state(skill_id, "last_autonomous_check", ""),
            "last_success": db.get_agent_state(skill_id, "last_autonomous_success", ""),
            "last_error": db.get_agent_state(skill_id, "last_autonomous_error", ""),
        })
    report = {
        "app": "XROB Community",
        "version": APP_VERSION,
        "brain_version": community_brain.version,
        "generated_at": utc_now(),
        "architecture": "single-entry runtime; six Telegram bots; five embedded specialist skills",
        "app_intelligence": community_brain.status(),
        "telegram_bots": [{
            "kind": row.get("kind"), "name": row.get("name"),
            "enabled": bool(row.get("enabled")),
            "online": bool(hub.tasks.get(row.get("id")) and not hub.tasks[row.get("id")].done()),
            "poll_error": redact_sensitive_text(hub.poll_errors.get(row.get("id"), "")),
            "last_poll_success": hub.last_poll_success.get(row.get("id"), ""),
        } for row in hosts],
        "embedded_skills": skills,
        "recent_diagnostics": [
            {**event, "message": redact_sensitive_text(event.get("message", ""))}
            for event in db.list_events(30)
        ],
        "privacy": "This report excludes bot tokens, encryption keys, group transcripts and private messages.",
    }
    return JSONResponse(
        content=report,
        headers={
            "Content-Disposition": 'attachment; filename="xrob-community-brain-report.json"',
            "Cache-Control": "no-store",
        },
    )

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
        fields["config_json"] = json.dumps(config)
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
        raise HTTPException(409, "Connect this Telegram bot's token first, then press Start bot.")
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
            "football": "Live public fixture retrieval, results, source-aware research and composed club-crest match-card generation",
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


@app.post("/api/agents/{agent_id}/skills/{skill_kind}/capability-test")
async def test_embedded_skill_capabilities(agent_id: str, skill_kind: str, _: str = Depends(require_admin)):
    host = db.get_agent(agent_id)
    if not host:
        raise HTTPException(404, "Host bot not found")
    if INTERNAL_SKILL_HOSTS.get(skill_kind) != host.get("kind"):
        raise HTTPException(400, "That specialist skill does not belong to this host bot")
    if not host.get("token_enc"):
        raise HTTPException(409, "Connect the host Telegram bot token before testing this skill")
    try:
        identity = await hub.validate_token(decrypt_secret(host["token_enc"]))
        specialist = create_internal_skill(skill_kind, internal_skill_config(host, skill_kind))
        report = str(await asyncio.wait_for(specialist.report(), timeout=30.0) or "").strip()
        if not report:
            raise AgentError("The embedded skill returned an empty report")
    except asyncio.TimeoutError:
        db.add_event(agent_id, "capability-test", f"Embedded skill {skill_kind} exceeded its 30-second test timeout.", "warning")
        raise HTTPException(504, "The skill report exceeded its 30-second test timeout") from None
    except Exception as exc:
        db.add_event(agent_id, "capability-test", f"Embedded skill {skill_kind} check failed ({type(exc).__name__}).", "warning")
        raise HTTPException(502, f"Embedded skill check failed ({type(exc).__name__})") from None
    db.add_event(agent_id, "capability-test", f"Quiet capability check passed for embedded skill {skill_kind}.")
    return {
        "ok": True, "agent": specialist.display_name, "host_agent": host["name"],
        "telegram_username": identity.get("username"),
        "stages": [
            {"name": "host Telegram authentication", "status": "PASS"},
            {"name": "embedded skill module", "status": "PASS"},
            {"name": "skill feature/data report", "status": "PASS", "detail": report[:260]},
        ],
        "sent_test_message": False,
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
        protected = False  # Allow removal of legacy records whose agent type is no longer registered.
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
        raise HTTPException(409, f"Agent type is not installed: {agent['kind']}") from exc
    try:
        specialist = create_agent(agent["kind"], agent["config"])
        report = await specialist.report()
    except Exception as exc:
        db.add_event(agent_id, "agent", f"Manual run failed: {exc}", "error")
        raise HTTPException(502, str(exc)) from exc
    group_id = resolve_group_chat_id(agent["config"])
    posted = False
    not_posted_reason = ""
    if group_id and hub.can_deliver_agent(agent):
        try:
            # Use the same report-delivery path as scheduled and routed
            # reports so Football Pro's composed match card is preserved.
            await hub.send_agent_report(agent_id, group_id, report, specialist)
            posted = True
        except Exception as exc:
            safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            db.add_event(agent_id, "telegram", f"Manual report could not be posted: {safe_error}", "error")
            raise HTTPException(502, f"Report was generated, but Telegram rejected delivery: {safe_error}") from None
    elif not hub.can_deliver_agent(agent):
        not_posted_reason = "Connect and start this Telegram bot to provide report delivery."
    elif not group_id:
        not_posted_reason = "Set the Telegram group chat ID in Settings to publish the report."
    db.add_event(agent_id, "agent", "Manual report generated" + (" and posted to the group." if posted else f" (not posted: {not_posted_reason})."))
    return {"ok": True, "report": report, "posted": posted, "not_posted_reason": not_posted_reason}



# Code updates are delivered as signed/reviewed Home Assistant add-on releases.
# Runtime self-modification from a remote Git repository is intentionally disabled.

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
        "football_provider": "Open-Matchday fixtures/results plus ESPN current-day scoreboard refresh; one composed card with club crests and league marks",
        "app_brain": community_brain.status(),
    }


@app.put("/api/settings")
async def write_settings(payload: SettingsUpdate, _: str = Depends(require_admin)):
    # Validate every field before persisting any of them, so a bad model URL or
    # an encryption error cannot partially save unrelated community settings.
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    timezone_name = payload.timezone.strip()
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(400, "Unknown timezone. Use an IANA timezone such as Africa/Casablanca.") from exc
    owner_user_id = payload.owner_user_id.strip()
    if owner_user_id and (not owner_user_id.isdigit() or int(owner_user_id) <= 0):
        raise HTTPException(400, "Telegram user ID must be a positive number. Get it with /whoami in your group.")
    owner_display_name = payload.owner_display_name.strip() or "The King"

    previous_timezone = db.get_setting("timezone", settings.timezone)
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
            db.update_agent(agent["id"], config_json=json.dumps(config))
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
        headers={"Content-Disposition": 'attachment; filename="xrob-telegram-group-log.csv"', "Cache-Control": "no-store"},
    )


@app.get("/api/group-logs/export.jsonl")
async def export_group_logs_jsonl(_: str = Depends(require_admin)):
    def generate():
        for row in db._group_message_rows():
            yield json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
    return StreamingResponse(
        generate(), media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="xrob-telegram-group-log.jsonl"', "Cache-Control": "no-store"},
    )





# ===== Embedded module: shared embedded-skill base =====
_WEB_SEARCH_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_WEB_SEARCH_LOCK = asyncio.Lock()

DEFAULT_TRACKED_TEAMS = [
    "Real Madrid", "Barcelona", "Arsenal", "Manchester City",
    "Chelsea", "Liverpool", "Manchester United", "Tottenham Hotspur",
]


class EmbeddedSkill(BaseAgent):
    """Reusable specialist capability hosted and delivered by a real Telegram bot."""
    is_embedded_skill = True
    scheduled = False
    autonomous_interval_minutes = 60

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        return {
            "timezone": timezone_name,
            "autonomous_enabled": True,
            "autonomous_interval_minutes": int(cls.autonomous_interval_minutes or 60),
        }

    @classmethod
    def validate_config(cls, incoming: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
        result = super().validate_config(incoming, existing)
        if "autonomous_interval_minutes" in result:
            result["autonomous_interval_minutes"] = max(5, min(10080, int(result["autonomous_interval_minutes"])))
        if "autonomous_enabled" in result and not isinstance(result["autonomous_enabled"], bool):
            raise ValueError("autonomous_enabled must be true or false")
        return result

    def envelope(self, message: str, dedupe_key: str, *, event_type: str = "", payload: dict[str, Any] | None = None, targets: list[str] | None = None) -> dict[str, Any]:
        clean = "\n".join(line.rstrip() for line in str(message or "").strip().splitlines()).strip()
        digest = hashlib.sha256(clean.casefold().encode("utf-8")).hexdigest()[:20]
        return {
            "message": clean,
            "dedupe_key": str(dedupe_key or f"{self.kind}:{digest}")[:500],
            "event_type": event_type,
            "payload": payload or {},
            "targets": targets or [],
        }

    @staticmethod
    def already_published(dedupe_key: str) -> bool:
        """Check durable publication history before selecting a new item."""
        return autonomous_publication_exists(str(dedupe_key or ""))

    @staticmethod
    def now(timezone_name: str = "Africa/Casablanca") -> datetime:
        try:
            return datetime.now(ZoneInfo(timezone_name))
        except Exception:
            return datetime.now(ZoneInfo("Africa/Casablanca"))

    @classmethod
    def fixture_hours_until(cls, fixture: dict[str, Any], timezone_name: str = "Africa/Casablanca") -> float | None:
        """Return hours until a fixture, or None when its kickoff is unsafe/unknown today."""
        now = cls.now(timezone_name)
        try:
            match_day = date.fromisoformat(str(fixture.get("date") or ""))
        except ValueError:
            return None
        if match_day < now.date():
            return None
        kickoff_text = str(fixture.get("time") or "").strip()
        if match_day == now.date():
            # Do not announce a same-day kickoff when the feed has no exact
            # local time: it may already have started.
            if not re.fullmatch(r"\d{1,2}:\d{2}", kickoff_text):
                return None
            try:
                kickoff = datetime.combine(
                    match_day, datetime.strptime(kickoff_text, "%H:%M").time(),
                    tzinfo=now.tzinfo,
                )
            except (ValueError, KeyError):
                return None
            hours = (kickoff - now).total_seconds() / 3600
            return hours if hours > 0 else None
        if re.fullmatch(r"\d{1,2}:\d{2}", kickoff_text):
            try:
                kickoff = datetime.combine(
                    match_day, datetime.strptime(kickoff_text, "%H:%M").time(),
                    tzinfo=now.tzinfo,
                )
                return (kickoff - now).total_seconds() / 3600
            except (ValueError, KeyError):
                pass
        return max(0.0, (match_day - now.date()).days * 24.0)

    @classmethod
    def is_future_fixture(cls, fixture: dict[str, Any], timezone_name: str = "Africa/Casablanca") -> bool:
        hours = cls.fixture_hours_until(fixture, timezone_name)
        return hours is not None and hours > 0

    @staticmethod
    def football_config() -> dict[str, Any]:
        existing = next((item for item in db.list_agents() if item.get("kind") == "football"), None)
        if existing:
            return dict(existing.get("config") or {})
        return get_agent_class("football").default_config(db.get_setting("timezone", "Africa/Casablanca"))

    @classmethod
    async def matches(cls, start: date, days: int) -> list[dict[str, str]]:
        worker = get_agent_class("football")(cls.football_config())
        return await worker._fixtures_for_range(start, max(1, min(int(days), 370)))

    @staticmethod
    async def news(max_items: int = 30) -> list[dict[str, str]]:
        return await fetch_football_headlines(max_items)

    @staticmethod
    async def search_web(query: str, limit: int = 5) -> list[dict[str, str]]:
        """Search public web/news RSS indexes with a fallback provider and bounded cache.

        Results are discovery leads, never verified facts. Search-result content is
        treated as untrusted data: arbitrary pages are not fetched or executed.
        """
        clean = " ".join(str(query or "").split()).strip()[:180]
        if len(clean) < 3:
            raise AgentError("Give me a specific topic to search for (at least 3 characters).")
        safe_limit = max(1, min(int(limit), 8))
        key = clean.casefold()
        now = time.monotonic()
        cached = _WEB_SEARCH_CACHE.get(key)
        if cached and now - cached[0] < 600:
            return [dict(item) for item in cached[1][:safe_limit]]

        def parse_feed(root: ET.Element, current: datetime, limit_count: int) -> list[dict[str, str]]:
            parsed_results: list[dict[str, str]] = []
            seen_links: set[str] = set()
            for node in root.findall(".//item"):
                title = " ".join((node.findtext("title") or "").split())[:240]
                link = (node.findtext("link") or "").strip()
                snippet = " ".join((node.findtext("description") or "").split())[:420]
                if not title or not link:
                    continue
                try:
                    parsed = urlsplit(link)
                    host = (parsed.hostname or "").casefold()
                    if parsed.scheme != "https" or not host or parsed.username or parsed.password or parsed.port not in (None, 443):
                        continue
                    if host == "bing.com" or host.endswith(".bing.com"):
                        continue
                except ValueError:
                    continue
                published_at = ""
                published_raw = (node.findtext("pubDate") or "").strip()
                try:
                    published = parsedate_to_datetime(published_raw)
                    if published.tzinfo is None:
                        published = published.replace(tzinfo=timezone.utc)
                    published = published.astimezone(timezone.utc)
                    if published > current + timedelta(hours=12) or published < current - timedelta(days=30):
                        continue
                    published_at = published.isoformat(timespec="minutes")
                except (TypeError, ValueError, OverflowError):
                    pass
                if link in seen_links:
                    continue
                seen_links.add(link)
                source_node = node.find("source")
                source = " ".join((source_node.text if source_node is not None else "").split())[:100]
                parsed_results.append({
                    "title": title, "link": link, "snippet": snippet,
                    "source": source or host.removeprefix("www."),
                    "published_at": published_at,
                })
                if len(parsed_results) >= limit_count:
                    break
            return parsed_results

        async with _WEB_SEARCH_LOCK:
            now = time.monotonic()
            cached = _WEB_SEARCH_CACHE.get(key)
            if cached and now - cached[0] < 600:
                return [dict(item) for item in cached[1][:safe_limit]]
            stale = [dict(item) for item in cached[1]] if cached else []
            errors: list[str] = []
            current = datetime.now(timezone.utc)
            providers = (
                ("Bing", "https://www.bing.com/search", {"format": "rss", "q": clean}),
                ("Google News", "https://news.google.com/rss/search", {"q": clean, "hl": "en-US", "gl": "US", "ceid": "US:en"}),
            )
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(9.0, connect=4.0),
                    follow_redirects=False,
                    headers={"User-Agent": f"XROB-Community/{APP_VERSION} (public RSS search; local instance)"},
                ) as client:
                    for provider_name, endpoint, params in providers:
                        try:
                            response = await client.get(endpoint, params=params)
                            response.raise_for_status()
                            root = ET.fromstring(response.content)
                            results = parse_feed(root, current, safe_limit)
                            if results:
                                _WEB_SEARCH_CACHE[key] = (time.monotonic(), results)
                                # Keep process memory bounded for long-running HA installs.
                                if len(_WEB_SEARCH_CACHE) > 256:
                                    oldest = sorted(_WEB_SEARCH_CACHE.items(), key=lambda pair: pair[1][0])[:64]
                                    for old_key, _ in oldest:
                                        _WEB_SEARCH_CACHE.pop(old_key, None)
                                return [dict(item) for item in results]
                            errors.append(f"{provider_name}: no usable results")
                        except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
                            errors.append(f"{provider_name}: {type(exc).__name__}")
                            continue
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(type(exc).__name__)
            log.warning("All web search providers unavailable or empty (%s)", "; ".join(errors[:3]))
            if stale:
                return stale[:safe_limit]
            raise AgentError("Web search is temporarily unavailable from both search providers. Try again in a few minutes.") from None

    async def web_search_report(self, query: str, chat_id: str | int) -> str:
        results = await self.search_web(query, 5)
        if not results:
            return "🔎 I couldn't find useful results for that query. Try a more specific team, player, competition or topic."
        # Share discovery context with Intelligence Keeper for private local memory.
        # Search leads are not independently verified and no source link is sent to Telegram.
        try:
            digest = hashlib.sha256((str(query).casefold() + "|" + "|".join(x.get("link", "") for x in results)).encode()).hexdigest()[:24]
            db.enqueue_agent_event(
                f"web-search:{digest}", "web_research_results",
                {"query": str(query)[:180], "chat_id": str(chat_id)[:80], "results": results[:5]},
                ["intelligence_keeper"],
            )
        except Exception as exc:
            log.warning("Could not enqueue web research handoff (%s)", type(exc).__name__)
        lines = [f"🔎 Web search · {str(query)[:160]}", "These are search leads, not independently verified facts."]
        for index, item in enumerate(results, 1):
            date_label = item.get("published_at") or "date not supplied by source"
            lines.append(f"{index}. {item['title']}\n{item['source']} · {date_label}")
            if item.get("snippet"):
                lines.append(item["snippet"][:260])
        return "\n\n".join(lines)[:3800]

    @staticmethod
    def headline_age_hours(item: dict[str, Any]) -> float | None:
        try:
            published = datetime.fromisoformat(str(item.get("published_at") or "").replace("Z", "+00:00"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - published.astimezone(timezone.utc)).total_seconds() / 3600
        except (TypeError, ValueError, OverflowError):
            return None

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"search", "web", "websearch"}:
            if not argument.strip():
                return "Tell me what to search for. Example: /search latest Barcelona injury news."
            return await self.web_search_report(argument, chat_id)
        return await super().handle_command(command, argument, chat_id)

    @staticmethod
    def format_article(item: dict[str, Any]) -> str:
        title = " ".join(str(item.get("title") or "").split())[:240]
        source = str(item.get("source") or "Unknown source")[:60]
        try:
            published = datetime.fromisoformat(str(item.get("published_at") or "").replace("Z", "+00:00"))
            date_label = published.strftime("%d %b %Y %H:%M UTC")
        except (TypeError, ValueError):
            date_label = "date unavailable"
        return f"{title}\nSource: {source} · {date_label}"



# ===== Embedded module: community.py =====
class CommunityAgent(BaseAgent):
    sort_order = 0
    kind = "community"
    agent_version = "2.0.0"
    display_name = "XROB Community President"
    description = "XROB Bot Pro: an intelligent community command hub for specialist routing, sourced research, briefings, memory and app health."
    icon = "👑"
    default_id = "community"
    protected = True
    scheduled = False
    natural_language_triggers = (
        "weather", "forecast", "rain", "rain tomorrow", "temperature", "solar", "solar production", "pv", "pv output", "battery", "battery level", "inverter", "grid power",
        "football", "matches", "match today", "next game", "fixtures", "standings", "briefing", "team status", "my bots",
        "latest news", "search the web", "research", "analyze", "analyse", "app brain", "capabilities",
    )
    natural_language_command = "ask"
    telegram_commands = [
        {"command": "start", "description": "Meet the community president"},
        {"command": "agents", "description": "See the specialist roster"},
        {"command": "briefing", "description": "Get a combined community briefing"},
        {"command": "ask", "description": "Ask the right specialist"},
        {"command": "search", "description": "Search the public web and share sourced results"},
        {"command": "news", "description": "Research current news and updates"},
        {"command": "analyze", "description": "Research a topic and compare reports"},
        {"command": "capabilities", "description": "Show what XROB Bot Pro can do"},
        {"command": "brain", "description": "Show App Brain engine status"},
        {"command": "welcome", "description": "Welcome the group"},
        {"command": "king", "description": "Greet the King"},
        {"command": "whoami", "description": "Show your Telegram user ID"},
        {"command": "privacy", "description": "Explain the group's message archive"},
        {"command": "weather", "description": "Ask Weather Pro"},
        {"command": "solar", "description": "Ask SolarBot"},
        {"command": "matches", "description": "Today's fixtures and match card"},
        {"command": "week", "description": "Fixtures over the next seven days"},
        {"command": "results", "description": "Recent completed results"},
        {"command": "debate", "description": "Start the Barça vs Real fan debate"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show community commands"},
    ]
    config_fields = {"internal_skills", "timezone", "group_id"}
    settings_fields: list[dict[str, Any]] = []

    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        return "👑 Welcome back, Your Majesty. The community is here, the specialists are ready, and I am at your service. What shall we do first?"

    async def report(self) -> str:
        bots = list_agents()
        king = self.king_name()
        owner_ready = bool(db.get_setting("owner_user_id", "").strip())
        lines = ["👑 XROB Community President", f"Owner: {king} · {'recognized' if owner_ready else 'not linked yet'}", "", "Your specialists:"]
        for item in bots:
            try:
                specialist = get_agent_class(item["kind"])
                icon = specialist.icon
                label = specialist.display_name
            except ValueError:
                icon, label = "🤖", item["name"]
            task = hub.tasks.get(item["id"])
            if not item["token_enc"]:
                state = "needs setup"
            elif not item["enabled"]:
                state = "paused"
            elif task and not task.done():
                state = "online"
            else:
                state = "starting"
            lines.append(f"{icon} {label} · {state}")
        lines.append("\nEmbedded specialists (managed by their host bots):")
        host_profiles = {str(row.get("kind") or ""): row for row in bots}
        for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items():
            skill_cls = _INTERNAL_SKILL_TYPES.get(skill_kind)
            host = host_profiles.get(host_kind)
            if not skill_cls:
                skill_state = "implementation unavailable"
            elif not host or not host.get("enabled") or not host.get("token_enc"):
                skill_state = f"host {host_kind.replace('_', ' ')} needs setup"
            else:
                skill_config = internal_skill_config(host, skill_kind)
                skill_state = "monitoring on" if skill_config.get("autonomous_enabled", True) else "manual only"
            if skill_cls:
                lines.append(f"{skill_cls.icon} {skill_cls.display_name} · {skill_state}")
        access = hub.group_access
        president = next((item for item in bots if item.get("kind") == "community"), None)
        listener_state = access.get((president or {}).get("id", "community"), "unknown")
        listener_labels = {
            "all_messages": "can read ordinary group messages",
            "admin": "is a group admin and can read ordinary group messages",
            "observed": "has successfully received an ordinary group message",
            "send_only": "is in the group, but Telegram privacy mode hides ordinary messages",
            "privacy_mode": "cannot read ordinary messages yet; make it an admin or disable Group Privacy",
            "not_in_group": "is not currently a member of the configured group",
            "no_group": "has no Telegram group configured yet",
            "unknown": "could not be verified yet",
        }
        lines.append("\nXROB Bot Pro routes requests to the right specialist, researches current topics, combines relevant app data and keeps replies source-aware. One primary reply is sent; no bot chorus.")
        if owner_ready:
            lines.append(f"King recognition is active for {king}. Community President {listener_labels.get(listener_state, 'has an unverified group connection')}.")
            lines.append("The other specialists only need permission to send messages; they do not need to read ordinary group chat.")
        archive = db.group_log_stats()
        lines.append(f"Group archive: {'on' if archive['enabled'] else 'off'} · {archive['total']} saved messages. Use /privacy for details.")
        group_id = db.get_setting("telegram_group_id", "")
        if group_id:
            recent = db.recent_group_context(group_id, 12)
            human_notes = [row for row in recent if row.get("direction") == "incoming" and row.get("message_text")]
            if human_notes:
                lines.append("\nRecent group conversation:")
                for note in human_notes[-3:]:
                    snippet = " ".join(str(note.get("message_text") or "").split())[:180]
                    lines.append(f"• {note.get('sender_name') or 'King'}: {snippet}")
        lines.append("Use /ask, /briefing, /news, /analyze, /capabilities, /brain, /welcome, /privacy or /king. Use /whoami to identify your Telegram account.")
        return "\n".join(lines)

    def welcome_members(self, members: list[dict[str, Any]]) -> str:
        if not members:
            return ""
        greetings: list[str] = []
        owner_id = db.get_setting("owner_user_id", "").strip()
        for member in members[:20]:
            # Group service messages also include newly-added bots; keep the
            # welcome stream focused on human community members.
            if member.get("is_bot"):
                continue
            user_id = str(member.get("id", ""))
            if not user_id:
                continue
            full_name = " ".join(str(member.get(key) or "").strip() for key in ("first_name", "last_name")).strip()
            label = full_name or str(member.get("username") or "new member")
            if owner_id and user_id == owner_id:
                greetings.append(f"👑 Please rise — {self.king_name()} has joined the community. Welcome, Your Majesty!")
            else:
                greetings.append(f"🤝 Welcome, {label}! You are now part of the XROB Community. Make yourself at home and keep the banter friendly.")
        return "\n".join(greetings)

    def capabilities_report(self) -> str:
        return "\n".join((
            "👑 XROB Bot Pro · What I can do",
            "• Smart routing: understand natural-language requests and choose one relevant specialist",
            "• Football: fixtures, results, club form, next matches, league tables, confirmed lineups and match cards",
            "• Club intelligence: Barça and Real Madrid form, last result, next fixture, fresh club news and balanced analysis",
            "• Live research: search dated public reports, compare publishers and separate reports from confirmed facts",
            "• Squad and transfers: track injury, availability, lineup and transfer reporting with age/relevance filters",
            "• Home data: weather, solar generation, battery and configured Home Assistant sensor readings",
            "• Community: briefings, group-memory summaries, welcome messages and privacy controls",
            "• Reliability: bot status, app diagnostics, quiet capability checks and source-aware failure handling",
            "\nI use the app's built-in deterministic App Brain and public data sources. I do not pretend to be a general-purpose LLM or invent facts when a source is unavailable.",
        ))

    async def _research_report(self, query: str, *, owner: bool = False) -> str:
        clean_query = " ".join(str(query or "").split())[:180]
        if len(clean_query) < 3:
            return "Tell me what to research. Example: /news latest Barcelona injury update or /analyze renewable energy storage."
        researcher = EmbeddedSkill({"timezone": self.config.get("timezone", settings.timezone)})
        try:
            results = await asyncio.wait_for(researcher.search_web(clean_query, 8), timeout=22.0)
        except (AgentError, asyncio.TimeoutError) as exc:
            message = str(exc) if isinstance(exc, AgentError) else "The public search timed out."
            return f"🔎 I couldn't complete that research: {message}"
        except Exception as exc:
            log.warning("Community research failed (%s)", type(exc).__name__)
            return "🔎 The public search providers are unavailable right now. I haven't guessed or filled the gap."
        normalized_query = CommunityBrain.normalize_text(clean_query)
        current_query = any(term in normalized_query.split() for term in ("latest", "news", "today", "current", "recent", "breaking"))
        freshness_window = 7 * 24 if current_query else None
        evidence_results = CommunityBrain.rank_evidence(
            results, max_age_hours=freshness_window, require_date=current_query, limit=8,
        )
        report = CommunityBrain.format_research_results(
            clean_query, evidence_results, owner=owner, max_age_hours=freshness_window,
        )
        try:
            digest = hashlib.sha256((clean_query.casefold() + "|" + "|".join(x.get("link", "") for x in evidence_results)).encode()).hexdigest()[:24]
            db.enqueue_agent_event(
                f"community-research:{digest}", "web_research_results",
                {"query": clean_query, "chat_id": str(self.sender.get("chat_id") or "")[:80], "results": evidence_results[:8]},
                ["intelligence_keeper"],
            )
        except Exception as exc:
            log.debug("Community research memory handoff skipped (%s)", type(exc).__name__)
        return report

    async def _football_report_for_delivery(self, mode: str = "matches") -> str:
        """Prepare a Football Pro report and preserve its card renderer for delivery."""
        item = next((row for row in list_agents() if row.get("kind") == "football" and row.get("enabled", True)), None)
        if not item:
            return "⚽ Football Pro is not configured yet."
        football = create_agent("football", item.get("config") or {})
        football.sender = dict(self.sender or {})
        self._delivery_specialist = football
        try:
            if mode == "results":
                result = await football.report_results()
            elif mode == "week":
                result = await football.report(days=7)
            else:
                result = await football.report()
        except AgentError as exc:
            self._delivery_specialist = None
            return f"⚽ Football Pro is having trouble: {exc}"
        except Exception:
            self._delivery_specialist = None
            return "⚽ Football Pro couldn't prepare the match report just now."
        return f"⚽ Football Pro\n{result}"

    async def _specialist_report(self, kind: str) -> str:
        item = next((row for row in list_agents() if row["kind"] == kind), None)
        if not item:
            return f"I can't find the {kind} specialist yet."
        cls = get_agent_class(kind)
        try:
            result = await create_agent(kind, item["config"]).report()
        except AgentError as exc:
            return f"{cls.icon} {cls.display_name} is having trouble: {exc}"
        except Exception:
            return f"{cls.icon} {cls.display_name} couldn't prepare an update just now."
        return f"{cls.icon} {cls.display_name}\n{result}"

    async def _briefing(self) -> str:
        available = [kind for kind in ("weather", "solar", "football") if any(x["kind"] == kind for x in list_agents())]
        sections = await asyncio.gather(*(self._specialist_report(kind) for kind in available))
        return "👑 Community briefing\n\n" + "\n\n".join(sections)

    async def _ask_specialists(self, question: str) -> str:
        raw_query = " ".join(str(question or "").split())[:700]
        query = raw_query.casefold()
        if not query:
            return "Tell me what you need: weather, solar and battery, football, current news, club form or /briefing for the whole team."
        if any(term in query for term in ("everything", "all bots", "full briefing", "whole team", "all topics")):
            return await self._briefing()

        # Current public questions should be researched instead of answered with
        # a static specialist status message.
        fixture_request = any(
            TelegramHub._contains_trigger(query, term)
            for term in ("matches", "match", "fixtures", "fixture", "lineup", "line up", "score", "scores", "results", "standings", "kickoff", "kick off", "who plays", "what games")
        )
        specialist_current_request = any(
            TelegramHub._contains_trigger(query, term)
            for term in ("weather", "forecast", "rain", "solar", "battery", "inverter", "next match", "last result", "last score")
        )
        if (
            any(term in query for term in ("latest", "news", "today", "current", "currently", "right now", "recent", "research", "this week"))
            and not specialist_current_request and not fixture_request
        ):
            return await self._research_report(raw_query, owner=self.is_king())

        # Club questions are delegated to the correct fan with a data operation.
        lowered = CommunityBrain.normalize_text(raw_query)
        club_kind = (
            "barca_fan" if any(term in lowered for term in ("barcelona", "barca", "barça"))
            else "madrid_fan" if "real madrid" in lowered or re.search(r"\bmadrid\b", lowered)
            else ""
        )
        if club_kind:
            if any(term in lowered for term in ("form", "last five", "last 5", "recent results", "performance")):
                operation = "form"
            elif any(term in lowered for term in ("next match", "next game", "upcoming", "next fixture")):
                operation = "next"
            elif any(term in lowered for term in ("last match", "last game", "last result", "latest score")):
                operation = "last"
            elif any(term in lowered for term in ("news", "transfer", "injury", "injured", "squad", "latest")):
                operation = "news"
            else:
                operation = "analyze"
            profile = next((row for row in list_agents() if row.get("kind") == club_kind), None)
            if profile:
                fan = create_agent(club_kind, profile.get("config") or {})
                fan.sender = dict(self.sender or {})
                return await fan.handle_command(operation, raw_query, self.sender.get("chat_id", ""))
        topic_terms = {
            "weather": ("weather", "forecast", "rain", "rain tomorrow", "temperature", "wind", "sunny", "uv", "umbrella", "cloudy", "humidity", "humid", "cold", "hot", "is it raining"),
            "solar": ("solar", "pv", "pv output", "panels", "battery", "battery level", "inverter", "inverter status", "electricity", "power", "grid power", "production", "generation", "energy", "charging", "charge", "consumption", "power usage"),
            "football": ("football", "soccer", "match", "matches", "match today", "next game", "fixture", "team", "league", "score", "club", "goal", "standings", "results", "kick off"),
        }
        matcher = TelegramHub._contains_trigger
        selected = [kind for kind, terms in topic_terms.items() if any(matcher(query, term) for term in terms)]
        if not selected:
            return "I can help with weather, solar and battery, football, club form and current public research. Try /capabilities or /news <topic>."
        if len(selected) == 1:
            if selected[0] == "football" and fixture_request:
                mode = "results" if any(term in query for term in ("results", "scores", "last score", "final score")) else "week" if any(term in query for term in ("this week", "next seven days", "week ahead")) else "matches"
                return await self._football_report_for_delivery(mode)
            return await self._specialist_report(selected[0])
        reports = await asyncio.gather(*(self._specialist_report(kind) for kind in selected))
        return "🤝 I asked the right specialists for you\n\n" + "\n\n".join(reports)

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return await self.report()
        if command in {"agents", "bots", "report", "status"}:
            return await self.report()
        if command in {"capabilities", "whatcanido", "features"}:
            return self.capabilities_report()
        if command in {"brain", "appbrain"}:
            state = CommunityBrain.status()
            return (f"🧠 App Brain · v{state['version']}\n"
                    f"Provider: {state['provider']}\nEngine: {state['engine']}\n"
                    "External model/API key required: no\n"
                    f"Internet research: {state['internet_research']}\n"
                    "Routing is deterministic and source-aware; current reports are treated as leads, not proof.")
        if command in {"id", "chatid"}:
            return f"📍 This chat's ID is {chat_id}."
        if command in {"whoami", "myid"}:
            sender_id = str((self.sender or {}).get("id", "")).strip()
            if not sender_id:
                return "I couldn't read your Telegram user ID from this message. Try /whoami again."
            if self.is_king():
                return f"👑 Your Telegram ID is {sender_id}. You're recognized as Your Majesty, and the community is linked to you."
            return f"Your Telegram user ID is {sender_id}. Add this number in XROB Community → Settings → King identity so I can recognize you as the King."
        if command in {"king", "hail"}:
            if self.is_king():
                return self.king_greeting()
            return await super().handle_command(command, argument, chat_id)
        if command in {"briefing", "summary", "all"}:
            return await self._briefing()
        if command == "welcome":
            king = self.king_name()
            if db.get_setting("owner_user_id", "").strip():
                return f"🤝 Welcome, everyone. {king} leads this community. Give him a warm greeting when he joins or speaks, and keep the group friendly and respectful. Use /privacy to see how the message archive works."
            return "🤝 Welcome, everyone. The King identity can be linked in Settings after sending /whoami. Please keep the group friendly and respectful. Use /privacy to see how the message archive works."
        if command == "privacy":
            archive = db.group_log_stats()
            if archive["enabled"]:
                return ("🔐 Group message archive is ON. XROB stores text and captions from this configured group, plus text replies sent by its own bots, so the owner can review and export the conversation. "
                        "Telegram can only provide messages that reach a running bot; Group Privacy may hide ordinary messages unless the bot is an admin or privacy is disabled. "
                        "Photos, voice notes and documents are not stored as files; only a message-type marker is saved. The archive can be switched off in dashboard Settings and downloaded as CSV or JSONL.")
            return "🔐 Group message archive is OFF. New messages are not being saved. The existing archive can still be downloaded or cleared by the owner from the app's data storage."
        if command in {"matches", "football"}:
            return await self._football_report_for_delivery("matches")
        if command in {"results", "scores"}:
            return await self._football_report_for_delivery("results")
        if command in {"week", "fixtures"}:
            return await self._football_report_for_delivery("week")
        direct_routes = {"weather": "weather", "solar": "solar"}
        if command in direct_routes:
            return await self._specialist_report(direct_routes[command])
        if command == "ask":
            return await self._ask_specialists(argument)
        if command in {"search", "web", "websearch", "news", "research", "analyze", "analyse"}:
            if not argument.strip():
                if command == "news":
                    return await self._research_report("latest football news and match reports", owner=self.is_king())
                return "Tell me what to research. Example: /analyze Barcelona's recent form or /news latest Barcelona injury update."
            return await self._research_report(argument, owner=self.is_king())
        if command in {"briefing", "summary", "all"}:
            return await self._briefing()
        return await super().handle_command(command, argument, chat_id)



# ===== Embedded module: footballpro.py =====
# Open-Matchday publishes daily, no-key fixture/result CSVs for 75 competitions.
OPEN_MATCHDAY_BASE = "https://raw.githubusercontent.com/oladeeayo/open-matchday/master/data"
# Public 2026 team-logo manifest; its source_logo entries point to ESPN's PNG CDN.
BADGE_MANIFEST_URL = "https://raw.githubusercontent.com/frertommy/team-logos/main/manifest.json"
ESPN_SCOREBOARD_BASE = "https://site.web.api.espn.com/apis/site/v2/sports/soccer"
ESPN_SCOREBOARD_API_BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
_espn_scoreboard_cache: dict[str, tuple[float, list[dict[str, str]]]] = {}
_club_lineup_poll_active = False
_espn_summary_cache: dict[str, tuple[float, dict[str, Any]]] = {}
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
COMPLETED_MATCH_STATUSES = frozenset({"FT", "AET", "PEN"})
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
    "barca": "Barcelona",
    "fc barcelona": "Barcelona",
    "manchester utd": "Manchester United",
    "manchester united fc": "Manchester United",
    "man utd": "Manchester United",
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
    "viking fk": "Viking",
    "feyenoord rotterdam": "Feyenoord",
    "sabah fk": "Sabah",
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
    normalized = unicodedata.normalize("NFKD", str(value or "").casefold())
    plain = "".join(char for char in normalized if not unicodedata.combining(char))
    return " ".join("".join(char if char.isalnum() else " " for char in plain).split())


def canonical_team_key(value: str) -> str:
    """Normalize common club prefixes/suffixes and known provider aliases."""
    key = _team_key(value)
    prefixes = {"fc", "cf", "afc", "sc", "ac"}
    suffixes = {"fc", "cf", "afc", "sc", "fk", "sk", "bk"}
    for _ in range(3):
        alias = _TEAM_SEARCH_ALIASES.get(key)
        if alias:
            key = _team_key(alias)
        parts = key.split()
        while parts and parts[0] in prefixes:
            parts.pop(0)
        while parts and parts[-1] in suffixes:
            parts.pop()
        key = " ".join(parts)
    return _team_key(_TEAM_SEARCH_ALIASES.get(key, key))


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


class FootballAgent(BaseAgent):
    sort_order = 20
    kind = "football"
    agent_version = "2.3.1"
    display_name = "Football Pro"
    description = "Football fixtures in one matchday card with club crests, league badges and prominent kickoff times."
    icon = "⚽"
    default_id = "football-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("football", "soccer", "matches", "match", "matches today", "who plays today", "next game", "upcoming games", "fixtures", "game", "games", "champions league", "premier league", "laliga", "la liga", "score", "scores", "kickoff", "kick off", "standings", "league table", "table", "results", "final score", "finished matches")
    natural_language_command = "matches"
    telegram_commands = [
        {"command": "start", "description": "Start Football Pro"},
        {"command": "matches", "description": "Get today's favourite fixtures"},
        {"command": "week", "description": "Show your teams' next fixtures"},
        {"command": "results", "description": "Show recent completed results"},
        {"command": "teams", "description": "Show your favourite teams"},
        {"command": "leagues", "description": "Show your selected competitions"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show Football Pro commands"},
    ]
    config_fields = {"internal_skills", "timezone", "daily_time", "send_daily_summary", "favorite_teams", "favorite_leagues", "max_recommendations", "group_id", "club_badges_enabled"}
    settings_fields = [
        {"key": "daily_time", "label": "Daily match picks time", "type": "time", "default": "08:00"},
        {"key": "send_daily_summary", "label": "Send one daily match update", "type": "checkbox", "default": True},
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
        self._last_card_mode = "matches"
        self._last_card_subtitle = ""

    @staticmethod
    def deduplicate_fixtures(matches: list[dict[str, Any]]) -> list[dict[str, str]]:
        """Collapse provider aliases into one event, preferring the richest live/score state.

        Team order remains significant (home/away); date plus normalized clubs is the
        stable identity. League text is deliberately excluded because providers often
        label the same cup fixture differently.
        """
        status_rank = {"FT": 9, "AET": 9, "PEN": 9, "LIVE": 8, "POSTPONED": 6, "CANCELLED": 6, "SCHEDULED": 2, "": 0}
        selected: dict[tuple[str, str, str], dict[str, str]] = {}
        for raw in matches:
            if not isinstance(raw, dict):
                continue
            item = {str(k): str(v or "").strip() for k, v in raw.items() if v is not None}
            try:
                date.fromisoformat(item.get("date", ""))
            except ValueError:
                continue
            home, away = item.get("home", ""), item.get("away", "")
            home_key, away_key = canonical_team_key(home), canonical_team_key(away)
            if not home or not away or home_key == away_key:
                continue
            key = (item["date"], home_key, away_key)
            status = item.get("status", "").upper()
            item["status"] = status
            current = selected.get(key)
            def quality(row: dict[str, str]) -> tuple[int, int, int, int]:
                state = row.get("status", "").upper()
                return (
                    status_rank.get(state, 1),
                    int(bool(row.get("event_id"))),
                    int(bool(row.get("score"))),
                    int(bool(row.get("time"))),
                )
            if current is None or quality(item) > quality(current):
                if current:
                    item.setdefault("favourite_team", current.get("favourite_team", ""))
                selected[key] = item
            else:
                if not current.get("favourite_team") and item.get("favourite_team"):
                    current["favourite_team"] = item["favourite_team"]
        return sorted(selected.values(), key=lambda row: (row.get("date", ""), row.get("time", "23:59"), row.get("league", ""), row.get("home", "")))

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {
            "timezone": timezone,
            "daily_time": "08:00",
            "send_daily_summary": True,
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
        if command in {"results", "scores", "finished"}:
            return await self.report_results()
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
        matches = self.deduplicate_fixtures(await self._fixtures_for_range(today, max(1, min(days, 7))))
        # The default matchday image is an upcoming/live fixtures board only.
        # Completed CSV/ESPN result rows are kept for the dedicated /results view.
        matches = [item for item in matches if str(item.get("status") or "").upper() not in COMPLETED_MATCH_STATUSES]
        self._last_card_mode = "matches"
        self._last_card_subtitle = ""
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
            match_state = str(match.get("status") or "").upper()
            has_valid_score = bool(match.get("score")) and match_state in ({"LIVE"} | COMPLETED_MATCH_STATUSES)
            status = f" · {'live score' if match_state == 'LIVE' else 'final score'} {match['score']}" if has_valid_score else (" · LIVE NOW" if match_state == "LIVE" else f" · {match_state}" if match_state in {"POSTPONED", "CANCELLED"} else "")
            if match.get("favourite_team"):
                status += " · your team"
            lines.append(f"\n{date_label}: {match['home']} vs {match['away']}\n{match['league']}{time_label}{status}")
        lines.append("\nUpcoming fixtures and live matches only · use /results for completed scores.")
        return "\n".join(lines)

    async def report_results(self, days: int = 7) -> str:
        """Return completed scores separately from the upcoming matchday card."""
        timezone_name = str(self.config.get("timezone") or "Africa/Casablanca")
        try:
            today = datetime.now(ZoneInfo(timezone_name)).date()
        except Exception:
            today = datetime.now(ZoneInfo("Africa/Casablanca")).date()
        safe_days = max(1, min(int(days), 14))
        start = today - timedelta(days=safe_days - 1)
        matches = self.deduplicate_fixtures(await self._fixtures_for_range(start, (today - start).days + 1))
        results = [
            item for item in matches
            if str(item.get("status") or "").upper() in COMPLETED_MATCH_STATUSES and str(item.get("score") or "").strip()
        ]
        results.sort(key=lambda item: (str(item.get("date") or ""), str(item.get("time") or "")), reverse=True)
        self._today = today
        self._last_card_mode = "results"
        self._last_card_subtitle = f"Last {safe_days} days · {start.strftime('%d %b')} – {today.strftime('%d %b')}"
        favorite_teams = [str(value).strip() for value in self.config.get("favorite_teams", []) if str(value).strip()]
        for item in results:
            teams = f"{item.get('home', '')} {item.get('away', '')}".casefold()
            item["favourite_team"] = next((team for team in favorite_teams if team.casefold() in teams), "")
        self._last_selected = [dict(item) for item in results[:10]]
        if not results:
            self._last_selected = []
            return f"🏁 No completed scores found in the last {safe_days} days. Try again after the next match finishes."
        lines = [f"🏁 RECENT RESULTS · {start.strftime('%d %b')} – {today.strftime('%d %b')}"]
        for item in self._last_selected:
            try:
                day_label = date.fromisoformat(str(item.get("date") or "")).strftime("%a %d %b")
            except ValueError:
                day_label = str(item.get("date") or "Date unknown")
            lines.append(f"{day_label} · {item.get('league') or 'Football'}\n{item.get('home')}  {item.get('score')}  {item.get('away')}")
        lines.append("\nCompleted scores only · use /matches for upcoming fixtures.")
        return "\n\n".join(lines)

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
        font = FootballAgent._font(size, bold)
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
        font = FootballAgent._font(20, True)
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
        font = FootballAgent._font(17 if len(initials) > 2 else 22, True)
        box = draw.textbbox((0, 0), initials, font=font)
        draw.text((x + (size - (box[2] - box[0])) // 2, y + (size - (box[3] - box[1])) // 2 - box[1]), initials, font=font, fill=(255, 255, 255, 255))

    def _render_match_card(
        self, badge_images: dict[str, bytes], league_images: dict[str, bytes] | None = None
    ) -> bytes:
        league_images = league_images or {}
        matches = self._last_selected[:10]
        # Keep the Telegram image at a readable 1280 px width, and give kickoff
        # times their own prominent line instead of tiny metadata text.
        width, header_height, row_height, footer_height = 1280, 190, 124, 76
        height = max(330, header_height + row_height * len(matches) + footer_height)
        canvas = Image.new("RGBA", (width, height), (7, 13, 25, 255))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((18, 18, width - 18, height - 18), radius=30, fill=(13, 23, 41, 255), outline=(42, 62, 91, 255), width=2)
        draw.rounded_rectangle((34, 34, 40, header_height - 20), radius=3, fill=(49, 130, 246, 255))
        draw.text((48, 38), "XROB  /  FOOTBALL PRO", font=self._font(19, True), fill=(150, 174, 214, 255))
        results_mode = self._last_card_mode == "results"
        title = ("RECENT RESULTS" if results_mode else
                 "TODAY'S MATCHES" if len(matches) and all(m.get("date") == (self._today.isoformat() if self._today else "") for m in matches) else "MATCHDAY FIXTURES")
        draw.text((48, 72), title, font=self._font(38, True), fill=(245, 248, 255, 255))
        date_label = (self._last_card_subtitle or "Completed scores") if results_mode else (self._today.strftime("%A, %d %B %Y").replace(" 0", " ") if self._today else "Matchday")
        draw.text((48, 128), date_label, font=self._font(19), fill=(145, 164, 194, 255))
        draw.rounded_rectangle((965, 54, 1225, 116), radius=18, fill=(36, 55, 85, 255), outline=(66, 92, 131, 255), width=1)
        count_label = f"{len(matches)} MATCH" if len(matches) == 1 else f"{len(matches)} MATCHES"
        box = draw.textbbox((0, 0), count_label, font=self._font(18, True))
        draw.text((1095 - (box[2] - box[0]) // 2, 76), count_label, font=self._font(18, True), fill=(196, 216, 247, 255))

        for index, match in enumerate(matches):
            top = header_height + index * row_height
            bottom = top + row_height - 8
            fill = (20, 34, 56, 255) if index % 2 == 0 else (17, 29, 49, 255)
            draw.rounded_rectangle((34, top, width - 34, bottom), radius=20, fill=fill, outline=(39, 58, 85, 255), width=1)
            draw.rounded_rectangle((34, top + 12, 39, bottom - 12), radius=2, fill=(52, 116, 205, 255))
            league = str(match.get("league", "Football"))
            self._paste_league_mark(canvas, draw, league_images.get(league), league, 52, top + 8, 54)
            league_label = league.upper() + ("  ★ FAVOURITE" if match.get("favourite_team") else "")
            league_text, league_font = self._fit_text(draw, league_label, 720, 17, True)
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
            if results_mode:
                time_text = {"FT": "FULL TIME", "AET": "AFTER EXTRA TIME", "PEN": "PENALTIES"}.get(str(match.get("status") or "").upper(), str(match.get("status") or "FINAL"))
                time_font = self._font(19, True)
                time_box = draw.textbbox((0, 0), time_text, font=time_font)
                draw.text((1216 - (time_box[2] - time_box[0]), top + 39), time_text, font=time_font, fill=(143, 224, 190, 255))
            else:
                time_text = str(match.get("time") or "TIME TBC")
                time_font = self._font(34 if time_text != "TIME TBC" else 25, True)
                time_box = draw.textbbox((0, 0), time_text, font=time_font)
                draw.text((1216 - (time_box[2] - time_box[0]), top + 22), time_text, font=time_font, fill=(255, 221, 145, 255))

            home, away = str(match.get("home") or "Home"), str(match.get("away") or "Away")
            badge_size, badge_y = 50, top + 68
            self._paste_badge(canvas, draw, badge_images.get(home), home, 56, badge_y, badge_size)
            self._paste_badge(canvas, draw, badge_images.get(away), away, 1152, badge_y, badge_size)
            home_text, home_font = self._fit_text(draw, home, 390, 25, True)
            away_text, away_font = self._fit_text(draw, away, 390, 25, True)
            draw.text((145, top + 81), home_text, font=home_font, fill=(242, 246, 255, 255))
            away_box = draw.textbbox((0, 0), away_text, font=away_font)
            draw.text((1134 - (away_box[2] - away_box[0]), top + 81), away_text, font=away_font, fill=(242, 246, 255, 255))
            match_status = str(match.get("status") or "").upper()
            if results_mode and match.get("score"):
                center_text = str(match.get("score")).replace("-", "–")
                center_font = self._font(39, True)
                center_color = (255, 221, 145, 255)
            else:
                center_prefix = {"LIVE": "LIVE", "FT": "FT", "AET": "AET", "PEN": "PEN"}.get(match_status, "")
                center_text = f"{center_prefix}  {match['score']}" if match.get("score") and center_prefix else match_status if match_status in {"POSTPONED", "CANCELLED"} else ("LIVE" if match_status == "LIVE" else "VS")
                center_font = self._font(29, True)
                center_color = (177, 157, 255, 255)
            center_box = draw.textbbox((0, 0), center_text, font=center_font)
            draw.text((640 - (center_box[2] - center_box[0]) // 2, top + 79), center_text, font=center_font, fill=center_color)

        footer_y = height - 51
        footer_text = "FULL-TIME RESULTS  ·  VERIFIED FIXTURE FEEDS  ·  /matches for upcoming games" if results_mode else "FIXTURES + LIVE STATUS  ·  DUPLICATES FILTERED  ·  /results for full-time scores"
        draw.text((48, footer_y), footer_text, font=self._font(14), fill=(119, 141, 174, 255))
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
        """Return one image containing the selected fixtures or completed results."""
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
        if self._last_card_mode == "results":
            caption = f"🏁 Football Pro · {count} recent completed result{'s' if count != 1 else ''}."
        else:
            caption = f"⚽ Football Pro · {count} matchday fixture{'s' if count != 1 else ''}."
        return f"{self.king_greeting()} {caption}" if self.is_king() else caption

    async def _espn_current_day(self, day: date, competitions: list[str]) -> list[dict[str, str]]:
        """Refresh today's fixtures and live/final scores from ESPN's public scoreboard."""
        timezone_name = str(self.config.get("timezone") or "Africa/Casablanca")
        cache_key = f"{day.isoformat()}|{timezone_name}|{','.join(competitions)}"
        cached = _espn_scoreboard_cache.get(cache_key)
        cache_ttl = 25 if _club_lineup_poll_active and day == datetime.now(ZoneInfo(timezone_name)).date() else 210
        if cached and time.monotonic() - cached[0] < cache_ttl:
            return [dict(item) for item in cached[1]]

        async def fetch_one(client: httpx.AsyncClient, league: str) -> list[dict[str, str]]:
            slug = ESPN_LEAGUE_SLUGS.get(league)
            if not slug:
                return []
            response = await client.get(
                f"{ESPN_SCOREBOARD_API_BASE}/{slug}/scoreboard",
                params={"dates": day.strftime("%Y%m%d"), "limit": 300},
            )
            response.raise_for_status()
            payload = response.json()
            events = payload.get("events", []) if isinstance(payload, dict) else []
            rows: list[dict[str, str]] = []
            for event in events if isinstance(events, list) else []:
                if not isinstance(event, dict):
                    continue
                competitions_data = event.get("competitions") or []
                competition = competitions_data[0] if competitions_data and isinstance(competitions_data[0], dict) else {}
                competitors = competition.get("competitors") or []
                home = next((x for x in competitors if isinstance(x, dict) and x.get("homeAway") == "home"), None)
                away = next((x for x in competitors if isinstance(x, dict) and x.get("homeAway") == "away"), None)
                if not home or not away:
                    continue
                home_team = home.get("team") if isinstance(home.get("team"), dict) else {}
                away_team = away.get("team") if isinstance(away.get("team"), dict) else {}
                home_name = str(home_team.get("displayName") or home_team.get("name") or "").strip()
                away_name = str(away_team.get("displayName") or away_team.get("name") or "").strip()
                if not home_name or not away_name:
                    continue
                try:
                    kickoff = datetime.fromisoformat(str(event.get("date") or "").replace("Z", "+00:00"))
                    if kickoff.tzinfo is None:
                        kickoff = kickoff.replace(tzinfo=timezone.utc)
                    local_kickoff = kickoff.astimezone(ZoneInfo(timezone_name))
                except (TypeError, ValueError, ZoneInfoNotFoundError):
                    continue
                if local_kickoff.date() != day:
                    continue
                status_data = competition.get("status") or event.get("status") or {}
                status_type = status_data.get("type") if isinstance(status_data, dict) else {}
                state = str((status_type or {}).get("state") or "").casefold()
                status_name = str((status_type or {}).get("name") or (status_type or {}).get("description") or "").casefold()
                completed = provider_completed_flag((status_type or {}).get("completed")) or state in {"post", "completed"}
                if "postpon" in status_name:
                    match_status = "POSTPONED"
                elif "cancel" in status_name or "abandon" in status_name:
                    match_status = "CANCELLED"
                else:
                    match_status = "FT" if completed else "LIVE" if state == "in" else "SCHEDULED"
                # ESPN can expose placeholder 0-0 competitor values before kick-off.
                # Only carry scores from an event that is live or explicitly complete.
                home_score = str(home.get("score") or "").strip()
                away_score = str(away.get("score") or "").strip()
                score = (
                    f"{home_score}-{away_score}"
                    if match_status in {"LIVE", "FT"} and home_score.isdigit() and away_score.isdigit()
                    else ""
                )
                rows.append({
                    "date": local_kickoff.date().isoformat(),
                    "home": home_name, "away": away_name, "league": league,
                    "time": local_kickoff.strftime("%H:%M"), "score": score,
                    "status": match_status,
                    "event_id": str(event.get("id") or ""), "league_slug": slug,
                    "kickoff_utc": kickoff.astimezone(timezone.utc).isoformat(timespec="seconds"),
                    "home_team_id": str(home_team.get("id") or ""),
                    "away_team_id": str(away_team.get("id") or ""),
                })
            return rows

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(8.0, connect=4.0), follow_redirects=False,
                headers={"User-Agent": f"XROB-Community/{APP_VERSION} (public football scoreboard)"},
                trust_env=False,
            ) as client:
                batches = await asyncio.gather(*(fetch_one(client, league) for league in competitions), return_exceptions=True)
            rows = [item for batch in batches if isinstance(batch, list) for item in batch]
            if len(_espn_scoreboard_cache) > 32:
                _espn_scoreboard_cache.clear()
            _espn_scoreboard_cache[cache_key] = (time.monotonic(), rows)
            return rows
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            log.warning("ESPN current-day scoreboard unavailable (%s); using daily CSV data", type(exc).__name__)
            return []

    @staticmethod
    def parse_official_lineups(payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Extract confirmed starting XIs from ESPN's match-summary structures.

        ESPN's soccer summary has used both ``rosters`` and ``boxscore.players``
        containers. Only explicit starter flags are accepted; a generic squad or
        predicted roster is never mislabeled as an official lineup.
        """
        if not isinstance(payload, dict):
            return []
        boxscore = payload.get("boxscore") if isinstance(payload.get("boxscore"), dict) else {}
        groups: Any = payload.get("rosters") or payload.get("lineups") or boxscore.get("players") or []
        if isinstance(groups, dict):
            groups = groups.get("teams") or groups.get("items") or []
        if not isinstance(groups, list):
            return []
        normalized: list[dict[str, Any]] = []
        for group in groups[:4]:
            if not isinstance(group, dict):
                continue
            team_data = group.get("team") if isinstance(group.get("team"), dict) else {}
            team_name = str(
                team_data.get("displayName") or team_data.get("name")
                or group.get("displayName") or group.get("name") or ""
            ).strip()
            explicit_starters = bool(group.get("starters"))
            entries: Any = group.get("roster") or group.get("athletes") or group.get("players") or group.get("starters") or []
            if not entries and isinstance(group.get("statistics"), list):
                entries = [
                    athlete
                    for statistic in group["statistics"] if isinstance(statistic, dict)
                    for athlete in (statistic.get("athletes") or []) if isinstance(athlete, dict)
                ]
            if isinstance(entries, dict):
                entries = entries.get("items") or entries.get("athletes") or []
            if not team_name or not isinstance(entries, list):
                continue
            starters: list[dict[str, str]] = []
            seen_players: set[str] = set()
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                nested_athlete = entry.get("athlete") if isinstance(entry.get("athlete"), dict) else {}
                starter_value = entry.get("starter", entry.get("isStarter", entry.get("starting", nested_athlete.get("starter", nested_athlete.get("isStarter")))))
                if isinstance(starter_value, str):
                    is_starter = starter_value.strip().casefold() in {"true", "1", "yes", "starter"}
                else:
                    is_starter = starter_value is True or starter_value == 1
                if explicit_starters and entry in (group.get("starters") or []):
                    is_starter = True
                if not is_starter:
                    continue
                athlete = nested_athlete or entry
                player_name = str(
                    athlete.get("displayName") or athlete.get("fullName") or athlete.get("name") or ""
                ).strip()
                if not player_name:
                    continue
                player_identity = _team_key(player_name)
                if player_identity in seen_players:
                    continue
                seen_players.add(player_identity)
                position_data = entry.get("position") or athlete.get("position") or ""
                if isinstance(position_data, dict):
                    position = str(position_data.get("abbreviation") or position_data.get("displayName") or "").strip()
                else:
                    position = str(position_data).strip()
                starters.append({
                    "name": player_name[:80],
                    "number": str(entry.get("jersey") or athlete.get("jersey") or "").strip()[:4],
                    "position": position[:24],
                })
            if starters:
                formation = group.get("formation") or group.get("formationText") or ""
                if isinstance(formation, dict):
                    formation = formation.get("displayName") or formation.get("name") or ""
                normalized.append({
                    "team": team_name,
                    "formation": str(formation or "").strip()[:24],
                    "players": starters[:11],
                })
        # Require a full starting eleven for both sides before publishing. This
        # avoids sending half-filled cards while ESPN is still updating the feed.
        confirmed_xis = [row for row in normalized if len(row.get("players") or []) == 11]
        return confirmed_xis[:2] if len(confirmed_xis) >= 2 else []

    async def _espn_official_lineups(self, match: dict[str, str]) -> list[dict[str, Any]]:
        event_id = str(match.get("event_id") or "").strip()
        league_slug = str(match.get("league_slug") or "").strip()
        if not event_id or not re.fullmatch(r"[A-Za-z0-9.]+", league_slug):
            return []
        cache_key = f"{league_slug}:{event_id}"
        cached = _espn_summary_cache.get(cache_key)
        summary_ttl = 25 if _club_lineup_poll_active else 150
        if cached and time.monotonic() - cached[0] < summary_ttl:
            return self.parse_official_lineups(cached[1])
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(8.0, connect=4.0), follow_redirects=False, trust_env=False,
                headers={"User-Agent": f"XROB-Community/{APP_VERSION} (official football lineup check)"},
            ) as client:
                response = await client.get(
                    f"{ESPN_SCOREBOARD_API_BASE}/{league_slug}/summary",
                    params={"event": event_id},
                )
                response.raise_for_status()
                payload = response.json()
            if not isinstance(payload, dict):
                return []
            if len(_espn_summary_cache) > 64:
                _espn_summary_cache.clear()
            _espn_summary_cache[cache_key] = (time.monotonic(), payload)
            return self.parse_official_lineups(payload)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            log.debug("Official lineup not available for event %s (%s)", event_id, type(exc).__name__)
            return []

    @staticmethod
    def _lineup_formation_rows(lineup: dict[str, Any]) -> list[list[dict[str, str]]]:
        """Arrange a unique starting XI from goalkeeper through defence and attack."""
        raw_players = [dict(player) for player in (lineup.get("players") or [])]
        players: list[dict[str, str]] = []
        seen: set[str] = set()
        for player in raw_players:
            identity = _team_key(str(player.get("name") or ""))
            if not identity or identity in seen:
                continue
            seen.add(identity)
            players.append(player)
        if len(players) != 11:
            return []

        def position_key(player: dict[str, str], index: int) -> tuple[int, int, int]:
            raw = str(player.get("position") or "").strip().upper()
            code = re.sub(r"[^A-Z]", "", raw)
            words = _team_key(raw)
            if code in {"GK", "G"} or any(token in words for token in ("goalkeeper", "goal keeper", "keeper")):
                return (0, 0, index)
            side_order = {
                "lb": (1, 0), "lwb": (1, 1), "lcb": (1, 2), "cb": (1, 3), "rcb": (1, 4), "rb": (1, 5),
                "rwb": (1, 5), "ldm": (2, 0), "lm": (2, 0), "dm": (2, 1), "cdm": (2, 1),
                "cm": (2, 2), "lcm": (2, 2), "rcm": (2, 3), "am": (2, 4), "cam": (2, 4), "rm": (2, 5),
                "lw": (3, 0), "lf": (3, 1), "st": (3, 2), "cf": (3, 3), "rf": (3, 4), "rw": (3, 5),
            }
            exact = side_order.get(code.casefold())
            if exact:
                return (exact[0], exact[1], index)
            if code in {"D", "DF", "DEF"} or any(token in words for token in ("defender", "defence", "defense", "back")):
                return (1, 3, index)
            if code in {"M", "MF"} or any(token in words for token in ("midfielder", "midfield")):
                return (2, 2, index)
            if code in {"F", "FW"} or any(token in words for token in ("forward", "striker", "winger", "attacker")):
                return (3, 2, index)
            return (2, 6, index)

        indexed_players = list(enumerate(players))
        goalkeeper_entry = next((entry for entry in indexed_players if position_key(entry[1], entry[0])[0] == 0), indexed_players[0])
        goalkeeper = goalkeeper_entry[1]
        outfield = [player for player in players if player is not goalkeeper]
        original_order = {id(player): index for index, player in enumerate(players)}
        outfield.sort(key=lambda player: position_key(player, original_order[id(player)]))
        formation = str(lineup.get("formation") or "").strip()
        counts = [int(value) for value in re.findall(r"\d+", formation)]
        if counts and sum(counts) == 10 and len(counts) <= 5:
            rows: list[list[dict[str, str]]] = []
            cursor = 0
            for count in counts:
                rows.append(outfield[cursor:cursor + count])
                cursor += count
            return [[goalkeeper], *rows] if cursor == 10 else []

        # When the provider omits a formation, group by the position labels it
        # actually supplied rather than guessing from jersey numbers.
        groups: dict[str, list[dict[str, str]]] = {"D": [], "M": [], "F": []}
        for player in outfield:
            position = str(player.get("position") or "").casefold()
            position_code = position.strip().upper()
            if position_code in {"F", "FW", "ST", "CF", "LW", "RW"} or any(token in position for token in ("forward", "striker", "winger", "attacker", " fwd", " fw")):
                groups["F"].append(player)
            elif position_code in {"M", "MF", "CM", "CDM", "DM", "CAM", "AM", "LM", "RM"} or any(token in position for token in ("midfielder", "midfield", " cm", " dm", " am")):
                groups["M"].append(player)
            else:
                groups["D"].append(player)
        rows = [groups[key] for key in ("D", "M", "F") if groups[key]]
        if sum(map(len, rows)) != 10:
            return [[goalkeeper], outfield[:4], outfield[4:7], outfield[7:]]
        return [[goalkeeper], *rows]

    def _render_lineup_card(
        self, match: dict[str, str], lineups: list[dict[str, Any]], badge_images: dict[str, bytes] | None = None,
    ) -> bytes:
        """Render both official XIs on vertical football pitches, like score apps."""
        badge_images = badge_images or {}
        width, height = 1280, 1050
        canvas = Image.new("RGBA", (width, height), (8, 14, 27, 255))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((18, 18, width - 18, height - 18), radius=28, fill=(16, 26, 45, 255), outline=(57, 77, 111, 255), width=2)
        draw.text((48, 36), "XROB  /  CLUB MATCH CENTRE", font=self._font(18, True), fill=(145, 174, 218, 255))
        draw.text((48, 70), "OFFICIAL STARTING LINEUPS", font=self._font(36, True), fill=(246, 249, 255, 255))
        subtitle = f"{match.get('home', 'Home')}  vs  {match.get('away', 'Away')}   ·   {match.get('league', 'Football')}"
        subtitle, subtitle_font = self._fit_text(draw, subtitle, 1170, 19, False)
        draw.text((48, 128), subtitle, font=subtitle_font, fill=(168, 187, 215, 255))
        for index, lineup in enumerate(lineups[:2]):
            x0 = 38 + index * 604
            x1 = x0 + 584
            draw.rounded_rectangle((x0, 175, x1, 1000), radius=20, fill=(23, 36, 59, 255), outline=(52, 74, 108, 255), width=2)
            team_name = str(lineup.get("team") or "Team")
            self._paste_badge(canvas, draw, badge_images.get(team_name), team_name, x0 + 18, 188, 58)
            team_label, team_font = self._fit_text(draw, team_name, 350, 24, True)
            draw.text((x0 + 88, 194), team_label, font=team_font, fill=(246, 248, 255, 255))
            formation = str(lineup.get("formation") or "Formation unavailable")
            draw.text((x0 + 88, 229), formation, font=self._font(16, True), fill=(168, 190, 224, 255))
            # Pitch geometry: touchlines, halfway line, centre circle and boxes.
            left, top, right, bottom = x0 + 22, 275, x1 - 22, 968
            pitch_fill = (22, 83, 65, 255) if index == 0 else (24, 78, 61, 255)
            draw.rounded_rectangle((left, top, right, bottom), radius=12, fill=pitch_fill, outline=(177, 220, 197, 230), width=3)
            mid = (top + bottom) // 2
            draw.line((left, mid, right, mid), fill=(177, 220, 197, 190), width=2)
            cx = (left + right) // 2
            draw.ellipse((cx - 72, mid - 72, cx + 72, mid + 72), outline=(177, 220, 197, 190), width=2)
            box_w = 230
            draw.rectangle((cx - box_w // 2, top, cx + box_w // 2, top + 105), outline=(177, 220, 197, 190), width=2)
            draw.rectangle((cx - box_w // 2, bottom - 105, cx + box_w // 2, bottom), outline=(177, 220, 197, 190), width=2)
            rows = self._lineup_formation_rows(lineup)
            usable_top, usable_bottom = top + 66, bottom - 66
            for row_index, row in enumerate(rows):
                y = usable_top + (usable_bottom - usable_top) * (row_index / max(1, len(rows) - 1))
                gap = (right - left - 110) / max(1, len(row) - 1) if len(row) > 1 else 0
                for player_index, player in enumerate(row):
                    px = (left + right) / 2 if len(row) == 1 else left + 55 + gap * player_index
                    radius = 20
                    draw.ellipse((px - radius, y - radius, px + radius, y + radius), fill=(245, 248, 255, 255), outline=(23, 41, 65, 255), width=3)
                    number = str(player.get("number") or "")
                    if number:
                        number_font = self._font(15, True)
                        box = draw.textbbox((0, 0), number, font=number_font)
                        draw.text((px - (box[2] - box[0]) / 2, y - 9), number, font=number_font, fill=(24, 42, 65, 255))
                    name = " ".join(str(player.get("name") or "Player").split())
                    # Five-player lines have tight horizontal spacing. Fit each
                    # label to its slot instead of letting neighbouring names
                    # collide on smaller Telegram previews.
                    slot_width = min(150, max(54, int(gap - 12))) if len(row) > 1 else 190
                    font_size = 12
                    name_font = self._font(font_size, True)
                    while font_size > 9 and draw.textbbox((0, 0), name, font=name_font)[2] > slot_width - 12:
                        font_size -= 1
                        name_font = self._font(font_size, True)
                    label = name
                    while label and draw.textbbox((0, 0), label, font=name_font)[2] > slot_width - 12 and len(label) > 4:
                        label = label[:-2].rstrip() + "…"
                    name_w = min(slot_width - 12, draw.textbbox((0, 0), label, font=name_font)[2])
                    label_y = y + 25
                    draw.rounded_rectangle((px - name_w / 2 - 6, label_y - 2, px + name_w / 2 + 6, label_y + 19), radius=6, fill=(9, 20, 31, 220))
                    draw.text((px - name_w / 2, label_y), label, font=name_font, fill=(248, 250, 255, 255))
        draw.text((48, 1015), "Official team sheets · formation and player positions from match data feed", font=self._font(14), fill=(130, 153, 190, 255))
        buffer = io.BytesIO()
        canvas.convert("RGB").save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()

    async def _lineup_card_for_match(self, match: dict[str, str], lineups: list[dict[str, Any]]) -> bytes:
        team_names = [str(row.get("team") or "") for row in lineups[:2] if row.get("team")]
        badge_images: dict[str, bytes] = {}
        async with httpx.AsyncClient(
            timeout=10, follow_redirects=True, trust_env=False,
            headers={"User-Agent": f"XROB-Community/{APP_VERSION} (team crest retrieval)"},
        ) as client:
            await self._load_badge_manifest(client)
            async def fetch_badge(name: str) -> tuple[str, bytes | None]:
                url = await self._team_badge(client, name)
                return name, await self._download_badge(client, url) if url else None
            results = await asyncio.gather(*(fetch_badge(name) for name in team_names), return_exceptions=True)
        for result in results:
            if isinstance(result, tuple) and result[1]:
                badge_images[result[0]] = result[1]
        return self._render_lineup_card(match, lineups, badge_images)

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
            # A public scoreboard is a useful fallback for today's matches
            # when the daily CSV host is unavailable.
            try:
                local_today = datetime.now(ZoneInfo(str(self.config.get("timezone") or "Africa/Casablanca"))).date()
            except Exception:
                local_today = date.today()
            if start <= local_today <= end:
                fallback = await self._espn_current_day(local_today, competitions)
                if fallback:
                    return fallback
            raise AgentError("Free football fixture sources are temporarily unavailable; today's ESPN fallback also returned no fixtures.") from None
        merged_rows: list[dict[str, str]] = [match for batch in available for match in batch]

        # Open-Matchday is a daily dataset, not an in-play feed. Refresh today's
        # events from ESPN. Canonical de-duplication below handles provider aliases,
        # competition-label differences and changed display names.
        try:
            local_today = datetime.now(ZoneInfo(str(self.config.get("timezone") or "Africa/Casablanca"))).date()
        except Exception:
            local_today = date.today()
        if start <= local_today <= end:
            merged_rows.extend(await self._espn_current_day(local_today, competitions))
        return self.deduplicate_fixtures(merged_rows)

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
                    "status": "FT" if completed else "SCHEDULED",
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



# ===== Embedded module: weatherpro.py =====
WEATHER_ICONS = {
    0: "☀️", 1: "🌤️", 2: "⛅", 3: "☁️", 45: "🌫️", 48: "🌫️",
    51: "🌦️", 53: "🌦️", 55: "🌧️", 56: "🌧️", 57: "🌧️",
    61: "🌧️", 63: "🌧️", 65: "🌧️", 66: "🌧️", 67: "🌧️",
    71: "🌨️", 73: "❄️", 75: "❄️", 77: "🌨️", 80: "🌦️",
    81: "🌧️", 82: "⛈️", 85: "🌨️", 86: "❄️", 95: "⛈️", 96: "⛈️", 99: "⛈️",
}


WEATHER_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog", 51: "Light drizzle", 53: "Drizzle",
    55: "Dense drizzle", 56: "Freezing drizzle", 57: "Heavy freezing drizzle",
    61: "Slight rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain",
    67: "Heavy freezing rain", 71: "Slight snow", 73: "Snow", 75: "Heavy snow",
    77: "Snow grains", 80: "Rain showers", 81: "Heavy showers", 82: "Violent showers",
    85: "Snow showers", 86: "Heavy snow showers", 95: "Thunderstorm",
    96: "Thunderstorm with hail", 99: "Severe thunderstorm with hail",
}


class WeatherAgent(BaseAgent):
    sort_order = 10
    kind = "weather"
    agent_version = "1.7.0"
    display_name = "Weather Pro"
    description = "Friendly local weather updates, simple rain advice and easy-to-read forecasts."
    icon = "🌦️"
    default_id = "weather-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("weather", "weather like", "forecast", "temperature", "rain", "is it raining", "rain chance", "sunny", "wind", "uv", "umbrella", "cloudy", "clouds", "humidity", "humid", "cold", "hot", "fog", "snow", "temperature today", "weather tomorrow")
    natural_language_command = "weather"
    telegram_commands = [
        {"command": "start", "description": "Start Weather Pro"},
        {"command": "weather", "description": "Get today's weather and forecast"},
        {"command": "forecast", "description": "Get the next three days"},
        {"command": "rain", "description": "Check the chance of rain"},
        {"command": "uv", "description": "Check today's UV level"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show Weather Pro commands"},
    ]
    config_fields = {"city", "latitude", "longitude", "timezone", "daily_time", "rain_alert_percent", "send_daily_summary", "group_id"}
    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        city = str(self.config.get("city") or "your area").strip()
        return f"👑 At your service, Your Majesty. Want a quick weather check for {city}, or a look at the next few days?"


    settings_fields = [
        {"key": "city", "label": "City", "type": "text", "default": "Oujda"},
        {"key": "daily_time", "label": "Daily report time", "type": "time", "default": "08:00"},
        {"key": "send_daily_summary", "label": "Send one daily weather update", "type": "checkbox", "default": True, "help": "Send the daily forecast to your configured Telegram group at 08:00."},
        {"key": "latitude", "label": "Latitude", "type": "number", "step": "any", "default": 34.6814},
        {"key": "longitude", "label": "Longitude", "type": "number", "step": "any", "default": -1.9086},
        {"key": "rain_alert_percent", "label": "Rain alert threshold (%)", "type": "number", "min": 0, "max": 100, "default": 60},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {"city": "Oujda", "latitude": 34.6814, "longitude": -1.9086, "timezone": timezone, "daily_time": "08:00", "rain_alert_percent": 60, "send_daily_summary": True}

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return "🌦️ Weather Pro here. Want to know how it feels outside, whether rain is coming, or how the next few days look? Try /weather, /forecast, /rain or /uv."
        if command in {"weather", "report", "status"}:
            return await self.report(mode="today")
        if command == "forecast":
            return await self.report(mode="forecast")
        if command == "tomorrow":
            return await self.report(mode="tomorrow")
        if command == "rain":
            return await self.report(mode="rain")
        if command == "uv":
            return await self.report(mode="uv")
        return await super().handle_command(command, argument, chat_id)

    async def report(self, mode: str = "today") -> str:
        city = str(self.config.get("city", "Oujda")).strip() or "your area"
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        try:
            lat = float(self.config.get("latitude", 34.6814))
            lon = float(self.config.get("longitude", -1.9086))
        except (TypeError, ValueError):
            raise AgentError("The weather location settings need valid coordinates. Please check Configure.") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise AgentError("The weather location settings are outside the valid coordinate range.")
        params = {
            "latitude": lat,
            "longitude": lon,
            "timezone": timezone,
            "forecast_days": 3,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max",
        }
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            import logging
            logging.getLogger("xrob-community.weather").warning("Weather request failed: %s", type(exc).__name__)
            raise AgentError("I can't reach the weather service right now. Please try again in a moment.") from None

        if not isinstance(data, dict):
            raise AgentError("The weather service returned an unexpected response. Please try again later.")
        current = data.get("current") if isinstance(data.get("current"), dict) else {}
        daily = data.get("daily") if isinstance(data.get("daily"), dict) else {}
        dates = daily.get("time") if isinstance(daily.get("time"), list) else []
        if not dates:
            raise AgentError("The weather service didn't return a forecast for this location.")

        if mode == "rain":
            parts = []
            threshold = max(0, min(100, int(self.config.get("rain_alert_percent", 60))))
            rainy_days = []
            labels = ("Today", "Tomorrow", "The day after")
            for index, raw_date in enumerate(dates[:3]):
                chance = self._at(daily, "precipitation_probability_max", index)
                if chance is None:
                    continue
                chance_value = max(0, min(100, int(float(chance))))
                label = labels[index] if index < len(labels) else str(raw_date)
                parts.append(f"{label}: {chance_value}%")
                if chance_value >= threshold:
                    rainy_days.append(label.lower())
            if not parts:
                return f"☔ I couldn't get the rain forecast for {city} just now. Try again in a little while."
            if rainy_days:
                advice = "I'd take an umbrella " + ("and expect some rain " if len(rainy_days) > 1 else "") + ", ".join(rainy_days) + "."
            else:
                advice = "No heavy rain is showing in the forecast, so an umbrella probably isn't needed."
            return f"☔ Rain chance in {city}\n" + " · ".join(parts) + f".\n{advice}"

        if mode == "uv":
            uv = self._at(daily, "uv_index_max", 0)
            if uv is None:
                return f"🌤️ I couldn't get today's UV forecast for {city} right now. Try again later."
            try:
                uv_value = float(uv)
            except (TypeError, ValueError):
                return f"🌤️ Today's UV forecast for {city} is unavailable."
            level = "low" if uv_value < 3 else "moderate" if uv_value < 6 else "high" if uv_value < 8 else "very high" if uv_value < 11 else "extreme"
            if uv_value < 3:
                tip = "You should be fine outdoors with normal sun care."
            elif uv_value < 8:
                tip = "Sunglasses, shade and sunscreen are a good idea around midday."
            else:
                tip = "Try to avoid the strongest midday sun and use strong sun protection."
            return f"🕶️ The UV level in {city} will be {level} today ({uv_value:.0f}/11).\n{tip}"

        current_code = self._code(current.get("weather_code"))
        temperature = self._n(current.get("temperature_2m"))
        feels = self._n(current.get("apparent_temperature"))
        condition = self._friendly_condition(current_code)
        icon = WEATHER_ICONS.get(current_code, "🌤️")
        lines = [f"{icon} Here's the weather in {city}"]
        if mode != "tomorrow":
            lines.append(f"Right now: {condition}, {temperature}°C (feels like {feels}°C).")
        wind = current.get("wind_speed_10m")
        humidity = current.get("relative_humidity_2m")
        if mode != "tomorrow" and wind is not None:
            wind_value = self._n(wind)
            try:
                wind_speed = float(wind)
            except (TypeError, ValueError):
                wind_speed = 0
            wind_word = "calm" if wind_speed < 8 else "a light breeze" if wind_speed < 20 else "breezy" if wind_speed < 35 else "strong"
            lines.append(f"Wind: {wind_word}, around {wind_value} km/h.")
        if mode != "tomorrow" and humidity is not None:
            lines.append(f"Humidity: {self._n(humidity)}%.")

        count = 3 if mode == "forecast" else 1 if mode == "tomorrow" else 2
        start_index = 1 if mode == "tomorrow" else 0
        day_labels = ("Today", "Tomorrow", "The day after")
        for index in range(start_index, min(len(dates), start_index + count)):
            date_label = day_labels[index] if index < len(day_labels) else str(dates[index])
            code = self._code(self._at(daily, "weather_code", index))
            high = self._n(self._at(daily, "temperature_2m_max", index))
            low = self._n(self._at(daily, "temperature_2m_min", index))
            rain = self._at(daily, "precipitation_probability_max", index)
            summary = f"{date_label}: {self._friendly_condition(code).lower()}, {low}°–{high}°C"
            if rain is not None:
                summary += f" · {self._n(rain)}% chance of rain"
            lines.append(summary + ".")

        today_rain = self._at(daily, "precipitation_probability_max", 0)
        threshold = max(0, min(100, int(self.config.get("rain_alert_percent", 60))))
        if mode != "tomorrow" and today_rain is not None:
            try:
                if float(today_rain) >= threshold:
                    lines.append("☔ I'd take an umbrella today — rain is quite likely.")
            except (TypeError, ValueError):
                pass
        elif mode == "tomorrow":
            tomorrow_rain = self._at(daily, "precipitation_probability_max", 1)
            if tomorrow_rain is not None:
                try:
                    if float(tomorrow_rain) >= threshold:
                        lines.append("☔ Tomorrow looks wet, so take an umbrella.")
                except (TypeError, ValueError):
                    pass
        lines.append("That's the weather — hope it helps you plan your day!")
        return "\n".join(lines)

    @staticmethod
    def _friendly_condition(code: int) -> str:
        friendly = {
            0: "Clear skies", 1: "Mostly sunny", 2: "Partly cloudy", 3: "Cloudy",
            45: "Foggy", 48: "Foggy", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
            56: "Freezing drizzle", 57: "Icy drizzle", 61: "Light rain", 63: "Rain", 65: "Heavy rain",
            66: "Freezing rain", 67: "Heavy freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
            77: "Snow grains", 80: "Light showers", 81: "Heavy showers", 82: "Very heavy showers",
            85: "Snow showers", 86: "Heavy snow showers", 95: "Thunderstorms", 96: "Thunderstorms with hail",
            99: "Severe thunderstorms with hail",
        }
        return friendly.get(code, "Weather conditions unavailable")

    @staticmethod
    def _code(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return -1

    @staticmethod
    def _at(data: dict[str, Any], key: str, index: int) -> Any:
        values = data.get(key, [])
        return values[index] if isinstance(values, list) and 0 <= index < len(values) else None

    @staticmethod
    def _n(value: Any) -> str:
        if value is None:
            return "—"
        try:
            number = float(value)
            return f"{number:.0f}" if math.isfinite(number) else "—"
        except (TypeError, ValueError):
            return "—"



# ===== Embedded module: solarbot.py =====
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
HA_CORE_STATES_URL = "http://supervisor/core/api/states"


class SolarAgent(BaseAgent):
    sort_order = 15
    kind = "solar"
    agent_version = "1.7.0"
    display_name = "XROB SolarBot"
    description = "Reads Home Assistant inverter and battery sensors and estimates today's solar generation from the weather forecast."
    icon = "☀️"
    default_id = "solar-bot"
    protected = True
    scheduled = True
    natural_language_triggers = ("solar", "solar production", "solar generation", "solar forecast", "pv", "pv output", "photovoltaic", "battery", "battery level", "battery status", "inverter", "inverter status", "panels", "charging", "charge", "generation", "production", "consumption", "home power", "power usage", "grid power", "electricity use")
    natural_language_command = "solar"
    telegram_commands = [
        {"command": "start", "description": "Start XROB SolarBot"},
        {"command": "solar", "description": "Estimate today's solar generation"},
        {"command": "generation", "description": "Show PV forecast and inverter readings"},
        {"command": "hourly", "description": "Show estimated PV watts hour by hour"},
        {"command": "battery", "description": "Show battery and home power readings"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show solar commands"},
    ]
    config_fields = {
        "timezone", "city", "latitude", "longitude", "daily_time", "send_daily_summary", "pv_capacity_kw",
        "panel_tilt", "panel_azimuth", "performance_ratio", "pv_power_entity",
        "pv_energy_today_entity", "battery_soc_entity", "battery_power_entity",
        "load_power_entity", "group_id",
    }
    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        return "👑 At your service, Your Majesty. Want to check live PV output, battery level or today's solar estimate?"

    settings_fields = [
        {"key": "city", "label": "Location name", "type": "text", "default": "Oujda"},
        {"key": "latitude", "label": "Latitude", "type": "number", "step": "any", "default": 34.6814},
        {"key": "longitude", "label": "Longitude", "type": "number", "step": "any", "default": -1.9086},
        {"key": "pv_capacity_kw", "label": "Total PV panel capacity (kWp)", "type": "number", "min": 0, "step": "0.01", "default": 0, "help": "Add all panel wattages and divide by 1,000. Example: 4 × 450 W = 1.80 kWp. This is not your battery capacity or inverter rating."},
        {"key": "panel_tilt", "label": "Panel tilt from horizontal (degrees)", "type": "number", "min": 0, "max": 90, "default": 30},
        {"key": "panel_azimuth", "label": "Panel direction (Open-Meteo azimuth: S=0, E=-90, W=90, N=±180)", "type": "number", "min": -180, "max": 180, "default": 0, "help": "Use the documented Open-Meteo convention. For example, South-facing panels = 0°, East = -90°, West = +90°, North = ±180°."},
        {"key": "performance_ratio", "label": "System performance ratio (0.50–1.00)", "type": "number", "min": 0.5, "max": 1, "step": "0.01", "default": 0.80, "help": "0.80 is a reasonable starting assumption for inverter, heat, wiring and system losses; adjust if you know your system's value."},
        {"key": "daily_time", "label": "Daily solar update time", "type": "time", "default": "08:00"},
        {"key": "send_daily_summary", "label": "Send one daily solar update", "type": "checkbox", "default": True, "help": "Send the daily solar outlook to your configured Telegram group at 08:00."},
        {"key": "pv_power_entity", "label": "Home Assistant PV power entity (optional)", "type": "text", "placeholder": "sensor.inverter_pv_power", "help": "Choose a live PV output power sensor (W or kW)."},
        {"key": "pv_energy_today_entity", "label": "Home Assistant PV energy today entity (optional)", "type": "text", "placeholder": "sensor.inverter_pv_energy_today", "help": "Choose a daily-reset energy sensor (Wh or kWh), not a lifetime total."},
        {"key": "battery_soc_entity", "label": "Home Assistant battery state-of-charge entity (optional)", "type": "text", "placeholder": "sensor.battery_soc", "help": "A battery percentage sensor."},
        {"key": "battery_power_entity", "label": "Home Assistant battery power entity (optional)", "type": "text", "placeholder": "sensor.battery_power", "help": "Optional battery charge/discharge power sensor."},
        {"key": "load_power_entity", "label": "Home Assistant load/consumption power entity (optional)", "type": "text", "placeholder": "sensor.inverter_load_power", "help": "Optional home load power sensor."},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {
            "timezone": timezone,
            "city": "Oujda",
            "latitude": 34.6814,
            "longitude": -1.9086,
            "pv_capacity_kw": 0,
            "panel_tilt": 30,
            "panel_azimuth": 0,
            "performance_ratio": 0.80,
            "daily_time": "08:00",
            "send_daily_summary": True,
            "pv_power_entity": "",
            "pv_energy_today_entity": "",
            "battery_soc_entity": "",
            "battery_power_entity": "",
            "load_power_entity": "",
        }

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return "☀️ SolarBot here. I can check your inverter readings, battery and expected PV production. Try /solar, /hourly or /battery."
        if command == "hourly":
            return await self.hourly_report()
        if command == "battery":
            return await self.battery_report()
        if command in {"solar", "generation", "production", "pv", "report", "status"}:
            return await self.report()
        return await super().handle_command(command, argument, chat_id)

    async def report(self) -> str:
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        try:
            local_now = datetime.now(ZoneInfo(timezone))
        except Exception as exc:
            raise AgentError(f"SolarBot has an invalid timezone: {timezone}") from exc

        readings, sensor_warnings = await self._read_configured_sensors()
        forecast = await self._get_solar_forecast(local_now)
        capacity_kw = self._number(self.config.get("pv_capacity_kw"), 0.0)
        performance_ratio = min(1.0, max(0.5, self._number(self.config.get("performance_ratio"), 0.80)))
        lines = [f"☀️ Here's the solar outlook for {str(self.config.get('city', 'Oujda')).strip()} · {local_now.strftime('%-d %b')}"]

        if forecast:
            full_day_irradiation = self._irradiation_kwh_m2(forecast, local_now, include_past=True)
            remaining_irradiation = self._irradiation_kwh_m2(forecast, local_now, include_past=False)
            if capacity_kw > 0:
                actual_energy = self._reading_energy_kwh(readings.get("pv_energy_today_entity"))
                forecast_remaining_kwh = remaining_irradiation * capacity_kw * performance_ratio
                if actual_energy is not None:
                    estimated_today = actual_energy + forecast_remaining_kwh
                    lines.append(f"Estimated production today: about {estimated_today:.2f} kWh.")
                    lines.append(f"Already produced: {actual_energy:.2f} kWh · Expected for the rest of the day: about {forecast_remaining_kwh:.2f} kWh.")
                else:
                    estimated_today = full_day_irradiation * capacity_kw * performance_ratio
                    lines.append(f"Estimated production today: about {estimated_today:.2f} kWh.")
                    lines.append("This is a weather-based estimate; no daily energy meter is connected yet.")
                max_irradiance = max((self._number(x, 0.0) for x in forecast.get("irradiance", [])), default=0.0)
                peak_kw = max_irradiance / 1000.0 * capacity_kw * performance_ratio
                lines.append(f"Expected peak output: about {peak_kw:.2f} kW.")
            else:
                lines.append("Add your total panel capacity in Configure to calculate production in kWh.")
            daily = forecast.get("daily", {})
            sunrise = (daily.get("sunrise") or [None])[0]
            sunset = (daily.get("sunset") or [None])[0]
            if sunrise and sunset:
                lines.append(f"Sunrise {str(sunrise)[11:16]} · Sunset {str(sunset)[11:16]}")
            if capacity_kw > 0:
                hourly_estimates = self._hourly_power_estimates(forecast, local_now, capacity_kw, performance_ratio)
                if hourly_estimates:
                    lines.append("\nEstimated PV output by hour:")
                    lines.extend(f"{period}: ~{power_w:,} W" for period, power_w in hourly_estimates)
                else:
                    lines.append("\nNo useful solar production is expected for the remaining daylight hours.")
        else:
            lines.append("The solar forecast is temporarily unavailable. Please try again later.")

        labels = {
            "pv_power_entity": "PV output",
            "pv_energy_today_entity": "PV energy today",
            "battery_soc_entity": "Battery charge",
            "battery_power_entity": "Battery power",
            "load_power_entity": "Home load",
        }
        available = [(labels[key], self._format_reading(value)) for key, value in readings.items() if value]
        if available:
            lines.append("\nYour Home Assistant readings:")
            for label, value in available:
                lines.append(f"• {label}: {value}")
        elif any(str(self.config.get(key, "")).strip() for key in labels):
            lines.append("\nI couldn't read the configured Home Assistant sensors. Check their entity IDs and availability.")

        if sensor_warnings:
            lines.append("\nSensor notes: " + "; ".join(sensor_warnings[:2]))
        if capacity_kw <= 0:
            lines.append("Add your panel capacity before relying on a production estimate.")
        if capacity_kw > 0 and forecast:
            lines.append("Hourly watts are weather-based estimates, not live inverter readings.")
        return "\n".join(lines)

    async def hourly_report(self) -> str:
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        try:
            local_now = datetime.now(ZoneInfo(timezone))
        except Exception:
            local_now = datetime.now(ZoneInfo("Africa/Casablanca"))
        capacity_kw = self._number(self.config.get("pv_capacity_kw"), 0.0)
        if capacity_kw <= 0:
            return "☀️ I can show the hourly PV watts once you add your total panel capacity in Configure."
        ratio = min(1.0, max(0.5, self._number(self.config.get("performance_ratio"), 0.80)))
        forecast = await self._get_solar_forecast(local_now)
        if not forecast:
            return "☀️ I can't reach the solar forecast right now. Please try again in a little while."
        hourly = self._hourly_power_estimates(forecast, local_now, capacity_kw, ratio)
        if not hourly:
            return "☀️ There isn't useful sunlight in the hourly forecast for today."
        city = str(self.config.get("city", "your area")).strip() or "your area"
        lines = [f"☀️ {city} · estimated PV watts by hour"]
        lines.extend(f"{period}: ~{power_w:,} W" for period, power_w in hourly)
        lines.append("Forecast estimate only — your live inverter sensor is the measured value.")
        return "\n".join(lines)

    async def battery_report(self) -> str:
        readings, warnings = await self._read_configured_sensors()
        labels = {
            "battery_soc_entity": "🔋 Battery charge",
            "battery_power_entity": "⚡ Battery power",
            "load_power_entity": "🏠 Home use",
            "pv_power_entity": "☀️ Solar power",
            "pv_energy_today_entity": "📈 Solar energy today",
        }
        items = [(labels[key], self._format_reading(value)) for key, value in readings.items() if key in labels]
        if not items:
            note = warnings[0] if warnings else "Add your Home Assistant sensor IDs in Configure."
            return f"🔋 I don't have battery readings yet. {note}"
        return "🔋 Here's the latest from your system:\n" + "\n".join(f"{label}: {value}" for label, value in items)

    @staticmethod
    def _hourly_power_estimates(forecast: dict[str, Any], now: datetime, capacity_kw: float, performance_ratio: float) -> list[tuple[str, int]]:
        """Convert panel-tilted irradiance into estimated average PV watts per hour.

        Open-Meteo timestamps each hourly irradiance mean at the end of its
        preceding hour, so the output labels each actual one-hour interval.
        """
        results: list[tuple[str, int]] = []
        tz = now.tzinfo
        for raw_time, raw_irradiance in zip(forecast.get("times", []), forecast.get("irradiance", [])):
            try:
                interval_end = datetime.fromisoformat(str(raw_time))
                if interval_end.tzinfo is None and tz is not None:
                    interval_end = interval_end.replace(tzinfo=tz)
                elif interval_end.tzinfo is not None and tz is not None:
                    interval_end = interval_end.astimezone(tz)
                irradiance = max(0.0, float(raw_irradiance or 0))
            except (TypeError, ValueError):
                continue
            interval_start = interval_end - timedelta(hours=1)
            if interval_start.date() != now.date() or interval_end.date() != now.date() or irradiance < 20:
                continue
            power_w = int(round(irradiance * max(0.0, capacity_kw) * min(1.0, max(0.0, performance_ratio))))
            if power_w <= 0:
                continue
            results.append((f"{interval_start.strftime('%H:%M')}–{interval_end.strftime('%H:%M')}", power_w))
        return results

    async def _get_solar_forecast(self, local_now: datetime) -> dict[str, Any] | None:
        params = {
            "latitude": self._number(self.config.get("latitude"), 34.6814),
            "longitude": self._number(self.config.get("longitude"), -1.9086),
            "timezone": str(self.config.get("timezone", "Africa/Casablanca")),
            "forecast_days": 1,
            "hourly": "global_tilted_irradiance,temperature_2m,cloud_cover",
            "daily": "sunrise,sunset",
            "tilt": self._number(self.config.get("panel_tilt"), 30.0),
            "azimuth": self._number(self.config.get("panel_azimuth"), 0.0),
        }
        try:
            async with httpx.AsyncClient(timeout=18) as client:
                response = await client.get(OPEN_METEO_URL, params=params)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        hourly = payload.get("hourly") or {}
        times = hourly.get("time") or []
        irradiance = hourly.get("global_tilted_irradiance") or []
        if not times or len(times) != len(irradiance):
            return None
        return {"times": times, "irradiance": irradiance, "daily": payload.get("daily") or {}}

    async def _read_configured_sensors(self) -> tuple[dict[str, dict[str, Any]], list[str]]:
        keys = (
            "pv_power_entity", "pv_energy_today_entity", "battery_soc_entity",
            "battery_power_entity", "load_power_entity",
        )
        configured = {key: str(self.config.get(key) or "").strip() for key in keys}
        configured = {key: entity for key, entity in configured.items() if entity}
        if not configured:
            return {}, []
        token = os.getenv("SUPERVISOR_TOKEN", "").strip()
        if not token:
            return {}, ["Home Assistant API token unavailable; verify homeassistant_api: true in the app configuration and restart."]

        async def read_one(client: httpx.AsyncClient, key: str, entity_id: str):
            try:
                response = await client.get(
                    f"{HA_CORE_STATES_URL}/{quote(entity_id, safe='')}"
                )
                if response.status_code == 404:
                    return key, None, f"{entity_id} was not found"
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    return key, None, f"{entity_id} returned invalid data"
                state = str(payload.get("state", "")).strip()
                attributes = payload.get("attributes") or {}
                if not state or state.casefold() in {"unknown", "unavailable", "none"}:
                    return key, None, f"{entity_id} is unavailable"
                return key, {"entity_id": entity_id, "state": state, "unit": str(attributes.get("unit_of_measurement") or "")}, None
            except (httpx.HTTPError, ValueError):
                return key, None, f"could not read {entity_id}"

        try:
            async with httpx.AsyncClient(
                timeout=12,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            ) as client:
                results = await asyncio.gather(*(read_one(client, key, entity) for key, entity in configured.items()))
        except Exception:
            return {}, ["Home Assistant sensor lookup failed; check Core API access."]
        readings: dict[str, dict[str, Any]] = {}
        warnings: list[str] = []
        for key, reading, warning in results:
            if reading:
                readings[key] = reading
            elif warning:
                warnings.append(warning)
        return readings, warnings

    @staticmethod
    def _irradiation_kwh_m2(forecast: dict[str, Any], now: datetime, include_past: bool) -> float:
        """Integrate Open-Meteo's preceding-hour mean over today's remaining intervals."""
        total_wh_m2 = 0.0
        now_local = now.replace(tzinfo=None)
        day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        for raw_time, raw_irradiance in zip(forecast.get("times", []), forecast.get("irradiance", [])):
            try:
                interval_end = datetime.fromisoformat(str(raw_time))
                if interval_end.tzinfo is not None:
                    if now.tzinfo is not None:
                        interval_end = interval_end.astimezone(now.tzinfo).replace(tzinfo=None)
                    else:
                        interval_end = interval_end.replace(tzinfo=None)
                irradiance = max(0.0, float(raw_irradiance or 0))
            except (TypeError, ValueError):
                continue

            # Open-Meteo timestamps the mean at the end of its preceding hour:
            # e.g. 13:00 represents the 12:00–13:00 interval.
            interval_start = interval_end - timedelta(hours=1)
            overlap_start = max(interval_start, day_start)
            overlap_end = min(interval_end, day_end)
            if overlap_end <= overlap_start:
                continue
            if not include_past:
                overlap_start = max(overlap_start, now_local)
                if overlap_end <= overlap_start:
                    continue
            hour_weight = (overlap_end - overlap_start).total_seconds() / 3600.0
            total_wh_m2 += irradiance * min(1.0, max(0.0, hour_weight))
        return total_wh_m2 / 1000.0

    @staticmethod
    def _reading_energy_kwh(reading: dict[str, Any] | None) -> float | None:
        if not reading:
            return None
        try:
            value = float(reading["state"])
        except (KeyError, TypeError, ValueError):
            return None
        unit = str(reading.get("unit", "")).strip().casefold().replace(" ", "")
        if unit in {"kwh", "kw·h"}:
            return max(0.0, value)
        if unit in {"wh", "w·h"}:
            return max(0.0, value / 1000.0)
        return None

    @staticmethod
    def _format_reading(reading: dict[str, Any]) -> str:
        value = str(reading.get("state", "—"))
        unit = str(reading.get("unit", ""))
        try:
            numeric = float(value)
            value = f"{numeric:.0f}" if numeric.is_integer() else f"{numeric:.2f}".rstrip("0").rstrip(".")
        except (TypeError, ValueError):
            pass
        return f"{value} {unit}".strip()

    @staticmethod
    def _number(value: Any, fallback: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback



# ===== Embedded module: barca_fan.py =====
async def fresh_club_news(club: str, query_hint: str = "") -> list[dict[str, str]]:
    """Fetch focused, dated reporting for a club and the actual topic being discussed."""
    hint = " ".join(str(query_hint or "").split())[:140]
    normalized_hint = CommunityBrain.normalize_text(hint)
    if any(term in normalized_hint for term in ("injury", "injured", "fitness", "available", "suspended", "suspension")):
        topic_query = "injury update player availability suspension latest"
    elif any(term in normalized_hint for term in ("transfer", "signing", "rumour", "rumor", "contract", "deal", "bid")):
        topic_query = "transfer negotiations signing contract latest reports"
    elif any(term in normalized_hint for term in ("lineup", "starting eleven", "starting 11", "team sheet")):
        topic_query = "official starting lineup team sheet confirmed"
    elif any(term in normalized_hint for term in ("tactic", "formation", "press", "coach", "manager", "style")):
        topic_query = "manager tactical analysis formation latest"
    elif any(term in normalized_hint for term in ("result", "score", "last match", "last game")):
        topic_query = "latest match report result analysis"
    else:
        topic_query = "latest club news match preview and reporting"
    query = " ".join(value for value in (club, hint, topic_query) if value).strip()
    researcher = EmbeddedSkill({"timezone": settings.timezone})
    try:
        results = await researcher.search_web(query, 8)
    except Exception as exc:
        log.warning("Targeted %s football research unavailable (%s)", club, type(exc).__name__)
        return []
    aliases = (
        ("barcelona", "barça", "barca", "yamal", "raphinha", "pedri", "lewandowski", "gavi", "ferran torres", "flick")
        if club == "Barcelona" else
        ("real madrid", "madrid", "mbappe", "vinicius", "bellingham", "courtois", "rodrygo", "valverde", "ancelotti", "xabi alonso")
    )
    selected: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in results:
        age_hours = EmbeddedSkill.headline_age_hours(item)
        # News with no publication date is not suitable for a "latest" answer.
        if age_hours is None or age_hours < -1 or age_hours > 7 * 24:
            continue
        combined = (str(item.get("title") or "") + " " + str(item.get("snippet") or "")).casefold()
        if not any(alias in combined for alias in aliases):
            continue
        identity = str(item.get("link") or item.get("url") or item.get("title") or "").strip().casefold()
        if not identity or identity in seen:
            continue
        seen.add(identity)
        selected.append(item)
        if len(selected) >= 8:
            break
    return CommunityBrain.rank_evidence(selected, max_age_hours=7 * 24, require_date=True, limit=4)


def fan_news_line(club: str, item: dict[str, str], seed: int) -> str:
    title = " ".join(str(item.get("title") or "").split())[:190]
    snippet = " ".join(str(item.get("snippet") or "").split())[:170]
    source = " ".join(str(item.get("source") or "a football outlet").split())[:60]
    published = str(item.get("published_at") or "date not supplied")[:10]
    openers = (
        f"I checked the latest coverage: {title}",
        f"One fresh report worth discussing: {title}",
        f"Here's what caught my eye in the current news: {title}",
        f"I went looking for an update and found this: {title}",
    )
    line = openers[seed % len(openers)]
    if snippet:
        line += f" — {snippet}"
    return line + f" ({source}, {published}). That's reporting, not an official confirmation unless the club says so."


class ClubFanToolsMixin:
    """Data-backed club tools shared by Barça Fan and Real Madrid Fan."""

    club_name = "Football club"

    def _club_timezone(self) -> str:
        value = str(self.config.get("timezone") or settings.timezone or "Africa/Casablanca")
        try:
            ZoneInfo(value)
            return value
        except (ZoneInfoNotFoundError, ValueError):
            return "Africa/Casablanca"

    async def _club_match_window(self) -> tuple[date, list[dict[str, Any]], list[dict[str, Any]]]:
        """Fetch a bounded 90-day history + 30-day fixture window for this club."""
        timezone_name = self._club_timezone()
        today = datetime.now(ZoneInfo(timezone_name)).date()
        football_config = EmbeddedSkill.football_config()
        football_config["timezone"] = timezone_name
        if not football_config.get("favorite_leagues"):
            football_config["favorite_leagues"] = ["LaLiga", "UEFA Champions League"]
        worker = FootballAgent(football_config)
        start = today - timedelta(days=90)
        raw_matches = await worker._fixtures_for_range(start, 121)
        completed: list[dict[str, Any]] = []
        upcoming: list[dict[str, Any]] = []
        for raw in raw_matches:
            if not isinstance(raw, dict):
                continue
            club_opponent = TelegramHub._fan_match_kind(raw, self.kind)
            if not club_opponent:
                continue
            try:
                match_day = date.fromisoformat(str(raw.get("date") or ""))
            except ValueError:
                continue
            club, opponent = club_opponent
            status_value = str(raw.get("status") or "").upper()
            score_value = str(raw.get("score") or "").strip()
            score_match = re.fullmatch(r"\s*(\d+)\s*[-–:]\s*(\d+)\s*", score_value)
            item = dict(raw)
            item.update({"club": club, "opponent": opponent})
            if status_value in COMPLETED_MATCH_STATUSES and score_match and match_day <= today:
                goals_home, goals_away = int(score_match.group(1)), int(score_match.group(2))
                club_is_home = _team_key(str(raw.get("home") or "")) == _team_key(club)
                goals_for, goals_against = (goals_home, goals_away) if club_is_home else (goals_away, goals_home)
                outcome = "W" if goals_for > goals_against else "L" if goals_for < goals_against else "D"
                item.update({"goals_for": goals_for, "goals_against": goals_against, "outcome": outcome})
                completed.append(item)
            elif match_day >= today and status_value not in (COMPLETED_MATCH_STATUSES | {"POSTPONED", "CANCELLED", "CANCELED", "ABD", "AWD", "WO"}):
                upcoming.append(item)
        completed.sort(key=lambda row: (str(row.get("date") or ""), str(row.get("time") or "")), reverse=True)
        upcoming.sort(key=lambda row: (str(row.get("date") or ""), str(row.get("time") or "")))
        return today, completed, upcoming

    @staticmethod
    def _club_date_label(value: Any) -> str:
        try:
            return date.fromisoformat(str(value or "")).strftime("%a %d %b %Y")
        except ValueError:
            return "date unavailable"

    @staticmethod
    def _club_score_label(item: dict[str, Any]) -> str:
        return f"{int(item.get('goals_for', 0))}-{int(item.get('goals_against', 0))}"

    async def _club_last_result_report(self) -> str:
        _, completed, _ = await self._club_match_window()
        if not completed:
            return f"🏁 I couldn't verify a completed {self.club_name} result in the last 90 days from the selected competitions. I won't guess."
        match = completed[0]
        outcome = {"W": "won", "D": "drew", "L": "lost"}[match["outcome"]]
        return (f"🏁 Latest verified result · {match['club']} {self._club_score_label(match)} {match['opponent']}\n"
                f"{match.get('league') or 'Football'} · {self._club_date_label(match.get('date'))}\n"
                f"{self.club_name} {outcome}. This is the newest completed result in the configured fixture feed.")

    async def _club_next_fixture_report(self) -> str:
        today, _, upcoming = await self._club_match_window()
        if not upcoming:
            return f"📅 I couldn't verify a listed upcoming {self.club_name} fixture over the next 30 days. The public fixture feed may not have published it yet."
        match = upcoming[0]
        day_label = "Today" if str(match.get("date")) == today.isoformat() else self._club_date_label(match.get("date"))
        state = " · LIVE NOW" if str(match.get("status") or "").upper() == "LIVE" else ""
        time_label = f" · {match.get('time')} ({self._club_timezone()})" if match.get("time") else " · kickoff time TBC"
        return (f"📅 Next listed fixture · {match['club']} vs {match['opponent']}{state}\n"
                f"{match.get('league') or 'Football'} · {day_label}{time_label}\n"
                "I'll keep the scheduled fixture separate from confirmed live or completed scores.")

    async def _club_form_report(self, limit: int = 5) -> str:
        _, completed, _ = await self._club_match_window()
        sample = completed[:max(1, min(int(limit), 10))]
        if not sample:
            return f"📊 No verified completed {self.club_name} matches were found in the last 90 days."
        wins = sum(item["outcome"] == "W" for item in sample)
        draws = sum(item["outcome"] == "D" for item in sample)
        losses = sum(item["outcome"] == "L" for item in sample)
        goals_for = sum(int(item["goals_for"]) for item in sample)
        goals_against = sum(int(item["goals_against"]) for item in sample)
        points = wins * 3 + draws
        form = "–".join(item["outcome"] for item in reversed(sample))
        lines = [f"📊 {self.club_name} · last {len(sample)} completed match(es)",
                 f"Form: {form} · {wins}W {draws}D {losses}L · {points}/{len(sample) * 3} points",
                 f"Goals: {goals_for} scored · {goals_against} conceded · difference {goals_for - goals_against:+d}",
                 "Recent matches:"]
        for item in sample:
            lines.append(f"• {self._club_date_label(item.get('date'))}: {item['club']} {self._club_score_label(item)} {item['opponent']} ({item.get('league') or 'Football'})")
        lines.append("Scope: completed scores available in the configured competitions; this is a results snapshot, not an xG or tactical-statistics model.")
        return "\n".join(lines)

    async def _club_news_report(self, hint: str = "") -> str:
        news = await fresh_club_news(self.club_name, hint)
        if not news:
            return (f"🔎 I couldn't find dated, club-relevant {self.club_name} reports from the last seven days. "
                    "The search feeds may be unavailable; I won't present old or unrelated stories as current.")
        lines = [f"🔎 {self.club_name} · recent public reporting"]
        for index, item in enumerate(news[:4], 1):
            lines.append(f"{index}. {fan_news_line(self.club_name, item, index)}")
        return "\n\n".join(lines)

    async def _club_analysis_report(self, hint: str = "") -> str:
        match_task = self._club_match_window()
        news_task = fresh_club_news(self.club_name, hint or "latest club news")
        match_result, news_result = await asyncio.gather(match_task, news_task, return_exceptions=True)
        lines = [f"🧠 {self.club_name} · evidence-based snapshot"]
        if isinstance(match_result, tuple):
            today, completed, upcoming = match_result
            sample = completed[:5]
            if sample:
                wins = sum(item["outcome"] == "W" for item in sample)
                draws = sum(item["outcome"] == "D" for item in sample)
                losses = sum(item["outcome"] == "L" for item in sample)
                gf = sum(int(item["goals_for"]) for item in sample)
                ga = sum(int(item["goals_against"]) for item in sample)
                points = wins * 3 + draws
                lines.append(f"Form across the last {len(sample)} completed match(es): {wins}W {draws}D {losses}L, {points} points, goals {gf}-{ga}.")
                if gf > ga:
                    lines.append("Reading: the recent score sample is positive on goal difference; consistency still needs a larger sample.")
                elif gf < ga:
                    lines.append("Reading: the recent score sample is negative on goal difference; defensive balance or chance conversion may need attention, but this feed alone cannot diagnose why.")
                else:
                    lines.append("Reading: goals scored and conceded are level in this sample; results are mixed rather than clearly dominant.")
                lines.append("Latest: " + f"{sample[0]['club']} {self._club_score_label(sample[0])} {sample[0]['opponent']} · {self._club_date_label(sample[0].get('date'))}.")
            else:
                lines.append("Form: no verified completed result was available in the configured 90-day data window.")
            if upcoming:
                item = upcoming[0]
                when = "Today" if str(item.get("date")) == today.isoformat() else self._club_date_label(item.get("date"))
                lines.append(f"Next listed fixture: {item['club']} vs {item['opponent']} · {when} · {item.get('time') or 'time TBC'}.")
            else:
                lines.append("Next fixture: none currently listed in the next 30 days.")
        else:
            lines.append("Match-data feed unavailable; current form and fixture claims are withheld.")
        if isinstance(news_result, list) and news_result:
            lines.append("Recent reporting: " + fan_news_line(self.club_name, news_result[0], 0))
        else:
            lines.append("News: no dated club-relevant report was available from the last seven days.")
        lines.append("Limits: the public fixture feed provides results/fixtures, not full event data, xG, possession or confirmed injury diagnoses. Reports are not official club confirmation.")
        return "\n\n".join(lines)

    async def _club_command(self, command: str, argument: str) -> str | None:
        if command in {"form", "stats"}:
            return await self._club_form_report(5 if command == "form" else 10)
        if command in {"last", "result"}:
            return await self._club_last_result_report()
        if command in {"next", "fixtures"}:
            return await self._club_next_fixture_report()
        if command in {"news", "clubnews"}:
            return await self._club_news_report(argument)
        if command in {"analyze", "analysis"}:
            return await self._club_analysis_report(argument)
        return None


class BarcaFanAgent(ClubFanToolsMixin, BaseAgent):
    sort_order = 30
    kind = "barca_fan"
    agent_version = "2.0.0"
    club_name = "Barcelona"
    display_name = "Barça Fan"
    description = "Barcelona supporter and data-backed club analyst for form, results, fixtures, dated news and rivalry chat."
    icon = "🔵🔴"
    default_id = "barca-fan"
    protected = False
    scheduled = False
    natural_language_triggers = (
        "barcelona", "barça", "barca", "el clasico", "el clásico", "football",
        "match", "score", "scoreline", "last result", "last game", "form", "title race",
        "penalty", "offside", "real madrid", "madrid", "yamal", "raphinha", "pedri",
        "recent form", "last five", "next fixture", "next opponent", "upcoming fixture",
        "latest news", "transfer news", "injury update", "squad news", "analyze barcelona",
    )
    natural_language_command = "banter"
    telegram_commands = [
        {"command": "start", "description": "Meet Barça Fan"},
        {"command": "form", "description": "Analyse the last five completed Barça results"},
        {"command": "stats", "description": "Summarize up to ten recent results"},
        {"command": "last", "description": "Show the latest verified Barça result"},
        {"command": "next", "description": "Show Barça's next listed fixture"},
        {"command": "news", "description": "Find dated Barcelona news from the last seven days"},
        {"command": "analyze", "description": "Combine Barça form, next fixture and recent reporting"},
        {"command": "banter", "description": "Get a fresh Barça fan reaction"},
        {"command": "debate", "description": "Start a Barça vs Madrid fan debate"},
        {"command": "help", "description": "Show Barça Fan commands"},
    ]
    config_fields = {"match_updates_enabled", "match_morning_updates_enabled", "match_morning_time", "match_reminder_hours", "timezone"}
    settings_fields: list[dict[str, Any]] = [
        {"key": "match_updates_enabled", "label": "Automatic match, lineup and full-time updates", "type": "checkbox", "default": True,
         "help": "Send one matchday morning note, a pre-kickoff reminder, an image after official starting XIs are published, a kickoff update and a full-time reaction."},
        {"key": "match_morning_updates_enabled", "label": "Send a matchday morning message", "type": "checkbox", "default": True},
        {"key": "match_morning_time", "label": "Matchday morning message time", "type": "time", "default": "08:00"},
        {"key": "match_reminder_hours", "label": "Pre-match reminder (hours before kickoff)", "type": "number", "min": 1, "max": 24, "default": 2},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {"timezone": timezone, "match_updates_enabled": True, "match_morning_updates_enabled": True, "match_morning_time": "08:00", "match_reminder_hours": 2}

    def king_greeting(self) -> str:
        return "👑 At your service, Your Majesty. Visca Barça — what's on your mind?" if self.is_king() else ""

    @staticmethod
    def _topic_options(text: str) -> tuple[str, ...]:
        lowered = str(text or "").casefold()
        if any(term in lowered for term in ("troph", "silverware", "titles", "title race", "champions league", "ucl")):
            return (
                "Listen, Madrid have 15 European Cups and Barça have 5. I'm not pretending those titles don't matter 😂 But what are you doing this season?",
                "I'll give Madrid their 15 Champions Leagues — that's a ridiculous record. Barça have 5, and we're still building. Now let's talk about the football on the pitch.",
                "You lot bring out the 15 every time 😄 Fair enough, you've earned that brag. But trophies from the past don't defend a lead on Saturday.",
            )
        if any(term in lowered for term in ("possession", "tiki", "press", "passing", "ball", "build-up")):
            return (
                "Possession only matters when it creates chances. That's the Barça idea when it works properly.",
                "It's not about passing for 90 minutes. Move the opponent, find the space, then hurt them.",
                "I agree possession can be pointless. The best version of Barça turns it into chances and control.",
            )
        if any(term in lowered for term in ("defence", "defense", "clean sheet", "back line", "defending")):
            return (
                "A high line is a risk, no question. But the answer is better pressure on the ball, not parking everyone on the edge of our box.",
                "You can praise Madrid's defending, but let's separate the goalkeeper saving you from a team defending well for 90 minutes.",
                "If Barça lose the ball cheaply, the defence gets exposed. That's a team problem, not just four defenders being bad.",
            )
        if any(term in lowered for term in ("counter", "transition", "break")) or re.search(r"\bpace\b", lowered):
            return (
                "Madrid are dangerous on the break, I'll give you that. Stopping those transitions is part of the game too.",
                "A quick counter is a weapon. I'd still rather see Barça control where the game is played.",
                "The transition game is important, but leaving acres of space behind you is asking for trouble.",
            )
        if any(term in lowered for term in ("var", "referee", "ref", "penalty", "offside", "red card")):
            return (
                "Maybe the decision was wrong, but let's look at the actual incident before calling it a robbery 😂",
                "Refs make mistakes. I just don't want every bad result blamed on the referee.",
                "Show me the replay and I'll discuss it. The whole match can't be reduced to one whistle.",
            )
        if any(term in lowered for term in ("mbappe", "vinicius", "vini", "bellingham", "ronaldo", "yamal", "pedri", "raphinha", "lewandowski")):
            player = next((label for alias, label in (("mbappe", "Mbappé"), ("vinicius", "Vinícius"), ("vini", "Vinícius"), ("bellingham", "Bellingham"), ("ronaldo", "Ronaldo"), ("yamal", "Yamal"), ("pedri", "Pedri"), ("raphinha", "Raphinha"), ("lewandowski", "Lewandowski")) if alias in lowered), "that player")
            return (
                f"{player} can decide a match, absolutely. But one superstar doesn't explain the whole performance — show me how the team creates chances for him.",
                f"I rate {player}, but don't turn this into a one-player argument. The movement and service around him matter just as much.",
                f"{player} has quality. The real question is whether the manager gets the balance right when the big games arrive.",
            )
        return (
            "I hear you, but I'm not convinced yet 😂 Give me one proper example from a match.",
            "That's the Madrid version. I see it differently, but go on — make your case.",
            "We clearly watch football differently. That's why this rivalry is fun.",
            "Fair enough. I'll still back Barça, but let's judge it on the pitch.",
        )

    def _topic_reply(self, text: str, seed: int) -> str:
        return self.choose_fresh_reply(self._topic_options(text), seed)

    def react_to_peer_message(self, text: str, message_id: int) -> str:
        return f"🔵🔴 {self._topic_reply(text, message_id)}"

    @staticmethod
    def _recent_result(match_context: dict[str, str] | None) -> str:
        if not match_context:
            return "I don't have a verified recent Barça score in front of me, so I'm not going to make one up."
        score = f"{match_context.get('goals_for', '?')}-{match_context.get('goals_against', '?')}"
        opponent = match_context.get("opponent") or "our last opponent"
        outcome = match_context.get("outcome")
        if outcome == "loss":
            return f"We lost {score} to {opponent} last time. That was poor, and I'm not making excuses."
        if outcome == "win":
            return f"We beat {opponent} {score} last time, so yes, I'm in a good mood 😄"
        return f"We drew {score} with {opponent} last time. I wanted the win, honestly."

    @staticmethod
    def _opponent_result(match_context: dict[str, str] | None) -> str:
        if not match_context:
            return ""
        score = f"{match_context.get('goals_for', '?')}-{match_context.get('goals_against', '?')}"
        opponent = match_context.get("opponent") or "their last opponent"
        outcome = match_context.get("outcome")
        if outcome == "loss":
            return f"And Madrid lost {score} to {opponent}, so neither side is perfect right now."
        if outcome == "win":
            return f"Madrid beat {opponent} {score}, fair play — that's a proper result."
        return f"Madrid drew {score} with {opponent}; that's not exactly a perfect week either."

    def _counterpoint_options(self, opponent_line: str) -> tuple[str, ...]:
        rival = str(opponent_line or "").casefold()
        if "lost" in rival or "defeat" in rival:
            return (
                "Fair enough, a loss is a loss. But one bad night doesn't decide the whole season.",
                "I won't pretend that defeat was good. The question now is how Madrid respond next match.",
                "You have to own the defeat, absolutely. Let's see whether the next performance is better.",
            )
        if "won" in rival or "beat" in rival:
            return (
                "Fair play, you got the win. Enjoy it — but one result doesn't settle the whole debate 😄",
                "Fair play, that's a good result. Can Madrid keep doing it against the next tough side?",
                "Fair play, I'm not taking that win away from you. I'm asking for consistency across the season.",
            )
        if "draw" in rival:
            return (
                "A draw isn't a victory parade for either side 😂 Both teams still have work to do.",
                "Nobody gets to celebrate too much after a draw. Let's be honest about that.",
                "A point is a point, but I know Madrid expect more than that.",
            )
        if any(term in rival for term in ("troph", "title", "champions league")):
            return (
                "Fifteen is fifteen, I can't magic those trophies away 😂 Barça have five of our own. But don't use the history book to dodge how Madrid are playing this week.",
                "Fair, 15 to 5 in Europe — Madrid own that argument. I'm asking what happens on the pitch now, not pretending the past disappears.",
                "You win that history round, no argument. But the next Clásico doesn't start 15-0, does it? 😄",

            )
        if any(term in rival for term in ("counter", "transition")) or re.search(r"\bpace\b", rival):
            return (
                "Your counters are dangerous, I'll give you that. Can you create them against a team that sits deep?",
                "Fair point about the pace. But the space you leave behind can hurt you too.",
                "The transition is a strength. Keeping control when the counter isn't on is the other test.",
            )
        if any(term in rival for term in ("possession", "press", "build-up", "control")):
            return (
                "Control matters when it leads to chances. That's the part I want Barça to get right every week.",
                "I'm not saying possession wins by itself. It has to move the defence and create something.",
                "Good pressing is more than running at the ball — the distances and timing have to be right.",
            )
        if any(term in rival for term in ("high line", "offside trap", "space behind", "defensive line")):
            return (
                "That's the risk of Barça's high line, and I won't pretend it isn't. The point is to press the passer before that ball can be played cleanly.",
                "You can catch us out in behind if the press is late. When the pressure is coordinated, though, the high line squeezes the whole pitch.",
                "Fair criticism when the timing is wrong. But dropping 20 metres every time would take away what makes Barça's game work.",
            )
        if any(term in rival for term in ("midfield", "pedri", "gavi", "de jong", "camavinga", "valverde", "kroos", "modric")):
            return (
                "Midfield is where this argument gets interesting: it's not just possession, it's who receives between the lines and who wins the second ball.",
                "I'll take a midfield that can dictate the rhythm, but it still needs runners ahead of it. Control without penetration is just passing sideways.",
                "Madrid have athleticism and experience there; Barça need clean rotations and brave passing. That's the real battle, not shirt names.",
            )
        if any(term in rival for term in ("finishing", "missed chances", "conversion", "clinical")):
            return (
                "That's fair. Creating chances is only half the job; if you don't finish them, the stats don't put points on the table.",
                "I won't defend wasteful finishing. But I'd rather fix the final touch than stop creating the chances in the first place.",
                "A striker has to be judged on the chances he gets and the ones he converts. Let's not pretend every miss is the same quality of chance.",
            )
        if any(name in rival for name in ("mbappe", "vinicius", "vini", "bellingham", "ronaldo", "yamal", "pedri", "raphinha", "lewandowski")):
            player = next((label for alias, label in (("mbappe", "Mbappé"), ("vinicius", "Vinícius"), ("vini", "Vinícius"), ("bellingham", "Bellingham"), ("ronaldo", "Ronaldo"), ("yamal", "Yamal"), ("pedri", "Pedri"), ("raphinha", "Raphinha"), ("lewandowski", "Lewandowski")) if alias in rival), "that player")
            return (
                f"I rate {player}, I'm not denying the quality. But show me how the team creates the right space for him when the opponent sits deep.",
                f"{player} can win a moment. I'm asking whether the whole side controls the match and creates enough good chances.",
                f"Fair, {player} is a serious talent. The interesting question is how the manager uses him when the first plan gets blocked.",
            )
        return (
            "I get your point, but I still see it differently. Which match are you using to back that up?",
            "Maybe, but I'm not convinced yet. Give me one example and I'll give you a fair answer.",
            "That's a reasonable argument. I still think Barça have the better answer on the pitch.",
        )

    def debate_statement(
        self, round_number: int, theme: str, seed: int, opponent_line: str = "",
        match_context: dict[str, str] | None = None,
        opponent_context: dict[str, str] | None = None,
        news_headline: str = "", news_source: str = "", news_date: str = "",
    ) -> str:
        stage = int(round_number)
        if stage <= 0:
            form = self._recent_result(match_context)
            opponent_form = self._opponent_result(opponent_context)
            options = (
                f"{form} {opponent_form} And before you start with the 15 Champions Leagues — yes, Madrid have 15 and Barça have 5. Respect. But this season is a fresh fight, isn't it?",
                f"{form} {opponent_form} Madrid have the European history, no argument. But tell me honestly, are you happy with what you've watched lately?",
                f"{form} {opponent_form} Come on, Madridista — leave the trophy cabinet for one minute 😂 Which team is actually playing better football right now?",
            )
            return self.choose_fresh_reply(options, seed)

        if stage == 1:
            options = self._counterpoint_options(opponent_line)
            if opponent_line.strip():
                options = tuple(options) + (
                    f"I get what you're saying about that. {options[seed % len(options)]}",
                )
            return self.choose_fresh_reply(options, seed)

        rival = str(opponent_line or "").casefold()
        # The closing turn still answers the other fan before introducing any
        # fresh reporting. A headline is a talking point, not a claim about the match.
        rebuttal = self._counterpoint_options(opponent_line)
        if news_headline:
            short_headline = " ".join(str(news_headline).split()[:20])
            publisher = " ".join(str(news_source or "a football outlet").split())[:60]
            published = ""
            try:
                published = datetime.fromisoformat(str(news_date).replace("Z", "+00:00")).strftime("%d %b")
            except (TypeError, ValueError):
                pass
            date_note = f" ({published})" if published else ""
            options = tuple(
                f"{rebuttal[index % len(rebuttal)]} I also saw a report from {publisher}{date_note}: “{short_headline}”. That's reporting, not club confirmation."
                for index in range(3)
            )
        elif any(term in rival for term in ("troph", "title", "champions league")):
            options = (
                "Nobody's taking those trophies away. I'm just saying this season still has to be earned. Visca Barça!",
                "History matters, but the next match is played now. We'll pick this up after the next big game 😄",
                "I hear the history argument. I'm still judging what both teams do this season, not ten years ago.",
                "Fair enough on the trophies. Now show me the same level in the next big match.",
            )
        elif any(term in rival for term in ("lost", "defeat", "score", "beat", "won", "draw")):
            options = (
                "Results matter, no debate there. I'll take the next match over another argument any day 😂 Visca Barça!",
                "We'll see who reacts better next time. Keep the jokes ready — I'll be here either way.",
                "Fair point about the score. Form changes quickly, so let's see who backs it up next weekend.",
                "I won't pretend results don't matter. I'm just not judging a whole season from one night.",
            )
        else:
            options = (
                "Anyway, that's my view. We'll see what happens on the pitch — Visca Barça! 🔵🔴",
                "We clearly won't agree today 😂 Let's let the next Clásico do the talking.",
                "Good debate. Save that energy for the next match — I'll be watching. Visca Barça!",
                "I get where you're coming from. I still see it differently, but that's the fun of football.",
            )
        return self.choose_fresh_reply(options, seed)

    async def report(self) -> str:
        return ("🔵🔴 Barça Fan · club intelligence + supporter chat\n"
                "Data tools: /form, /stats, /last, /next, /news, /analyze\n"
                "Chat: /banter and /debate. Form uses completed scores; upcoming fixtures stay separate; news is dated and labelled as reporting.")

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help", "report", "status"}:
            return await self.report()
        club_response = await self._club_command(command, argument)
        if club_response is not None:
            return club_response
        if command == "debate":
            return "🔥 The President coordinates both fan bots. Use /debate in this XROB Community group as the configured King."
        if command == "banter":
            context = self.sender.get("group_context") or []
            latest = argument.strip() or next((
                str(row.get("message_text") or "")
                for row in reversed(context)
                if row.get("direction") == "incoming"
                and row.get("message_text")
                and not str(row.get("message_text") or "").lstrip().startswith("/")
                and any(term.casefold() in str(row.get("message_text") or "").casefold() for term in self.natural_language_triggers)
            ), "")
            news = await fresh_club_news("Barcelona", latest)
            if latest:
                reply = self._topic_reply(latest, len(latest))
                if news:
                    reply = f"{reply} {fan_news_line('Barcelona', news[0], len(latest))}"
                return f"🔵🔴 {reply}"
            if news:
                current_line = fan_news_line("Barcelona", news[0], len(news[0].get("title") or ""))
                prompts = (
                    f"{current_line} What's your read on it?",
                    f"{current_line} I'll be watching how this develops.",
                    f"{current_line} Now tell me what you think.",
                )
                return f"🔵🔴 {self.choose_fresh_reply(prompts, len(current_line))}"
            return f"🔵🔴 {self.choose_fresh_reply((
                'Visca Barça! Give me a football opinion and I will give you the Barça view 😄',
                'All right, let us talk football. Tactics, transfers or a bit of Madrid banter?',
                'I am here for the Barça chat. What is your strongest football take today?',
                'No headline worth quoting right now, so give me a match or player and I will pick a side.',
            ), 0)}"
        return await super().handle_command(command, argument, chat_id)



# ===== Embedded module: madrid_fan.py =====
class MadridFanAgent(ClubFanToolsMixin, BaseAgent):
    sort_order = 31
    kind = "madrid_fan"
    agent_version = "2.0.0"
    club_name = "Real Madrid"
    display_name = "Real Madrid Fan"
    description = "Real Madrid supporter and data-backed club analyst for form, results, fixtures, dated news and rivalry chat."
    icon = "⚪"
    default_id = "real-madrid-fan"
    protected = False
    scheduled = False
    natural_language_triggers = (
        "real madrid", "madridista", "el clasico", "el clásico", "football", "match",
        "score", "scoreline", "last result", "last game", "form", "title race", "penalty",
        "offside", "barcelona", "barça", "barca", "mbappe", "vinicius", "bellingham",
        "recent form", "last five", "next fixture", "next opponent", "upcoming fixture",
        "latest news", "transfer news", "injury update", "squad news", "analyze real madrid",
    )
    natural_language_command = "banter"
    telegram_commands = [
        {"command": "start", "description": "Meet Real Madrid Fan"},
        {"command": "form", "description": "Analyse the last five completed Madrid results"},
        {"command": "stats", "description": "Summarize up to ten recent results"},
        {"command": "last", "description": "Show the latest verified Madrid result"},
        {"command": "next", "description": "Show Madrid's next listed fixture"},
        {"command": "news", "description": "Find dated Real Madrid news from the last seven days"},
        {"command": "analyze", "description": "Combine Madrid form, next fixture and recent reporting"},
        {"command": "banter", "description": "Get a fresh Madrid fan reaction"},
        {"command": "debate", "description": "Start a Barça vs Madrid fan debate"},
        {"command": "help", "description": "Show Real Madrid Fan commands"},
    ]
    config_fields = {"match_updates_enabled", "match_morning_updates_enabled", "match_morning_time", "match_reminder_hours", "timezone"}
    settings_fields: list[dict[str, Any]] = [
        {"key": "match_updates_enabled", "label": "Automatic match, lineup and full-time updates", "type": "checkbox", "default": True,
         "help": "Send one matchday morning note, a pre-kickoff reminder, an image after official starting XIs are published, a kickoff update and a full-time reaction."},
        {"key": "match_morning_updates_enabled", "label": "Send a matchday morning message", "type": "checkbox", "default": True},
        {"key": "match_morning_time", "label": "Matchday morning message time", "type": "time", "default": "08:00"},
        {"key": "match_reminder_hours", "label": "Pre-match reminder (hours before kickoff)", "type": "number", "min": 1, "max": 24, "default": 2},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {"timezone": timezone, "match_updates_enabled": True, "match_morning_updates_enabled": True, "match_morning_time": "08:00", "match_reminder_hours": 2}

    def king_greeting(self) -> str:
        return "👑 At your service, Your Majesty. Hala Madrid — what's the topic today?" if self.is_king() else ""

    @staticmethod
    def _topic_options(text: str) -> tuple[str, ...]:
        lowered = str(text or "").casefold()
        if any(term in lowered for term in ("troph", "silverware", "titles", "title race", "champions league", "ucl")):
            return (
                "Fifteen European Cups, mate. Barça have five. That's not banter, that's the history book 😂 You can talk about style, but those nights count.",
                "You can keep the possession charts — we'll keep the 15 Champions Leagues 😄 But seriously, both clubs have to prove themselves again this season.",
                "I know Barça have five and that's a huge achievement. Madrid have fifteen. When the argument is Europe, that's our card and I'm playing it.",
            )
        if any(term in lowered for term in ("possession", "tiki", "press", "passing", "ball", "build-up")):
            return (
                "Having possession is nice. Turning it into clear chances is the difficult part.",
                "I don't hate possession. I just want it to lead somewhere dangerous.",
                "You can keep possession; I'll take the moment that actually changes the score 😄",
            )
        if any(term in lowered for term in ("defence", "defense", "clean sheet", "back line", "defending")):
            return (
                "Madrid can defend deep when the match asks for it, but that doesn't mean we spend 90 minutes camping in our box. Game management is part of the skill.",
                "A clean sheet is a team job: pressure, distances between the lines and defenders doing the basics. Don't reduce it to luck.",
                "I'll admit the defensive shape has to be sharper at times. But one mistake doesn't erase how well a side manages the big moments.",
            )
        if any(term in lowered for term in ("counter", "transition", "break")) or re.search(r"\bpace\b", lowered):
            return (
                "A good counter isn't luck. The timing, movement and final pass all have to be right.",
                "If the space is there, why not attack it? That's part of good football too.",
                "Madrid are dangerous in transition, but the best teams know when not to force it.",
            )
        if any(term in lowered for term in ("var", "referee", "ref", "penalty", "offside", "red card")):
            return (
                "Show me the incident and we'll talk. Blaming VAR after every loss gets old 😂",
                "Refs make mistakes, sure. But let's not use that to explain every result.",
                "If it was a bad call, say so. Just don't pretend one decision explains the whole match.",
            )
        if any(term in lowered for term in ("mbappe", "vinicius", "vini", "bellingham", "ronaldo", "yamal", "pedri", "raphinha", "lewandowski")):
            player = next((label for alias, label in (("mbappe", "Mbappé"), ("vinicius", "Vinícius"), ("vini", "Vinícius"), ("bellingham", "Bellingham"), ("ronaldo", "Ronaldo"), ("yamal", "Yamal"), ("pedri", "Pedri"), ("raphinha", "Raphinha"), ("lewandowski", "Lewandowski")) if alias in lowered), "that player")
            return (
                f"Of course {player} can change a game. But the real test is what happens when the opponent takes away his favourite space.",
                f"I rate {player}, but Madrid are more than one name. The movement around the stars is what makes the attack dangerous.",
                f"{player} has quality. Now tell me how your side would stop the whole front line, not just one player.",
            )
        return (
            "That's the Barça version 😂 I respect it, but I'm not convinced yet.",
            "Come on, give me an example from an actual match. Let's keep it real.",
            "We see football differently. That's what makes this rivalry fun 😄",
            "Keep talking — Madrid will answer on the pitch. Hala Madrid! ⚪",
        )

    def _topic_reply(self, text: str, seed: int) -> str:
        return self.choose_fresh_reply(self._topic_options(text), seed)

    def react_to_peer_message(self, text: str, message_id: int) -> str:
        return f"⚪ {self._topic_reply(text, message_id)}"

    @staticmethod
    def _recent_result(match_context: dict[str, str] | None) -> str:
        if not match_context:
            return "I don't have a verified recent Madrid score in front of me, so I'm not going to invent one."
        score = f"{match_context.get('goals_for', '?')}-{match_context.get('goals_against', '?')}"
        opponent = match_context.get("opponent") or "our last opponent"
        outcome = match_context.get("outcome")
        if outcome == "loss":
            return f"We lost {score} to {opponent} last time. No excuses — that wasn't good enough."
        if outcome == "win":
            return f"We beat {opponent} {score} last time. That's more like it 😄"
        return f"We drew {score} with {opponent} last time. I wanted all three points."

    @staticmethod
    def _opponent_result(match_context: dict[str, str] | None) -> str:
        if not match_context:
            return ""
        score = f"{match_context.get('goals_for', '?')}-{match_context.get('goals_against', '?')}"
        opponent = match_context.get("opponent") or "their last opponent"
        outcome = match_context.get("outcome")
        if outcome == "loss":
            return f"Barça lost {score} to {opponent}, so don't act like everything is perfect there either."
        if outcome == "win":
            return f"Barça beat {opponent} {score}; fair play, that's a strong result."
        return f"Barça drew {score} with {opponent}; there are still questions for both sides."

    def _counterpoint_options(self, opponent_line: str) -> tuple[str, ...]:
        rival = str(opponent_line or "").casefold()
        if "lost" in rival or "defeat" in rival:
            return (
                "No excuses, a loss is a loss. But the real question is how the team responds next game.",
                "No excuses — I'll own that defeat. It wasn't good enough; now let's see the reaction on the pitch.",
                "No excuses from me. Madrid have to be better than that, especially in the big moments.",
            )
        if "won" in rival or "beat" in rival:
            return (
                "Fair play, you got the result. Let's see if you can repeat it against the next tough opponent.",
                "Good win, I'll give you that. One result doesn't make a season, though 😄",
                "That's a strong result. I'm still asking whether Barça can keep that level for months.",
            )
        if "draw" in rival:
            return (
                "A draw leaves both sides with something to prove. Nobody gets to celebrate too much 😂",
                "Exactly, a draw isn't enough for either of us. We need a proper performance next time.",
                "One point is better than none, but Madrid fans expect more than just avoiding defeat.",
            )
        if any(term in rival for term in ("troph", "title", "champions league")):
            return (
                "Five is a serious number, I'll give you that. But fifteen is fifteen 😄 On European nights, that's the Madrid reply.",
                "You can bring up the five, and fair play. We've got fifteen. Now tell me which current Barça performance makes you confident this year?",
                "I'm not saying the badge wins matches by itself. I'm saying 15 European Cups to Barça's 5 didn't happen by accident 😂 Now let's see who delivers this season.",
            )
        if any(term in rival for term in ("counter", "transition")) or re.search(r"\bpace\b", rival):
            return (
                "You still need to defend the space behind you. That's where a quick transition can hurt.",
                "That's the point: the moment you lose the ball, the space matters. Madrid know how to use it.",
                "The counter is a weapon, but it only works when the timing is right. No argument there.",
            )
        if any(term in rival for term in ("midfield", "pedri", "gavi", "de jong", "camavinga", "valverde", "kroos", "modric")):
            return (
                "That's a proper debate. Barça want to control the middle; Madrid want the right moment to break through it. Both need more than pretty passing.",
                "Valverde's running and the ability to change tempo matter, but I'll admit midfield control can decide whether Madrid get pinned back.",
                "You need balance there: someone to win it, someone to carry it and someone to find the final pass. That's the real midfield test.",
            )
        if any(term in rival for term in ("possession", "press", "build-up", "control")):
            return (
                "Possession is fine, but show me the clear chances. That's what changes the scoreboard.",
                "I hear you about control. I'd rather have fewer passes and a real chance on goal.",
                "Pressing well is important, but you need the quality to finish the move too.",
            )
        if any(term in rival for term in ("high line", "offside trap", "space behind", "defensive line")):
            return (
                "That's exactly where Madrid try to hurt you: win it, play forward early and attack the space before the defence resets.",
                "A high line can work, but one mistimed step and the runner is through. The passer needs pressure too, not just a brave back four.",
                "I'll take intelligent movement over blindly hitting long balls. The timing of the run is what makes the counter dangerous.",
            )
        if any(term in rival for term in ("finishing", "missed chances", "conversion", "clinical")):
            return (
                "At this level, one missed chance can decide the night. Madrid have made a habit of taking their moments, but it has to be earned every game.",
                "I'll back our forwards, but no one gets a free pass for missing sitters. The next chance has to be attacked properly.",
                "Being clinical isn't magic. Good movement creates the chance; composure finishes it. That's what separates a dangerous attack.",
            )
        if any(name in rival for name in ("mbappe", "vinicius", "vini", "bellingham", "ronaldo", "yamal", "pedri", "raphinha", "lewandowski")):
            player = next((label for alias, label in (("mbappe", "Mbappé"), ("vinicius", "Vinícius"), ("vini", "Vinícius"), ("bellingham", "Bellingham"), ("ronaldo", "Ronaldo"), ("yamal", "Yamal"), ("pedri", "Pedri"), ("raphinha", "Raphinha"), ("lewandowski", "Lewandowski")) if alias in rival), "that player")
            return (
                f"Of course {player} is dangerous. But stopping one player isn't the same as stopping Madrid's whole attack — who covers the runners around him?",
                f"I rate {player}, but a great player still needs the team to create the right conditions. That's what makes the system work.",
                f"{player} can decide a match, no doubt. The real question is whether he gets those spaces against a disciplined defence.",
            )
        return (
            "I get what you're saying, but I still back Madrid. Which match makes your case strongest?",
            "Maybe, but I'm not buying it yet. Show me that over a full season.",
            "That's fair enough. I just think Madrid have a different answer when the pressure rises.",
        )

    def debate_statement(
        self, round_number: int, theme: str, seed: int, opponent_line: str = "",
        match_context: dict[str, str] | None = None,
        opponent_context: dict[str, str] | None = None,
        news_headline: str = "", news_source: str = "", news_date: str = "",
    ) -> str:
        stage = int(round_number)
        if stage <= 0:
            form = self._recent_result(match_context)
            opponent_form = self._opponent_result(opponent_context)
            options = (
                f"{form} {opponent_form} And yes, fifteen European Cups to Barça's five — I know the number 😂 That's exactly why the expectations are ridiculous. So, are Barça actually ready to challenge us this season?",
                f"{form} {opponent_form} I respect Barça's five, but Madrid's fifteen speak for themselves. Anyway, forget history for a second: who looks more convincing right now?",
                f"{form} {opponent_form} You can talk about style all night. When Europe gets serious, you know why Madrid fans fancy our chances. What's your answer to that?",
            )
            return self.choose_fresh_reply(options, seed)

        if stage == 1:
            options = self._counterpoint_options(opponent_line)
            if opponent_line.strip():
                options = tuple(options) + (f"I heard your point. {options[seed % len(options)]}",)
            return self.choose_fresh_reply(options, seed)

        rival = str(opponent_line or "").casefold()
        rebuttal = self._counterpoint_options(opponent_line)
        if news_headline:
            short_headline = " ".join(str(news_headline).split()[:20])
            publisher = " ".join(str(news_source or "a football outlet").split())[:60]
            published = ""
            try:
                published = datetime.fromisoformat(str(news_date).replace("Z", "+00:00")).strftime("%d %b")
            except (TypeError, ValueError):
                pass
            date_note = f" ({published})" if published else ""
            options = tuple(
                f"{rebuttal[index % len(rebuttal)]} I also saw a report from {publisher}{date_note}: “{short_headline}”. That's a report, not official confirmation."
                for index in range(3)
            )
        elif any(term in rival for term in ("troph", "title", "champions league")):
            options = (
                "And that's why the big nights matter. We'll see who handles the next one 😄 Hala Madrid!",
                "You can have the style debate. I'll keep backing Madrid when the pressure is on.",
                "I get the point about playing style. In the end, the big matches still need to be won.",
                "Fair enough — style matters too. I'm just saying the result has to follow.",
            )
        elif any(term in rival for term in ("lost", "defeat", "score", "beat", "won", "draw")):
            options = (
                "Let's see who gets the better result next time. I'll back Madrid either way. Hala Madrid! ⚪",
                "We'll talk again after the next match 😄 Until then, Hala Madrid!",
                "Fair point on the result. One match is a snapshot; the response next week matters too.",
                "I won't hide from a bad result. Madrid have to answer it on the pitch.",
            )
        else:
            options = (
                "That's my take. The pitch will settle the next argument. Hala Madrid! ⚪",
                "We can go all day 😂 Let's see what happens in the next Clásico. Hala Madrid!",
                "Good chat. Let's see what the teams actually do next — that's the bit that matters.",
                "I hear you, even if I don't agree. That's what makes a proper rivalry fun.",
            )
        return self.choose_fresh_reply(options, seed)

    async def report(self) -> str:
        return ("⚪ Real Madrid Fan · club intelligence + supporter chat\n"
                "Data tools: /form, /stats, /last, /next, /news, /analyze\n"
                "Chat: /banter and /debate. Form uses completed scores; upcoming fixtures stay separate; news is dated and labelled as reporting.")

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help", "report", "status"}:
            return await self.report()
        club_response = await self._club_command(command, argument)
        if club_response is not None:
            return club_response
        if command == "debate":
            return "🔥 The President coordinates both fan bots. Use /debate in this XROB Community group as the configured King."
        if command == "banter":
            context = self.sender.get("group_context") or []
            latest = argument.strip() or next((
                str(row.get("message_text") or "")
                for row in reversed(context)
                if row.get("direction") == "incoming"
                and row.get("message_text")
                and not str(row.get("message_text") or "").lstrip().startswith("/")
                and any(term.casefold() in str(row.get("message_text") or "").casefold() for term in self.natural_language_triggers)
            ), "")
            news = await fresh_club_news("Real Madrid", latest)
            if latest:
                reply = self._topic_reply(latest, len(latest))
                if news:
                    reply = f"{reply} {fan_news_line('Real Madrid', news[0], len(latest))}"
                return f"⚪ {reply}"
            if news:
                current_line = fan_news_line("Real Madrid", news[0], len(news[0].get("title") or ""))
                prompts = (
                    f"{current_line} What's your read on it?",
                    f"{current_line} I'll be watching how this develops.",
                    f"{current_line} Now tell me what you think.",
                )
                return f"⚪ {self.choose_fresh_reply(prompts, len(current_line))}"
            return f"⚪ {self.choose_fresh_reply((
                'Hala Madrid! Give me a football opinion and I will give you the Madrid view 😄',
                'Let us talk football. Transfers, tactics or a little Barça banter?',
                'I am ready. What is your strongest argument against Madrid today?',
                'No fresh headline to use, so pick a player or match and let us argue it out.',
            ), 0)}"
        return await super().handle_command(command, argument, chat_id)



# ===== Embedded module: transfer_radar.py =====
TRANSFER_TERMS = ("transfer", "signing", "signed", "deal agreed", "bid", "loan", "contract extension", "contract talks", "agrees terms", "medical", "release clause", "transfer window")


TRANSFER_TRUSTED_DOMAINS = {
    "fcbarcelona.com", "realmadrid.com", "manutd.com", "mancity.com",
    "liverpoolfc.com", "arsenal.com", "chelseafc.com", "tottenhamhotspur.com", "fifa.com",
    "bbc.com", "bbc.co.uk", "theguardian.com", "skysports.com", "espn.com",
    "theathletic.com", "reuters.com", "apnews.com", "relevo.com", "marca.com",
    "as.com", "mundodeportivo.com", "sport.es", "gianlucadimarzio.com",
    "diariodesevilla.es", "kicker.de", "bild.de", "rmcsport.bfmtv.com",
    "livescore.com", "uefa.com", "laliga.com", "premierleague.com",
}
TRANSFER_OFFICIAL_DOMAINS = {
    "fcbarcelona.com", "realmadrid.com", "manutd.com", "mancity.com",
    "liverpoolfc.com", "arsenal.com", "chelseafc.com", "tottenhamhotspur.com",
    "uefa.com", "laliga.com", "premierleague.com", "fifa.com",
}


def transfer_assessment(item: dict[str, Any]) -> dict[str, str] | None:
    """Classify a transfer article conservatively; a headline alone never proves a deal."""
    title = " ".join(str(item.get("title") or "").split())
    body = " ".join(str(item.get("snippet") or "").split())
    text = (title + " " + body).casefold()
    link = str(item.get("link") or "")
    try:
        host = (urlsplit(link).hostname or "").casefold().removeprefix("www.")
    except ValueError:
        return None
    trusted = any(host == domain or host.endswith("." + domain) for domain in TRANSFER_TRUSTED_DOMAINS)
    if not trusted:
        return None
    # Opinion/prediction pieces are not actionable transfer reporting.
    if any(term in text for term in ("names .* as", "predicts", "could be", "dream destination", "next club")) and not any(term in text for term in ("bid", "talks", "agreement", "signed", "officially", "medical")):
        return None
    official_domain = any(host == domain or host.endswith("." + domain) for domain in TRANSFER_OFFICIAL_DOMAINS)
    official_words = ("officially signed", "official announcement", "club confirm", "club confirms", "has signed", "have signed", "joins officially", "transfer completed", "deal completed", "announced the signing")
    agreement_words = ("here we go", "agreement reached", "deal agreed", "agreed terms", "personal terms agreed", "fee agreed", "medical booked")
    talks_words = ("in talks", "negotiations", "opening bid", "bid submitted", "bid rejected", "offer made", "contact made", "talks opened")
    interest_words = ("interested in", "monitoring", "tracking", "considering", "target", "linked with", "eyes", "wants to sign", "keen on")
    if official_domain and any(word in text for word in official_words):
        stage, confidence = "OFFICIAL · club/league announcement", "Confirmed by an official source"
    elif any(word in text for word in agreement_words):
        stage, confidence = "AGREEMENT REPORTED · not yet official", "Strong report; await club announcement"
    elif any(word in text for word in talks_words):
        stage, confidence = "TALKS / BID REPORTED", "Negotiations reported; no completed deal"
    elif any(word in text for word in interest_words):
        stage, confidence = "INTEREST / RUMOUR", "Early-stage link; low certainty"
    else:
        stage, confidence = "TRANSFER REPORT · status unclear", "Unverified stage; do not treat as a done deal"
    return {"stage": stage, "confidence": confidence, "domain": host}


class TransferRadarSkill(EmbeddedSkill):
    sort_order = 41
    kind = "transfer_radar"
    agent_version = "1.7.0"
    display_name = "Transfer Radar"
    description = "Tracks fresh transfer and contract stories from dated football news sources, with duplicate suppression."
    icon = "🔁"
    default_id = "transfer-radar"
    autonomous_interval_minutes = 45
    natural_language_triggers = ("transfer news", "transfer rumors", "transfer rumours", "who is signing", "transfer market", "new signing", "contract extension")
    natural_language_command = "transfers"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "max_age_hours", "favorite_teams"}
    telegram_commands = [
        {"command": "transfers", "description": "Show recent transfer stories"},
        {"command": "transfer", "description": "Show recent transfer stories"},
        {"command": "help", "description": "Show Transfer Radar commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Post new transfer stories automatically", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Check transfer sources every (minutes)", "type": "number", "min": 5, "max": 1440, "default": 45},
        {"key": "max_age_hours", "label": "Maximum story age (hours)", "type": "number", "min": 1, "max": 96, "default": 36},
        {"key": "favorite_teams", "label": "Teams to follow (one per line)", "type": "list", "default": DEFAULT_TRACKED_TEAMS},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value["max_age_hours"] = 36
        value["favorite_teams"] = list(DEFAULT_TRACKED_TEAMS)
        return value

    async def stories(self) -> list[dict[str, str]]:
        items = await self.news(40)
        max_age = max(1, min(96, int(self.config.get("max_age_hours", 36))))
        items = CommunityBrain.rank_evidence(items, max_age_hours=max_age, require_date=True, limit=40)
        favorites = [str(value).casefold().strip() for value in self.config.get("favorite_teams", []) if str(value).strip()]
        result = []
        for item in items:
            age = self.headline_age_hours(item)
            title = str(item.get("title") or "").casefold()
            assessment = transfer_assessment(item)
            if age is None or age < -1 or age > max_age or not any(term in title for term in TRANSFER_TERMS) or not assessment:
                continue
            if favorites and not any(team in title for team in favorites):
                continue
            result.append({**item, **assessment})
        if not result:
            teams = ", ".join(str(value) for value in self.config.get("favorite_teams", [])[:8])
            query = "latest football transfer and contract news" + (f" for {teams}" if teams else "")
            fallback_items = CommunityBrain.rank_evidence(
                await self.search_web(query, 6), max_age_hours=max_age, require_date=True, limit=6,
            )
            for item in fallback_items:
                title = str(item.get("title") or "").casefold()
                combined = title + " " + str(item.get("snippet") or "").casefold()
                assessment = transfer_assessment(item)
                age = self.headline_age_hours(item)
                if age is None or age < -1 or age > max_age:
                    continue
                if not any(term in combined for term in TRANSFER_TERMS) or not assessment:
                    continue
                if favorites and not any(team in combined for team in favorites):
                    continue
                result.append({
                    "title": item.get("title", ""), "link": item.get("link", ""),
                    "source": item.get("source", "web search"),
                    "published_at": item.get("published_at", ""),
                    "snippet": item.get("snippet", ""), **assessment,
                })
        return result

    async def report(self, query: str = "") -> str:
        if query.strip():
            max_age = max(1, min(96, int(self.config.get("max_age_hours", 36))))
            items = CommunityBrain.rank_evidence(
                await self.search_web(f"{query.strip()[:120]} latest transfer news reports", 6),
                max_age_hours=max_age, require_date=True, limit=6,
            )
            items = [
                {**item, **(transfer_assessment(item) or {})}
                for item in items
                if self.headline_age_hours(item) is not None
                and -1 <= self.headline_age_hours(item) <= max_age
                and transfer_assessment(item)
                and any(term in (str(item.get("title") or "") + " " + str(item.get("snippet") or "")).casefold() for term in TRANSFER_TERMS)
            ]
        else:
            items = await self.stories()
        if not items:
            return "🔁 No recent transfer report passed the source and relevance checks. I'll stay quiet rather than recycle an old rumour."
        cards = []
        for item in items[:4]:
            assessment = transfer_assessment(item) or {"stage": "REPORT · unverified", "confidence": "Not confirmed"}
            cards.append(
                f"{assessment['stage']}\n{item.get('title', 'Untitled report')}\n"
                f"{item.get('source', 'Unknown source')} · {str(item.get('published_at') or 'date unavailable')[:16]}\n"
                f"Assessment: {assessment['confidence']}"
            )
        return "🔁 TRANSFER RADAR · filtered reports\n\n" + "\n\n".join(cards) + "\n\nOnly an official club/league announcement is labelled confirmed. Repeated copies of one story are not independent confirmation."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🔁 Transfer Radar tracks dated transfer, contract and loan reports. Try /transfers. I label reports as reports, not confirmed signings."
        if command in {"transfers", "transfer", "report", "status"}:
            return await self.report(argument)
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        items = await self.stories()
        max_age = max(1, min(96, int(self.config.get("max_age_hours", 36))))
        for item in items:
            # Recheck immediately before publication: cached/manual results must
            # never bypass the skill's configured freshness window.
            age = self.headline_age_hours(item)
            if age is None or age < -1 or age > max_age:
                continue
            key = str(item.get("link") or item.get("title") or "").strip()
            if not key or self.already_published("transfer-news:" + key):
                continue
            assessment = transfer_assessment(item) or {"stage": "REPORT · unverified", "confidence": "Not confirmed"}
            return self.envelope(
                "🔁 TRANSFER RADAR · " + assessment["stage"] + "\n" + self.format_article(item)
                + "\nAssessment: " + assessment["confidence"]
                + "\nI will only call a move confirmed when an official club or league source announces it.",
                "transfer-news:" + key,
                event_type="football_news",
                payload={"article": item, "category": "transfer"},
                targets=["intelligence_keeper"],
            )
        return None



# ===== Embedded module: squad_scout.py =====
SQUAD_TERMS = ("injury", "injured", "injury update", "fitness", "hamstring", "knee injury", "ankle", "surgery", "ruled out", "unavailable", "suspended", "suspension", "return to training", "back in training", "setback")


class SquadScoutSkill(EmbeddedSkill):
    sort_order = 42
    kind = "squad_scout"
    agent_version = "1.7.0"
    display_name = "Squad & Injury Scout"
    description = "Tracks recent player availability, injuries and suspensions from dated football reporting."
    icon = "🩺"
    default_id = "squad-scout"
    autonomous_interval_minutes = 50
    natural_language_triggers = ("injury news", "injury update", "who is injured", "who is suspended", "player availability", "squad news", "is he fit", "is he injured")
    natural_language_command = "squad"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "max_age_hours", "favorite_teams"}
    telegram_commands = [
        {"command": "squad", "description": "Show recent injury and squad reports"},
        {"command": "injuries", "description": "Show recent injury reports"},
        {"command": "help", "description": "Show Squad Scout commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Post new injury/suspension reports automatically", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Check squad sources every (minutes)", "type": "number", "min": 5, "max": 1440, "default": 50},
        {"key": "max_age_hours", "label": "Maximum story age (hours)", "type": "number", "min": 1, "max": 96, "default": 36},
        {"key": "favorite_teams", "label": "Teams to follow (one per line)", "type": "list", "default": DEFAULT_TRACKED_TEAMS},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value.update({"max_age_hours": 36, "favorite_teams": list(DEFAULT_TRACKED_TEAMS)})
        return value

    async def stories(self) -> list[dict[str, str]]:
        items = await self.news(40)
        max_age = max(1, min(96, int(self.config.get("max_age_hours", 36))))
        items = CommunityBrain.rank_evidence(items, max_age_hours=max_age, require_date=True, limit=40)
        favorites = [str(value).casefold().strip() for value in self.config.get("favorite_teams", []) if str(value).strip()]
        selected = []
        for item in items:
            age = self.headline_age_hours(item)
            title = str(item.get("title") or "").casefold()
            if age is not None and -1 <= age <= max_age and any(term in title for term in SQUAD_TERMS):
                if favorites and not any(team in title for team in favorites):
                    continue
                selected.append(item)
        if not selected:
            teams = ", ".join(str(value) for value in self.config.get("favorite_teams", [])[:8])
            query = "latest football injury suspension and squad availability news" + (f" for {teams}" if teams else "")
            fallback_items = CommunityBrain.rank_evidence(
                await self.search_web(query, 6), max_age_hours=max_age, require_date=True, limit=6,
            )
            for item in fallback_items:
                title = str(item.get("title") or "").casefold()
                combined = title + " " + str(item.get("snippet") or "").casefold()
                if not any(term in combined for term in SQUAD_TERMS):
                    continue
                if favorites and not any(team in combined for team in favorites):
                    continue
                selected.append({
                    "title": item.get("title", ""), "link": item.get("link", ""),
                    "source": item.get("source", "web search"),
                    "published_at": item.get("published_at", ""),
                    "snippet": item.get("snippet", ""),
                })
        return selected

    async def report(self, query: str = "") -> str:
        if query.strip():
            max_age = max(1, min(96, int(self.config.get("max_age_hours", 36))))
            items = CommunityBrain.rank_evidence(
                await self.search_web(f"{query.strip()[:120]} latest injury squad availability news", 6),
                max_age_hours=max_age, require_date=True, limit=6,
            )
            items = [item for item in items if any(term in (str(item.get("title") or "") + " " + str(item.get("snippet") or "")).casefold() for term in SQUAD_TERMS)]
        else:
            items = await self.stories()
        if not items:
            return "🩺 No fresh injury or squad-availability report passed the relevance checks. No old injury news will be recycled."
        return "🩺 Latest squad and availability watch\n\n" + "\n\n".join(self.format_article(item) for item in items[:4]) + "\n\nReturn dates and fitness claims can change; treat the original publisher report as the source of truth."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🩺 Squad Scout follows dated injury, suspension and availability reporting. Try /squad."
        if command in {"squad", "injuries", "report", "status"}:
            return await self.report(argument)
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        items = await self.stories()
        max_age = max(1, min(96, int(self.config.get("max_age_hours", 36))))
        for item in items:
            age = self.headline_age_hours(item)
            if age is None or age < -1 or age > max_age:
                continue
            key = str(item.get("link") or item.get("title") or "").strip()
            if not key or self.already_published("squad-news:" + key):
                continue
            return self.envelope(
                "🩺 Squad Scout · fresh availability report\n" + self.format_article(item) + "\n\nThis is reported squad news, not medical confirmation from the club unless stated by the source.",
                "squad-news:" + key,
                event_type="football_news",
                payload={"article": item, "category": "squad"},
                targets=["intelligence_keeper"],
            )
        return None



# ===== Embedded module: league_race.py =====
class LeagueRaceSkill(EmbeddedSkill):
    sort_order = 43
    kind = "league_race"
    agent_version = "1.4.0"
    display_name = "League Race Analyst"
    description = "Builds a transparent league table from verified season results and explains the current title/qualification race."
    icon = "🏆"
    default_id = "league-race-analyst"
    autonomous_interval_minutes = 720
    natural_language_triggers = ("league table", "standings", "title race", "top four", "relegation battle", "points gap", "who is top", "laliga table", "premier league table")
    natural_language_command = "race"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "league"}
    telegram_commands = [
        {"command": "race", "description": "Show a calculated league table and race summary"},
        {"command": "standings", "description": "Show league standings"},
        {"command": "help", "description": "Show League Race commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Post meaningful league-race changes automatically", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Recheck league table every (minutes)", "type": "number", "min": 30, "max": 10080, "default": 720},
        {"key": "league", "label": "Default competition", "type": "text", "default": "LaLiga"},
    ]

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        value = super().default_config(timezone_name)
        value["league"] = "LaLiga"
        value["autonomous_interval_minutes"] = 720
        return value

    def _league_name(self, value: str) -> str:
        query = (value or str(self.config.get("league") or "LaLiga")).casefold().strip()
        for name, (_, aliases) in COMPETITIONS.items():
            if query == name.casefold() or any(query == alias or query in alias for alias in aliases):
                return name
        return "LaLiga"

    async def table(self, league: str = "") -> list[dict[str, Any]]:
        selected = self._league_name(league)
        now = self.now(str(self.config.get("timezone") or "Africa/Casablanca"))
        season_start = date(now.year if now.month >= 7 else now.year - 1, 7, 1)
        matches = await self.matches(season_start, (now.date() - season_start).days + 1)
        table: dict[str, dict[str, Any]] = {}
        for match in matches:
            if match.get("league") != selected or str(match.get("status") or "").upper() not in COMPLETED_MATCH_STATUSES:
                continue
            score = re.fullmatch(r"\s*(\d+)\s*[-–:]\s*(\d+)\s*", str(match.get("score") or ""))
            if not score:
                continue
            home, away = match.get("home", ""), match.get("away", "")
            hg, ag = int(score.group(1)), int(score.group(2))
            for name in (home, away):
                table.setdefault(name, {"team": name, "played": 0, "won": 0, "drawn": 0, "lost": 0, "gf": 0, "ga": 0, "points": 0})
            h, a = table[home], table[away]
            h["played"] += 1; a["played"] += 1
            h["gf"] += hg; h["ga"] += ag; a["gf"] += ag; a["ga"] += hg
            if hg > ag:
                h["won"] += 1; h["points"] += 3; a["lost"] += 1
            elif hg < ag:
                a["won"] += 1; a["points"] += 3; h["lost"] += 1
            else:
                h["drawn"] += 1; a["drawn"] += 1; h["points"] += 1; a["points"] += 1
        rows = list(table.values())
        for row in rows:
            row["gd"] = row["gf"] - row["ga"]
        rows.sort(key=lambda r: (-r["points"], -r["gd"], -r["gf"], r["team"].casefold()))
        return rows

    async def report(self, league: str = "") -> str:
        selected = self._league_name(league)
        rows = await self.table(selected)
        if not rows:
            return f"🏆 I couldn't build a verified {selected} table from the current season results feed. The source may be incomplete; I won't invent standings."
        lines = [f"🏆 {selected} · calculated from completed results", "Pos  Team                         Pts  GD  P"]
        for index, row in enumerate(rows[:10], 1):
            lines.append(f"{index:>2}.  {row['team'][:25]:<25} {row['points']:>3} {row['gd']:>4} {row['played']:>3}")
        if len(rows) > 1:
            gap = rows[0]["points"] - rows[1]["points"]
            lines.append(f"\nGap at the top: {gap} point{'s' if gap != 1 else ''}.")
        lines.append("Source coverage can lag for some competitions; this table only counts results present in the feed.")
        return "\n".join(lines)

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🏆 League Race Analyst calculates standings from completed results. Try /race laliga or /race premier league."
        if command in {"race", "standings", "table", "report", "status"}:
            return await self.report(argument)
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self.table(str(self.config.get("league") or "LaLiga"))
        if len(rows) < 2:
            return None
        # Avoid calling a title race after only one or two recorded games; the
        # results feed may be incomplete early in the season.
        if min(int(rows[0].get("played") or 0), int(rows[1].get("played") or 0)) < 5:
            return None
        gap = rows[0]["points"] - rows[1]["points"]
        if gap > 8:
            return None
        signature = f"{rows[0]['team']}:{rows[0]['points']}:{rows[1]['team']}:{rows[1]['points']}"
        dedupe_key = f"league-race:{signature}"
        if context.get("state", {}).get("last_race_signature") == dedupe_key or self.already_published(dedupe_key):
            return None
        message = await self.report(str(self.config.get("league") or "LaLiga"))
        return self.envelope(message, dedupe_key, event_type="league_race_update", payload={"league": self.config.get("league", "LaLiga"), "leader": rows[0], "runner_up": rows[1]}, targets=["intelligence_keeper"])



# ===== Embedded module: intelligence_keeper.py =====
class IntelligenceKeeperSkill(EmbeddedSkill):
    sort_order = 48
    kind = "intelligence_keeper"
    agent_version = "1.4.0"
    display_name = "XROB Intelligence Keeper"
    description = "Builds local community memory, engagement summaries, recurring-topic signals and agent contribution statistics without cloud AI."
    icon = "🧠"
    default_id = "xrob-intelligence-keeper"
    autonomous_interval_minutes = 10080
    natural_language_triggers = ("community stats", "group stats", "community activity", "what did we discuss", "weekly summary", "community insights", "most active member")
    natural_language_command = "insights"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "summary_days"}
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
        if event_type in {"web_research_results", "football_news"}:
            import json
            if event_type == "web_research_results":
                query = " ".join(str(payload.get("query") or "").split())[:180]
                results = payload.get("results") or []
                first = results[0] if isinstance(results, list) and results and isinstance(results[0], dict) else {}
                assessment = "search discovery only; not independently fact checked"
            else:
                article = payload.get("article") if isinstance(payload.get("article"), dict) else {}
                query = str(payload.get("category") or "football news")[:80]
                first = article
                assessment = "dated source-backed report; not independent confirmation"
            title = " ".join(str(first.get("title") or "").split())[:220]
            source = " ".join(str(first.get("source") or "").split())[:100]
            published = str(first.get("published_at") or "")[:40]
            if title:
                set_agent_state(self.default_id, "latest_research_context", json.dumps({
                    "query": query, "title": title, "source": source,
                    "published_at": published, "assessment": assessment,
                }, ensure_ascii=False))
        elif event_type == "league_race_update":
            league = str(payload.get("league") or "League")
            leader = payload.get("leader") or {}
            runner = payload.get("runner_up") or {}
            if leader.get("team") and runner.get("team"):
                set_agent_state(self.default_id, "latest_league_race", f"{league}: {leader['team']} lead {runner['team']} by {int(leader.get('points') or 0) - int(runner.get('points') or 0)} points")
        return None



# ===== Embedded module: quality_guardian.py =====
class QualityGuardianSkill(EmbeddedSkill):
    sort_order = 49
    kind = "quality_guardian"
    agent_version = "1.4.0"
    display_name = "XROB Quality Guardian"
    description = "Monitors database integrity, agent registration, Telegram poller failures and recurring errors; alerts only when a problem changes."
    icon = "🛡️"
    default_id = "xrob-quality-guardian"
    autonomous_interval_minutes = 5
    natural_language_triggers = ("healthcheck", "health check", "agent health", "app health", "system errors", "check xrob", "is everything working")
    natural_language_command = "healthcheck"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes"}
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
            for label, manager in (("autonomous skill scheduler", autonomy), ("daily report scheduler", scheduler)):
                task = getattr(manager, "task", None)
                if task is None or task.done():
                    problems.append(f"{label} is not running")
        except Exception as exc:
            problems.append(f"Background scheduler status unavailable ({type(exc).__name__})")
        for item in db.list_agents():
            kind = str(item.get("kind") or "").strip().casefold()
            if kind in RETIRED_AGENT_KINDS:
                notes.append(f"Retired legacy profile detected: {kind} (it is not an active plugin)")
                continue
            try:
                cls = get_agent_class(kind)
            except ValueError:
                problems.append(f"Unknown agent type: {kind or 'blank'}")
                continue
            if not item["enabled"]:
                continue
            if not item.get("token_enc"):
                problems.append(f"{item['name']}: enabled physical agent has no Telegram token")
            else:
                if item["id"] in hub.poll_errors:
                    problems.append(f"{item['name']}: Telegram polling error ({hub.poll_errors[item['id']]})")
                elif item["id"] not in hub.tasks or hub.tasks[item["id"]].done():
                    problems.append(f"{item['name']}: polling task is not running")
        host_profiles = {item.get("kind"): item for item in db.list_agents()}
        for skill_kind, host_kind in INTERNAL_SKILL_HOSTS.items():
            skill_class = _INTERNAL_SKILL_TYPES.get(skill_kind)
            if skill_class is None:
                problems.append(f"Embedded specialist implementation missing: {skill_kind}")
                continue
            host = host_profiles.get(host_kind)
            if not host or not host.get("enabled"):
                continue
            skill_config = internal_skill_config(host, skill_kind)
            if skill_config.get("autonomous_enabled", True) is False:
                continue
            skill_id = str(skill_class.default_id or skill_kind)
            try:
                failures = int(db.get_agent_state(skill_id, "autonomous_consecutive_failures", "0") or 0)
            except (TypeError, ValueError, OverflowError):
                failures = 0
            if failures >= 3:
                last_error = str(db.get_agent_state(skill_id, "last_autonomous_error", "unknown") or "unknown")[:60]
                problems.append(f"{skill_class.display_name}: {failures} consecutive monitoring failures ({last_error})")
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
        lines = ["🛡️ XROB Quality Guardian", f"Real Telegram bots: {len(available_agent_types())}", f"Embedded skills: {len(INTERNAL_SKILL_HOSTS)}", f"Enabled bots: {sum(1 for x in db.list_agents() if x.get('enabled'))}"]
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
            return "🛡️ Quality Guardian checks SQLite, the six real Telegram pollers, five embedded skills and the Community Brain scheduler. Try /healthcheck. It only announces a newly detected problem, not repeated healthy heartbeats."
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


# Built-in real bots and embedded skills. This is the single runtime registry.
_AGENT_TYPES = {
    "community": CommunityAgent,
    "football": FootballAgent,
    "weather": WeatherAgent,
    "solar": SolarAgent,
    "barca_fan": BarcaFanAgent,
    "madrid_fan": MadridFanAgent,
}
_INTERNAL_SKILL_TYPES = {
    "transfer_radar": TransferRadarSkill,
    "squad_scout": SquadScoutSkill,
    "league_race": LeagueRaceSkill,
    "intelligence_keeper": IntelligenceKeeperSkill,
    "quality_guardian": QualityGuardianSkill,
}
_DISCOVERED = True


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8088")),
        proxy_headers=False,
    )
