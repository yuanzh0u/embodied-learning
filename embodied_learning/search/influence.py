#!/usr/bin/env python3
"""Rank the most influential papers in a root paper's citation neighborhood.

Library API: :class:`InfluenceRanking` (discovery, enrichment, scoring, output
shaping) plus the module-level pure helpers (``classify_venue``,
``parse_weights``, ``filter_papers``, ``log_normalize``, ``citations_per_year``,
...). The CLI surface owns argument parsing and lives in the skill entry
``skills/embodied-ai-literature-hub/scripts/rank_influential_papers.py``.

Unlike the citation-expansion library (which de-noises a *multi-seed* citation
graph by bibliographic coupling / co-citation), this library answers a single
question: given one root paper, which of its 1-hop neighbors (what it cites and
what cites it) are the *most influential*?

Influence is a multi-dimensional score, not a raw citation count. For every
neighbor the library assembles four signals and folds them into one weighted
composite in [0, 1]:

* **citation**  -- Semantic Scholar ``citationCount``. Default (``cohort``) model:
  ``0.6·same-year velocity percentile + 0.4·log(velocity)/log(max velocity)``,
  where velocity = ``citations / max(age_years, 0.10)``. The same-year percentile
  keeps a fast new paper from being buried by early, high-count papers; the log
  term keeps absolute-velocity differences from vanishing. ``--citation-model log``
  reproduces the pre-2026 pure-log formula for A/B.
* **venue**     -- conference/journal mapped to a prestige tier (see
  ``references/scoring-rubric.md``). Preprints score below any peer-reviewed
  venue; an unmappable venue scores neutrally rather than guessing.
* **author**    -- the strongest author's Semantic Scholar ``hIndex`` (default:
  max across authors; ``--author-strategy first-author`` uses the first author).
* **code**      -- link strength of any public code project (repo > project page >
  other link > bare prose promise > none; see ``references/scoring-rubric.md``).
  An absent mention scores neutrally rather than penalizing.

Raw signals, per-dimension sub-scores, and non-scored context flags (survey /
dataset / benchmark type, citation velocity, direction) are all emitted so the
ranking is auditable. Output is candidate-level only: it is a *discovery*
artifact, never accepted evidence.

Retry/backoff is copied from ``embodied_learning/search/arxiv.py`` so behavior under rate
limiting is identical; only the target API and URLs differ.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from embodied_learning import ratelimit

API_BASE = "https://api.semanticscholar.org/graph/v1"
NEIGHBOR_FIELDS = "title,abstract,year,publicationDate,citationCount,venue,authors,externalIds"
# Full metadata used by the batch endpoint to enrich pre-discovered arXiv IDs
# (e.g. 2-hop expansion from expand_via_citations.py) that lack citationCount/venue.
ENRICH_FIELDS = "title,abstract,year,publicationDate,citationCount,venue,authors.name,authors.hIndex,authors.citationCount,externalIds"
PWC_BASE = "https://paperswithcode.com/api/v1/papers/"
from embodied_learning.search.http import (  # noqa: F401  (re-exported for callers)
    MAX_RETRIES,
    TRANSIENT_HTTP_CODES,
    bounded_retries,
    is_retryable,
    retry_after_seconds,
    retry_wait_seconds,
)
from embodied_learning.utils.arxiv_id import normalize_arxiv_id  # noqa: E402
from embodied_learning.config import (  # noqa: E402
    BATCH_MAX_IDS,
    INFLUENCE_BATCH_CHUNK_RETRIES,
    INFLUENCE_BATCH_CHUNK_SLEEP_S,
    INFLUENCE_CITATION_COHORT_W,
    INFLUENCE_CODE_TIERS,
    INFLUENCE_MIN_AGE_YEARS,
)

# Canonical (lowercased) venue substrings -> (canonical name, tier score).
# Ordered: more specific phrases must precede phrases they contain, e.g.
# "robotics and automation letters" before "robotics and automation".
VENUE_RULES: list[tuple[str, str, float]] = [
    # tier 1
    ("computer vision and pattern recognition", "CVPR", 1.0),
    ("european conference on computer vision", "ECCV", 1.0),
    ("international conference on computer vision", "ICCV", 1.0),
    ("neural information processing systems", "NeurIPS", 1.0),
    ("advances in neural information processing", "NeurIPS", 1.0),
    ("international conference on learning representations", "ICLR", 1.0),
    ("international conference on machine learning", "ICML", 1.0),
    ("transactions on pattern analysis", "TPAMI", 1.0),
    ("international journal of computer vision", "IJCV", 1.0),
    ("robotics: science and systems", "RSS", 1.0),
    ("nature", "Nature/Science", 1.0),
    ("science", "Nature/Science", 1.0),
    # tier 2
    ("transactions on robotics", "T-RO", 0.66),
    ("robotics and automation letters", "RA-L", 0.66),
    ("robotics and automation", "ICRA", 0.66),
    ("intelligent robots and systems", "IROS", 0.66),
    ("conference on robot learning", "CoRL", 0.66),
    ("robot learning", "CoRL", 0.66),
    ("aaai", "AAAI", 0.66),
    ("association for the advancement of artificial intelligence", "AAAI", 0.66),
    ("international joint conference on artificial intelligence", "IJCAI", 0.66),
    ("journal of machine learning research", "JMLR", 0.66),
    ("transactions on machine learning research", "TMLR", 0.66),
    ("acm transactions on graphics", "SIGGRAPH", 0.66),
    ("siggraph", "SIGGRAPH", 0.66),
    # tier 3
    ("winter conference on applications of computer vision", "WACV", 0.33),
    ("asian conference on computer vision", "ACCV", 0.33),
    ("british machine vision conference", "BMVC", 0.33),
    ("international conference on multimedia", "ACMMM", 0.33),
    ("acm multimedia", "ACMMM", 0.33),
]

CODE_MENTION_RE = re.compile(
    r"\b(?:github|open[- ]?source|code(?:base)? (?:is|are) (?:available|released|publicly)|"
    r"we release|we open|reproduc|implementation|source code|demo)\b",
    re.IGNORECASE,
)

# Link-strength tier patterns, strongest first. Ordered to match
# ``config.INFLUENCE_CODE_TIERS`` by name; the scores live in config so the
# rubric and tests read one source. ``page`` deliberately beats a bare ``url``:
# a self-hosted project page is a stronger reproducibility signal than an
# arbitrary link, which is often just the paper PDF or a conference page.
CODE_TIER_PATTERNS: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("repo", re.compile(r"(?:github|gitlab)\.com/[\w.\-]+/[\w.\-]+", re.IGNORECASE)),
    ("page", re.compile(r"\b[\w-]+\.(?:github\.io|inria\.fr|co\.uk|mpg\.de)|/projects?/", re.IGNORECASE)),
    ("url", re.compile(r"https?://\S+", re.IGNORECASE)),
    (
        "verbal",
        re.compile(
            r"code (?:is|are|will be) (?:released|available|open-sourced)|"
            r"source code|code release|project page",
            re.IGNORECASE,
        ),
    ),
)

_SURVEY_RE = re.compile(r"\b(?:survey|review|roadmap)\b", re.IGNORECASE)
_DATASET_RE = re.compile(r"\b(?:dataset|benchmark|corpus)\b", re.IGNORECASE)


class InfluenceRanking:
    """One influence-ranking run over a set of root (seed) arXiv IDs.

    Options are explicit constructor parameters (the CLI entry translates
    argparse into these); call :meth:`run` with no arguments.
    """

    def __init__(
        self,
        *,
        seed_id: list[str] | None = None,
        direction: str = "both",
        top: int = 10,
        max_per_seed_per_direction: int = 500,
        weights: str = "citation=0.40,venue=0.25,author=0.20,code=0.15",
        author_strategy: str = "max-hindex",
        code_source: str = "abstract",
        min_year: int | None = None,
        require_terms: str | None = None,
        require_title_terms: str | None = None,
        must_terms: str | None = None,
        paper_id_file: list[str] | None = None,
        output: str | None = None,
        markdown_output: str | None = None,
        sleep_seconds: float = 1.0,
        timeout: float = 20.0,
        retries: int = MAX_RETRIES,
        retry_base_seconds: float = 5.0,
        retry_max_seconds: float = 60.0,
        fail_fast: bool = False,
        citation_model: str = "cohort",
        snapshot_db: str | None = None,
        as_of: dt.date | None = None,
        user_agent: str = "embodied-ai-literature-hub/1.0 (local research workflow)",
        api_key: str | None = None,
    ) -> None:
        self.seed_id = list(seed_id or [])
        self.direction = direction
        self.top = top
        self.max_per_seed_per_direction = max_per_seed_per_direction
        self.weights = weights
        self.author_strategy = author_strategy
        self.code_source = code_source
        self.min_year = min_year
        self.require_terms = require_terms
        self.require_title_terms = require_title_terms
        self.must_terms = must_terms
        self.paper_id_file = list(paper_id_file or [])
        self.output = output
        # Stored separately from the markdown_output() method to avoid shadowing it.
        self.markdown_path = markdown_output
        self.sleep_seconds = sleep_seconds
        self.timeout = timeout
        self.retries = retries
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.fail_fast = fail_fast
        self.citation_model = citation_model
        self.snapshot_db = snapshot_db
        self.as_of = as_of
        self.user_agent = user_agent
        self.api_key = api_key

    # -- request plumbing ---------------------------------------------------

    def request_options(self) -> dict[str, object]:
        return {
            "user_agent": self.user_agent,
            "api_key": self.api_key,
            "retries": self.retries,
            "retry_base_seconds": self.retry_base_seconds,
            "retry_max_seconds": self.retry_max_seconds,
            "timeout": self.timeout,
        }

    def fetch_json(self, url: str, data: bytes | None = None) -> dict:
        return fetch_json(url, data=data, **self.request_options())  # type: ignore[arg-type]

    def _load_snapshot_rows(self, ids: list[str], errors: list[dict]) -> dict[str, dict]:
        """Best-effort snapshot lookup: a bad --snapshot-db is a hard error (EC-1),
        because silently ignoring it would hide a date-bias the user asked to fix.
        """
        try:
            import embodied_learning.search.arxiv_snapshot_db as snapshot_db
        except ImportError:  # pragma: no cover - module is part of the package
            errors.append({"phase": "snapshot-db", "error": "arxiv_snapshot_db unavailable"})
            return {}
        try:
            return snapshot_db.lookup_rows(self.snapshot_db or "", ids)  # type: ignore[arg-type]
        except Exception as exc:
            raise SystemExit(f"cannot read --snapshot-db {self.snapshot_db!r}: {exc}") from exc

    # -- discovery ----------------------------------------------------------

    def discover_neighbors(self, seed_id: str, direction: str) -> tuple[list[dict], int]:
        """Walk the whole neighbor list via the `next` offset, up to the cap."""
        papers: list[dict] = []
        excluded = 0
        offset = 0
        limit = max(1, min(self.max_per_seed_per_direction, 1000))
        while len(papers) < self.max_per_seed_per_direction:
            payload = self.fetch_json(neighbor_url(seed_id, direction, offset, limit))
            data = payload.get("data") or []
            wrapper_key = "citedPaper" if direction == "references" else "citingPaper"
            for item in data:
                if not isinstance(item, dict):
                    excluded += 1
                    continue
                inner = item.get(wrapper_key)
                if not isinstance(inner, dict):
                    excluded += 1
                    continue
                arxiv_id = arxiv_id_of(inner)
                if not arxiv_id:
                    excluded += 1
                    continue
                authors = [a.get("name") for a in inner.get("authors") or [] if isinstance(a, dict) and a.get("name")]
                published = published_value(inner)
                papers.append(
                    {
                        "arxiv_id": arxiv_id,
                        "title": inner.get("title") or "",
                        "abstract": inner.get("abstract") or "",
                        "authors": authors,
                        "published": published,
                        "published_source": published_source_of(inner),
                        "citation_count": inner.get("citationCount") or 0,
                        "venue": inner.get("venue") or "",
                        "direction": direction,
                        "connected_seeds": [seed_id],
                    }
                )
            next_offset = payload.get("next")
            if not data or next_offset is None or next_offset == offset:
                break
            offset = int(next_offset)
            if self.sleep_seconds > 0:
                time.sleep(self.sleep_seconds)
        return papers, excluded

    def batch_enrichment(self, arxiv_ids: list[str]) -> tuple[dict[str, dict], list[dict]]:
        """Fetch full metadata (title/abstract/year/citationCount/venue/authors+hIndex) for many
        arXiv IDs in one batch call (chunked at 500). Used both to add author h-index to
        discovered neighbors and to build full records for pre-discovered ``--paper-id-file`` IDs.

        Returns ``(records_by_arxiv_id, chunk_errors)``. A chunk that keeps failing is
        recorded and skipped rather than sinking the whole pass — the unenriched IDs are
        then dropped by the caller as unenriched, which the caller reports. Retry happens
        per chunk (not per request: ``http.py`` already caps request retries at
        ``MAX_RETRIES``), so one flaky chunk gets ``INFLUENCE_BATCH_CHUNK_RETRIES`` extra
        whole-call attempts before giving up.
        """
        out: dict[str, dict] = {}
        errors: list[dict] = []
        unique = sorted({i for i in arxiv_ids if i})
        url = f"{API_BASE}/paper/batch?fields=" + urllib.parse.quote(ENRICH_FIELDS)
        for start in range(0, len(unique), BATCH_MAX_IDS):
            chunk = unique[start : start + BATCH_MAX_IDS]
            ids = [f"ARXIV:{i}" for i in chunk]
            payload = None
            last_exc: Exception | None = None
            for attempt in range(max(0, INFLUENCE_BATCH_CHUNK_RETRIES) + 1):
                try:
                    payload = self.fetch_json(url, data=json.dumps({"ids": ids}).encode("utf-8"))
                    last_exc = None
                    break
                except Exception as exc:  # pragma: no cover - network dependent
                    last_exc = exc
                    if attempt < INFLUENCE_BATCH_CHUNK_RETRIES and INFLUENCE_BATCH_CHUNK_SLEEP_S > 0:
                        time.sleep(INFLUENCE_BATCH_CHUNK_SLEEP_S)
            if last_exc is not None:
                if self.fail_fast:
                    raise last_exc
                errors.append(
                    {
                        "phase": "enrichment-chunk",
                        "chunk_start": start,
                        "id_count": len(chunk),
                        "error": str(last_exc),
                    }
                )
                continue
            for paper in payload or []:
                if not isinstance(paper, dict):
                    continue
                arxiv_id = arxiv_id_of(paper)
                if not arxiv_id:
                    continue
                out[arxiv_id] = {
                    "title": paper.get("title") or "",
                    "abstract": paper.get("abstract") or "",
                    "published": published_value(paper),
                    "published_source": published_source_of(paper),
                    "citation_count": paper.get("citationCount") or 0,
                    "venue": paper.get("venue") or "",
                    "authors": paper.get("authors") or [],
                }
            if self.sleep_seconds > 0 and start + BATCH_MAX_IDS < len(unique):
                time.sleep(self.sleep_seconds)
        return out, errors

    # -- code availability --------------------------------------------------

    def pwc_repo_count(self, arxiv_id: str) -> tuple[int, bool]:
        """Return (num_repos, known). Unknown when PapersWithCode is unreachable/non-JSON."""
        return pwc_repo_count(arxiv_id, **self.request_options())  # type: ignore[arg-type]

    def code_score(self, source: str, arxiv_id: str, text: str, comments: str = "", title: str = "") -> dict:
        if source == "none":
            return {"score": 0.5, "known": False, "note": "neutral (code-source none)"}
        if source == "pwc":
            num, known = self.pwc_repo_count(arxiv_id)
            if not known:
                return {"score": 0.5, "known": False, "note": "unknown (PapersWithCode unreachable)"}
            return {"score": 1.0 if num > 0 else 0.0, "known": True, "note": f"{num} repo(s)"}
        # abstract: link-strength tiers. Absence is neutral (never a penalty); a bare
        # prose promise scores below a real link. ``comments`` (snapshot-only) sharpens
        # the call when present. When no tier regex hits we fall back to the legacy
        # mention check so an "open-source" keyword without a link still registers.
        tier, score = code_strength(title or text, text, comments)
        if tier != "missing":
            return {"score": score, "known": True, "note": f"code link tier: {tier}"}
        if code_mention(text):
            # A prose promise the tier regexes did not catch ("we open-source ...")
            # is still only a verbal claim, not a link -- score it as such.
            verbal = dict(INFLUENCE_CODE_TIERS).get("verbal", 0.45)
            return {"score": verbal, "known": True, "note": "code mention, no link"}
        return {"score": score, "known": False, "note": "no code signal (neutral)"}

    # -- scoring and ranking ------------------------------------------------

    def score_paper(self, paper: dict, weights: dict, cohort: dict, author_map: dict) -> dict:
        """Score one paper against the pool context in ``cohort``.

        ``cohort`` carries ``max_velocity``, ``pct_by_id`` (same-year velocity
        percentiles) and ``citation_model``. Under ``cohort`` the citation
        sub-score blends the same-year percentile with the pool-relative log
        velocity; under ``log`` the percentile term is dropped so the old value
        reproduces exactly (one formula, two branches).
        """
        arxiv_id = paper["arxiv_id"]
        citation = float(paper.get("citation_count") or 0)
        venue = classify_venue(paper.get("venue"))
        text = f"{paper.get('title', '')} {paper.get('abstract', '')}"

        enrich = author_map.get(arxiv_id, {})
        enriched_authors = enrich.get("authors") or []
        if not enriched_authors:
            enriched_authors = paper.get("authors") or []
        h_index, author_known = author_h_index(enriched_authors, self.author_strategy)

        def author_name(a: object) -> str:
            if isinstance(a, dict):
                return a.get("name") or ""
            return str(a or "")

        author_names = [author_name(a) for a in enriched_authors if author_name(a)]

        code = self.code_score(
            self.code_source,
            arxiv_id,
            text,
            comments=str(paper.get("comments") or ""),
            title=str(paper.get("title") or ""),
        )

        age, dated = age_years(paper.get("published"), self.as_of)
        # Unknown dates had velocity 0 in the pre-calibration formula (they sort last
        # on the citation dimension); keep that so the ``log`` model reproduces it.
        velocity = velocity_of(citation, age) if dated else 0.0
        pct = cohort.get("pct_by_id", {}).get(arxiv_id)
        if cohort.get("citation_model") == "log":
            # Faithful to the old formula: velocity and its pool max were rounded to
            # 1 decimal before the log compression. The percentile is not used, so it
            # is reported as absent rather than implying a cohort term was applied.
            citation_sub = log_normalize(round(velocity, 1), float(cohort.get("max_velocity_rounded") or 0.0))
            pct = None
        else:
            w = INFLUENCE_CITATION_COHORT_W
            log_term = log_normalize(velocity, float(cohort.get("max_velocity") or 0.0))
            citation_sub = w * (pct if pct is not None else 0.0) + (1.0 - w) * log_term

        sub = {
            # Same-year percentile anchors a paper against its cohort; the log term keeps
            # absolute-velocity differences from vanishing. Unknown-year papers get only
            # the log term (their percentile is undefined), reported as cohort_pct=null.
            "citation": citation_sub,
            "venue": venue["score"],
            "author": log_normalize(h_index, 100.0) if author_known else 0.5,
            "code": code["score"],
        }
        composite = sum(weights.get(k, 0.0) * v for k, v in sub.items())
        composite = round(min(1.0, composite), 4)

        year = year_of(paper.get("published")) or 0

        flags = type_flags(paper.get("title", ""))

        return {
            "arxiv_id": arxiv_id,
            "title": paper.get("title") or "",
            "abstract": paper.get("abstract") or "",
            "authors": author_names,
            "published": paper.get("published", ""),
            "published_source": paper.get("published_source", ""),
            # Auditable alongside published_source: "" = paper's own abstract,
            # "snapshot-fill" = blank abstract backfilled from the snapshot.
            "abstract_source": paper.get("abstract_source", ""),
            "year": year,
            "venue": venue["venue"],
            "venue_canonical": venue["canonical"],
            "citation_count": int(citation),
            "citations_per_year": round(velocity, 1) if dated else 0.0,
            "cohort_pct": round(pct, 4) if pct is not None else None,
            "author_h_index": round(h_index, 1),
            "author_known": author_known,
            "code_known": code["known"],
            "code_note": code["note"],
            "is_survey": flags["is_survey"],
            "is_dataset": flags["is_dataset"],
            "direction": paper.get("direction", ""),
            "connected_seeds": paper.get("connected_seeds", []),
            "sub_scores": {k: round(v, 4) for k, v in sub.items()},
            "composite_score": composite,
        }

    def rank_papers(
        self,
        papers: list[dict],
        weights: dict,
        author_map: dict,
        top: int,
        *,
        citation_model: str | None = None,
        as_of: dt.date | None = None,
    ) -> list[dict]:
        """Score every paper, then rank. ``citation_model``/``as_of`` default to the
        instance values so positional callers are unaffected.

        Two passes: compute unrounded (velocity, year) for the whole pool and group
        by year to derive same-year percentiles, then score each paper with that
        context. Rounding is deferred to the emitted fields so the composite is not
        built on already-rounded velocities.
        """
        model = citation_model or self.citation_model
        prev_as_of = self.as_of
        if as_of is not None:
            self.as_of = as_of
        try:
            velocity_by_id: dict[str, float] = {}
            year_by_id: dict[str, int] = {}
            by_year: dict[int, list[str]] = {}
            for p in papers:
                age, dated = age_years(p.get("published"), self.as_of)
                vel = velocity_of(float(p.get("citation_count") or 0), age)
                year = year_of(p.get("published")) or 0
                velocity_by_id[p["arxiv_id"]] = vel
                year_by_id[p["arxiv_id"]] = year
                if dated and year:
                    by_year.setdefault(year, []).append(p["arxiv_id"])

            pct_by_id: dict[str, float] = {}
            for ids in by_year.values():
                for aid, pct in zip(ids, percentile_rank([velocity_by_id[i] for i in ids])):
                    pct_by_id[aid] = pct

            max_velocity = max(velocity_by_id.values(), default=0.0)
            cohort = {
                "max_velocity": max_velocity,
                # The legacy log model divided by the max of the ROUNDED velocities.
                "max_velocity_rounded": max((round(v, 1) for v in velocity_by_id.values()), default=0.0),
                "pct_by_id": pct_by_id,
                "citation_model": model,
            }
            scored = [self.score_paper(p, weights, cohort, author_map) for p in papers]
            scored.sort(key=lambda item: (-item["composite_score"], -item["citation_count"], item["arxiv_id"]))
            for rank, item in enumerate(scored[:top], start=1):
                item["rank"] = rank
            return scored[:top]
        finally:
            self.as_of = prev_as_of

    # -- output shaping -----------------------------------------------------

    def build_output(self, seed_ids: list[str], seed_meta: dict, ranked: list[dict],
                     candidate_count: int, excluded_no_arxiv_id: int, filtered_count: int,
                     truncated_count: int, errors: list[dict], *,
                     pool_mode: str = "seed-neighborhood",
                     unknown_year_count: int = 0,
                     chunk_error_count: int = 0) -> dict:
        as_of = self.as_of or _as_of_date(None)
        return {
            "generated_at": stable_now(),
            "method": "multi-dimensional influence ranking (citation/yr + venue + author + code)",
            "citation_model": self.citation_model,
            "as_of": as_of.isoformat(),
            "snapshot_db": self.snapshot_db or "",
            "pool_mode": pool_mode,
            "seeds": sorted(seed_ids),
            "seed_meta": seed_meta,
            "direction": self.direction,
            "weights": self.weights,
            "author_strategy": self.author_strategy,
            "code_source": self.code_source,
            "min_year": self.min_year,
            "require_terms": self.require_terms,
            "require_title_terms": self.require_title_terms,
            "must_terms": self.must_terms,
            "candidate_count": candidate_count,
            "top_count": len(ranked),
            "excluded_no_arxiv_id": excluded_no_arxiv_id,
            "filtered_count": filtered_count,
            "truncated_count": truncated_count,
            "unknown_year_count": unknown_year_count,
            "chunk_error_count": chunk_error_count,
            "errors": errors,
            "papers": ranked,
        }

    def markdown_output(self, seed_ids: list[str], ranked: list[dict], *, pool_mode: str = "seed-neighborhood") -> str:
        weights = parse_weights(self.weights)
        if self.citation_model == "log":
            citation_desc = f"citation ({weights.get('citation', 0):.2f}, log-normalized velocity = count/age)"
        else:
            w = INFLUENCE_CITATION_COHORT_W
            citation_desc = (
                f"citation ({weights.get('citation', 0):.2f} = {w:.1f}·same-year velocity percentile + "
                f"{1 - w:.1f}·log velocity)"
            )
        method = (
            f"- Method: {citation_desc} + "
            f"venue ({weights.get('venue', 0):.2f}) + author h-index ({weights.get('author', 0):.2f}) + "
            f"code ({weights.get('code', 0):.2f}), each normalized to [0,1]."
        )
        header = (
            "| # | arXiv | Title | Year | Venue | Cit. | Cit/yr | Pct | H-idx | Code | Composite |"
            if pool_mode == "whole-pool"
            else "| # | arXiv | Title | Year | Venue | Cit. | Cit/yr | Pct | H-idx | Code | Composite | Dir |"
        )
        divider = (
            "|---:|---|---|---:|---|---:|---:|---:|---:|---:|---:|"
            if pool_mode == "whole-pool"
            else "|---:|---|---|---:|---|---:|---:|---:|---:|---:|---:|:--:|"
        )
        title = f"# Influence ranking: {', '.join(seed_ids)}" if seed_ids else "# Influence ranking (whole pool)"
        lines = [
            title,
            "",
            method,
            f"- Direction: {self.direction} · Author strategy: {self.author_strategy} · Code source: {self.code_source} · "
            f"Citation model: {self.citation_model}.",
            f"- Composite = weighted sum of sub-scores. *Candidate-level only — not accepted evidence.*",
            "",
            header,
            divider,
        ]
        for item in ranked:
            code_cell = ("✓" if item["code_known"] and item["sub_scores"]["code"] >= 0.99
                         else ("~" if item["code_known"] else "?"))
            pct_cell = f"{item['cohort_pct']:.2f}" if item.get("cohort_pct") is not None else "—"
            row = (
                f"| {item['rank']} | [{item['arxiv_id']}](https://arxiv.org/abs/{item['arxiv_id']}) "
                f"| {item['title']} | {item['year'] or '—'} | {item['venue_canonical']} "
                f"| {item['citation_count']} | {item['citations_per_year']} | {pct_cell} "
                f"| {item['author_h_index'] if item['author_known'] else '—'} "
                f"| {code_cell} | {item['composite_score']}"
            )
            if pool_mode != "whole-pool":
                row += f" | {item['direction'][:3]}"
            lines.append(row + " |")
        return "\n".join(lines) + "\n"

    # -- orchestration ------------------------------------------------------

    def run(self) -> int:
        seed_ids = sorted({normalize_arxiv_id(i) for i in self.seed_id if i})
        if not seed_ids and not self.paper_id_file:
            raise SystemExit("provide at least one --seed-id or --paper-id-file")
        whole_pool = not seed_ids
        pool_mode = "whole-pool" if whole_pool else "seed-neighborhood"

        directions = ["references", "citations"] if self.direction == "both" else [self.direction]
        papers: list[dict] = []
        excluded_no_arxiv_id = 0
        errors: list[dict] = []

        for seed_id in seed_ids:
            for direction in directions:
                try:
                    discovered, excluded = self.discover_neighbors(seed_id, direction)
                except Exception as exc:  # pragma: no cover - network dependent
                    if self.fail_fast:
                        raise
                    errors.append({"seed": seed_id, "direction": direction, "error": str(exc)})
                    discovered, excluded = [], 0
                excluded_no_arxiv_id += excluded
                papers.extend(discovered)
            if len(seed_ids) > 1 and self.sleep_seconds > 0:
                time.sleep(self.sleep_seconds)

        # Pre-discovered IDs (e.g. 2-hop expansion from expand_via_citations.py) enlarge the pool.
        # They carry only an arXiv id here; full metadata is filled by batch enrichment below.
        extra_ids: set[str] = set()
        for path in self.paper_id_file:
            try:
                extra_ids.update(
                    normalize_arxiv_id(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()
                )
            except OSError as exc:  # pragma: no cover - file handling
                errors.append({"phase": "paper-id-file", "file": path, "error": str(exc)})

        # Deduplicate by arXiv id, keeping the merged direction labels.
        by_id: dict[str, dict] = {}
        for p in papers:
            key = p["arxiv_id"]
            if key in seed_ids:
                continue
            existing = by_id.setdefault(key, dict(p))
            for field in ("title", "abstract", "published", "venue", "citation_count"):
                if not existing.get(field) and p.get(field):
                    existing[field] = p[field]
            if not existing.get("authors") and p.get("authors"):
                existing["authors"] = p["authors"]
            existing["connected_seeds"] = sorted(set(existing.get("connected_seeds", [])) | set(p.get("connected_seeds", [])))
            dirs = set(existing.get("direction", "").split(",")) | {p.get("direction", "")}
            existing["direction"] = ",".join(sorted(d for d in dirs if d))

        all_ids = sorted(set(by_id.keys()) | extra_ids)

        # Snapshot the enrichment pool's metadata up front when a snapshot db is
        # available: it overrides published dates with the reliable v1 date and
        # fills blank abstracts. Run BEFORE the year/term filter so --min-year gates
        # on v1, not on a conference year that often post-dates publication.
        snapshot_rows: dict[str, dict] = {}
        if self.snapshot_db and all_ids:
            snapshot_rows = self._load_snapshot_rows(all_ids, errors)

        author_map: dict[str, dict] = {}
        chunk_error_count = 0
        try:
            if self.sleep_seconds > 0:
                time.sleep(self.sleep_seconds)
            author_map, chunk_errors = self.batch_enrichment(all_ids)
            errors.extend(chunk_errors)
            chunk_error_count = len(chunk_errors)
        except Exception as exc:  # pragma: no cover - network dependent
            if self.fail_fast:
                raise
            errors.append({"phase": "enrichment", "error": str(exc)})

        # Build candidate records: discovered papers keep their own metadata, enriched with
        # author h-index; pre-discovered IDs are reconstructed entirely from batch metadata.
        extra_missing = 0
        for arxiv_id in extra_ids:
            if arxiv_id in by_id or arxiv_id in seed_ids:
                continue
            meta = author_map.get(arxiv_id, {})
            snap = snapshot_rows.get(arxiv_id, {})
            if not meta.get("title") and not snap.get("title"):
                extra_missing += 1  # not in Semantic Scholar nor the snapshot — reported, not silently dropped
                continue
            by_id[arxiv_id] = {
                "arxiv_id": arxiv_id,
                "title": meta.get("title") or snap.get("title") or "",
                # Abstract comes from meta only; a snapshot backfill happens in
                # apply_snapshot_override so it records abstract_source correctly.
                "abstract": meta.get("abstract") or "",
                "authors": meta.get("authors", []),
                "published": meta.get("published", ""),
                "published_source": meta.get("published_source", ""),
                "citation_count": meta.get("citation_count", 0),
                "venue": meta.get("venue", ""),
                "direction": "citation-expansion",
                "connected_seeds": [],
            }

        # Apply the snapshot override to every candidate now that their records exist.
        if snapshot_rows:
            for arxiv_id, paper in by_id.items():
                apply_snapshot_override(paper, snapshot_rows.get(arxiv_id, {}))

        candidates = list(by_id.values())

        # Apply the field/time scope to the combined pool (1-hop + pre-discovered), so every
        # candidate is gated identically regardless of how it entered the pool.
        candidates, filtered_out = filter_papers(candidates, self.min_year, self.require_terms, self.require_title_terms, self.must_terms)

        weights = parse_weights(self.weights)
        ranked = self.rank_papers(candidates, weights, author_map, self.top)
        truncated_count = max(0, len(candidates) - self.top)

        # A paper whose published date yielded no usable year still enters the pool
        # (filter_papers keeps it), but has no cohort percentile. Count it so the run
        # output can show how many ranked rows carry cohort_pct=null.
        unknown_year_count = sum(
            1 for p in candidates if year_of(p.get("published")) is None
        )

        seed_meta: dict = {}
        if seed_ids:
            try:
                url = f"{API_BASE}/paper/ARXIV:{seed_ids[0]}?fields=" + urllib.parse.quote("title,year,citationCount,venue")
                seed_meta = self.fetch_json(url)
            except Exception as exc:  # pragma: no cover
                errors.append({"phase": "seed-meta", "error": str(exc)})

        output = self.build_output(
            seed_ids, seed_meta, ranked, len(candidates), excluded_no_arxiv_id, filtered_out, truncated_count,
            errors, pool_mode=pool_mode, unknown_year_count=unknown_year_count, chunk_error_count=chunk_error_count,
        )
        write_json(self.output, output)
        if self.markdown_path:
            write_text(self.markdown_path, self.markdown_output(seed_ids, ranked, pool_mode=pool_mode))

        chunk_note = f", {chunk_error_count} enrichment chunk(s) failed" if chunk_error_count else ""
        print(
            f"influence ranking from {len(seed_ids)} seed(s) [{pool_mode}]: {len(candidates)} candidates, "
            f"top {len(ranked)} emitted, {excluded_no_arxiv_id} excluded (no arXiv id), "
            f"{filtered_out} filtered (min-year / require-terms), "
            f"{extra_missing} extra IDs unenriched, "
            f"{truncated_count} below top, {len(errors)} error(s){chunk_note}",
            file=sys.stderr,
        )
        return 0


def stable_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()




def arxiv_id_of(paper: dict) -> str:
    """Return the normalized arXiv ID from a Semantic Scholar paper record, or ""."""
    external_ids = paper.get("externalIds") or {}
    arxiv_raw = external_ids.get("ArXiv") if isinstance(external_ids, dict) else None
    return normalize_arxiv_id(arxiv_raw) if arxiv_raw else ""


def published_value(paper: dict) -> str:
    """Prefer publicationDate, else fall back to the year field."""
    return paper.get("publicationDate") or (str(paper["year"]) if paper.get("year") else "")


def published_source_of(paper: dict) -> str:
    """Label where the published date came from, for auditing the age input.

    ``publicationDate`` is S2's best guess (often the conference year for a paper
    that went up on arXiv earlier); a bare year is coarser still. A snapshot v1
    override rewrites both, so this label lets a reader tell which value won.
    """
    if paper.get("publicationDate"):
        return "s2-publicationDate"
    if paper.get("year"):
        return "s2-year"
    return ""


def snapshot_published(row: dict) -> str:
    """UTC date string from a snapshot row's ``v1_date`` (Unix seconds), or ""."""
    raw = row.get("v1_date")
    if not raw:
        return ""
    try:
        stamp = dt.datetime.fromtimestamp(int(raw), dt.timezone.utc)
    except (TypeError, ValueError, OSError):
        return ""
    return stamp.strftime("%Y-%m-%d")


