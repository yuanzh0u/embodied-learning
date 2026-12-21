"""文献身份层：bib 条目 → 发表版身份 + 预印本孪生（specs/001-evidence-apps D1）。

A reference in an ``extraction["references"][]`` entry is a citation string —
venue claims and all. This module answers "which paper is that?" by querying
independent registries and requiring ≥2 of them to agree before a title-based
resolution counts as resolved. Registry set (2026-10-30 field reality):
Crossref + OpenAlex are the reliable published-version authorities, arXiv
confirms preprint twins, DBLP and Semantic Scholar stay in the sweep as
opportunistic sources (DBLP sits behind an Anubis bot-wall, S2's anonymous
pool 429s often — a single-source failure is traced, never fatal).

引用身份与抓取身份分离（P-D5）：the resolved :class:`PaperIdentity` records the
**published version** (conference/journal, DBLP venue record) as its identity;
the arXiv twin is only a ``preprint_id`` used to fetch full text and to fall
back for existence. Never cite the preprint as the identity.

Library contract (ADR 0005): no argparse, no prompt text, no main — the
dispatcher ``skills/embodied-ai-paper-reader/scripts/audit.py`` owns the flag
table. All outbound HTTP goes through ``ratelimit.gated_urlopen``; tests inject
a fake fetcher instead of touching the network.
"""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from embodied_learning import ratelimit
from embodied_learning.atomicio import atomic_write_json
from embodied_learning.config import (
    IDENTITY_AUTHOR_OVERLAP_THRESHOLD,
    IDENTITY_CANDIDATES_PER_SOURCE,
    IDENTITY_MIN_SOURCES,
    IDENTITY_QUERY_TIMEOUT_S,
    IDENTITY_TITLE_SIM_THRESHOLD,
    IDENTITY_YEAR_TOLERANCE,
)
from embodied_learning.knowledge.claim_support import normalize
from embodied_learning.search.http import (
    MAX_RETRIES,
    is_retryable,
    retry_wait_seconds,
)
from embodied_learning.utils.arxiv_id import normalize_arxiv_id

# Fetcher contract: (url, group) -> raw bytes. Tests inject a canned fetcher.
Fetcher = Callable[[str, str], bytes]

API_DBLP = "https://dblp.org/search/publ/api"
API_S2 = "https://api.semanticscholar.org/graph/v1"
API_ARXIV = "https://export.arxiv.org/api/query"
API_CROSSREF = "https://api.crossref.org/works"
API_OPENALEX = "https://api.openalex.org/works"

# Display vocabulary (ID_TYPES/RESOLUTIONS) lives in ``config.py`` beside the
# fidelity/stance vocabularies — D3 keeps them apart, ADR 0005 keeps them there.

_ARXIV_LITERAL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5}(?:v\d+)?)", re.I)
_ARXIV_BIB_RE = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?)", re.I)
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s,;]+")
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_VENUE_MARK_RE = re.compile(r"\.\s+In\s+[A-Z0-9]")
# An initial is a single letter + dot ("T.", "P."); a surname token has ≥2
# letters before the dot, so "Hedman. Mip-nerf" splits but "T. Barron" does not.
_AUTHOR_TITLE_SPLIT_RE = re.compile(r"(?<![A-Za-z])\w{2,}\.\s+")


