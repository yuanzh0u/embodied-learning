"""WeChat official-account media channel.

WeChat exposes no public article-search API. This module queries the gateway
search tool with `site:mp.weixin.qq.com <account> <topic>`, converts the
returned article body into Markdown with frontmatter, and persists it twice:

- per-run snapshot: ``<run>/snapshots/<sha>.md`` (audited by check-bundle)
- shared KB media store: ``<kb>/media/wechat/<sha>.md`` + ``index.jsonl``
  (deduplicated by URL so later runs reuse instead of re-accumulating)

Records enter the run as family ``industry_media`` (Tier C media evidence).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from embodied_learning import atomicio
from embodied_learning.config import (
    INDUSTRY_TOOL_PRICE_CNY,
    INDUSTRY_WECHAT_ACCOUNTS,
    INDUSTRY_WECHAT_DAYS,
    INDUSTRY_WECHAT_MIN_CONTENT_CHARS,
    INDUSTRY_WECHAT_RESULTS_PER_QUERY,
    INDUSTRY_WECHAT_SITE,
    INDUSTRY_WECHAT_TOPICS,
)
from embodied_learning.industry import tools
from embodied_learning.industry.adapters.http_source import make_source_id
from embodied_learning.industry.runfiles import (
    kb_root_for, persist_media_to_kb, read_jsonl, record_stage, update_source_status, write_jsonl,
)
from embodied_learning.industry.sources import SOURCE_SPECS

_TAG_RE = re.compile(r"<[^>]+>")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")


def clean_article_text(content: str) -> str:
    """Normalize gateway article text into clean Markdown-ish body."""

    text = str(content or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            lines.append(stripped)
        elif lines and lines[-1] != "":
            lines.append("")
    return "\n".join(lines).strip()


def article_sections(body: str) -> list[str]:
    return [m.group(2).strip() for m in (_HEADING_RE.match(line) for line in body.splitlines()) if m]


def article_to_markdown(
    *, title: str, account: str, url: str, published_at: str, retrieved_at: str,
    query: str, content: str, body: str | None = None,
) -> str:
    """Render one article as Markdown with YAML-style frontmatter."""

    body = clean_article_text(content) if body is None else body
    safe_title = title.replace('"', "'")
    front = [
        "---",
        f'title: "{safe_title}"',
        f'account: "{account}"',
        f'url: "{url}"',
        f'published_at: "{published_at}"',
        f'retrieved_at: "{retrieved_at}"',
        f'query: "{query}"',
        "source_family: industry_media",
        "source_tier: C",
        "via: dmx-tool-search",
        "---",
        "",
        f"# {title}",
        "",
    ]
    return "\n".join(front) + body + "\n"


def estimate_cost(accounts: list[str] | None = None, topics: list[str] | None = None) -> dict[str, Any]:
    accounts = accounts or list(INDUSTRY_WECHAT_ACCOUNTS)
    topics = topics or list(INDUSTRY_WECHAT_TOPICS)
    queries = len(accounts) * len(topics)
    return {
        "accounts": len(accounts),
        "topics": len(topics),
        "queries": queries,
        "price_per_call_cny": INDUSTRY_TOOL_PRICE_CNY,
        "max_search_cost_cny": round(queries * INDUSTRY_TOOL_PRICE_CNY, 4),
        "note": "search with need_content=true returns article body in one call; "
                "failed/empty calls are not billed",
    }


def collect_wechat_media(
    run_dir: Path,
    *,
    kb_root: Path | None = None,
    accounts: list[str] | None = None,
    topics: list[str] | None = None,
    days: int | None = None,
    per_query: int | None = None,
    dry_run: bool = False,
    search_fn: Callable[[str, int, bool], list[dict[str, Any]]] | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    kb = Path(kb_root).expanduser() if kb_root else kb_root_for(run_dir)
    accounts = accounts or list(INDUSTRY_WECHAT_ACCOUNTS)
    topics = topics or list(INDUSTRY_WECHAT_TOPICS)
    days = INDUSTRY_WECHAT_DAYS if days is None else int(days)
    per_query = INDUSTRY_WECHAT_RESULTS_PER_QUERY if per_query is None else int(per_query)
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = (now - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    retrieved_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    search = search_fn or (lambda q, c, nc: tools.search(q, c, need_content=nc))

    queries = [(account, topic, f"{INDUSTRY_WECHAT_SITE} {account} {topic}") for account in accounts for topic in topics]
    if dry_run:
        return {"dry_run": True, "queries": len(queries), "cutoff": cutoff, "estimate": estimate_cost(accounts, topics)}

    def run_query(item: tuple[str, str, str]) -> tuple[str, str, str, list[dict[str, Any]]]:
        account, topic, query = item
        try:
            return account, topic, query, search(query, per_query, True)
        except Exception:  # noqa: BLE001 - one query failure must not stop the sweep
            return account, topic, query, []

    results: list[tuple[str, str, str, list[dict[str, Any]]]] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run_query, queries))

    existing_records = read_jsonl(run_dir / "source-records.jsonl")
    by_id = {str(r.get("source_id") or ""): r for r in existing_records if r.get("source_id")}
    seen_urls: set[str] = set()
    new_records = 0
    skipped_old = 0
    skipped_short = 0
    kb_new = 0
    articles: list[dict[str, Any]] = []
    snapshots_dir = run_dir / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)

    for account, topic, query, items in results:
        for item in items or []:
            url = str(item.get("url") or "").split("#", 1)[0].strip()
            if "mp.weixin.qq.com" not in url or url in seen_urls:
                continue
            seen_urls.add(url)
            published = str(item.get("date") or item.get("published_at") or "")[:10]
            if published and published < cutoff:
                skipped_old += 1
                continue
            content = str(item.get("content") or "")
            if len(content.strip()) < INDUSTRY_WECHAT_MIN_CONTENT_CHARS:
                skipped_short += 1
                continue
            title = " ".join(str(item.get("title") or "").split()) or url
            body = clean_article_text(content)
            markdown = article_to_markdown(
                title=title, account=account, url=url, published_at=published,
                retrieved_at=retrieved_at, query=query, content=content, body=body,
            )
            raw = markdown.encode("utf-8")
            sha = hashlib.sha256(raw).hexdigest()
            rel = f"snapshots/{sha}.md"
            if not (run_dir / rel).exists():
                atomicio.atomic_write_bytes(run_dir / rel, raw)
            sections = article_sections(body)
            meta = {
                "title": title, "account": account, "topic": topic, "published_at": published,
                "retrieved_at": retrieved_at, "content_chars": len(content),
            }
            if persist_media_to_kb(kb, subdir="wechat", lock_name="media-wechat-index", url=url, sha=sha, markdown=markdown, meta=meta):
                kb_new += 1
            source_id = make_source_id("industry_media", url, published)
            if source_id not in by_id:
                by_id[source_id] = {
                    "source_id": source_id,
                    "family": "industry_media",
                    "url": url,
                    "title": title,
                    "tier": SOURCE_SPECS["industry_media"].tier,
                    "kind": "wechat-article",
                    "published_at": published,
                    "retrieved_at": retrieved_at,
                    "snapshot_path": rel,
                    "snapshot_sha256": sha,
                    "content_type": "text/markdown",
                    "via": "dmx-tool-search",
                    "payload": {
                        "account": account, "topic": topic, "query": query,
                        "sections": sections[:20], "content_chars": len(content),
                        "snapshot_format": "markdown",
                    },
                }
                new_records += 1
            articles.append({
                "title": title, "account": account, "published_at": published, "url": url,
                "content_chars": len(content), "sha256": sha,
            })

    write_jsonl(run_dir / "source-records.jsonl", list(by_id.values()))
    update_source_status(run_dir, list(by_id.values()), family="industry_media", mark_ok=True)

    articles.sort(key=lambda a: a["published_at"], reverse=True)
    detail = {
        "queries": len(queries),
        "cutoff": cutoff,
        "articles": len(articles),
        "new_records": new_records,
        "kb_new": kb_new,
        "skipped_old": skipped_old,
        "skipped_short": skipped_short,
        "search_cost_cny": round(len(queries) * INDUSTRY_TOOL_PRICE_CNY, 4),
        "media_store": str(kb / "media" / "wechat"),
    }
    (run_dir / ".stages").mkdir(parents=True, exist_ok=True)
    atomicio.atomic_write_text(run_dir / ".stages" / "wechat_media.done", json.dumps(detail, ensure_ascii=False))
    atomicio.atomic_write_json(run_dir / "wechat-media-summary.json", {**detail, "top_articles": articles[:50]})
    record_stage(run_dir, "wechat_media", True, detail)
    return detail


def run(args: argparse.Namespace) -> int:
    detail = collect_wechat_media(
        Path(args.run_dir),
        kb_root=Path(args.kb_root).expanduser() if getattr(args, "kb_root", None) else None,
        accounts=list(args.account or []) or None,
        topics=list(args.topic or []) or None,
        days=getattr(args, "days", None),
        per_query=getattr(args, "per_query", None),
        dry_run=bool(getattr(args, "dry_run", False)),
    )
    print(json.dumps(detail, ensure_ascii=False, indent=2))
    return 0
