"""Small stdlib helpers shared by source adapters: HTML→text, RSS parsing,
record construction and snapshot writing through the injected context."""

from __future__ import annotations

import hashlib
import html.parser
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from embodied_learning.industry.models import SourceRecord
from embodied_learning.industry.sources import CollectContext, spec_for


class FetchError(RuntimeError):
    """A source fetch failed in a way that maps to an explicit status."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # blocked | needs_key | unreachable


class _TextExtractor(html.parser.HTMLParser):
    _SKIP = {"script", "style", "noscript", "svg", "template"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4", "br", "tr", "section", "article"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)

    def text(self) -> str:
        joined = "".join(self.parts)
        lines = [" ".join(line.split()) for line in joined.splitlines()]
        return "\n".join(line for line in lines if line)


def html_to_text(raw: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(raw or "")
        parser.close()
    except Exception:  # malformed markup should still yield whatever parsed
        pass
    return parser.text()


def extract_title(raw: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", raw or "", re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return " ".join(re.sub(r"<[^>]+>", " ", match.group(1)).split())


def make_source_id(family: str, url: str, published_at: str = "") -> str:
    digest = hashlib.sha256(f"{family}\n{url}\n{published_at}".encode("utf-8")).hexdigest()
    return f"sr-{digest[:12]}"


def record(
    ctx: CollectContext,
    *,
    family: str,
    url: str,
    title: str,
    text: str,
    kind: str = "page",
    published_at: str = "",
    content_type: str = "text/plain",
    via: str = "direct",
    payload: dict[str, Any] | None = None,
) -> SourceRecord:
    spec = spec_for(family)
    snapshot_path, sha = ctx.save_snapshot(
        text,
        "txt",
        {
            "family": family,
            "url": url,
            "title": title,
            "retrieved_at": ctx.now(),
            "via": via,
            "content_type": content_type,
        },
    )
    return SourceRecord(
        source_id=make_source_id(family, url, published_at),
        family=family,
        url=url,
        title=title,
        tier=spec.tier,
        kind=kind,
        published_at=published_at,
        retrieved_at=ctx.now(),
        snapshot_path=snapshot_path,
        snapshot_sha256=sha,
        content_type=content_type,
        via=via,
        payload=dict(payload or {}),
    )


def parse_rss_items(raw: str, limit: int) -> list[dict[str, str]]:
    """Extract {title, link, published, summary} from RSS 2.0 or Atom."""

    try:
        root = ET.fromstring((raw or "").strip())
    except ET.ParseError:
        return []
    items: list[dict[str, str]] = []

    def text_of(node: ET.Element, names: tuple[str, ...]) -> str:
        for name in names:
            for child in node:
                local = child.tag.rsplit("}", 1)[-1]
                if local.casefold() == name:
                    return " ".join((child.text or "").split())
        return ""

    nodes = []
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] in {"item", "entry"}:
            nodes.append(elem)
    for node in nodes[:limit]:
        link = text_of(node, ("link",))
        if not link:
            for child in node:
                if child.tag.rsplit("}", 1)[-1] == "link":
                    link = child.attrib.get("href", "")
                    if link:
                        break
        title = text_of(node, ("title",))
        if title or link:
            items.append({
                "title": title,
                "link": link,
                "published": text_of(node, ("pubdate", "published", "updated")),
                "summary": text_of(node, ("description", "summary", "content"))[:600],
            })
    return items


def matches_terms(text: str, terms: tuple[str, ...]) -> bool:
    haystack = (text or "").casefold()
    return any(term.casefold() in haystack for term in terms if term)


def page_text(ctx: CollectContext, url: str, group: str, headers: dict[str, str] | None = None) -> tuple[str, str]:
    """Fetch a page and return (text, via). Uses the tool fetch channel when direct fails."""

    if ctx.fetch_page is not None:
        return ctx.fetch_page(url, group, headers)
    return ctx.fetch_text(url, group, headers), "direct"


def urlencode_query(base: str, params: dict[str, Any]) -> str:
    return base + ("&" if "?" in base else "?") + urllib.parse.urlencode(params)


def host_key(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.lower()
