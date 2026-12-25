"""Academic and public-knowledge adapters: arxiv, academic_graph, public_knowledge."""

from __future__ import annotations

import json
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from embodied_learning.industry.adapters.http_source import record, urlencode_query
from embodied_learning.industry.adapters.web_agent import finish_collect
from embodied_learning.industry.models import CollectQuery
from embodied_learning.industry.sources import CollectContext, CollectResult

_ATOM = "{http://www.w3.org/2005/Atom}"
_COMPANY_WORDS = ("robot", "robotics", "ai", "inc", "ltd", "corp", "technologies", "automation")


def _terms(query: CollectQuery, cap: int = 2) -> list[str]:
    terms = [t for t in query.terms if t.strip()]
    return terms[:cap] or [query.topic]


def collect_arxiv(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records = []
    errors = []
    for term in _terms(query):
        url = urlencode_query(
            "https://export.arxiv.org/api/query",
            {"search_query": f'all:"{term}"', "start": 0, "max_results": min(query.limit, 20)},
        )
        try:
            raw = ctx.fetch_text(url, "arxiv", None)
        except Exception as exc:  # noqa: BLE001 - surface as explicit status
            errors.append(f"{term}: {exc}")
            continue
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            errors.append(f"{term}: invalid_atom ({exc})")
            continue
        for entry in root.findall(f"{_ATOM}entry")[: query.limit]:
            title = " ".join((entry.findtext(f"{_ATOM}title") or "").split())
            summary = " ".join((entry.findtext(f"{_ATOM}summary") or "").split())
            published = (entry.findtext(f"{_ATOM}published") or "")[:10]
            entry_id = entry.findtext(f"{_ATOM}id") or ""
            authors = [
                " ".join((a.findtext(f"{_ATOM}name") or "").split())
                for a in entry.findall(f"{_ATOM}author")
            ]
            if not entry_id:
                continue
            text = json.dumps(
                {"title": title, "summary": summary, "authors": authors,
                 "published": published, "url": entry_id},
                ensure_ascii=False, indent=2,
            )
            records.append(record(
                ctx, family="arxiv", url=entry_id, title=title, text=text,
                kind="paper", published_at=published, content_type="application/json",
                payload={"authors": authors, "categories": [c.attrib.get("term", "") for c in entry.findall(f"{_ATOM}category")]},
            ))
    if not records:
        return CollectResult("arxiv", status="unreachable", reason="no_arxiv_entries", errors=errors)
    return CollectResult("arxiv", status="partial" if errors else "ok", records=records,
                         reason="some_terms_failed" if errors else "", errors=errors)


def collect_academic_graph(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records = []
    errors = []
    for term in _terms(query):
        url = urlencode_query(
            "https://api.crossref.org/works",
            {"query": term, "rows": min(query.limit, 20),
             "select": "DOI,title,author,published,container-title,URL,abstract"},
        )
        try:
            data = ctx.fetch_json(url, "crossref", None)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{term}: {exc}")
            continue
        items = ((data or {}).get("message") or {}).get("items") or []
        for item in items[: query.limit]:
            doi = str(item.get("DOI") or "")
            title = " ".join(str((item.get("title") or [""])[0]).split())
            if not doi or not title:
                continue
            published = ""
            parts = ((item.get("published") or {}).get("date-parts") or [[]])[0]
            if parts:
                published = "-".join(str(p) for p in parts)
            text = json.dumps(item, ensure_ascii=False, indent=2)[:8000]
            records.append(record(
                ctx, family="academic_graph", url=str(item.get("URL") or f"https://doi.org/{doi}"),
                title=title, text=text, kind="paper", published_at=published,
                content_type="application/json",
                payload={"doi": doi, "container": ((item.get("container-title") or [""])[0])},
            ))
    if not records:
        return CollectResult("academic_graph", status="unreachable", reason="no_crossref_items", errors=errors)
    return CollectResult("academic_graph", status="partial" if errors else "ok", records=records,
                         reason="some_terms_failed" if errors else "", errors=errors)


def collect_public_knowledge(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records = []
    errors = []
    for term in _terms(query, cap=1):
        url = urlencode_query(
            "https://en.wikipedia.org/w/api.php",
            {"action": "query", "list": "search", "srsearch": term, "format": "json",
             "srlimit": min(query.limit, 20)},
        )
        try:
            data = ctx.fetch_json(url, "industry_site", None)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
            continue
        hits = ((data or {}).get("query") or {}).get("search") or []
        for hit in hits[: query.limit]:
            title = str(hit.get("title") or "")
            page_id = hit.get("pageid")
            if not title:
                continue
            snippet = str(hit.get("snippet") or "")
            payload: dict[str, Any] = {"pageid": page_id}
            if any(word in title.casefold() for word in _COMPANY_WORDS):
                payload["entity"] = {"name": title, "identifiers": {"wikidata": str(hit.get("pageid") or "")}}
            records.append(record(
                ctx, family="public_knowledge",
                url=f"https://en.wikipedia.org/?curid={page_id}",
                title=title, text=json.dumps(hit, ensure_ascii=False), kind="wiki",
                content_type="application/json", payload=payload,
            ))
    # Direct API is blocked on some hosts; degrade through the agent channel.
    return finish_collect(
        "public_knowledge", query, ctx, records, errors,
        hint="Wikipedia/Wikidata company baseline",
    )


ADAPTERS = {
    "arxiv": collect_arxiv,
    "academic_graph": collect_academic_graph,
    "public_knowledge": collect_public_knowledge,
}