def apply_snapshot_override(paper: dict, row: dict) -> None:
    """Overwrite a paper's published date with the snapshot v1 date, fill a blank
    abstract, and stash comments/journal_ref for the code classifier.

    v1 is the only reliable "first public" time; S2's publicationDate is often the
    venue year and an order of magnitude later. Abstract is only filled when blank
    (never clobber a paper's own abstract). Comments/journal_ref are copied through
    so a code-source=abstract run can see a link the abstract omits.
    """
    if not row:
        return
    v1 = snapshot_published(row)
    if v1:
        paper["published"] = v1
        paper["published_source"] = "snapshot-v1"
    if not str(paper.get("abstract") or "").strip() and row.get("abstract"):
        paper["abstract"] = " ".join(str(row["abstract"]).split())
        paper["abstract_source"] = "snapshot-fill"
    if row.get("comments"):
        paper["comments"] = row["comments"]
    if row.get("journal_ref"):
        paper["journal_ref"] = row["journal_ref"]


def parse_weights(raw: str) -> dict[str, float]:
    weights: dict[str, float] = {}
    for part in raw.split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, _, val = part.partition("=")
        try:
            weights[key.strip()] = float(val.strip())
        except ValueError:
            continue
    total = sum(weights.values())
    if total <= 0:
        return {"citation": 0.40, "venue": 0.25, "author": 0.20, "code": 0.15}
    if abs(total - 1.0) > 1e-6:
        weights = {k: v / total for k, v in weights.items()}
    return weights


