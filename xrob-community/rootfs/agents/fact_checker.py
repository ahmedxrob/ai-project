from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from main import AgentError, set_agent_state
from agents._virtual_base import VirtualAgent, normalize_name, wikipedia_summary


class Agent(VirtualAgent):
    sort_order = 47
    kind = "fact_checker"
    plugin_version = "1.5.0"
    display_name = "Football Fact Checker"
    description = "Checks football claims against available match results and dated sources, and clearly labels anything it cannot verify."
    icon = "🧾"
    default_id = "football-fact-checker"
    autonomous_interval_minutes = 60
    natural_language_triggers = ("is it true", "fact check", "fact-check", "verify this", "check this claim", "is that true", "source for this", "statistics prove")
    natural_language_command = "verify"
    config_fields = {"timezone", "autonomous_enabled", "autonomous_interval_minutes", "transport_agent_id"}
    telegram_commands = [
        {"command": "verify", "description": "Check a football claim against available sources"},
        {"command": "factcheck", "description": "Check a football claim"},
        {"command": "help", "description": "Show Fact Checker commands"},
    ]
    settings_fields = [
        {"key": "autonomous_enabled", "label": "Check claims/news passed by other agents", "type": "checkbox", "default": True},
        {"key": "autonomous_interval_minutes", "label": "Refresh source cache every (minutes)", "type": "number", "min": 5, "max": 1440, "default": 60},
    ]

    async def verify(self, claim: str) -> str:
        text = " ".join(str(claim or "").split()).strip()
        if len(text) < 6:
            return "Give me a specific football claim to check. Example: /verify Barcelona beat Sevilla 2-1."
        score_claim = re.search(r"(.{2,70}?)\s+(?:beat|defeated|lost to)\s+(.{2,70}?)\s+(\d{1,2})\s*[-–:]\s*(\d{1,2})", text, re.I)
        if score_claim:
            now = self.now(str(self.config.get("timezone") or "Africa/Casablanca"))
            matches = await self.matches(now.date() - timedelta(days=60), 60)
            left_name = normalize_name(score_claim.group(1))
            right_name = normalize_name(score_claim.group(2))
            expected = (int(score_claim.group(3)), int(score_claim.group(4)))
            for match in matches:
                home = normalize_name(match.get("home", "")); away = normalize_name(match.get("away", ""))
                score = re.fullmatch(r"\s*(\d+)\s*[-–:]\s*(\d+)\s*", str(match.get("score") or ""))
                if not score:
                    continue
                hg, ag = int(score.group(1)), int(score.group(2))
                if left_name in home and right_name in away and expected == (hg, ag):
                    return f"✅ Supported by the connected results feed: {match['home']} {hg}-{ag} {match['away']} · {match['date']} · {match.get('league', 'Football')}. Source: Open-Matchday results dataset."
                if left_name in away and right_name in home and expected == (ag, hg):
                    return f"✅ Supported by the connected results feed: {match['away']} {ag}-{hg} {match['home']} · {match['date']} · {match.get('league', 'Football')}. Source: Open-Matchday results dataset."
            return "⚠️ I couldn't match that exact score and fixture in the connected results dataset for the last 60 days. That does not prove the claim is false; the competition may not be covered or the feed may lag."

        items = await self.news(40)
        words = {word for word in normalize_name(text).split() if len(word) > 3}
        matches: list[tuple[int, dict[str, str]]] = []
        for item in items:
            title_words = set(normalize_name(item.get("title", "")).split())
            overlap = len(words & title_words)
            if overlap >= 2:
                matches.append((overlap, item))
        # Rank claim overlap first, then prefer the newest dated source among
        # equally relevant headlines. The previous ascending date tie-break
        # could accidentally choose an older article.
        matches.sort(key=lambda pair: pair[1].get("published_at", ""), reverse=True)
        matches.sort(key=lambda pair: pair[0], reverse=True)
        if matches:
            item = matches[0][1]
            return "🟡 Related current reporting found, but a headline alone does not prove the full claim:\n" + self.format_article(item)
        # Search the exact wording when the curated football feeds have no match.
        # Search results are leads only and must not be promoted to a verdict.
        try:
            web_results = await self.search_web(text, 4)
        except AgentError:
            web_results = []
        if web_results:
            lines = ["🟡 I found related web pages, but search snippets do not verify the claim:"]
            for item in web_results[:3]:
                lines.append(f"{item.get('title', 'Untitled')}\n{item.get('source', 'Web source')} · {item.get('published_at') or 'date unavailable'}\n{item.get('link', '')}")
            return "\n\n".join(lines)
        # For general historic/biographical claims, give a linked reference, but
        # never pretend that a summary is a full fact-check of the wording.
        try:
            data = await wikipedia_summary(text)
            return f"🟡 I found a relevant reference, but this is context rather than a definitive verdict:\n{data['title']}\n{data['extract'][:650]}\nSource: {data['url']}"
        except AgentError:
            return "⚪ Not verified. I couldn't find enough matching evidence in the connected recent-results and football-news sources. Send a source or narrow the claim and I'll check again."

    async def report(self) -> str:
        return "🧾 Football Fact Checker is ready. Use /verify followed by a specific claim. It distinguishes confirmed match data, related reporting and claims that remain unverified."

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"help", "start"}:
            return "🧾 Try /verify Barcelona beat Sevilla 2-1. I use connected results and dated reporting, and I'll say when evidence is insufficient."
        if command in {"verify", "factcheck", "fact_check"}:
            return await self.verify(argument)
        return await super().handle_command(command, argument, chat_id)

    async def autonomous_update(self, context: dict[str, Any]) -> dict[str, Any] | None:
        return None

    async def on_agent_event(self, event_type: str, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
        if event_type == "web_research_results":
            query = " ".join(str(payload.get("query") or "").split())[:180]
            raw_results = payload.get("results") or []
            if not query or not isinstance(raw_results, list):
                return None
            safe_results = []
            for raw in raw_results[:5]:
                if not isinstance(raw, dict):
                    continue
                title = " ".join(str(raw.get("title") or "").split())[:220]
                link = str(raw.get("link") or "").strip()
                try:
                    parsed = urlsplit(link)
                    valid = parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username and not parsed.password and parsed.port in (None, 443)
                except ValueError:
                    valid = False
                if title and valid:
                    safe_results.append({"title": title, "link": link, "source": str(raw.get("source") or "")[:100], "published_at": str(raw.get("published_at") or "")[:40]})
            if not safe_results:
                return None
            summary = {
                "query": query,
                "results": safe_results,
                "assessment": "search_discovery_only_not_independently_fact_checked",
            }
            set_agent_state(self.default_id, "latest_web_research", json.dumps(summary, ensure_ascii=False))
            return {
                "internal_event_type": "research_context_reviewed",
                "internal_targets": ["football_historian", "intelligence_keeper"],
                "internal_payload": summary,
            }
        if event_type != "football_news":
            return None
        item = payload.get("article") or {}
        source = str(item.get("source") or "")[:80]
        age = self.headline_age_hours(item)
        title = " ".join(str(item.get("title") or "").split())[:220]
        link = str(item.get("link") or "").strip()
        try:
            host = (urlsplit(link).hostname or "").casefold()
        except ValueError:
            host = ""
        trusted_host = host == "bbc.com" or host.endswith(".bbc.com") or host == "bbc.co.uk" or host.endswith(".bbc.co.uk") or host == "theguardian.com" or host.endswith(".theguardian.com")
        # RSS articles are treated as source-backed reports, not independently
        # verified facts. Reject malformed or stale event payloads before
        # allowing another agent to use them.
        if not title or not source or not trusted_host or age is None or age < -1 or age > 96:
            return None
        digest = hashlib.sha256((link or title).encode("utf-8")).hexdigest()[:20]
        checked = {
            "title": title, "source": source, "published_at": str(item.get("published_at") or ""),
            "link": link, "category": str(payload.get("category") or "football"),
            "assessment": "fresh_source_backed_report_not_independently_verified",
        }
        set_agent_state(self.default_id, f"news-check:{digest}", json.dumps(checked, ensure_ascii=False))
        return {
            "internal_event_type": "news_context_verified",
            "internal_targets": ["football_historian", "intelligence_keeper"],
            "internal_payload": checked,
        }
