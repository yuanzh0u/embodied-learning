"""OpenReview API v2 conference-notes client and resumable harvester.

Why a term-fanout harvester: ``/notes/search`` requires a ``term``, ranks by
relevance, and caps one term family at 10000 hits (``offset >= 10000`` is a 400
SearchError). Full coverage of a conference's submissions therefore comes from
the union of many broad terms, deduped by note id. Deep offsets are also slow
(offset 2000 ~11s, 3000 ~26s), so the default budget takes only the two fast
head pages (offset 0 and 1000, ``limit=1000``) and buys coverage from breadth:
the 2026-12 ICLR 2027 harvest with this vocabulary reached 42,548 unique notes
against a 42,762-submission conference.

Decisions are NOT harvestable here: the Decision invitation is gated behind a
Cloudflare challenge (403) and ``/notes/search`` returns 0 notes for it. Read
accept/reject labels from the papercopilot table (``papercopilot.py``) instead.

The CLI accepts a raw ``--invitation`` or ``--conference`` + ``--year`` from
``conferences.py``. ICLR lives at ``ICLR.cc/{year}/Conference``; CVPR / ICCV /
ECCV under ``thecvf.com/{VENUE}/{year}/Conference``; 3DV under
``3DV/{year}/Conference``. ICRA / IROS are PaperPlaza-only (no OpenReview
submission venue) and have to go through papercopilot.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from embodied_learning.atomicio import atomic_write_json
from embodied_learning.config import TRANSIENT_HTTP_CODES
from embodied_learning.search.http import fetch_gated_json, retry_after_seconds
from embodied_learning.sources import USER_AGENT

API_BASE = "https://api2.openreview.net/notes/search"
RATE_GROUP = "openreview"

LIMIT = 1000
# Deep pages get slow and the per-term cap is 10000 anyway; two head pages per
# term plus breadth across the vocabulary covers the conference.
DEFAULT_MAX_OFFSET = 1000
DEFAULT_TIMEOUT_S = 240.0
DEFAULT_RETRIES = 8

# Broad ML vocabulary for term fan-out (185 unique; duplicates in the original
# hand-written list are removed by normalise_terms). The union of these families
# approaches full submission coverage.
BROAD_TERM_VOCABULARY: tuple[str, ...] = (
    "learning", "model", "data", "training", "language", "representation", "neural",
    "network", "image", "policy", "generation", "reasoning", "optimization", "agent",
    "agentic", "reinforcement", "vision", "efficient", "benchmark", "retrieval",
    "multimodal", "robot", "code", "graph", "diffusion", "transformer", "alignment",
    "attention", "privacy", "fairness", "video", "audio", "speech", "planning",
    "control", "exploration", "math", "proof", "knowledge", "memory", "embedding",
    "contrastive", "federated", "continual", "meta", "adversarial", "generative",
    "robust", "evaluation", "dataset", "prompt", "llm", "text", "visual", "object",
    "detection", "segmentation", "point", "pose", "camera", "sequence", "state",
    "space", "search", "query", "user", "human", "medical", "biology", "protein",
    "physics", "chemistry", "climate", "scientific", "discovery", "inference",
    "scaling", "sparse", "expert", "context", "decision", "world", "environment",
    "interaction", "simulation", "driving", "manipulation", "navigation", "embodied",
    "tool", "api", "game", "strategy", "safety", "bias", "watermark", "attack",
    "defense", "generalization", "transfer", "domain", "instruction", "thought",
    "reflection", "self", "improve", "evolution", "autonomous", "orchestration",
    "skill", "workflow", "sql", "spreadsheet", "web", "browser", "computer",
    "software", "debug", "repository", "tuning", "distillation", "quantization",
    "compression", "regularization", "bayesian", "causal", "probabilistic", "time",
    "temporal", "spatial", "motion", "trajectory", "sensor", "lidar", "3d", "nerf",
    "gaussian", "splatting", "mesh", "render", "editing", "style", "translation",
    "caption", "vqa", "question", "answer", "conversation", "dialogue",
    "summarization", "classification", "clustering", "anomaly", "outlier",
    "imbalance", "noise", "distribution", "calibration", "uncertainty",
    "interpretability", "explanation", "hyperbolic", "manifold", "topology",
    "differential", "equations", "symbolic", "logic", "formal", "verification",
    "theorem", "constraint", "satisfiability", "heuristic", "bandit", "offline",
    "online", "imitation", "demonstration", "preference", "reward", "rlhf",
    "critique", "feedback", "curriculum",
)


def normalise_terms(terms: list[str]) -> list[str]:
    """Lowercase, strip and dedupe while preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in terms:
        term = str(raw).strip().lower()
        if term and term not in seen:
            seen.add(term)
            out.append(term)
    return out


def load_terms(path: str | Path) -> list[str]:
    """Read a terms file: JSON array of strings or one term per line."""
    text = Path(path).read_text(encoding="utf-8")
    stripped = text.lstrip()
    if stripped.startswith("["):
        return [str(item) for item in json.loads(stripped)]
    return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def _wait_seconds(exc: Exception, attempt: int) -> float:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            delay = retry_after_seconds(exc)
            return (delay if delay is not None else 5.0) + 1.0
        return 8.0
    return 4.0