# ---------------------------------------------------------------------------
# Venue classification
# ---------------------------------------------------------------------------


def classify_venue(venue: object) -> dict:
    """Map a Semantic Scholar venue string to (canonical, score)."""
    text = (venue or "").strip()
    if not text:
        return {"venue": "", "canonical": "preprint", "score": 0.0}
    lowered = re.sub(r"\s+", " ", text.lower())
    for needle, canonical, score in VENUE_RULES:
        if needle in lowered:
            return {"venue": text, "canonical": canonical, "score": score}
    return {"venue": text, "canonical": "unknown", "score": 0.5}


def log_normalize(value: float, max_value: float) -> float:
    if max_value <= 0:
        return 0.0
    return min(1.0, math.log1p(max(0.0, float(value))) / math.log1p(max(0.0, float(max_value))))


def author_h_index(authors: list[dict], strategy: str) -> tuple[float, bool]:
    """Return (h-index, known). Authors lacking an hIndex are skipped."""
    values = []
    for a in authors or []:
        if not isinstance(a, dict):
            continue
        h = a.get("hIndex")
        if isinstance(h, (int, float)) and h is not None:
            values.append(float(h))
    if not values:
        return 0.0, False
    if strategy == "first-author":
        chosen = values[0]
    else:
        chosen = max(values)
    return chosen, True


