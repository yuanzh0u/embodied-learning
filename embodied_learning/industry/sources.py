"""The fixed 18-source-family registry and the adapter contract.

Every family has a tier (A structured/authoritative, B first-party,
C second-hand media/demo, D discovery-only calibration). Adapters return
source records; they never create fact events themselves.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from embodied_learning.config import INDUSTRY_SOURCE_FAMILIES
from embodied_learning.industry.models import CollectQuery, SourceRecord, SourceSpec


@dataclass
class CollectResult:
    family: str
    status: str = "ok"
    records: list[SourceRecord] = field(default_factory=list)
    reason: str = ""
    errors: list[str] = field(default_factory=list)
    fallback: str = ""

    def to_status(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "status": self.status,
            "reason": self.reason,
            "records": len(self.records),
            "errors": list(self.errors),
            "fallback": self.fallback,
        }


@dataclass
class CollectContext:
    """Callables injected by collect.py so adapters stay testable offline."""

    run_dir: Path
    snapshot_dir: Path
    settings: dict[str, Any]
    fetch_text: Callable[[str, str, dict[str, str] | None], str]
    fetch_json: Callable[[str, str, dict[str, str] | None], Any]
    agent_search: Callable[[str, str, int], list[dict[str, Any]]]
    save_snapshot: Callable[[str, str, dict[str, Any]], tuple[str, str]]
    now: Callable[[], str]
    fetch_page: Callable[[str, str, dict[str, str] | None], tuple[str, str]] | None = None


# ---- the fixed 18 source families -------------------------------------------

SOURCE_SPECS: dict[str, SourceSpec] = {
    "arxiv": SourceSpec(
        "arxiv", "arXiv API / RSS", "A",
        ("products", "patents_count"), "api",
        ("https://export.arxiv.org/api/query",), "arxiv", term_cap=4,
    ),
    "academic_graph": SourceSpec(
        "academic_graph", "Semantic Scholar / OpenAlex / Crossref", "A",
        ("company_profile", "products"), "api",
        ("https://api.crossref.org/works", "https://api.openalex.org/works",
         "https://api.semanticscholar.org/graph/v1/paper/search"), "crossref", term_cap=4,
    ),
    "github": SourceSpec(
        "github", "GitHub REST API", "A",
        ("company_profile", "products", "hiring"), "api",
        ("https://api.github.com/search/repositories",), "github",
        auth_env="GITHUB_TOKEN",
    ),
    "huggingface": SourceSpec(
        "huggingface", "Hugging Face Hub API", "A",
        ("products", "company_profile"), "api",
        ("https://huggingface.co/api/models", "https://huggingface.co/api/datasets"), "huggingface",
    ),
    "official_site": SourceSpec(
        "official_site", "企业官网与 Newsroom", "B",
        ("company_profile", "products", "customers_deployments", "partnerships",
         "facilities_capacity", "leadership"), "mixed",
        (), "industry_site",
    ),
    "careers_ats": SourceSpec(
        "careers_ats", "招聘页与 ATS", "B",
        ("hiring", "company_profile", "facilities_capacity"), "mixed",
        ("https://boards-api.greenhouse.io/v1/boards/",
         "https://api.lever.co/v0/postings/",
         "https://api.ashbyhq.com/posting-api/job-board/"), "industry_site",
    ),
    "sec_edgar": SourceSpec(
        "sec_edgar", "SEC EDGAR", "A",
        ("funding_round", "revenue", "public_market", "leadership",
         "facilities_capacity", "company_profile"), "api",
        ("https://data.sec.gov/submissions/", "https://efts.sec.gov/LATEST/search-index"), "sec",
    ),
    "crunchbase": SourceSpec(
        "crunchbase", "Crunchbase 公司与融资页", "A",
        ("funding_round", "valuation", "total_funding", "company_profile",
         "leadership", "investors"), "mixed",
        ("https://www.crunchbase.com/organization/", "https://api.crunchbase.com/api/v4/"),
        "crunchbase", auth_env="CRUNCHBASE_API_KEY",
    ),
    "cn_registry": SourceSpec(
        "cn_registry", "中国工商与创投公开页", "B",
        ("company_profile", "funding_round", "equity_chain", "leadership"), "mixed",
        ("https://www.itjuzi.com/", "https://www.qcc.com/", "https://www.tianyancha.com/"),
        "industry_site",
    ),
    "patents": SourceSpec(
        "patents", "专利数据库（USPTO/EPO/WIPO/Google Patents）", "A",
        ("patents_count", "products", "company_profile"), "mixed",
        ("https://patents.google.com/", "https://api.patentsview.org/patents/query"), "patents",
        auth_env="PATENTSVIEW_API_KEY",
    ),
    "industry_media": SourceSpec(
        "industry_media", "科技与机器人媒体", "C",
        ("products", "customers_deployments", "sales_orders", "funding_round",
         "partnerships", "company_profile"), "rss",
        ("https://techcrunch.com/feed/", "https://www.therobotreport.com/feed/",
         "https://spectrum.ieee.org/feeds/topic/robotics.rss", "https://36kr.com/"),
        "industry_site",
    ),
    "industry_reports": SourceSpec(
        "industry_reports", "行业协会与研究报告（IFR 等）", "B",
        ("company_profile", "sales_orders", "revenue", "policy", "other"), "mixed",
        ("https://ifr.org/",), "industry_site",
    ),
    "gov_policy": SourceSpec(
        "gov_policy", "政府与监管公开公告", "A",
        ("policy", "company_profile", "funding_round"), "mixed",
        ("https://www.miit.gov.cn/", "https://www.nist.gov/", "https://digital-strategy.ec.europa.eu/"),
        "industry_site",
    ),
    "product_reviews": SourceSpec(
        "product_reviews", "产品平台与应用商店", "B",
        ("products", "customers_deployments"), "mixed",
        ("https://itunes.apple.com/search", "https://www.producthunt.com/", "https://www.g2.com/"),
        "app_store",
    ),
    "video_demos": SourceSpec(
        "video_demos", "视频演示平台（YouTube/Bilibili）", "C",
        ("products", "customers_deployments"), "mixed",
        ("https://www.youtube.com/", "https://www.bilibili.com/"), "industry_site",
    ),
    "community_social": SourceSpec(
        "community_social", "社区与社交校准（Reddit/HN/X）", "D",
        ("other",), "api",
        ("https://hn.algolia.com/api/v1/search", "https://www.reddit.com/"), "industry_site",
    ),
    "conferences_awards": SourceSpec(
        "conferences_awards", "会议/展会/榜单与奖项", "B",
        ("awards", "products", "company_profile"), "mixed",
        ("https://www.icra2026.org/", "https://www.corl.org/", "https://www.ces.tech/"),
        "industry_site",
    ),
    "public_knowledge": SourceSpec(
        "public_knowledge", "Wikipedia / Wikidata（实体基线）", "D",
        ("company_profile",), "api",
        ("https://en.wikipedia.org/w/api.php", "https://query.wikidata.org/sparql"),
        "industry_site",
    ),
}

assert len(SOURCE_SPECS) == INDUSTRY_SOURCE_FAMILIES == 18


def spec_for(family: str) -> SourceSpec:
    if family not in SOURCE_SPECS:
        raise KeyError(f"unknown source family: {family}")
    return SOURCE_SPECS[family]


def adapter_for(family: str) -> Callable[[CollectQuery, CollectContext], CollectResult]:
    from embodied_learning.industry import adapters  # lazy: adapters import this module

    return adapters.ADAPTERS[family]


def query_for_family(plan: dict[str, Any], family: str) -> CollectQuery:
    entry = (plan.get("sources") or {}).get(family) or {}
    query = entry.get("query") if isinstance(entry.get("query"), dict) else {}
    return CollectQuery(
        topic=str(plan.get("topic") or ""),
        terms=tuple(str(x) for x in query.get("terms") or plan.get("terms") or []),
        segment_hints=tuple(str(x) for x in query.get("segment_hints") or []),
        geography_hints=tuple(str(x) for x in query.get("geography_hints") or []),
        limit=int(query.get("limit") or entry.get("limit") or 20),
        seed_urls=tuple(str(x) for x in query.get("seed_urls") or entry.get("seed_urls") or []),
        seed_companies=tuple(
            c for c in (plan.get("seed_companies") or []) if isinstance(c, dict)
        ),
        round_index=int(query.get("round_index") or entry.get("round_index") or 1),
        extra=dict(query.get("extra") or {}),
    )
