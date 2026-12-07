from __future__ import annotations

import hashlib
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlsplit
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import httpx

from main import APP_VERSION, AgentError, BaseAgent, autonomous_publication_exists, db, fetch_football_headlines, get_agent_class

_WIKI_CACHE: dict[str, tuple[float, dict[str, str]]] = {}
_WEB_SEARCH_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_WEB_SEARCH_LOCK = __import__("asyncio").Lock()

DEFAULT_TRACKED_TEAMS = [
    "Real Madrid", "Barcelona", "Arsenal", "Manchester City",
    "Chelsea", "Liverpool", "Manchester United", "Tottenham Hotspur",
]


class VirtualAgent(BaseAgent):
    """Logical specialist: its own logic/state, shared existing Telegram sender."""
    virtual = True
    scheduled = False
    transport_agent_id_default = "community"
    autonomous_interval_minutes = 60

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        if not self.config.get("favorite_teams"):
            self.config["favorite_teams"] = list(DEFAULT_TRACKED_TEAMS)

    @classmethod
    def default_config(cls, timezone_name: str) -> dict[str, Any]:
        return {
            "timezone": timezone_name,
            "autonomous_enabled": True,
            "autonomous_interval_minutes": int(cls.autonomous_interval_minutes or 60),
            "transport_agent_id": cls.transport_agent_id_default,
            "favorite_teams": list(DEFAULT_TRACKED_TEAMS),
        }

    @classmethod
    def validate_config(cls, incoming: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
        result = super().validate_config(incoming, existing)
        if "autonomous_interval_minutes" in result:
            result["autonomous_interval_minutes"] = max(5, min(10080, int(result["autonomous_interval_minutes"])))
        if "autonomous_enabled" in result and not isinstance(result["autonomous_enabled"], bool):
            raise ValueError("autonomous_enabled must be true or false")
        transport = str(result.get("transport_agent_id") or "community").strip()
        if len(transport) > 80:
            raise ValueError("transport_agent_id is too long")
        result["transport_agent_id"] = transport or "community"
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
        # Share discovery context with the Fact Checker. This is a source
        # discovery handoff only; it must never be described as fact verification.
        try:
            digest = hashlib.sha256((str(query).casefold() + "|" + "|".join(x.get("link", "") for x in results)).encode()).hexdigest()[:24]
            db.enqueue_agent_event(
                f"web-search:{digest}", "web_research_results",
                {"query": str(query)[:180], "chat_id": str(chat_id)[:80], "results": results[:5]},
                ["fact_checker"],
            )
        except Exception as exc:
            log.warning("Could not enqueue web research handoff (%s)", type(exc).__name__)
        lines = [f"🔎 Web search · {str(query)[:160]}", "These are search leads, not independently verified facts."]
        for index, item in enumerate(results, 1):
            date_label = item.get("published_at") or "date not supplied by source"
            lines.append(f"{index}. {item['title']}\n{item['source']} · {date_label}\n{item['link']}")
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
        link = str(item.get("link") or "").strip()
        return f"{title}\nSource: {source} · {date_label}" + (f"\n{link}" if link else "")


async def wikipedia_summary(query: str) -> dict[str, str]:
    """Fetch a short cited Wikipedia summary for a user-requested topic."""
    clean = " ".join(str(query or "").split()).strip()[:120]
    if not clean:
        raise AgentError("Give me a football team, player, competition or historical topic.")
    key = clean.casefold()
    cached = _WIKI_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < 6 * 60 * 60:
        return dict(cached[1])
    headers = {"User-Agent": "XROB-Community/1.2.0 (personal football community assistant)"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=5), follow_redirects=True, headers=headers) as client:
            search_response = await client.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "query", "list": "search", "srsearch": clean, "format": "json", "utf8": 1, "srlimit": 3},
            )
            search_response.raise_for_status()
            data = search_response.json()
            results = ((data.get("query") or {}).get("search") or []) if isinstance(data, dict) else []
            if not results:
                raise AgentError("I couldn't find a reliable encyclopedia entry for that topic.")
            title = str(results[0].get("title") or clean)
            summary_response = await client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title, safe='')}")
            summary_response.raise_for_status()
            summary_data = summary_response.json()
    except AgentError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise AgentError(f"The history source is unavailable right now ({type(exc).__name__}).") from None
    extract = " ".join(str(summary_data.get("extract") or "").split())
    page = summary_data.get("content_urls", {}).get("desktop", {}).get("page") or f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
    if not extract:
        raise AgentError("The source returned no summary for that topic.")
    result = {"title": title, "extract": extract[:1100], "url": str(page)}
    _WIKI_CACHE[key] = (time.monotonic(), result)
    return dict(result)


def normalize_name(value: str) -> str:
    return " ".join(re.findall(r"[\w]+", str(value or "").casefold(), flags=re.UNICODE))