def code_mention(text: str) -> bool:
    return bool(CODE_MENTION_RE.search(text or ""))


def type_flags(title: str) -> dict:
    title = title or ""
    return {
        "is_survey": bool(_SURVEY_RE.search(title)),
        "is_dataset": bool(_DATASET_RE.search(title)),
    }


def year_of(published: object) -> int | None:
    text = str(published or "").strip()
    match = re.match(r"(\d{4})", text)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _as_of_date(as_of: dt.date | None) -> dt.date:
    # UTC default matches v1_date's UTC conversion so a local-midnight read
    # does not shift a paper's age by a day around the year boundary.
    return as_of or dt.datetime.now(dt.timezone.utc).date()


def age_years(published: object, as_of: dt.date | None = None) -> tuple[float, bool]:
    """Return ``(age_in_years, dated)`` from a publication date string.

    Precise ``YYYY-MM-DD`` wins; a bare ``YYYY`` is anchored to ``-07-01``
    (mid-year minimises the error when only the year is known — ``published_value``
    falls back to a bare year whenever Semantic Scholar omits ``publicationDate``).
    Undated/unparseable text returns a neutral ``(1.0, False)``; the floor keeps a
    first-day paper from reading as hundreds of citations per year.
    """
    text = str(published or "").strip()
    if not text:
        return 1.0, False
    if re.fullmatch(r"\d{4}", text):
        text = f"{text}-07-01"
    try:
        day = dt.date.fromisoformat(text[:10])
    except ValueError:
        return 1.0, False
    age = (_as_of_date(as_of) - day).days / 365.25
    return max(INFLUENCE_MIN_AGE_YEARS, age), True


