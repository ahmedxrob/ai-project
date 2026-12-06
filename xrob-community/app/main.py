from __future__ import annotations

import logging
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from . import core as db
from .agents import available_agent_types, create_agent, get_agent_class
from .core import DailyScheduler, SecretStoreError, TelegramHub, encrypt_secret, settings

logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
log = logging.getLogger("xrob-community")

BASE_DIR = Path(__file__).resolve().parent
security = HTTPBasic(auto_error=True)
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
        raise RuntimeError("Set a unique ADMIN_PASSWORD in .env before starting XROB Community.")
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
    version="0.2.1",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


def require_admin(credentials: HTTPBasicCredentials = Depends(security)) -> str:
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
        "enabled": agent["enabled"],
        "configured": bool(agent["token_enc"]),
        "online": bool(task and not task.done()),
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
    return {"ok": True, "service": "xrob-community", "version": "0.2.1"}


@app.get("/")
async def dashboard(_: str = Depends(require_admin)):
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/agent-types")
async def agent_types(_: str = Depends(require_admin)):
    return [
        {
            "kind": kind,
            "name": cls.display_name,
            "description": cls.description,
            "icon": cls.icon,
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
    group_id = db.get_setting("telegram_group_id", settings.telegram_group_id)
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
            "football": {"name": "API-Football" if settings.api_football_key else "football-data.org", "configured": bool(settings.api_football_key or settings.football_data_token)},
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
    agent_id = f"{payload.kind}-{uuid.uuid4().hex[:8]}"
    config = _default_config(payload.kind)
    try:
        db.add_agent(agent_id, payload.name.strip(), payload.kind, config)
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
        fields["name"] = payload.name.strip()
    if payload.config is not None:
        config = _validate_config(agent["kind"], payload.config, agent["config"])
        fields["config_json"] = __import__("json").dumps(config)
    db.update_agent(agent_id, **fields)
    await hub.sync()
    db.add_event(agent_id, "agent", "Agent settings updated.")
    return _safe_agent(db.get_agent(agent_id))


@app.post("/api/agents/{agent_id}/token")
async def update_agent_token(agent_id: str, payload: TokenUpdate, _: str = Depends(require_admin)):
    agent = db.get_agent(agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    try:
        bot_info = await hub.validate_token(payload.token.strip())
        encrypted = encrypt_secret(payload.token.strip())
    except SecretStoreError as exc:
        raise HTTPException(400, str(exc)) from exc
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
    if not agent_class.scheduled:
        return {"ok": True, "report": await create_agent(agent["kind"], agent["config"]).report(), "posted": False}
    try:
        report = await create_agent(agent["kind"], agent["config"]).report()
    except Exception as exc:
        db.add_event(agent_id, "agent", f"Manual run failed: {exc}", "error")
        raise HTTPException(502, str(exc)) from exc
    group_id = str(agent["config"].get("group_id") or db.get_setting("telegram_group_id", "")).strip()
    posted = False
    if group_id and agent["token_enc"]:
        try:
            await hub.send_message(agent_id, group_id, report)
            posted = True
        except Exception as exc:
            safe_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            db.add_event(agent_id, "telegram", f"Manual report could not be posted: {safe_error}", "error")
            raise HTTPException(502, f"Report created but Telegram posting failed ({type(exc).__name__}).") from None
    db.add_event(agent_id, "agent", "Manual report generated" + (" and posted to the group." if posted else " (not posted: group ID not configured)."))
    return {"ok": True, "report": report, "posted": posted}


@app.get("/api/settings")
async def read_settings(_: str = Depends(require_admin)):
    return {
        "telegram_group_id": db.get_setting("telegram_group_id", settings.telegram_group_id),
        "timezone": db.get_setting("timezone", settings.timezone),
        "football_provider_configured": bool(settings.api_football_key or settings.football_data_token),
        "football_provider": "API-Football" if settings.api_football_key else "football-data.org",
    }


@app.put("/api/settings")
async def write_settings(payload: SettingsUpdate, _: str = Depends(require_admin)):
    # Validate the requested timezone before persisting it.
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        ZoneInfo(payload.timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(400, "Unknown timezone. Use an IANA timezone such as Africa/Casablanca.") from exc
    previous_timezone = db.get_setting("timezone", settings.timezone)
    db.set_setting("telegram_group_id", payload.telegram_group_id.strip())
    db.set_setting("timezone", payload.timezone.strip())
    # Keep agents on the global timezone unless an individual agent already has a custom override.
    for agent in db.list_agents():
        config = dict(agent["config"])
        if config.get("timezone") == previous_timezone or not config.get("timezone"):
            config["timezone"] = payload.timezone.strip()
            db.update_agent(agent["id"], config_json=__import__("json").dumps(config))
    db.add_event(None, "settings", "Community settings updated.")
    return {"ok": True}


@app.get("/api/events")
async def events(limit: int = 30, _: str = Depends(require_admin)):
    return db.list_events(limit)