@dataclass(frozen=True)
class PaperIdentity:
    """Resolved identity of one cited work (published version + preprint twin)."""

    id_type: str  # "arxiv" | "doi" | "dblp" | "unresolved"
    key: str  # 2608.05704 / 10.1109/CVPR... / conf/cvpr/BarronMSVH22
    title: str  # canonical (published-version) title
    authors: tuple[str, ...]
    venue: str  # "CVPR 2022" — the citation identity
    year: str
    preprint_id: str  # arXiv twin; "" when none known
    doi: str
    sources: tuple[str, ...]  # agreeing registries: ("dblp", "s2", "arxiv")
    resolution: str  # "resolved" | "ambiguous" | "unresolved"
    candidates: tuple[dict, ...] = field(default=())  # candidates + query trace

    def to_dict(self) -> dict:
        payload = dataclasses.asdict(self)
        # asdict keeps tuple fields as tuples; the JSON round-trip contract is lists.
        payload["authors"] = list(self.authors)
        payload["sources"] = list(self.sources)
        payload["candidates"] = [dict(c) for c in self.candidates]
        return payload

    @classmethod
    def from_dict(cls, payload: dict) -> "PaperIdentity":
        """JSON round-trip counterpart of :meth:`to_dict` (tuple fields coerced).

        Field-driven so a new dataclass field needs no third hand-written map.
        """
        data = {f.name: payload.get(f.name) for f in dataclasses.fields(cls)}
        data["id_type"] = str(data.get("id_type") or "unresolved")
        data["resolution"] = str(data.get("resolution") or "unresolved")
        data["authors"] = tuple(str(a) for a in (data.get("authors") or ()))
        data["sources"] = tuple(str(s) for s in (data.get("sources") or ()))
        data["candidates"] = tuple(dict(c) for c in (data.get("candidates") or ()))
        for name in ("key", "title", "venue", "year", "preprint_id", "doi"):
            data[name] = str(data.get(name) or "")
        return cls(**data)


# ---------------------------------------------------------------------------
# bib entry parsing
# ---------------------------------------------------------------------------


def strip_bib_number(text: str) -> str:
    return re.sub(r"^\s*\[\d+\]\s*", "", str(text or "")).strip()


def split_authors_title(body: str) -> tuple[str, str]:
    """Split "Authors. Title." — the first dot-space that is not an initial."""
    match = _AUTHOR_TITLE_SPLIT_RE.search(body)
    if not match:
        return "", body.strip()
    cut = match.end() - len(match.group(0)) + match.group(0).index(". ") + 1
    return body[:cut].strip(" ."), body[cut:].strip(" .")


def parse_bib_entry(text: str) -> dict:
    """One extraction reference entry → query hints.

    Returns ``{authors, title, venue_hint, year_hint, arxiv_id, doi}``. The
    venue claim in the bib text is treated as a *hint only* (the citing paper
    may be wrong — see the PoseNet ICCV-vs-IROS case in the bench annotation);
    identity comes from the registries.
    """
    raw = strip_bib_number(text)
    arxiv_id = ""
    for pattern in (_ARXIV_BIB_RE, _ARXIV_LITERAL_RE):
        found = pattern.search(raw)
        if found:
            arxiv_id = found.group(1)
            break
    doi = ""
    doi_match = _DOI_RE.search(raw)
    if doi_match:
        doi = doi_match.group(0).rstrip(".")
    venue_match = _VENUE_MARK_RE.search(raw)
    if venue_match:
        head = raw[: venue_match.start()].strip(" .")
        venue_hint = raw[venue_match.start() + 2 :].strip(" .")
    else:
        head, venue_hint = raw.strip(" ."), ""
    authors, title = split_authors_title(head)
    years = _YEAR_RE.findall(venue_hint or raw)
    return {
        "authors": authors,
        "title": title,
        "venue_hint": venue_hint,
        "year_hint": years[-1] if years else "",
        "arxiv_id": arxiv_id,
        "doi": doi,
    }


def author_last_names(authors: Any) -> set[str]:
    """Last-name set from a string ("A. B. Surname, …") or a list of names."""
    names: list[str] = []
    if isinstance(authors, str):
        names = [part.strip() for part in re.split(r",| and ", authors) if part.strip()]
    elif isinstance(authors, (list, tuple)):
        names = [str(part).strip() for part in authors if str(part).strip()]
    out: set[str] = set()
    for name in names:
        tokens = [t for t in re.split(r"\s+", normalize(name)) if t]
        if not tokens:
            continue
        last = tokens[-1]
        if last in {"jr", "sr", "ii", "iii"} and len(tokens) > 1:
            last = tokens[-2]
        out.add(last)
    return out