def velocity_of(citations: float, age: float) -> float:
    """Citations per year, not rounded (rounding happens at output time).

    ``age`` already carries the floor via :func:`age_years`, but guard it here
    too so a direct caller cannot divide by zero.
    """
    return float(citations) / max(age, INFLUENCE_MIN_AGE_YEARS)


def percentile_rank(values: list[float]) -> list[float]:
    """Fractional rank in ``[0, 1]`` (largest = 1.0); ties share the average rank.

    A single-element cohort scores 0.5, not 1.0: a lone paper has no peer to beat,
    and handing it a perfect percentile would contradict the all-zero cohort case
    where every member scores 0.5.
    """
    n = len(values)
    if n == 0:
        return []
    if n == 1:
        return [0.5]
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return [r / (n - 1) for r in ranks]


def code_strength(title: object, abstract: object, comments: object = "") -> tuple[str, float]:
    """Classify code availability by link strength, returning ``(tier, score)``.

    Strongest first: an official repo beats a self-hosted project page, which
    beats an arbitrary link, which beats a bare prose promise, which beats no
    mention at all (scored neutrally so absence is never a penalty). The tier
    scores live in ``config.INFLUENCE_CODE_TIERS``.
    """
    text = f"{title or ''} {abstract or ''} {comments or ''}"
    scores = dict(INFLUENCE_CODE_TIERS)
    for tier, pattern in CODE_TIER_PATTERNS:
        if pattern.search(text):
            return tier, scores.get(tier, 0.5)
    return "missing", scores.get("missing", 0.5)


