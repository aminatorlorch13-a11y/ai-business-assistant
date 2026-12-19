from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen

from app.research.errors import ResearchProviderError, ResearchProviderUnavailable
from app.research.provider import ResearchProvider
from app.research.result import ResearchFinding, ResearchResult, ResearchSource


_TIMEOUT = 12
_MAX_BYTES = 1_500_000
_AGENT = "AminationResearch/1.0"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _safe_url(value):
    if not isinstance(value, str) or len(value) > 4096:
        return None
    try:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password:
            return None
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith(
            (".localhost", ".local", ".internal", ".test", ".invalid")
        ):
            return None
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host:
                return None
        else:
            if not address.is_global:
                return None
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            return None
        return parsed.geturl()
    except (ValueError, TypeError):
        return None


def _fetch(url, accept="application/json"):
    request = Request(
        url,
        headers={"User-Agent": _AGENT, "Accept": accept},
        method="GET",
    )
    try:
        with urlopen(request, timeout=_TIMEOUT) as response:
            payload = response.read(_MAX_BYTES + 1)
    except (HTTPError, URLError, TimeoutError, socket.timeout, OSError) as exc:
        raise ResearchProviderUnavailable(
            f"Public search endpoint unavailable ({type(exc).__name__})."
        ) from exc
    if len(payload) > _MAX_BYTES:
        raise ResearchProviderError("Search response exceeded the size limit.")
    return payload


