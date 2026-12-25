"""Discovery stage: fan out web searches + Wikipedia categories to expand the
company candidate pool before collection.

Single-round adapters only surface a few dozen records; directory/list pages
and category listings are where the industry roster comes from. Discovery
writes `discovered-companies.jsonl` (consumed by registry) and
`discovery-pages.jsonl` (pages with snapshots for provenance).
"""

from __future__ import annotations

import argparse
import json
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
import urllib.request
from pathlib import Path
from typing import Any, Callable

from embodied_learning import atomicio, ratelimit
from embodied_learning.config import INDUSTRY_DISCOVERY_PAGES, INDUSTRY_DISCOVERY_QUERIES
from embodied_learning.harness import claude, prompt
from embodied_learning.industry import tools
from embodied_learning.industry.runfiles import kb_root_for, read_json, record_stage, write_jsonl
from embodied_learning.industry.taxonomy import classify_segments

_WIKI_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("Robotics companies", ""),
    ("Robotics companies of the United States", "United States"),
    ("Robotics companies of China", "China"),
    ("Robotics companies of Japan", "Japan"),
    ("Robotics companies of Germany", "Germany"),
    ("Robotics companies of South Korea", "South Korea"),
    ("Robotics companies of the United Kingdom", "United Kingdom"),
    ("Robotics companies of Canada", "Canada"),
    ("Robotics companies of France", "France"),
    ("Robotics companies of Switzerland", "Switzerland"),
    ("Robotics companies of Israel", "Israel"),
    ("Robotics companies of Norway", "Norway"),
    ("Robotics companies of Sweden", "Sweden"),
    ("Robotics companies of the Netherlands", "Netherlands"),
    ("Robotics companies of Spain", "Spain"),
    ("Robotics companies of Italy", "Italy"),
    ("Robotics companies of Australia", "Australia"),
    ("Robotics companies of India", "India"),
    ("Robotics companies of Singapore", "Singapore"),
    ("Automation companies", ""),
    ("Artificial intelligence companies", ""),
    ("Drone companies", ""),
    ("Self-driving car companies", ""),
)

_QUERY_TEMPLATES: tuple[str, ...] = (
    "{term} companies list",
    "{term} startups funding",
    "{term} company directory",
    "{term} 公司 名单",
    "{term} 企业 融资",
    "{term} 厂商",
)



def _build_queries(plan: dict[str, Any], profile: str) -> list[str]:
    terms = [str(t) for t in (plan.get("terms") or []) if str(t).strip()]
    topic = str(plan.get("topic") or "").strip()
    base = [topic] if topic else terms[:2]
    queries: list[str] = []
    for term in base:
        for template in _QUERY_TEMPLATES:
            queries.append(template.format(term=term))
    cap = INDUSTRY_DISCOVERY_QUERIES.get(profile, 8)
    return queries[:cap]


def _wiki_members(category: str) -> list[dict[str, Any]]:
    url = (
        "https://en.wikipedia.org/w/api.php?action=query&list=categorymembers"
        f"&cmtitle={urllib.parse.quote('Category:' + category)}&cmlimit=500"
        "&cmtype=page%7Csubcat&format=json"
    )
    request = urllib.request.Request(url, headers={"User-Agent": "embodied-learning-industry-intel/0.1"})
    try:
        with ratelimit.gated_urlopen(request, group="wikipedia", timeout=20) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001 - a blocked category is skipped, others continue
        return []
    return [m for m in ((data.get("query") or {}).get("categorymembers") or []) if isinstance(m, dict)]


def _wiki_candidates() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    queue: list[tuple[str, str, int]] = [(cat, country, 0) for cat, country in _WIKI_CATEGORIES]
    subcat_budget = 40
    while queue:
        category, country, depth = queue.pop(0)
        for member in _wiki_members(category):
            title = str(member.get("title") or "").strip()
            ns = int(member.get("ns") or 0)
            if not title:
                continue
            if ns == 14:
                if depth == 0 and subcat_budget > 0 and title.startswith(("Category:", "Robotics", "Automation", "Artificial", "Drone", "Self-driving")):
                    subcat_budget -= 1
                    queue.append((title.replace("Category:", ""), country, 1))
                continue
            if ns != 0 or title.startswith(("List of", "Timeline", "Index of")) or title in seen:
                continue
            seen.add(title)
            out.append({
                "name": title,
                "name_zh": "",
                "website": "",
                "domains": [],
                "country": country,
                "aliases": [],
                "chain_segments": classify_segments(title),
                "identifiers": {"wikidata": ""},
                "seed_sources": [f"wiki:{category}"],
                "seed_url": f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}",
                "confidence": "reported",
            })
    return out


