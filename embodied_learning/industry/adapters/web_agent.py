"""Degraded web-retrieval channel: WebSearch/WebFetch-backed agent search.

The host's direct network is restricted for several sources (YouTube, Wikipedia,
Google Patents, ...). The fallback asks the model capability layer for a strict
JSON list of URLs/snippets and stores each snippet as an explicit `agent-web`
snapshot — never pretending it is a full-page fetch.
"""

from __future__ import annotations

import json
from typing import Any

from embodied_learning.industry.adapters.http_source import record
from embodied_learning.industry.models import SourceRecord
from embodied_learning.industry.sources import CollectContext, CollectResult, CollectQuery


def agent_records(
    ctx: CollectContext,
    family: str,
    query_text: str,
    limit: int,
    *,
    tier_kind: str = "agent-excerpt",
    via: str = "agent-web",
) -> list[SourceRecord]:
    results = ctx.agent_search(query_text, family, limit)
    records: list[SourceRecord] = []
    for item in results[:limit]:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        if not url or not title:
            continue
        item_via = "dmx-tool-search" if (item.get("site_name") is not None or item.get("summary") is not None or item.get("date") is not None) else via
        item_kind = "search-result" if item_via == "dmx-tool-search" else tier_kind
        snippet = str(
            item.get("snippet") or item.get("summary") or item.get("content") or item.get("text") or ""
        ).strip()
        published = str(item.get("published_at") or item.get("date") or "")[:10]
        payload: dict[str, Any] = {
            "snippet": snippet,
            "agent_query": query_text,
            "agent_response": item,
        }
        entity = item.get("entity") or item.get("company")
        if isinstance(entity, dict):
            payload["entity"] = entity
        elif isinstance(entity, str) and entity.strip():
            payload["entity"] = {"name": entity.strip()}
        entities = item.get("entities")
        if isinstance(entities, list):
            payload["entities"] = [e for e in entities if isinstance(e, dict)]
        text = json.dumps(
            {
                "url": url,
                "title": title,
                "published_at": published,
                "snippet": snippet,
                "retrieved_via": item_via,
            },
            ensure_ascii=False,
            indent=2,
        )
        records.append(
            record(
                ctx,
                family=family,
                url=url,
                title=title,
                text=text,
                kind=item_kind,
                published_at=published,
                content_type="application/json",
                via=item_via,
                payload=payload,
            )
        )
    return records


def collect_via_agent(family: str, query: CollectQuery, ctx: CollectContext, *, hint: str = "") -> CollectResult:
    terms = list(query.terms) or [query.topic]
    joined = " / ".join(terms[:3])
    query_text = f"{query.topic}｜{hint or family}：{joined}"
    try:
        records = agent_records(ctx, family, query_text, query.limit)
        fallback = records[0].via if records else "agent-web"
    except Exception as exc:  # noqa: BLE001 - agent failure maps to an explicit status
        return CollectResult(
            family, status="unreachable",
            reason=f"agent_web_failed: {type(exc).__name__}: {str(exc)[:200]}",
            errors=[str(exc)[:200]], fallback="agent-web",
        )
    if not records:
        return CollectResult(family, status="unreachable", reason="agent_web_returned_zero_records", fallback=fallback)
    return CollectResult(family, status="ok", records=records, fallback=fallback)


def finish_collect(
    family: str,
    query: CollectQuery,
    ctx: CollectContext,
    records: list[SourceRecord],
    errors: list[str],
    *,
    hint: str = "",
    reason: str = "",
) -> CollectResult:
    """Shared adapter tail: agent fallback on empty, partial/ok otherwise."""
    if not records:
        result = collect_via_agent(family, query, ctx, hint=hint)
        if errors:
            result.errors.extend(errors)
        return result
    return CollectResult(
        family,
        status="partial" if errors else "ok",
        records=records,
        reason=reason or ("some_urls_failed" if errors else ""),
        errors=errors,
    )