def citations_per_year(citation: float, published: object, as_of: dt.date | None = None) -> float:
    """Time-normalized citation velocity: raw count / age, rounded to 1 decimal.

    Thin wrapper over :func:`age_years` + :func:`velocity_of` kept for callers
    (markdown, tests) that want the display value; the scorer uses the unrounded
    pair directly. Unknown dates yield 0.0 so they sort last rather than posing
    as a fresh paper with an enormous velocity.
    """
    age, dated = age_years(published, as_of)
    if not dated:
        return 0.0
    return round(velocity_of(float(citation), age), 1)


def filter_papers(
    papers: list[dict],
    min_year: int | None,
    require_terms: str | None,
    require_title_terms: str | None = None,
    must_terms: str | None = None,
) -> tuple[list[dict], int]:
    """Drop neighbors below a publication-year floor and/or outside a topical term set.

    ``require_terms`` matches against title+abstract (recall-oriented);
    ``require_title_terms`` matches against the title only (precision-oriented field gate);
    ``must_terms`` is a hard AND-gate: a paper is dropped unless at least one must-term
    appears in title+abstract (e.g. the third-person/exo side must be present).
    Unknown-year papers are kept (a citing paper already post-dates its cited seed, so
    dropping them would silently discard valid downstream work). Returns (kept, dropped).
    """
    terms = [t.strip().lower() for t in (require_terms or "").split(",") if t.strip()]
    title_terms = [t.strip().lower() for t in (require_title_terms or "").split(",") if t.strip()]
    must = [t.strip().lower() for t in (must_terms or "").split(",") if t.strip()]
    need_text = bool(must or terms)
    kept: list[dict] = []
    dropped = 0
    for paper in papers:
        year = year_of(paper.get("published"))
        if min_year is not None and year is not None and year < min_year:
            dropped += 1
            continue
        if title_terms:
            title = (paper.get("title") or "").lower()
            if not any(term in title for term in title_terms):
                dropped += 1
                continue
        if need_text:
            text = f"{paper.get('title', '')} {paper.get('abstract', '')}".lower()
            if must and not any(term in text for term in must):
                dropped += 1
                continue
            if terms and not any(term in text for term in terms):
                dropped += 1
                continue
        kept.append(paper)
    return kept, dropped


