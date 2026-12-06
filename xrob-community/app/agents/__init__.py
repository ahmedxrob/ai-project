"""Plugin registry for independent XROB Community agents.

Create one Python file per specialist directly in this folder, for example
``weatherpro.py`` or ``footballpro.py``. Every file exports an ``Agent``
class extending BaseAgent. The registry discovers files automatically.
"""
from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class AgentError(RuntimeError):
    """An expected error from an agent's external service or business logic."""


class BaseAgent:
    kind = "base"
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
            return f"This chat ID is: {chat_id}"
        if command in {"report", "status"}:
            return await self.report()
        return "I didn't recognize that command. Use /help to see what this specialist can do."


_AGENT_TYPES: dict[str, type[BaseAgent]] = {}
_DISCOVERED = False


def discover_agents(force: bool = False, plugin_root: Path | None = None) -> dict[str, type[BaseAgent]]:
    """Load one ``Agent`` class from every direct ``*.py`` file in app/agents/.

    Filenames are for humans (``weatherpro.py``); each class's ``kind`` is the
    stable database/API identifier (``weather``). These intentionally differ.
    """
    global _AGENT_TYPES, _DISCOVERED
    if _DISCOVERED and not force and plugin_root is None:
        return dict(_AGENT_TYPES)

    discovered: dict[str, type[BaseAgent]] = {}
    folder = plugin_root or Path(__file__).resolve().parent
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
            spec.loader.exec_module(module)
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