def _wikidata_candidates() -> list[dict[str, Any]]:
    """Companies in robotics/automation/AI industries, from Wikidata SPARQL."""

    queries = (
        """SELECT ?item ?itemLabel ?site ?countryLabel WHERE {
  ?item wdt:P452 ?ind . VALUES ?ind { wd:Q170978 wd:Q11660 wd:Q2539 wd:Q30642 wd:Q11661 }
  OPTIONAL { ?item wdt:P856 ?site }
  OPTIONAL { ?item wdt:P17 ?country }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,zh". }
} LIMIT 4000""",
    )
    out: list[dict[str, Any]] = []
    seen_qids: set[str] = set()
    for query in queries:
        url = "https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(query)
        request = urllib.request.Request(
            url, headers={"User-Agent": "embodied-learning-industry-intel/0.1 (research)"},
        )
        try:
            with ratelimit.gated_urlopen(request, group="wikidata", timeout=45) as response:
                data = json.loads(response.read().decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001 - Wikidata is optional; try the next query
            continue
        for row in ((data.get("results") or {}).get("bindings") or []):
            name = str((row.get("itemLabel") or {}).get("value") or "").strip()
            qid = str((row.get("item") or {}).get("value") or "").rsplit("/", 1)[-1]
            if not name or not qid.startswith("Q") or qid in seen_qids:
                continue
            seen_qids.add(qid)
            site = str((row.get("site") or {}).get("value") or "")
            country = str((row.get("countryLabel") or {}).get("value") or "")
            out.append({
                "name": name,
                "name_zh": "",
                "website": site,
                "domains": [site],
                "country": country,
                "aliases": [],
                "chain_segments": classify_segments(name),
                "identifiers": {"wikidata": qid},
                "seed_sources": [f"wikidata:{qid}"],
                "seed_url": site or f"https://www.wikidata.org/wiki/{qid}",
                "confidence": "reported",
            })
    return out


def _extract_from_pages(
    pages: list[dict[str, Any]],
    *,
    extractor: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
    kb_root: Path | None = None,
) -> list[dict[str, Any]]:
    if extractor is None:
        def extractor(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
            text = claude.complete(
                prompt.build_industry_discovery_prompt(batch),
                timeout_s=300.0,
                cwd=str(kb_root) if kb_root else None,
                label="industry-discover",
            ).stdout
            return prompt.read_industry_discovery_output(text)

    companies: list[dict[str, Any]] = []
    batch_size = 4
    batches = [pages[start : start + batch_size] for start in range(0, len(pages), batch_size)]

    def run_batch(batch: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        try:
            return batch, extractor(batch)
        except Exception:  # noqa: BLE001 - keep other batches
            return batch, []

    results: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
    if batches:
        with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
            results = list(pool.map(run_batch, batches))
    for batch, items in results:
        for item in items:
            if not isinstance(item, dict):
                continue
            name = " ".join(str(item.get("name") or "").split())
            if not name:
                continue
            companies.append({
                "name": name,
                "name_zh": str(item.get("name_zh") or ""),
                "website": str(item.get("website") or ""),
                "domains": [str(item.get("website") or "")],
                "country": str(item.get("country") or ""),
                "aliases": [str(a) for a in (item.get("aliases") or []) if str(a)],
                "chain_segments": [
                    s for s in (item.get("chain_segments") or []) if isinstance(s, str)
                ] or classify_segments(name),
                "identifiers": {},
                "seed_sources": [str(p.get("url") or "") for p in batch][:3],
                "seed_url": str(item.get("website") or batch[0].get("url") or ""),
                "confidence": "reported",
            })
    return companies


def discover(
    run_dir: Path,
    *,
    profile: str | None = None,
    extractor: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
    search_fn: Callable[[str, int, bool], list[dict[str, Any]]] | None = None,
    wiki_fn: Callable[[], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    plan = read_json(run_dir / "source-plan.json", {})
    manifest = read_json(run_dir / "run.json", {})
    profile = profile or str(manifest.get("profile") or plan.get("profile") or "scoping")
    queries = _build_queries(plan, profile)
    search = search_fn or (lambda q, c, nc: tools.search(q, c, need_content=nc))
    pages: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    errors: list[str] = []
    for query in queries:
        try:
            results = search(query, 20, True)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{query}: {exc}")
            continue
        for item in results:
            url = str(item.get("url") or "")
            if not url or url in seen_urls:
                continue
            content = str(item.get("content") or "")
            if len(content) < 600:
                continue
            seen_urls.add(url)
            pages.append({
                "query": query,
                "title": str(item.get("title") or ""),
                "url": url,
                "date": str(item.get("date") or ""),
                "content": content,
            })
    page_cap = INDUSTRY_DISCOVERY_PAGES.get(profile, 16)
    pages = pages[:page_cap]
    kb_root = kb_root_for(run_dir)
    extracted = _extract_from_pages(pages, extractor=extractor, kb_root=kb_root)
    wiki = (wiki_fn or _wiki_candidates)()
    wikidata = _wikidata_candidates() if wiki_fn is None else []
    companies = extracted + wiki + wikidata
    write_jsonl(run_dir / "discovered-companies.jsonl", companies)
    write_jsonl(
        run_dir / "discovery-pages.jsonl",
        [{"query": p["query"], "title": p["title"], "url": p["url"], "date": p["date"],
          "content_chars": len(p["content"]), "content": p["content"][:6000]} for p in pages],
    )
    detail = {
        "queries": len(queries),
        "pages": len(pages),
        "extracted_companies": len(extracted),
        "wiki_companies": len(wiki),
        "wikidata_companies": len(wikidata),
        "errors": errors[:10],
    }
    (run_dir / ".stages").mkdir(parents=True, exist_ok=True)
    atomicio.atomic_write_text(run_dir / ".stages" / "discover.done", json.dumps(detail, ensure_ascii=False))
    record_stage(run_dir, "discover", True, detail)
    return detail


def run(args: argparse.Namespace) -> int:
    detail = discover(Path(args.run_dir))
    print(json.dumps(detail, ensure_ascii=False, indent=2))
    return 0