def _json(url):
    try:
        value = json.loads(_fetch(url).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ResearchProviderError("Search endpoint returned invalid JSON.") from exc
    if not isinstance(value, dict):
        raise ResearchProviderError("Search endpoint returned an invalid response.")
    return value


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        value = " ".join(data.split())
        if value:
            self.parts.append(value)


def _plain(value, limit=700):
    if not isinstance(value, str):
        return ""
    parser = _Text()
    try:
        parser.feed(value)
        parser.close()
    except Exception:
        return ""
    return re.sub(r"\s+", " ", html.unescape(" ".join(parser.parts))).strip()[:limit]


class _DuckParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.active = None
        self.capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "a" and "result__a" in classes:
            href = attrs.get("href", "")
            redirect = parse_qs(urlparse(href).query).get("uddg")
            if redirect:
                href = redirect[0]
            self.active = {"url": href, "title": ""}
            self.capture = "title"
        elif self.active is not None and "result__snippet" in classes:
            self.capture = "snippet"
            self.active.setdefault("snippet", "")

    def handle_data(self, data):
        if self.active is not None and self.capture:
            self.active[self.capture] += (" " if self.active[self.capture] else "") + data.strip()

    def handle_endtag(self, tag):
        if tag == "a" and self.active is not None and self.capture == "title":
            self.capture = None
        if tag == "div" and self.active is not None and self.capture == "snippet":
            self.items.append(self.active)
            self.active = None
            self.capture = None


class DuckDuckGoResearchProvider(ResearchProvider):
    """DuckDuckGo public HTML search; unofficial and subject to rate limits."""

    def research(self, request):
        url = "https://html.duckduckgo.com/html/?" + urlencode({"q": request.query})
        parser = _DuckParser()
        parser.feed(_fetch(url, "text/html").decode("utf-8", errors="replace"))
        sources, findings = [], []
        for item in parser.items[:8]:
            link = _safe_url(item.get("url"))
            title = _plain(item.get("title"), 240)
            excerpt = _plain(item.get("snippet"), 700)
            if not link or not title:
                continue
            sources.append(ResearchSource(
                title=title, url=link,
                publisher=urlparse(link).hostname or "DuckDuckGo",
                retrieved_at=_now(),
            ))
            if excerpt:
                findings.append(ResearchFinding(
                    statement=excerpt,
                    significance="Search-result excerpt; verify against the original page.",
                    source_url=link,
                ))
        return ResearchResult(
            business_id=request.business_id, query=request.query,
            summary=f"DuckDuckGo returned {len(sources)} usable web result(s).",
            findings=tuple(findings), sources=tuple(sources),
            limitations=("DuckDuckGo HTML is an unofficial interface and may rate-limit or change format.",),
        )


class WikipediaResearchProvider(ResearchProvider):
    """Wikipedia API for encyclopedic background, not breaking news."""

    def research(self, request):
        params = urlencode({
            "action": "query", "list": "search", "srsearch": request.query,
            "format": "json", "utf8": "1", "srlimit": "6",
        })
        data = _json("https://en.wikipedia.org/w/api.php?" + params)
        rows = data.get("query", {}).get("search", [])
        sources, findings = [], []
        if not isinstance(rows, list):
            rows = []
        for row in rows[:6]:
            if not isinstance(row, dict):
                continue
            title = _plain(row.get("title"), 240)
            excerpt = _plain(row.get("snippet"), 700)
            if not title:
                continue
            link = _safe_url(
                "https://en.wikipedia.org/wiki/" +
                quote(title.replace(" ", "_"), safe="()_")
            )
            if not link:
                continue
            sources.append(ResearchSource(
                title=title, url=link, publisher="Wikipedia", retrieved_at=_now()
            ))
            if excerpt:
                findings.append(ResearchFinding(
                    statement=excerpt,
                    significance="Encyclopedic background; check article references and revision history.",
                    source_url=link,
                ))
        return ResearchResult(
            business_id=request.business_id, query=request.query,
            summary=f"Wikipedia returned {len(sources)} background article(s).",
            findings=tuple(findings), sources=tuple(sources),
            limitations=("Wikipedia is a secondary reference and may be incomplete or outdated.",),
        )


class GDELTResearchProvider(ResearchProvider):
    """GDELT public news-document search."""

    def research(self, request):
        params = urlencode({
            "query": request.query, "mode": "ArtList", "format": "json",
            "maxrecords": "10", "sort": "DateDesc",
        })
        data = _json("https://api.gdeltproject.org/api/v2/doc/doc?" + params)
        rows = data.get("articles", [])
        sources, findings = [], []
        if not isinstance(rows, list):
            rows = []
        for row in rows[:10]:
            if not isinstance(row, dict):
                continue
            link = _safe_url(row.get("url"))
            title = _plain(row.get("title"), 300)
            if not link or not title:
                continue
            publisher = _plain(row.get("domain") or urlparse(link).hostname, 160)
            sources.append(ResearchSource(
                title=title, url=link,
                publisher=publisher or "GDELT-indexed publisher",
                retrieved_at=_now(),
            ))
            findings.append(ResearchFinding(
                statement=title,
                significance="News headline indexed by GDELT; headline alone does not verify the reported event.",
                source_url=link,
            ))
        return ResearchResult(
            business_id=request.business_id, query=request.query,
            summary=f"GDELT returned {len(sources)} news article record(s).",
            findings=tuple(findings), sources=tuple(sources),
            limitations=("Check article dates, context and claims at the original publisher.",),
        )


class HackerNewsResearchProvider(ResearchProvider):
    """Hacker News discussion search via the public Algolia API."""

    def research(self, request):
        params = urlencode({
            "query": request.query, "tags": "story", "hitsPerPage": "8"
        })
        data = _json("https://hn.algolia.com/api/v1/search?" + params)
        rows = data.get("hits", [])
        sources, findings = [], []
        if not isinstance(rows, list):
            rows = []
        for row in rows[:8]:
            if not isinstance(row, dict):
                continue
            title = _plain(row.get("title") or row.get("story_title"), 240)
            object_id = str(row.get("objectID") or "").strip()
            link = _safe_url(row.get("url"))
            if not link and object_id.isdigit():
                link = f"https://news.ycombinator.com/item?id={object_id}"
            if not title or not link:
                continue
            sources.append(ResearchSource(
                title=title, url=link, publisher="Hacker News", retrieved_at=_now()
            ))
            body = _plain(row.get("story_text"), 500)
            findings.append(ResearchFinding(
                statement=body or title,
                significance="Community-submitted technology discussion, not authoritative verification.",
                source_url=link,
            ))
        return ResearchResult(
            business_id=request.business_id, query=request.query,
            summary=f"Hacker News returned {len(sources)} discussion result(s).",
            findings=tuple(findings), sources=tuple(sources),
            limitations=("Hacker News content is user-submitted and should not be treated as authoritative fact.",),
        )
