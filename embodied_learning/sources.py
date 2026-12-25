"""Catalog of the external data sources the literature hub polls.

One place to answer: what do we poll, through which host/endpoint, under which
rate-limit group, and with what pagination + resume strategy. The machine-wide
pacing itself lives in ``embodied_learning/ratelimit.py`` (gate + cooldown) and
the endpoint constants stay in their domain modules; this catalog is the index
tying them together. ``ratelimit.group_for_url`` resolves hosts against it, and
``search.py list-sources [--probe]`` prints/checks it for operators.

Keep an entry in sync when a module's endpoint, pacing group or polling mode
changes. ``access`` vocabulary: ``api`` (JSON/XML API), ``ajax`` (HTML table
page polled through an admin-ajax endpoint), ``llm`` (decision-model call).
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterable

USER_AGENT = "embodied-ai-literature-hub/1.0 (local research workflow)"


@dataclass(frozen=True)
class DataSource:
    id: str
    label: str
    access: str
    endpoints: tuple[str, ...]
    hosts: tuple[str, ...]
    rate_group: str
    polling: str
    auth_env: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "access": self.access,
            "endpoints": list(self.endpoints),
            "hosts": list(self.hosts),
            "rate_group": self.rate_group,
            "polling": self.polling,
            "auth_env": self.auth_env,
            "notes": self.notes,
        }


SOURCES: dict[str, DataSource] = {
    "arxiv": DataSource(
        id="arxiv",
        label="arXiv API / abs / HTML / PDF",
        access="api",
        endpoints=(
            "https://export.arxiv.org/api/query",
            "https://arxiv.org/abs",
            "https://arxiv.org/html",
            "https://arxiv.org/pdf",
        ),
        hosts=("arxiv.org",),
        rate_group="arxiv",
        polling=(
            "每条 query 单次调用（start/limit 翻页）；离线可换 OAI 快照或 "
            "search.py build-snapshot-db 产出的 SQLite/FTS5（--metadata-snapshot）。"
        ),
        notes="官方礼貌间隔 3s；406 间歇封禁（curl 可过而 urllib 被拒）。",
    ),
    "semanticscholar": DataSource(
        id="semanticscholar",
        label="Semantic Scholar Graph API",
        access="api",
        endpoints=("https://api.semanticscholar.org/graph/v1",),
        hosts=("semanticscholar.org",),
        rate_group="semanticscholar",
        polling="graph/v1/paper/search 单页 limit=100，逐 query 请求；429 退避并尊重 Retry-After。",
        notes="无 API key 时 429 频繁；只输出带 arXiv 交叉 ID 的条目。",
    ),
    "arxiv2md": DataSource(
        id="arxiv2md",
        label="arxiv2md 全文档转 Markdown",
        access="api",
        endpoints=("https://arxiv2md.org/api/markdown",),
        hosts=("arxiv2md.org",),
        rate_group="arxiv2md",
        polling="每篇一次 GET（url=<arxiv-id>），无翻页。",
        notes="30 req/min per IP（config 里间隔 2s）。",
    ),
    "mymemory": DataSource(
        id="mymemory",
        label="MyMemory 翻译（中文 topic → 英文查询词）",
        access="api",
        endpoints=("https://api.mymemory.translated.net/get",),
        hosts=("mymemory.translated.net",),
        rate_group="mymemory",
        polling="按查询串单次 GET，无翻页。",
        notes="匿名 q 上限 500 字节（config TRANSLATE_MAX_CHARS=400）。",
    ),
    "github": DataSource(
        id="github",
        label="GitHub REST + raw（awesome-list 策展列表）",
        access="api",
        endpoints=("https://api.github.com", "https://raw.githubusercontent.com"),
        hosts=("github.com", "githubusercontent.com"),
        rate_group="github",
        polling="git/trees 一次列整库 blob，再逐个拉文本文件；只产候选，不产证据。",
        auth_env="GITHUB_TOKEN",
        notes="curated-list 通道的来源；无 token 时受匿名限速限制。",
    ),
    "paperswithcode": DataSource(
        id="paperswithcode",
        label="Papers with Code 指标",
        access="api",
        endpoints=("https://paperswithcode.com/api/v1/papers/",),
        hosts=("paperswithcode.com",),
        rate_group="paperswithcode",
        polling="按 arXiv id / 标题逐篇查指标，单次 GET。",
        notes="只用于影响力排序（rank-influential-papers）。",
    ),
    "systemone": DataSource(
        id="systemone",
        label="System One 决策模型（jev 选文/筛选）",
        access="llm",
        endpoints=(),
        hosts=(),
        rate_group="systemone",
        polling="每个 chunk 一次 one-shot 决策调用（Choice/Score/Noul），无翻页。",
        auth_env="EMBODIED_SYSTEM_ONE_API_KEY",
        notes="端点与密钥只走环境变量（EMBODIED_SYSTEM_ONE_URL / EMBODIED_SYSTEM_ONE_API_KEY）。",
    ),
    "cvf_openaccess": DataSource(
        id="cvf_openaccess",
        label="CVF Open Access（CVPR/ICCV 录用列表与摘要页）",
        access="html",
        endpoints=("https://openaccess.thecvf.com",),
        hosts=("openaccess.thecvf.com",),
        rate_group="cvf",
        polling=(
            "{VENUE}{year}?day=all 列表页给出全部录用论文标题与详情页 URL；"
            "逐篇详情页取 abstract（无翻页）。"
        ),
        notes="CVPR/ICCV 官方开放获取站，只含录用论文；用于补 papercopilot 缺失的摘要。",
    ),
    "springer_link": DataSource(
        id="springer_link",
        label="SpringerLink 文章页（IJCV 等 Springer 期刊摘要回填）",
        access="html",
        endpoints=("https://link.springer.com/article/",),
        hosts=("link.springer.com",),
        rate_group="springer",
        polling="逐篇文章页 GET，从 <meta name=\"dc.description\"> 取摘要；无翻页。",
        notes="OpenAlex 对 Springer 付费文章常缺 abstract_inverted_index，用它回填。",
    ),
    "openalex": DataSource(
        id="openalex",
        label="OpenAlex（期刊/会议 works 与摘要倒排索引）",
        access="api",
        endpoints=("https://api.openalex.org/works", "https://api.openalex.org/sources"),
        hosts=("openalex.org",),
        rate_group="openalex",
        polling=(
            "/works 按 primary_location.source.id + 日期范围过滤，cursor 游标分页"
            "（per-page=200，meta.next_cursor）；摘要为 abstract_inverted_index（重建为文本）。"
        ),
        notes="无 API key 时与同 IP 共享每日免费预算，耗尽返回 429，需等重置。",
    ),
    "openreview": DataSource(
        id="openreview",
        label="OpenReview API v2（会议投稿检索 / notes）",
        access="api",
        endpoints=(
            "https://api2.openreview.net/notes/search",
            "https://api2.openreview.net/notes",
        ),
        hosts=("openreview.net",),
        rate_group="openreview",
        polling=(
            "notes/search 按 term 扇出 × offset 翻页：limit=1000，单 term 上限 10000，"
            "深页（offset≥2000）极慢，默认只取前两页（offset 0/1000）并用多 term 并集覆盖；"
            "按 note id 去重、逐页原子落盘、done_terms 断点续跑（search.py harvest-openreview）。"
        ),
        notes=(
            "Decision 邀请函被 Cloudflare challenge 拦截（403），且 /notes/search 对 Decision "
            "返回 0——录用/拒稿标签不在 OpenReview 取，改走 papercopilot。"
        ),
    ),
    "papercopilot": DataSource(
        id="papercopilot",
        label="papercopilot 会议论文表（含 decision / rating）",
        access="ajax",
        endpoints=("https://papercopilot.com/wp-admin/admin-ajax.php",),
        hosts=("papercopilot.com",),
        rate_group="papercopilot",
        polling=(
            "action=load_paperlist&mode=detail&conf&year&track&batch：batch 0 返回 100 行，"
            "之后每批 1500 行；响应带 offset/loaded_to/has_more/total；逐批 JSON 缓存断点续跑，"
            "最后按 forum id 合并成 CSV（search.py harvest-papercopilot）。"
        ),
        notes="OpenReview Decision 的替代源；Reject 只统计作者主动公开的投稿。",
    ),
}


def list_sources(ids: Iterable[str] | None = None) -> list[DataSource]:
    if not ids:
        return list(SOURCES.values())
    wanted = list(ids)
    missing = [item for item in wanted if item not in SOURCES]
    if missing:
        raise KeyError(", ".join(missing))
    return [SOURCES[item] for item in wanted]


def host_of(url: str) -> str:
    if "://" in url:
        netloc = urllib.parse.urlsplit(url).netloc
    else:
        netloc = url
    return netloc.rsplit("@", 1)[-1].split(":", 1)[0].lower()


def source_for_url(url: str) -> DataSource | None:
    """Source owning ``url`` (or bare host), matched by dotted host suffix."""
    host = host_of(url)
    if not host:
        return None
    for source in SOURCES.values():
        for suffix in source.hosts:
            if host == suffix or host.endswith("." + suffix):
                return source
    return None


def probe(source: DataSource, *, timeout: float = 8.0) -> str:
    """One reachability check against the source's first endpoint (gated)."""
    if not source.endpoints:
        return "no_endpoint"
    # Local import: ratelimit.group_for_url reads this catalog, so a top-level
    # import here would be circular.
    from embodied_learning import ratelimit

    request = urllib.request.Request(source.endpoints[0], headers={"User-Agent": USER_AGENT})
    try:
        with ratelimit.gated_urlopen(request, group=source.rate_group, timeout=timeout) as response:
            response.read(64)
            return f"http_{response.status}"
    except urllib.error.HTTPError as exc:
        return f"http_{exc.code}"
    except Exception as exc:  # noqa: BLE001 - probe reports reachability, never raises
        return f"error:{type(exc).__name__}"


def run(args: Any) -> int:
    """`list-sources`: list the catalog (text or JSON), optionally probe each."""
    ids = list(getattr(args, "source", None) or [])
    try:
        specs = list_sources(ids)
    except KeyError as exc:
        print(f"unknown source: {exc}", file=sys.stderr)
        return 2
    probe_mode = bool(getattr(args, "probe", False))
    if probe_mode:
        rows = []
        for spec in specs:
            row = spec.to_dict()
            row["probe"] = probe(spec, timeout=float(getattr(args, "timeout", 8.0) or 8.0))
            rows.append(row)
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if getattr(args, "format", "text") == "json":
        print(json.dumps([spec.to_dict() for spec in specs], ensure_ascii=False, indent=2))
        return 0
    for spec in specs:
        print(f"{spec.id}\t{spec.access}\t{spec.rate_group}\t{spec.label}")
    return 0