# ---------------------------------------------------------------------------
# Network: retry/backoff copied from search_arxiv.py (explicit params, no
# option object -- the class methods pass their own values in)
# ---------------------------------------------------------------------------


def _request(
    url: str,
    *,
    user_agent: str,
    api_key: str | None = None,
    retries: int = MAX_RETRIES,
    retry_base_seconds: float = 5.0,
    retry_max_seconds: float = 60.0,
    timeout: float = 20.0,
    data: bytes | None = None,
) -> bytes:
    headers = {"User-Agent": user_agent}
    if data is not None:
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "application/json"
    if api_key:
        headers["x-api-key"] = api_key
    request = urllib.request.Request(url, data=data, headers=headers)
    last_error: Exception | None = None
    attempts = 0
    capped_retries = bounded_retries(retries)
    for attempt in range(capped_retries + 1):
        attempts = attempt + 1
        try:
            with ratelimit.gated_urlopen(request, group="semanticscholar", timeout=timeout) as response:
                return response.read()
        except Exception as exc:  # pragma: no cover - network dependent
            last_error = exc
            if attempt < capped_retries and is_retryable(exc):
                time.sleep(retry_wait_seconds(exc, attempt, retry_base_seconds, retry_max_seconds))
                continue
            break
    raise RuntimeError(f"request to {url} failed after {attempts} attempt(s): {last_error}") from last_error


