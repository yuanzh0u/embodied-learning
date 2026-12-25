"""Developer-platform adapters: github, huggingface, product_reviews."""

from __future__ import annotations

import json
import os

from embodied_learning.industry.adapters.http_source import record, urlencode_query
from embodied_learning.industry.adapters.web_agent import finish_collect
from embodied_learning.industry.models import CollectQuery
from embodied_learning.industry.sources import CollectContext, CollectResult


def collect_github(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    records, errors = [], []
    for term in (query.terms[:2] or [query.topic]):
        url = urlencode_query(
            "https://api.github.com/search/repositories",
            {"q": term, "sort": "stars", "order": "desc", "per_page": min(query.limit, 30)},
        )
        try:
            data = ctx.fetch_json(url, "github", headers)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{term}: {exc}")
            continue
        for repo in ((data or {}).get("items") or [])[: query.limit]:
            full_name = str(repo.get("full_name") or "")
            html_url = str(repo.get("html_url") or "")
            if not full_name or not html_url:
                continue
            owner = repo.get("owner") if isinstance(repo.get("owner"), dict) else {}
            org = str(owner.get("login") or "") if owner.get("type") == "Organization" else ""
            text = json.dumps({
                "full_name": full_name,
                "description": repo.get("description") or "",
                "stars": repo.get("stargazers_count"),
                "language": repo.get("language"),
                "updated_at": repo.get("updated_at"),
                "homepage": repo.get("homepage"),
                "owner": owner.get("login"),
            }, ensure_ascii=False, indent=2)
            payload = {
                "stars": repo.get("stargazers_count"),
                "owner": owner.get("login") or "",
                "homepage": repo.get("homepage") or "",
                "description": repo.get("description") or "",
            }
            owner_login = str(owner.get("login") or "")
            if owner_login:
                payload["entity"] = {
                    "name": org or owner_login,
                    "website": str(repo.get("homepage") or ""),
                    "domains": [str(repo.get("homepage") or "")],
                    "aliases": [],
                    "seed_sources": [],
                }
            records.append(record(
                ctx, family="github", url=html_url, title=full_name, text=text,
                kind="repo", published_at=str(repo.get("created_at") or "")[:10],
                content_type="application/json", payload=payload,
            ))
    return finish_collect(
        "github", query, ctx, records, errors,
        hint="GitHub repositories and organizations", reason="some_terms_failed" if errors else "",
    )


def collect_huggingface(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records, errors = [], []
    for term in (query.terms[:2] or [query.topic]):
        url = urlencode_query(
            "https://huggingface.co/api/models",
            {"search": term, "limit": min(query.limit, 30), "sort": "downloads",
             "direction": "-1", "full": "false"},
        )
        try:
            data = ctx.fetch_json(url, "industry_site", None)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{term}: {exc}")
            continue
        if not isinstance(data, list):
            continue
        for item in data[: query.limit]:
            model_id = str((item or {}).get("modelId") or (item or {}).get("id") or "")
            if not model_id:
                continue
            url_rec = f"https://huggingface.co/{model_id}"
            text = json.dumps(item, ensure_ascii=False, indent=2)[:4000]
            records.append(record(
                ctx, family="huggingface", url=url_rec, title=model_id, text=text,
                kind="model", published_at=str(item.get("lastModified") or "")[:10],
                content_type="application/json",
                payload={"downloads": item.get("downloads"), "author": model_id.split("/", 1)[0]},
            ))
    return finish_collect(
        "huggingface", query, ctx, records, errors, hint="Hugging Face models/datasets",
    )


def collect_product_reviews(query: CollectQuery, ctx: CollectContext) -> CollectResult:
    records, errors = [], []
    for term in (query.terms[:2] or [query.topic]):
        url = urlencode_query(
            "https://itunes.apple.com/search",
            {"term": term, "entity": "software", "limit": min(query.limit, 30),
             "country": "us"},
        )
        try:
            data = ctx.fetch_json(url, "app_store", None)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{term}: {exc}")
            continue
        for item in ((data or {}).get("results") or [])[: query.limit]:
            track = str(item.get("trackName") or "")
            url_rec = str(item.get("trackViewUrl") or "")
            if not track or not url_rec:
                continue
            seller = str(item.get("sellerName") or item.get("artistName") or "")
            text = json.dumps({
                "trackName": track, "sellerName": seller,
                "averageUserRating": item.get("averageUserRating"),
                "userRatingCount": item.get("userRatingCount"),
                "releaseDate": item.get("releaseDate"),
                "description": str(item.get("description") or "")[:1200],
            }, ensure_ascii=False, indent=2)
            payload = {
                "seller": seller,
                "rating": item.get("averageUserRating"),
                "ratings": item.get("userRatingCount"),
                "entity": {"name": seller} if seller else {},
            }
            records.append(record(
                ctx, family="product_reviews", url=url_rec, title=track, text=text,
                kind="app", published_at=str(item.get("releaseDate") or "")[:10],
                content_type="application/json", payload=payload,
            ))
    return finish_collect(
        "product_reviews", query, ctx, records, errors, hint="Product Hunt / G2 / app stores",
    )


ADAPTERS = {
    "github": collect_github,
    "huggingface": collect_huggingface,
    "product_reviews": collect_product_reviews,
}
