"""OpenAlex journal-article harvester (abstracts via abstract_inverted_index).

OpenAlex's ``/works`` endpoint can filter by source id + publication date range
and returns the abstract as an inverted index (word -> positions). It is walked
with numbered pages (``page=1..N``, ``per-page=200``) because cursor paging past
page 1 requires an API key; page paging reaches the first 10,000 results
without a key (enough for a journal's 3-year window after filtering). Each page
is appended to the output JSONL and the page number saved to a progress file so
a killed run resumes from the last page. Pacing goes through the ``openalex``
rate-limit group.

Set ``OPENALEX_API_KEY`` to send a key (raises the shared anonymous budget).
A 429 usually means the shared no-key daily budget for this IP is spent; the
fetcher backs off until retries are exhausted and the harvester stops with its
progress intact.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from embodied_learning.atomicio import atomic_write_json
from embodied_learning.search.http import fetch_gated_json

API_BASE = "https://api.openalex.org/works"
RATE_GROUP = "openalex"
USER_AGENT = "embodied-ai-literature-hub/1.0 (local research workflow; mailto:research@example.com)"
PER_PAGE = 200
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_RETRIES = 4
SELECT = (
    "id,doi,title,abstract_inverted_index,publication_year,publication_date,"
    "type,authorships,primary_location"
)


def reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    """Rebuild plain text from OpenAlex's {word: [positions]} inverted index."""
    if not inverted_index:
        return ""
    ordered: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        for position in positions or []:
            ordered.append((position, word))
    ordered.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in ordered)


def fetch_work_page(
    source_id: str,
    *,
    from_date: str,
    to_date: str,
    page: int = 1,
    per_page: int = PER_PAGE,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
) -> dict[str, Any] | None:
    """One numbered page of works for a source; ``None`` after retries."""
    params = {
        "filter": (
            f"primary_location.source.id:{source_id},"
            f"from_publication_date:{from_date},to_publication_date:{to_date}"
        ),
        "per-page": per_page,
        "page": page,
        "select": SELECT,
    }
    api_key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if api_key:
        params["api_key"] = api_key
    url = API_BASE + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return fetch_gated_json(
        request, group=RATE_GROUP, timeout=timeout, retries=retries,
        wait=lambda exc, attempt: (
            (10 + attempt * 10) if isinstance(exc, urllib.error.HTTPError)
            else (5 + attempt * 5)
        ),
    )


def normalise_work(work: dict[str, Any], journal_id: str) -> dict[str, Any]:
    authors = []
    for item in work.get("authorships") or []:
        name = (item.get("author") or {}).get("display_name") or ""
        if name:
            authors.append(name)
    abstract = reconstruct_abstract(work.get("abstract_inverted_index"))
    doi = str(work.get("doi") or "")
    return {
        "journal": journal_id,
        "year": work.get("publication_year"),
        "source": "openalex",
        "openalex_id": str(work.get("id") or "").rsplit("/", 1)[-1],
        "doi": doi.replace("https://doi.org/", ""),
        "title": " ".join(str(work.get("title") or "").split()),
        "abstract": abstract,
        "abstract_source": "openalex" if abstract else "",
        "authors": "; ".join(authors),
        "type": work.get("type") or "",
        "url": doi or str(work.get("id") or ""),
    }


def harvest_journal(
    journal_id: str,
    source_id: str,
    *,
    from_date: str,
    to_date: str,
    output: str | Path,
    progress_path: str | Path | None = None,
    per_page: int = PER_PAGE,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    log: Callable[[str], Any] = print,
    fetch: Callable[..., dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Page through all works of ``source_id`` into a resumable JSONL."""
    fetch = fetch or fetch_work_page  # resolved at call time so patching works
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    prog = Path(progress_path) if progress_path else out.with_name(out.stem + ".progress.json")
    seen: set[str] = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("openalex_id"):
                seen.add(record["openalex_id"])
    state: dict[str, Any] = {"page": 1, "pages": 0, "done": False}
    if prog.exists():
        try:
            state.update(json.loads(prog.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            pass
    if state.get("done"):
        log(f"{journal_id}: already complete ({len(seen)} records)")
        return {"journal": journal_id, "unique": len(seen), "pages": int(state.get("pages") or 0), "done": True}
    page_number = int(state.get("page") or 1)
    pages = int(state.get("pages") or 0)
    while True:
        payload = fetch(
            source_id, from_date=from_date, to_date=to_date, page=page_number,
            per_page=per_page, timeout=timeout, retries=retries,
        )
        if payload is None:
            log(f"{journal_id}: fetch failed at page {page_number}; progress kept")
            return {"journal": journal_id, "unique": len(seen), "pages": pages, "done": False}
        results = payload.get("results") or []
        lines = []
        for work in results:
            work_id = str(work.get("id") or "").rsplit("/", 1)[-1]
            if not work_id or work_id in seen:
                continue
            seen.add(work_id)
            lines.append(json.dumps(normalise_work(work, journal_id), ensure_ascii=False))
        if lines:
            with out.open("a", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
        pages += 1
        meta = payload.get("meta") or {}
        count = int(meta.get("count") or 0)
        log(f"{journal_id}: page {page_number} got={len(results)} unique={len(seen)} total={count}")
        if not results or len(results) < per_page or (count and page_number * per_page >= count):
            atomic_write_json(prog, {"page": page_number + 1, "pages": pages, "done": True})
            return {"journal": journal_id, "unique": len(seen), "pages": pages, "done": True}
        page_number += 1
        atomic_write_json(prog, {"page": page_number, "pages": pages, "done": False})


def run(args: Any) -> int:
    """`harvest-openalex`: cursor-page journal works (resumable JSONL)."""
    from embodied_learning.search import journals

    ident = str(args.journal).strip()
    if ident.upper().startswith("S") and ident[1:].isdigit():
        journal_id, source_id = ident, ident
    else:
        journal = journals.get_journal(ident)
        if journal is None:
            known = ", ".join(journals.JOURNALS)
            print(f"unknown journal {ident!r} (known: {known})", file=sys.stderr)
            return 2
        journal_id, source_id = journal.id, journal.openalex_source_id
    output = Path(args.output) if getattr(args, "output", None) else Path(f"{journal_id}_works.jsonl")
    progress_path = Path(args.progress) if getattr(args, "progress", None) else None
    summary = harvest_journal(
        journal_id,
        source_id,
        from_date=args.from_date,
        to_date=args.to_date,
        output=output,
        progress_path=progress_path,
        per_page=int(getattr(args, "per_page", PER_PAGE)),
        timeout=float(getattr(args, "timeout", DEFAULT_TIMEOUT_S)),
        retries=int(getattr(args, "retries", DEFAULT_RETRIES)),
    )
    print(
        f"{'DONE' if summary['done'] else 'INCOMPLETE'} {journal_id}: "
        f"unique={summary['unique']} pages={summary['pages']} -> {output}"
    )
    return 0 if summary["done"] else 1
