"""Media, policy, report, video, social and conference adapters."""

from __future__ import annotations

import json

from embodied_learning.industry.adapters.http_source import (
    extract_title, html_to_text, matches_terms, page_text, parse_rss_items, record, urlencode_query,
)
from embodied_learning.industry.adapters.web_agent import collect_via_agent, finish_collect
from embodied_learning.industry.models import CollectQuery
from embodied_learning.industry.sources import CollectContext, CollectResult, spec_for

_RSS_FEEDS: tuple[tuple[str, str], ...] = (
    ("TechCrunch", "https://techcrunch.com/feed/"),
    ("The Robot Report", "https://www.therobotreport.com/feed/"),
    ("IEEE Spectrum Robotics", "https://spectrum.ieee.org/feeds/topic/robotics.rss"),
)


def collect_industry_media(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records, errors = [], []
    terms = query.terms or (query.topic,)
    for name, feed_url in _RSS_FEEDS:
        try:
            raw = ctx.fetch_text(feed_url, "industry_site", None)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
            continue
        for item in parse_rss_items(raw, query.limit * 2):
            if not matches_terms(f"{item.get('title', '')} {item.get('summary', '')}", terms):
                continue
            link = item.get("link") or ""
            title = item.get("title") or ""
            if not link or not title:
                continue
            text = json.dumps(item, ensure_ascii=False, indent=2)
            records.append(record(
                ctx, family="industry_media", url=link, title=title, text=text,
                kind="news", published_at=str(item.get("published") or "")[:10],
                content_type="application/json", payload={"feed": name},
            ))
            if len(records) >= query.limit:
                break
        if len(records) >= query.limit:
            break
    return finish_collect(
        "industry_media", query, ctx, records, errors,
        hint="TechCrunch/The Robot Report/IEEE Spectrum/36Kr news on companies, deployments, orders",
    )


def _page_family(
    family: str, query: CollectQuery, ctx: CollectContext, *, defaults: tuple[str, ...], hint: str,
    kind: str = "page",
) -> CollectResult:
    records, errors = [], []
    if query.seed_urls:
        urls = list(query.seed_urls)
    elif defaults:
        urls = list(defaults)
    else:
        urls = list(spec_for(family).base_urls)
    for url in urls[: query.limit]:
        try:
            raw, via = page_text(ctx, url, "industry_site")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {exc}")
            continue
        text = html_to_text(raw)[:10000] or raw[:3000]
        records.append(record(
            ctx, family=family, url=url, title=extract_title(raw) or url,
            text=text, kind=kind, content_type="text/html", via=via,
        ))
    return finish_collect(family, query, ctx, records, errors, hint=hint)


def collect_industry_reports(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    return _page_family(
        "industry_reports", query, ctx,
        defaults=("https://ifr.org/",),
        hint="IFR/CAICT/McKinsey/BCG robotics industry reports: market size, shipments, chain",
        kind="report",
    )


def collect_gov_policy(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    return _page_family(
        "gov_policy", query, ctx,
        defaults=(),
        hint="government policy/standards/subside announcements for embodied AI and robotics",
        kind="policy",
    )


def collect_video_demos(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    return collect_via_agent(
        "video_demos", query, ctx,
        hint="YouTube/Bilibili robot demo and launch videos with channel and date",
    )


def collect_community_social(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records, errors = [], []
    terms = query.terms[:2] or [query.topic]
    for term in terms:
        url = urlencode_query(
            "https://hn.algolia.com/api/v1/search",
            {"query": term, "tags": "story", "hitsPerPage": min(query.limit, 30)},
        )
        try:
            data = ctx.fetch_json(url, "industry_site", None)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{term}: {exc}")
            continue
        for hit in ((data or {}).get("hits") or [])[: query.limit]:
            title = str(hit.get("title") or "")
            object_id = hit.get("objectID")
            if not title or not object_id:
                continue
            link = f"https://news.ycombinator.com/item?id={object_id}"
            text = json.dumps({
                "title": title,
                "url": hit.get("url"),
                "points": hit.get("points"),
                "num_comments": hit.get("num_comments"),
                "created_at": hit.get("created_at"),
            }, ensure_ascii=False, indent=2)
            records.append(record(
                ctx, family="community_social", url=link, title=title, text=text,
                kind="social", published_at=str(hit.get("created_at") or "")[:10],
                content_type="application/json",
                payload={"discovery_only": True, "points": hit.get("points")},
            ))
    return finish_collect(
        "community_social", query, ctx, records, errors,
        hint="Reddit/Hacker News/X discussions (discovery/calibration only)",
    )


def collect_conferences_awards(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    return _page_family(
        "conferences_awards", query, ctx,
        defaults=(),
        hint="ICRA/CoRL/IROS/CES/WAIC awards, finalists, product launches and benchmark leaderboards",
        kind="conference",
    )


ADAPTERS = {
    "industry_media": collect_industry_media,
    "industry_reports": collect_industry_reports,
    "gov_policy": collect_gov_policy,
    "video_demos": collect_video_demos,
    "community_social": collect_community_social,
    "conferences_awards": collect_conferences_awards,
}
