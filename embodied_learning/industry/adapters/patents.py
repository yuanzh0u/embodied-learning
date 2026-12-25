"""Patent adapter: Google Patents page fetch when reachable, agent fallback."""

from __future__ import annotations

from embodied_learning.industry.adapters.http_source import extract_title, html_to_text, page_text, record
from embodied_learning.industry.adapters.web_agent import finish_collect
from embodied_learning.industry.models import CollectQuery
from embodied_learning.industry.sources import CollectContext, CollectResult


def collect_patents(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records, errors = [], []
    for url in query.seed_urls[: query.limit]:
        try:
            raw, via = page_text(ctx, url, "patents")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {exc}")
            continue
        text = html_to_text(raw)[:10000] or raw[:3000]
        records.append(record(
            ctx, family="patents", url=url,
            title=extract_title(raw) or url, text=text, kind="patent",
            content_type="text/html", via=via,
        ))
    return finish_collect(
        "patents", query, ctx, records, errors,
        hint="USPTO/EPO/WIPO/Google Patents records for robotics companies (title, assignee, date, url)",
    )


ADAPTERS = {"patents": collect_patents}
