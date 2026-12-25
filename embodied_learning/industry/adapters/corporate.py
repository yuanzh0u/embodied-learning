"""Corporate-source adapters: official_site, careers_ats, sec_edgar,
crunchbase, cn_registry."""

from __future__ import annotations

import json

from embodied_learning.config import INDUSTRY_COLLECT_TIMEOUT_S
from embodied_learning.industry.adapters.http_source import (
    extract_title, html_to_text, page_text, record, urlencode_query,
)
from embodied_learning.industry.adapters.web_agent import finish_collect
from embodied_learning.industry.models import CollectQuery
from embodied_learning.industry.sources import CollectContext, CollectResult
from embodied_learning.industry.taxonomy import normalize_domain

_SEC_UA = "embodied-learning industry-intel research (contact: research@example.org)"


def _entity_from_seed(seed: dict) -> dict:
    return {
        "name": str(seed.get("name") or ""),
        "name_zh": str(seed.get("name_zh") or ""),
        "website": str(seed.get("website") or ""),
        "domains": [str(seed.get("website") or "")],
        "country": str(seed.get("country") or ""),
        "aliases": list(seed.get("aliases") or []),
        "chain_segments": list(seed.get("chain_segments") or []),
        "identifiers": {
            k: str(v) for k, v in {
                "cik": seed.get("cik"), "ticker": seed.get("ticker"),
                "uscc": seed.get("uscc"), "wikidata": seed.get("wikidata"),
            }.items() if v
        },
    }


def _seed_targets(query: CollectQuery) -> list[tuple[dict, str]]:
    targets: list[tuple[dict, str]] = []
    for seed in query.seed_companies:
        website = str(seed.get("website") or "").strip()
        if website:
            targets.append((seed, website))
    for url in query.seed_urls:
        if url:
            targets.append(({}, url))
    seen: set[str] = set()
    unique = []
    for seed, url in targets:
        if url in seen:
            continue
        seen.add(url)
        unique.append((seed, url))
    return unique[: query.limit]


def collect_official_site(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records, errors = [], []
    targets = _seed_targets(query)
    for seed, url in targets:
        try:
            raw, via = page_text(ctx, url, "industry_site")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {exc}")
            continue
        text = html_to_text(raw)[:12000] or raw[:4000]
        title = extract_title(raw) or str(seed.get("name") or normalize_domain(url))
        payload: dict = {"website": url, "domain": normalize_domain(url)}
        entity = _entity_from_seed(seed) if seed else {"name": title, "website": url, "domains": [url]}
        if not entity.get("name"):
            entity["name"] = title
        entity["website"] = entity.get("website") or url
        entity["domains"] = [entity.get("website") or url]
        payload["entity"] = entity
        records.append(record(
            ctx, family="official_site", url=url, title=title, text=text,
            kind="page", content_type="text/html", via=via, payload=payload,
        ))
    return finish_collect(
        "official_site", query, ctx, records, errors,
        hint="company official sites/newsrooms (one entity per company)",
    )


def collect_careers_ats(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records, errors = [], []
    for seed in query.seed_companies[: query.limit]:
        ats = str(seed.get("ats") or "").strip().lower()
        token = str(seed.get("ats_token") or "").strip()
        website = str(seed.get("website") or "")
        entity = _entity_from_seed(seed)
        url = ""
        if ats == "greenhouse" and token:
            url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        elif ats == "lever" and token:
            url = f"https://api.lever.co/v0/postings/{token}?mode=json"
        elif ats == "ashby" and token:
            url = f"https://api.ashbyhq.com/posting-api/job-board/{token}"
        elif seed.get("careers_url"):
            url = str(seed["careers_url"])
        if not url:
            continue
        try:
            data = ctx.fetch_json(url, "industry_site", None)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{seed.get('name') or url}: {exc}")
            continue
        jobs = data.get("jobs") if isinstance(data, dict) else data
        count = len(jobs) if isinstance(jobs, list) else 0
        text = json.dumps({"source_url": url, "job_count": count, "sample": (jobs or [])[:40]},
                          ensure_ascii=False, indent=2)[:8000]
        records.append(record(
            ctx, family="careers_ats", url=url,
            title=f"{seed.get('name') or token} careers ({count} jobs)",
            text=text, kind="ats", content_type="application/json",
            payload={"entity": entity, "job_count": count, "startup_website": website},
        ))
    return finish_collect(
        "careers_ats", query, ctx, records, errors,
        hint="company careers/job board openings and hiring signals",
    )


def collect_sec_edgar(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    headers = {"User-Agent": _SEC_UA, "Accept-Encoding": "identity"}
    records, errors = [], []
    for seed in query.seed_companies[: query.limit]:
        cik = str(seed.get("cik") or "").strip().lstrip("0")
        if not cik:
            continue
        try:
            cik_int = int(cik)
        except ValueError:
            continue
        url = f"https://data.sec.gov/submissions/CIK{cik_int:010d}.json"
        try:
            data = ctx.fetch_json(url, "sec", headers)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{seed.get('name')}: {exc}")
            continue
        recent = ((data or {}).get("filings") or {}).get("recent") or {}
        forms = recent.get("form") or []
        dates = recent.get("filingDate") or []
        accns = recent.get("accessionNumber") or []
        filings = []
        for i, form in enumerate(forms[:50]):
            accession = str(accns[i] if i < len(accns) else "").replace("-", "")
            filings.append({
                "form": form, "filingDate": dates[i] if i < len(dates) else "",
                "url": f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{accession}/",
            })
        summary = {
            "name": data.get("name") if isinstance(data, dict) else "",
            "cik": cik_int, "filings": filings,
        }
        text = json.dumps(summary, ensure_ascii=False, indent=2)[:12000]
        payload = {"entity": _entity_from_seed(seed), "filings": filings[:20]}
        records.append(record(
            ctx, family="sec_edgar", url=url,
            title=str(summary.get("name") or seed.get("name") or url),
            text=text, kind="filing", content_type="application/json", payload=payload,
        ))
    return finish_collect(
        "sec_edgar", query, ctx, records, errors,
        hint="SEC EDGAR S-1/10-K/8-K filings, funding/revenue/risk disclosures",
    )


def _collect_seed_or_agent(
    family: str, query: CollectQuery, ctx: CollectContext, hint: str,
) -> CollectResult:
    records, errors = [], []
    for seed, url in _seed_targets(query):
        try:
            raw, via = page_text(ctx, url, "crunchbase" if family == "crunchbase" else "industry_site")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {exc}")
            continue
        text = html_to_text(raw)[:10000] or raw[:3000]
        payload = {"entity": _entity_from_seed(seed) if seed else {"name": extract_title(raw) or url, "website": url}}
        records.append(record(
            ctx, family=family, url=url,
            title=extract_title(raw) or str(seed.get("name") or normalize_domain(url) or url),
            text=text, kind="page", content_type="text/html", via=via, payload=payload,
        ))
    return finish_collect(family, query, ctx, records, errors, hint=hint)


def collect_crunchbase(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    return _collect_seed_or_agent(
        "crunchbase", query, ctx,
        "Crunchbase organization/funding pages: amount, round, investors, valuation",
    )


def collect_cn_registry(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    return _collect_seed_or_agent(
        "cn_registry", query, ctx,
        "IT桔子/企查查/天眼查/国家企业信用信息公示系统 公开页：注册信息、股东、融资",
    )


ADAPTERS = {
    "official_site": collect_official_site,
    "careers_ats": collect_careers_ats,
    "sec_edgar": collect_sec_edgar,
    "crunchbase": collect_crunchbase,
    "cn_registry": collect_cn_registry,
}