def fetch_json(
    url: str,
    *,
    user_agent: str,
    api_key: str | None = None,
    retries: int = MAX_RETRIES,
    retry_base_seconds: float = 5.0,
    retry_max_seconds: float = 60.0,
    timeout: float = 20.0,
    data: bytes | None = None,
) -> dict:
    raw = _request(
        url,
        user_agent=user_agent,
        api_key=api_key,
        retries=retries,
        retry_base_seconds=retry_base_seconds,
        retry_max_seconds=retry_max_seconds,
        timeout=timeout,
        data=data,
    )
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:  # pragma: no cover - data dependent
        raise RuntimeError(f"non-JSON response from {url}") from exc


# ---------------------------------------------------------------------------
# Discovery URL
# ---------------------------------------------------------------------------


def neighbor_url(seed_id: str, direction: str, offset: int, limit: int) -> str:
    endpoint = "references" if direction == "references" else "citations"
    params = {"fields": NEIGHBOR_FIELDS, "limit": str(max(1, min(limit, 1000))), "offset": str(max(0, offset))}
    return f"{API_BASE}/paper/ARXIV:{seed_id}/{endpoint}?" + urllib.parse.urlencode(params)


# ---------------------------------------------------------------------------
# Code availability (module-level so tests can patch it; the class method
# forwards its own request options)
# ---------------------------------------------------------------------------


def pwc_repo_count(
    arxiv_id: str,
    *,
    user_agent: str,
    api_key: str | None = None,
    retries: int = MAX_RETRIES,
    retry_base_seconds: float = 5.0,
    retry_max_seconds: float = 60.0,
    timeout: float = 20.0,
) -> tuple[int, bool]:
    """Return (num_repos, known). Unknown when PapersWithCode is unreachable/non-JSON."""
    url = PWC_BASE + "?" + urllib.parse.urlencode({"arxiv_id": arxiv_id})
    options = dict(
        user_agent=user_agent,
        api_key=api_key,
        retries=retries,
        retry_base_seconds=retry_base_seconds,
        retry_max_seconds=retry_max_seconds,
        timeout=timeout,
    )
    try:
        payload = fetch_json(url, **options)
    except Exception:  # pragma: no cover - network dependent
        return 0, False
    results = payload.get("results") or []
    if not results:
        return 0, True
    first = results[0] if isinstance(results[0], dict) else {}
    num = first.get("num_repositories")
    if isinstance(num, (int, float)):
        return int(num), True
    # Fall back to a repository relation URL, if present.
    repo_url = first.get("repositories")
    if isinstance(repo_url, str) and repo_url:
        try:
            repo_payload = fetch_json(repo_url, **options)
        except Exception:  # pragma: no cover
            return 0, False
        return int(repo_payload.get("count") or len(repo_payload.get("results") or [])), True
    return 0, False


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def write_json(path: str | None, data: dict) -> None:
    rendered = json.dumps(data, ensure_ascii=False, indent=2)
    if path:
        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


def write_text(path: str | None, text: str) -> None:
    if path:
        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text, encoding="utf-8")
    else:
        print(text)
