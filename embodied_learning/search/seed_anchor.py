"""Resolve user-supplied seed arXiv IDs to local-snapshot metadata records.

A seed used to reach the candidate registry only by luck: keyword retrieval can
rank a just-published seed below the per-query cut (`seeds` strategy skips
keyword retrieval entirely), citation expansion deliberately excludes the seed
from its own candidate set, and the known-works round only probes papers that
discovery already returned. The anchor round closes that hole — each ID is
looked up directly in the local snapshot (SQLite primary-key row, or one JSONL
pass), independent of query matching.

The date window does not filter seeds: the seed is the user's own framing of
the topic, so an out-of-window seed is still returned; the caller reports the
mismatch instead of silently dropping it.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path

from embodied_learning.search.arxiv_snapshot import record_to_paper

_DB_SUFFIXES = (".sqlite", ".sqlite3", ".db")
_PAPER_COLUMNS = (
    "id", "title", "abstract", "authors", "comments", "journal_ref",
    "categories", "v1_date", "update_date", "authors_parsed",
)


def _paper_from_row(row: tuple) -> dict:
    (arxiv_id, title, abstract, authors, comments, journal_ref,
     categories, v1_date, update_date, authors_parsed) = row
    record = {
        "id": arxiv_id,
        "title": title,
        "abstract": abstract,
        "authors": authors,
        "comments": comments,
        "journal-ref": journal_ref,
        "categories": categories,
        # The db stores no per-version dates; record_to_paper would fall back
        # to update_date, so the exact v1 timestamp is restored below.
        "versions": [{"version": "v1", "created": None}],
        "update_date": update_date,
        "authors_parsed": json.loads(authors_parsed or "[]"),
    }
    paper = record_to_paper(record, "seed-anchor", f'id:"{arxiv_id}"')
    if v1_date:
        paper["published"] = dt.datetime.fromtimestamp(
            v1_date, tz=dt.timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
    return paper


def _resolve_sqlite(seed_ids: list[str], db_path: str) -> tuple[list[dict], list[str], list[str]]:
    from embodied_learning.search.arxiv_snapshot_db import connect_readonly

    try:
        connection = connect_readonly(db_path)
    except sqlite3.Error as exc:
        return [], list(seed_ids), [f"快照库打不开：{exc}"]
    try:
        marks = ",".join("?" * len(seed_ids))
        rows = connection.execute(
            f"SELECT {', '.join(_PAPER_COLUMNS)} FROM papers WHERE id IN ({marks})",
            seed_ids,
        ).fetchall()
    except sqlite3.Error as exc:
        return [], list(seed_ids), [f"快照库查询失败：{exc}"]
    finally:
        connection.close()
    by_id = {str(row[0]): _paper_from_row(tuple(row)) for row in rows}
    # Seed order, not row order: the registry batch order must be deterministic.
    papers = [by_id[seed] for seed in seed_ids if seed in by_id]
    unresolved = [seed for seed in seed_ids if seed not in by_id]
    return papers, unresolved, []


def _resolve_jsonl(seed_ids: list[str], jsonl_path: str) -> tuple[list[dict], list[str], list[str]]:
    wanted = set(seed_ids)
    found: dict[str, dict] = {}
    notes: list[str] = []
    try:
        with open(jsonl_path, "r", encoding="utf-8") as handle:
            for line in handle:
                if not wanted or not any(seed in line for seed in wanted):
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                arxiv_id = str(record.get("id") or "")
                if arxiv_id in wanted:
                    found[arxiv_id] = record_to_paper(record, "seed-anchor", f'id:"{arxiv_id}"')
                    wanted.discard(arxiv_id)
                if not wanted:
                    break
    except OSError as exc:
        return [], list(seed_ids), [f"快照不可读：{exc}"]
    if wanted:
        notes.append(f"快照中未命中 {len(wanted)} 个种子：{', '.join(sorted(wanted))}")
    papers = [found[seed] for seed in seed_ids if seed in found]
    unresolved = [seed for seed in seed_ids if seed not in found]
    return papers, unresolved, notes


def resolve_seed_papers(
    seed_ids: list[str], snapshot_path: str | None
) -> tuple[list[dict], list[str], list[str]]:
    """(papers, unresolved_ids, notes) — never raises on an unreadable snapshot.

    ``papers`` are ``record_to_paper`` dicts with ``query_label="seed-anchor"``
    in seed order; ``notes`` carries human-readable degradation reasons for the
    caller to log (the anchor round is best-effort, the run still proceeds)."""
    ids = [str(seed).strip() for seed in seed_ids if str(seed).strip()]
    if not ids:
        return [], [], []
    if not snapshot_path:
        return [], ids, []
    path = Path(snapshot_path)
    if not path.is_file():
        return [], ids, [f"快照不可读：{path}"]
    if path.suffix.lower() in _DB_SUFFIXES:
        return _resolve_sqlite(ids, str(path))
    return _resolve_jsonl(ids, str(path))
