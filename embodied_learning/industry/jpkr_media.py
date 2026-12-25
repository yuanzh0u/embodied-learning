"""Japan / Korea robotics media channel (same contract as foreign_media.py).

Stores Markdown snapshots in `<kb>/media/jpkr/<sha>.md` + index.jsonl and
adds Tier C `industry_media` records with `kind="jpkr-media-article"`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from embodied_learning import atomicio
from embodied_learning.config import (
    INDUSTRY_JP_MEDIA, INDUSTRY_JP_TOPICS, INDUSTRY_JPKR_DAYS,
    INDUSTRY_JPKR_MIN_CONTENT_CHARS, INDUSTRY_JPKR_RESULTS_PER_QUERY,
    INDUSTRY_KR_MEDIA, INDUSTRY_KR_TOPICS, INDUSTRY_TOOL_PRICE_CNY,
)
from embodied_learning.industry import tools
from embodied_learning.industry.adapters.http_source import make_source_id
from embodied_learning.industry.sources import SOURCE_SPECS
from embodied_learning.industry.runfiles import (
    kb_root_for, persist_media_to_kb, read_jsonl, record_stage, update_source_status, write_jsonl,
)
from embodied_learning.industry.wechat import article_sections, article_to_markdown, clean_article_text


def _queries() -> list[tuple[str, str, str, str, str]]:
    out = []
    for name, domain in INDUSTRY_JP_MEDIA:
        for topic in INDUSTRY_JP_TOPICS:
            out.append(("jp", name, domain, topic, f"site:{domain} {topic}"))
    for name, domain in INDUSTRY_KR_MEDIA:
        for topic in INDUSTRY_KR_TOPICS:
            out.append(("kr", name, domain, topic, f"site:{domain} {topic}"))
    return out


def estimate_cost() -> dict[str, Any]:
    qs = _queries()
    return {"outlets": len(INDUSTRY_JP_MEDIA) + len(INDUSTRY_KR_MEDIA), "queries": len(qs),
            "price_per_call_cny": INDUSTRY_TOOL_PRICE_CNY,
            "max_search_cost_cny": round(len(qs) * INDUSTRY_TOOL_PRICE_CNY, 4)}


def collect_jpkr_media(
    run_dir: Path,
    *,
    kb_root: Path | None = None,
    days: int | None = None,
    per_query: int | None = None,
    dry_run: bool = False,
    search_fn: Callable[[str, int, bool], list[dict[str, Any]]] | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    kb = Path(kb_root).expanduser() if kb_root else kb_root_for(run_dir)
    days = INDUSTRY_JPKR_DAYS if days is None else int(days)
    per_query = INDUSTRY_JPKR_RESULTS_PER_QUERY if per_query is None else int(per_query)
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = (now - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    retrieved_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    search = search_fn or (lambda q, c, nc: tools.search(q, c, need_content=nc))
    queries = _queries()
    if dry_run:
        return {"dry_run": True, "queries": len(queries), "cutoff": cutoff, "estimate": estimate_cost()}

    def run_query(item: tuple[str, str, str, str, str]):
        region, name, domain, topic, query = item
        try:
            return region, name, domain, topic, query, search(query, per_query, True)
        except Exception:  # noqa: BLE001
            return region, name, domain, topic, query, []

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run_query, queries))

    by_id = {str(r.get("source_id") or ""): r for r in read_jsonl(run_dir / "source-records.jsonl") if r.get("source_id")}
    seen: set[str] = set()
    articles: list[dict[str, Any]] = []
    new_records = kb_new = skipped_old = skipped_short = 0
    snapshots_dir = run_dir / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    for region, name, domain, topic, query, items in results:
        for item in items or []:
            url = str(item.get("url") or "").split("#", 1)[0].strip()
            if domain not in url or url in seen:
                continue
            seen.add(url)
            published = str(item.get("date") or item.get("published_at") or "")[:10]
            if published and published < cutoff:
                skipped_old += 1
                continue
            content = str(item.get("content") or "")
            if len(content.strip()) < INDUSTRY_JPKR_MIN_CONTENT_CHARS:
                skipped_short += 1
                continue
            title = " ".join(str(item.get("title") or "").split()) or url
            body = clean_article_text(content)
            markdown = article_to_markdown(
                title=title, account=name, url=url, published_at=published,
                retrieved_at=retrieved_at, query=query, content=content, body=body,
            )
            raw = markdown.encode("utf-8")
            sha = hashlib.sha256(raw).hexdigest()
            rel = f"snapshots/{sha}.md"
            if not (run_dir / rel).exists():
                atomicio.atomic_write_bytes(run_dir / rel, raw)
            sections = article_sections(body)
            meta = {"title": title, "outlet": name, "domain": domain, "region": region,
                    "topic": topic, "published_at": published, "retrieved_at": retrieved_at, "content_chars": len(content)}
            if persist_media_to_kb(kb, subdir="jpkr", lock_name="media-jpkr-index", url=url, sha=sha, markdown=markdown, meta=meta):
                kb_new += 1
            source_id = make_source_id("industry_media", url, published)
            if source_id not in by_id:
                by_id[source_id] = {
                    "source_id": source_id, "family": "industry_media", "url": url, "title": title,
                    "tier": SOURCE_SPECS["industry_media"].tier, "kind": "jpkr-media-article",
                    "published_at": published, "retrieved_at": retrieved_at,
                    "snapshot_path": rel, "snapshot_sha256": sha,
                    "content_type": "text/markdown", "via": "dmx-tool-search",
                    "payload": {"outlet": name, "domain": domain, "region": region, "topic": topic,
                                "query": query, "sections": sections[:20], "content_chars": len(content),
                                "snapshot_format": "markdown"},
                }
                new_records += 1
            articles.append({"title": title, "outlet": name, "region": region, "published_at": published,
                             "url": url, "content_chars": len(content), "sha256": sha})

    write_jsonl(run_dir / "source-records.jsonl", list(by_id.values()))
    update_source_status(run_dir, list(by_id.values()), family="industry_media", mark_ok=True)
    articles.sort(key=lambda a: a["published_at"], reverse=True)
    detail = {
        "queries": len(queries), "cutoff": cutoff, "articles": len(articles), "new_records": new_records,
        "kb_new": kb_new, "skipped_old": skipped_old, "skipped_short": skipped_short,
        "search_cost_cny": round(len(queries) * INDUSTRY_TOOL_PRICE_CNY, 4),
        "media_store": str(kb / "media" / "jpkr"),
    }
    (run_dir / ".stages").mkdir(parents=True, exist_ok=True)
    atomicio.atomic_write_text(run_dir / ".stages" / "jpkr_media.done", json.dumps(detail, ensure_ascii=False))
    atomicio.atomic_write_json(run_dir / "jpkr-media-summary.json", {**detail, "top_articles": articles[:50]})
    record_stage(run_dir, "jpkr_media", True, detail)
    return detail


def run(args: argparse.Namespace) -> int:
    detail = collect_jpkr_media(
        Path(args.run_dir),
        kb_root=Path(args.kb_root).expanduser() if getattr(args, "kb_root", None) else None,
        days=getattr(args, "days", None),
        per_query=getattr(args, "per_query", None),
        dry_run=bool(getattr(args, "dry_run", False)),
    )
    print(json.dumps(detail, ensure_ascii=False, indent=2))
    return 0
