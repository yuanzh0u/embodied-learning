"""URL index stage: fan out per-company web searches and store every result
URL as a provenance-bearing record (shared per-query snapshot).

The company roster (discover + collect) says *who* exists; this stage builds
the verifiable URL index — one search per company, all result URLs deduped
and classified into the 18 source families.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from embodied_learning import atomicio
from embodied_learning.config import INDUSTRY_INDEX_COMPANIES, INDUSTRY_INDEX_RESULTS_PER_COMPANY
from embodied_learning.industry import tools
from embodied_learning.industry.adapters.http_source import make_source_id
from embodied_learning.industry.runfiles import read_json, read_jsonl, record_stage, update_source_status, write_jsonl
from embodied_learning.industry.sources import SOURCE_SPECS



_DOMAIN_OVERRIDES: dict[str, str] = {
    "github.com": "github",
    "arxiv.org": "arxiv",
    "huggingface.co": "huggingface",
    "patents.google.com": "patents",
    "crunchbase.com": "crunchbase",
    "sec.gov": "sec_edgar",
    "itjuzi.com": "cn_registry",
    "qcc.com": "cn_registry",
    "tianyancha.com": "cn_registry",
    "youtube.com": "video_demos",
    "bilibili.com": "video_demos",
    "reddit.com": "community_social",
    "news.ycombinator.com": "community_social",
    "x.com": "community_social",
    "twitter.com": "community_social",
    "wikipedia.org": "public_knowledge",
    "wikidata.org": "public_knowledge",
    "icra2026.org": "conferences_awards",
    "corl.org": "conferences_awards",
    "ces.tech": "conferences_awards",
}


def _host(url: str) -> str:
    return urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")


def family_for_url(url: str) -> str:
    host = _host(url)
    if not host:
        return "industry_media"
    for domain, family in _DOMAIN_OVERRIDES.items():
        if host == domain or host.endswith("." + domain):
            return family
    for family, spec in SOURCE_SPECS.items():
        for base in spec.base_urls:
            base_host = _host(base)
            if base_host and (host == base_host or host.endswith("." + base_host)):
                return family
    if host.endswith(".gov") or ".gov." in host:
        return "gov_policy"
    return "industry_media"

def _record_for_result(
    company: dict[str, Any],
    query: str,
    result: dict[str, Any],
    snapshot_path: str,
    snapshot_sha: str,
    retrieved_at: str,
) -> dict[str, Any] | None:
    url = str(result.get("url") or "").strip()
    title = str(result.get("title") or "").strip()
    if not url or not title:
        return None
    family = family_for_url(url)
    published = str(result.get("date") or result.get("published_at") or "")[:10]
    return {
        "source_id": make_source_id(family, url, published),
        "family": family,
        "url": url,
        "title": title,
        "tier": SOURCE_SPECS[family].tier,
        "kind": "search-result",
        "published_at": published,
        "retrieved_at": retrieved_at,
        "snapshot_path": snapshot_path,
        "snapshot_sha256": snapshot_sha,
        "content_type": "application/json",
        "via": "dmx-tool-search",
        "payload": {
            "index_only": True,
            "query": query,
            "company_id": str(company.get("company_id") or ""),
            "company_name": str(company.get("canonical_name") or ""),
            "snippet": str(result.get("snippet") or ""),
            "summary": str(result.get("summary") or ""),
            "site_name": str(result.get("site_name") or ""),
        },
    }


def index_companies(
    run_dir: Path,
    *,
    limit: int | None = None,
    per_company: int | None = None,
    search_fn: Callable[[str, int, bool], list[dict[str, Any]]] | None = None,
    workers: int = 6,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    manifest = read_json(run_dir / "run.json", {})
    profile = str(manifest.get("profile") or "scoping")
    companies = [c for c in read_jsonl(run_dir / "companies.jsonl") if str(c.get("canonical_name") or "").strip()]
    cap = int(limit) if limit is not None else int(INDUSTRY_INDEX_COMPANIES.get(profile, 2500))
    companies = companies[:cap]
    count = int(per_company) if per_company is not None else int(INDUSTRY_INDEX_RESULTS_PER_COMPANY.get(profile, 10))
    search = search_fn or (lambda q, c, nc: tools.search(q, c, need_content=nc))
    snapshot_dir = run_dir / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    existing = read_jsonl(run_dir / "source-records.jsonl")
    by_id = {str(r.get("source_id") or ""): r for r in existing if r.get("source_id")}
    started = time.time()
    errors: list[str] = []

    def run_query(company: dict[str, Any]) -> tuple[dict[str, Any], str, list[dict[str, Any]], str, str, str] | None:
        name = str(company.get("canonical_name") or "").strip()
        query = f"{name} robot"
        try:
            results = search(query, count, False)
        except Exception as exc:  # noqa: BLE001
            return None
        raw = json.dumps({"query": query, "company": name, "results": results}, ensure_ascii=False)
        encoded = raw.encode("utf-8")
        sha = hashlib.sha256(encoded).hexdigest()
        rel = f"snapshots/{sha}.txt"
        target = run_dir / rel
        if not target.exists():
            atomicio.atomic_write_bytes(target, encoded)
        retrieved_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return company, query, results, rel, sha, retrieved_at

    new_records = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for item in pool.map(run_query, companies):
            if item is None:
                errors.append("query_failed")
                continue
            company, query, results, rel, sha, retrieved_at = item
            for result in results:
                rec = _record_for_result(company, query, result, rel, sha, retrieved_at)
                if rec and rec["source_id"] not in by_id:
                    by_id[rec["source_id"]] = rec
                    new_records += 1

    records = list(by_id.values())
    write_jsonl(run_dir / "source-records.jsonl", records)

    update_source_status(run_dir, records, families=list(SOURCE_SPECS))

    links = {str(r.get("url") or "") for r in records if r.get("url")}
    detail = {
        "companies_queried": len(companies),
        "per_company": count,
        "new_records": new_records,
        "records": len(records),
        "links": len(links),
        "errors": len(errors),
        "seconds": round(time.time() - started, 1),
    }
    (run_dir / ".stages").mkdir(parents=True, exist_ok=True)
    atomicio.atomic_write_text(run_dir / ".stages" / "index.done", json.dumps(detail, ensure_ascii=False))
    record_stage(run_dir, "index", True, detail)
    return detail


def run(args: argparse.Namespace) -> int:
    detail = index_companies(
        Path(args.run_dir),
        limit=getattr(args, "limit", None),
        per_company=getattr(args, "per_company", None),
    )
    print(json.dumps(detail, ensure_ascii=False, indent=2))
    return 0