def search_notes(
    term: str,
    invitation: str,
    *,
    limit: int = LIMIT,
    offset: int = 0,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
) -> dict[str, Any] | None:
    """One ``/notes/search`` page; ``None`` after exhausting retries.

    A 400 is the API's end-of-term signal (offset cap or empty match), so it
    returns an empty page instead of raising. 429 waits ``Retry-After``; the
    403/5xx family backs off; other HTTP errors raise.
    """
    query = urllib.parse.urlencode(
        {"term": term, "invitation": invitation, "limit": limit, "offset": offset}
    )
    url = f"{API_BASE}?{query}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        return fetch_gated_json(
            request, group=RATE_GROUP, timeout=timeout, retries=retries,
            wait=_wait_seconds, retry_http_codes=TRANSIENT_HTTP_CODES | {403},
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            return {"notes": [], "count": 0}
        raise


def load_notes(path: str | Path) -> dict[str, dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    target = Path(path)
    if not target.exists():
        return seen
    with target.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                note = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(note, dict) and note.get("id"):
                seen[note["id"]] = note
    return seen


def append_notes(path: str | Path, notes: list[dict[str, Any]]) -> None:
    """Append only the newly seen notes (the file is append-only, not rewritten)."""
    if not notes:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        for note in notes:
            handle.write(json.dumps(note, ensure_ascii=False) + "\n")


def load_progress(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    if target.exists():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"done_terms": [], "last_term": None}
        if isinstance(data, dict):
            data.setdefault("done_terms", [])
            data.setdefault("last_term", None)
            return data
    return {"done_terms": [], "last_term": None}


def save_progress(path: str | Path, progress: dict[str, Any]) -> None:
    atomic_write_json(Path(path), progress)


def harvest_notes(
    invitation: str,
    terms: list[str],
    *,
    output: str | Path,
    progress_path: str | Path,
    limit: int = LIMIT,
    max_offset: int = DEFAULT_MAX_OFFSET,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    log: Callable[[str], Any] = print,
    fetch: Callable[..., dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Resumable term-fanout harvest of ``invitation`` into one JSONL.

    Each page appends its new notes to the JSONL so a slow/hung page never
    loses progress; a term that failed mid-way is not marked done and is
    retried on resume.
    """
    fetch = fetch or search_notes  # resolved at call time so patching search_notes works
    output = Path(output)
    progress_path = Path(progress_path)
    seen = load_notes(output)
    progress = load_progress(progress_path)
    done = set(progress.get("done_terms") or [])
    terms = normalise_terms(terms)
    log(f"resume: {len(seen)} notes, {len(done)} terms already done")
    for index, term in enumerate(terms):
        if term in done:
            continue
        offset = 0
        stopped = False
        while offset <= max_offset:
            page = fetch(term, invitation, limit=limit, offset=offset, timeout=timeout, retries=retries)
            if page is None:
                log(f"  [{term}] fetch failed at offset {offset}; stopping term")
                stopped = True
                break
            notes = page.get("notes") or []
            if not notes:
                break
            new_notes = []
            for note in notes:
                note_id = note.get("id")
                if note_id and note_id not in seen:
                    seen[note_id] = note
                    new_notes.append(note)
            append_notes(output, new_notes)
            log(f"  [{term}] off={offset} got={len(notes)} new={len(new_notes)} unique={len(seen)}")
            count = int(page.get("count") or 0)
            if offset + len(notes) >= count or len(notes) < limit:
                break
            offset += limit
        if not stopped:
            done.add(term)
        save_progress(progress_path, {"done_terms": sorted(done), "last_term": term})
        log(f"term {index + 1}/{len(terms)} '{term}' done: unique {len(seen)}")
    return {"unique": len(seen), "terms_done": len(done), "terms_total": len(terms)}


def resolve_invitation(args: Any) -> str | None:
    """Pick ``--invitation`` directly, else build it from ``--conference`` + ``--year``."""
    invitation = getattr(args, "invitation", None)
    if invitation:
        return invitation
    conference = getattr(args, "conference", None)
    year = getattr(args, "year", None)
    if not conference:
        print("pass --invitation, or --conference and --year", file=sys.stderr)
        return None
    if not year:
        print("--conference needs --year (e.g. --conference 3dv --year 2025)", file=sys.stderr)
        return None
    from embodied_learning.search import conferences

    try:
        return conferences.invitation_for(conference, year)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return None


def run(args: Any) -> int:
    """`harvest-openreview`: term-fanout submission harvest (resumable)."""
    invitation = resolve_invitation(args)
    if not invitation:
        return 2
    terms = list(getattr(args, "term", None) or [])
    terms_file = getattr(args, "terms_file", None)
    if terms_file:
        terms.extend(load_terms(terms_file))
    if getattr(args, "use_vocabulary", False):
        terms.extend(BROAD_TERM_VOCABULARY)
    if not terms:
        print("no terms: pass --term, --terms-file, or --use-vocabulary", file=sys.stderr)
        return 2
    output = Path(args.output)
    progress_path = (
        Path(args.progress) if getattr(args, "progress", None)
        else output.with_name(output.stem + ".progress.json")
    )
    print(f"invitation: {invitation}", flush=True)
    summary = harvest_notes(
        invitation,
        terms,
        output=output,
        progress_path=progress_path,
        limit=int(getattr(args, "limit", LIMIT)),
        max_offset=int(getattr(args, "max_offset", DEFAULT_MAX_OFFSET)),
        timeout=float(getattr(args, "timeout", DEFAULT_TIMEOUT_S)),
        retries=int(getattr(args, "retries", DEFAULT_RETRIES)),
    )
    print(
        f"DONE unique={summary['unique']} terms_done={summary['terms_done']}"
        f"/{summary['terms_total']} -> {output}"
    )
    if summary["unique"] == 0:
        print(
            "WARNING: 0 notes harvested — check --invitation/--conference (or the API is unavailable)",
            file=sys.stderr,
        )
    return 0