def title_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, normalize(a), normalize(b)).ratio()


def author_overlap(a: Any, b: Any) -> float:
    """|A∩B| / min(|A|,|B|) — containment survives truncated author lists."""
    sa, sb = author_last_names(a), author_last_names(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(min(len(sa), len(sb)))


# Precomputed comparison signature: normalized title, last-name set, year.
# Clustering compares every pair, so normalization/tokenization runs once per
# candidate instead of once per pair (O(n²) → O(n) prep).
WorkSig = tuple[str, set[str], str]


def _work_sig(cand: dict) -> WorkSig:
    return (
        normalize(str(cand.get("title") or "")),
        author_last_names(cand.get("authors")),
        str(cand.get("year") or ""),
    )


def _sig_match(
    a: WorkSig,
    b: WorkSig,
    *,
    title_threshold: float = IDENTITY_TITLE_SIM_THRESHOLD,
    author_threshold: float = IDENTITY_AUTHOR_OVERLAP_THRESHOLD,
    year_tolerance: int = IDENTITY_YEAR_TOLERANCE,
) -> bool:
    if difflib.SequenceMatcher(None, a[0], b[0]).ratio() < title_threshold:
        return False
    sa, sb = a[1], b[1]
    overlap = len(sa & sb) / float(min(len(sa), len(sb))) if sa and sb else 0.0
    if overlap < author_threshold:
        return False
    ya, yb = a[2], b[2]
    if ya.isdigit() and yb.isdigit() and abs(int(ya) - int(yb)) > year_tolerance:
        return False
    return True


def same_work(
    a: dict,
    b: dict,
    *,
    title_threshold: float = IDENTITY_TITLE_SIM_THRESHOLD,
    author_threshold: float = IDENTITY_AUTHOR_OVERLAP_THRESHOLD,
    year_tolerance: int = IDENTITY_YEAR_TOLERANCE,
) -> bool:
    return _sig_match(
        _work_sig(a),
        _work_sig(b),
        title_threshold=title_threshold,
        author_threshold=author_threshold,
        year_tolerance=year_tolerance,
    )


# ---------------------------------------------------------------------------
# registry clients (network behind the machine-wide gate)
# ---------------------------------------------------------------------------


def _http_get(url: str, group: str, *, timeout: float = IDENTITY_QUERY_TIMEOUT_S) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "embodied-learning/identity/1.0"})
    last: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            with ratelimit.gated_urlopen(request, group=group, timeout=timeout) as response:
                return response.read()
        except Exception as exc:  # transient ladder; permanent errors land in trace
            last = exc
            if attempt >= MAX_RETRIES or not is_retryable(exc):
                break
            import time

            time.sleep(retry_wait_seconds(exc, attempt, 5.0, 60.0))
    raise last if last else RuntimeError(f"fetch failed: {url}")


def _wrap_json_payload(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"))


def query_dblp(title: str, fetcher: Fetcher) -> list[dict]:
    url = (
        f"{API_DBLP}?q={urllib.parse.quote(title[:150])}"
        f"&format=json&h={IDENTITY_CANDIDATES_PER_SOURCE}"
    )
    payload = _wrap_json_payload(fetcher(url, "dblp"))
    hits = (((payload.get("result") or {}).get("hits") or {}).get("hit")) or []
    if isinstance(hits, dict):
        hits = [hits]
    out: list[dict] = []
    for hit in hits[: IDENTITY_CANDIDATES_PER_SOURCE]:
        info = hit.get("info") or {}
        authors_field = (info.get("authors") or {}).get("author")
        if isinstance(authors_field, dict):
            authors_field = [authors_field]
        names = []
        for author in authors_field or []:
            if isinstance(author, dict):
                names.append(str(author.get("text") or author.get("@pid") or ""))
            else:
                names.append(str(author))
        ee = info.get("ee") or []
        ee_list = [str(ee)] if isinstance(ee, str) else [str(x) for x in ee]
        out.append(
            {
                "source": "dblp",
                "title": str(info.get("title") or "").rstrip("."),
                "authors": [n for n in names if n],
                "year": str(info.get("year") or ""),
                "venue": str(info.get("venue") or ""),
                "dblp_key": str(info.get("key") or ""),
                "doi": str(info.get("doi") or ""),
                "urls": ee_list,
            }
        )
    return out


def _s2_candidate(paper: dict) -> dict:
    """One S2 paper payload → candidate dict (shared by search + by-id lookup)."""
    external = paper.get("externalIds") or {}
    urls = []
    oa = paper.get("openAccessPdf") or {}
    if oa.get("url"):
        urls.append(str(oa["url"]))
    return {
        "source": "s2",
        "title": str(paper.get("title") or ""),
        "authors": [str(a.get("name") or "") for a in (paper.get("authors") or [])],
        "year": str(paper.get("year") or ""),
        "venue": str(paper.get("venue") or ""),
        "doi": str(external.get("DOI") or ""),
        "preprint_id": str(external.get("ArXiv") or ""),
        "dblp_key": str(external.get("DBLP") or ""),
        "urls": urls,
    }


def query_s2(title: str, fetcher: Fetcher) -> list[dict]:
    fields = "title,authors,year,venue,externalIds,openAccessPdf"
    url = (
        f"{API_S2}/paper/search?query={urllib.parse.quote(title[:150])}"
        f"&fields={fields}&limit={IDENTITY_CANDIDATES_PER_SOURCE}"
    )
    payload = _wrap_json_payload(fetcher(url, "semanticscholar"))
    return [
        _s2_candidate(paper)
        for paper in (payload.get("data") or [])[: IDENTITY_CANDIDATES_PER_SOURCE]
    ]


def query_arxiv(arxiv_id: str, fetcher: Fetcher) -> dict | None:
    url = f"{API_ARXIV}?id_list={urllib.parse.quote(arxiv_id)}&max_results=1"
    raw = fetcher(url, "arxiv")
    from embodied_learning.search.arxiv import parse_feed

    papers = parse_feed(raw, "identity-literal", arxiv_id)
    if not papers or "/abs/" not in str(papers[0].get("abs_url") or ""):
        return None  # empty stub entry for unknown ids
    paper = papers[0]
    base = normalize_arxiv_id(arxiv_id)
    return {
        "source": "arxiv",
        "title": str(paper.get("title") or ""),
        "authors": [str(a) for a in (paper.get("authors") or [])],
        "year": str(paper.get("published") or "")[:4],
        "venue": "arXiv",
        "preprint_id": base,
        "doi": "",
        "dblp_key": "",
        "urls": [f"https://arxiv.org/abs/{base}"],
    }


def query_s2_by_id(kind: str, value: str, fetcher: Fetcher) -> dict | None:
    """S2 lookup by ArXiv:/DOI: — enrichment for literal-ID references."""
    fields = "title,authors,year,venue,externalIds,openAccessPdf"
    url = f"{API_S2}/paper/{urllib.parse.quote(kind + ':' + value)}?fields={fields}"
    payload = _wrap_json_payload(fetcher(url, "semanticscholar"))
    if not payload.get("title"):
        return None
    return _s2_candidate(payload)


def query_crossref(title: str, fetcher: Fetcher) -> list[dict]:
    url = (
        f"{API_CROSSREF}?query.bibliographic={urllib.parse.quote(title[:150])}"
        f"&rows={IDENTITY_CANDIDATES_PER_SOURCE}"
        "&select=title,author,DOI,container-title,issued,URL,link"
    )
    payload = _wrap_json_payload(fetcher(url, "crossref"))
    works = ((payload.get("message") or {}).get("items") or [])[:IDENTITY_CANDIDATES_PER_SOURCE]
    return [_crossref_work_to_candidate(work) for work in works]


def _crossref_work_to_candidate(work: dict) -> dict:
    titles = work.get("title") or []
    authors = [
        " ".join(x for x in (a.get("given"), a.get("family")) if x)
        for a in (work.get("author") or [])
    ]
    year = ""
    issued = ((work.get("issued") or {}).get("date-parts") or [[None]])[0]
    if issued and issued[0]:
        year = str(issued[0])
    container = work.get("container-title") or []
    doi = str(work.get("DOI") or "")
    urls = [str(u.get("URL") or "") for u in (work.get("link") or []) if u.get("URL")]
    if doi:
        urls.append(f"https://doi.org/{doi}")
    return {
        "source": "crossref",
        "title": str(titles[0] if titles else ""),
        "authors": authors,
        "year": year,
        "venue": str(container[0] if container else ""),
        "doi": doi,
        "preprint_id": "",
        "dblp_key": "",
        "urls": [u for u in urls if u],
    }


def query_crossref_doi(doi: str, fetcher: Fetcher) -> dict | None:
    url = f"{API_CROSSREF}/{urllib.parse.quote(doi)}"
    payload = _wrap_json_payload(fetcher(url, "crossref"))
    work = payload.get("message") or {}
    if not work.get("title"):
        return None
    return _crossref_work_to_candidate(work)


def query_openalex(title: str, fetcher: Fetcher) -> list[dict]:
    url = (
        f"{API_OPENALEX}?search={urllib.parse.quote(title[:150])}"
        f"&per-page={IDENTITY_CANDIDATES_PER_SOURCE}"
        "&select=id,doi,title,publication_year,primary_location,locations,authorships"
    )
    payload = _wrap_json_payload(fetcher(url, "openalex"))
    out: list[dict] = []
    for work in (payload.get("results") or [])[: IDENTITY_CANDIDATES_PER_SOURCE]:
        out.append(_openalex_work_to_candidate(work))
    return out


def _openalex_work_to_candidate(work: dict) -> dict:
    authors = []
    for authorship in work.get("authorships") or []:
        name = ((authorship.get("author") or {}).get("display_name")) or ""
        if name:
            authors.append(str(name))
    doi = str(work.get("doi") or "").replace("https://doi.org/", "")
    primary = work.get("primary_location") or {}
    source = primary.get("source") or {}
    venue = str(source.get("display_name") or "")
    preprint_id = ""
    urls: list[str] = []
    for loc in work.get("locations") or []:
        landing = str(loc.get("landing_page_url") or "")
        pdf = str(loc.get("pdf_url") or "")
        if "arxiv.org/abs/" in landing:
            found = _ARXIV_LITERAL_RE.search(landing)
            preprint_id = preprint_id or (found.group(1) if found else "")
        for candidate_url in (landing, pdf):
            if candidate_url and "doi.org/10.48550" not in candidate_url:
                urls.append(candidate_url)
    if doi:
        urls.append(f"https://doi.org/{doi}")
    return {
        "source": "openalex",
        "title": str(work.get("title") or ""),
        "authors": authors,
        "year": str(work.get("publication_year") or ""),
        "venue": venue,
        "doi": doi,
        "preprint_id": preprint_id,
        "dblp_key": "",
        "urls": [u for u in urls if u and not u.startswith("https://openalex.org")],
    }


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------


def _cluster(candidates: list[dict]) -> list[list[dict]]:
    clusters: list[list[dict]] = []
    sigs: list[WorkSig] = []
    for cand in candidates:
        sig = _work_sig(cand)
        for index, cluster in enumerate(clusters):
            if _sig_match(sigs[index], sig):
                cluster.append(cand)
                break
        else:
            clusters.append([cand])
            sigs.append(sig)
    return clusters


def _pick_identity(cluster: list[dict]) -> PaperIdentity:
    by_source = {c.get("source"): c for c in cluster}
    # Anchor metadata preference: DBLP (cleanest venue string) > Crossref
    # (registrant-of-record) > S2 (clean names + crosswalk) > OpenAlex (verbose
    # venue names) > arXiv (preprint date as year).
    pref = ("dblp", "crossref", "s2", "openalex", "arxiv")
    anchor = next((by_source[s] for s in pref if s in by_source), cluster[0])
    preprint_id = next((str(c["preprint_id"]) for c in cluster if c.get("preprint_id")), "")
    doi = next((str(c["doi"]) for c in cluster if c.get("doi")), "")
    # Published-version key preference (P-D5): a DBLP key — from the DBLP
    # record itself or via any registry's DBLP crosswalk — then DOI, then arXiv.
    id_type, key = "unresolved", normalize(anchor.get("title"))[:80]
    for cand in cluster:
        if cand.get("dblp_key"):
            id_type, key = "dblp", str(cand["dblp_key"])
            break
    if id_type == "unresolved" and doi:
        id_type, key = "doi", doi
    if id_type == "unresolved" and preprint_id:
        id_type, key = "arxiv", preprint_id
    venue = next(
        (str(cand["venue"]) for s in pref if (cand := by_source.get(s)) and cand.get("venue")),
        "",
    )
    return PaperIdentity(
        id_type=id_type,
        key=key,
        title=str(anchor.get("title") or ""),
        authors=tuple(a for a in (anchor.get("authors") or []) if a),
        venue=venue,
        year=str(anchor.get("year") or ""),
        preprint_id=preprint_id,
        doi=doi,
        sources=tuple(sorted({str(c.get("source")) for c in cluster})),
        resolution="resolved",
        candidates=tuple(dict(c) for c in cluster),
    )


def fetch_plan(identity: PaperIdentity) -> list[str]:
    """URL ladder for cited full text: arXiv → CVF open access → other OA (P-D4)."""
    ladder: list[str] = []
    if identity.preprint_id:
        ladder.append(f"arxiv:{identity.preprint_id}")
    cvf, other = "", []
    for cand in identity.candidates:
        for url in cand.get("urls") or []:
            url = str(url)
            if "openaccess.thecvf.com" in url and not cvf:
                cvf = url
            elif url and not url.startswith("https://arxiv.org") and url not in other:
                other.append(url)
    if cvf:
        ladder.append(f"cvf:{cvf}")
    for url in other:
        ladder.append(f"oa:{url}")
    return ladder


def _literal_candidates(
    hints: dict,
    fetcher: Fetcher,
    trace: list[dict],
) -> tuple[list[dict], dict | None]:
    """Confirm literal persistent IDs (AC-1): one confirming registry suffices.

    Returns ``(candidates, literal)`` where ``literal`` is
    ``{"kind": "arxiv"|"doi", "value": ...}`` on confirmation. The existence
    verdict later reports HOW the reference was confirmed (resolved-arxiv /
    resolved-doi); the identity itself still prefers the published version when
    an enrichment crosswalk agrees (P-D5).
    """
    candidates: list[dict] = []
    if hints.get("arxiv_id"):
        preprint = normalize_arxiv_id(hints["arxiv_id"])
        try:
            cand = query_arxiv(preprint, fetcher)
        except Exception as exc:
            trace.append({"source": "arxiv", "query": preprint, "error": str(exc)})
            cand = None
        if cand:
            candidates.append(cand)
            try:
                enriched = query_s2_by_id("arXiv", preprint, fetcher)
                if enriched and same_work(cand, enriched):
                    candidates.append(enriched)
            except Exception as exc:
                trace.append({"source": "s2", "query": preprint, "error": str(exc)})
            return candidates, {"kind": "arxiv", "value": preprint}
    if hints.get("doi"):
        probe = {
            "title": hints.get("title"),
            "authors": hints.get("authors"),
            "year": hints.get("year_hint"),
        }
        enriched = None
        for source, query in (
            ("crossref", lambda: query_crossref_doi(hints["doi"], fetcher)),
            ("s2", lambda: query_s2_by_id("DOI", hints["doi"], fetcher)),
        ):
            try:
                enriched = query()
            except Exception as exc:
                trace.append({"source": source, "query": hints["doi"], "error": str(exc)})
                enriched = None
            if enriched:
                break
        if enriched:
            if hints.get("title") and not same_work(probe, enriched):
                # DOI hit disagrees with the bib text — do not merge (R-2).
                trace.append({"source": "literal-doi", "query": hints["doi"], "error": "title mismatch, not merged"})
                return candidates, None
            candidates.append(enriched)
            return candidates, {"kind": "doi", "value": hints["doi"]}
    return candidates, None


def resolve_reference(
    ref: dict,
    *,
    cache: dict | None = None,
    fetcher: Fetcher | None = None,
    no_cache: bool = False,
) -> PaperIdentity:
    """One ``references[]`` entry → :class:`PaperIdentity` (never raises).

    Registry/network failures land in ``candidates`` as ``{"error": ...}``
    trace records and the verdict degrades to ``unresolved`` (EC-6); a rerun
    with warm registries converges. ``cache`` is a plain dict (see
    :func:`load_cache` / :func:`save_cache`); keyed by a digest of the entry.
    """
    do_fetch = fetcher or _http_get
    hints = parse_bib_entry(str(ref.get("text") or ""))
    if ref.get("arxiv_id") and not hints.get("arxiv_id"):
        hints["arxiv_id"] = str(ref["arxiv_id"])
    cache_key = hashlib.sha256(
        normalize(f"{ref.get('id')}|{ref.get('text')}").encode("utf-8")
    ).hexdigest()
    if cache is not None and not no_cache and cache_key in cache:
        return PaperIdentity.from_dict(cache[cache_key])

    trace: list[dict] = []
    literal_cands, literal = _literal_candidates(hints, do_fetch, trace)
    candidates = list(literal_cands)
    if hints.get("title"):
        for source, query in (
            ("crossref", query_crossref),
            ("openalex", query_openalex),
            ("dblp", query_dblp),
            ("s2", query_s2),
        ):
            try:
                candidates.extend(query(hints["title"], do_fetch))
            except Exception as exc:
                trace.append({"source": source, "query": hints["title"][:120], "error": str(exc)})

    clusters = _cluster(candidates) if candidates else []
    resolved: PaperIdentity | None = None
    if literal is not None:
        # Literal confirmation settles existence on ONE registry (AC-1); the
        # title sweep only enriches the literal-anchored cluster — its own
        # agreement rules never downgrades a confirmed literal.
        for cluster in clusters:
            if any(c is lit for lit in literal_cands for c in cluster):
                picked = _pick_identity(cluster)
                if literal["kind"] == "arxiv":
                    resolved = dataclasses.replace(picked, preprint_id=literal["value"])
                else:
                    resolved = dataclasses.replace(picked, doi=literal["value"])
                break
    else:
        for cluster in clusters:
            sources = {str(c.get("source")) for c in cluster}
            if len(sources) >= IDENTITY_MIN_SOURCES:
                resolved = _pick_identity(cluster)
                break
    if resolved is None:
        identity = PaperIdentity(
            id_type="unresolved",
            key=normalize(hints.get("title"))[:80],
            title=hints.get("title") or "",
            authors=tuple(a for a in author_last_names(hints.get("authors")) if a),
            venue=hints.get("venue_hint") or "",
            year=hints.get("year_hint") or "",
            preprint_id="",
            doi=hints.get("doi") or "",
            sources=(),
            resolution="ambiguous" if candidates else "unresolved",
            candidates=tuple(dict(c) for c in (candidates + trace)),
        )
    else:
        identity = dataclasses.replace(
            resolved, candidates=tuple(dict(c) for c in (list(resolved.candidates) + trace))
        )
    if cache is not None:
        cache[cache_key] = identity.to_dict()
    return identity


# ---------------------------------------------------------------------------
# cache persistence (run-local scratch, never KB content)
# ---------------------------------------------------------------------------


def load_cache(path: Path | str) -> dict:
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        payload = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def save_cache(path: Path | str, cache: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(p, cache, indent=1)
