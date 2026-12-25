"""papercopilot conference-table harvester (decisions, ratings, abstracts).

OpenReview's Decision invitation is gated (see ``openreview.py``), so
accept/reject labels for a conference are read from papercopilot's public
paper list, which syncs the OpenReview decisions into an HTML table.

The table is served page-wise by ``wp-admin/admin-ajax.php``:
``action=load_paperlist`` with ``batch`` as the page key — batch 0 returns 100
rows, every later batch 1500 — and each response carries
``offset``/``loaded_to``/``has_more``/``total``. The harvester caches each
batch response as ``raw_dir/batch_NNNN.json`` (a killed poll resumes from the
next uncached batch) and stitches all batches by OpenReview forum id into one
CSV: ``forum, idx, title, session, decision, rating, keywords, abstract``.

Works for every papercopilot conference (``conf`` slug; see
``conferences.py`` for the registered set: iclr, cvpr, iccv, eccv, 3dv, iros,
icra). Venue-specific table differences handled in ``parse_rows`` / ``stitch``:
empty forum links (ICCV 2023 → keyed by ``idx``), quoted titles (ECCV), and
venues where the "forum" value is the IEEE Xplore document id (ICRA/IROS).
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from embodied_learning.atomicio import atomic_write_json, atomic_write_text
from embodied_learning.search.http import fetch_gated_json

AJAX_URL = "https://papercopilot.com/wp-admin/admin-ajax.php"
RATE_GROUP = "papercopilot"
USER_AGENT = "Mozilla/5.0"
DEFAULT_TIMEOUT_S = 90.0
DEFAULT_RETRIES = 5
# Pacing already comes from the machine-wide gate (DEFAULT_INTERVALS["papercopilot"]);
# this is only an optional extra pause (0 by default).
DEFAULT_SLEEP_S = 0.0

CSV_COLUMNS = ["forum", "idx", "title", "session", "decision", "rating", "keywords", "abstract"]


# papercopilot's ajax `conf` slug differs from its paper-list page slug for some venues.
_PAPER_LIST_SLUG = {"siggraphasia": "siggraph-asia"}


def referer_url(conf: str, year: str | int) -> str:
    slug = _PAPER_LIST_SLUG.get(conf, conf)
    return f"https://papercopilot.com/paper-list/{slug}-paper-list/{slug}-{year}-paper-list/"


def resolve_conf(conf: str) -> str:
    """Map a conference id to its papercopilot ``conf`` slug; unknown ids pass through lowercased."""
    from embodied_learning.search import conferences

    known = conferences.get_conference(conf)
    if known is not None:
        if not known.papercopilot_conf:
            raise ValueError(f"{known.id}: no papercopilot conf slug registered")
        return known.papercopilot_conf
    return str(conf).strip().lower()


def _clean(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", text).strip()


def fetch_batch(
    batch: int,
    *,
    conf: str,
    year: str | int,
    track: str = "main",
    mode: str = "detail",
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
) -> dict[str, Any] | None:
    """One batch page from the admin-ajax endpoint; ``None`` after retries."""
    conf = resolve_conf(conf)
    params = {
        "action": "load_paperlist",
        "batch": batch,
        "mode": mode,
        "conf": conf,
        "year": str(year),
        "track": track,
    }
    url = f"{AJAX_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "X-Requested-With": "XMLHttpRequest",
            "Referer": referer_url(conf, year),
        },
    )
    try:
        return fetch_gated_json(
            request, group=RATE_GROUP, timeout=timeout, retries=retries,
            wait=lambda exc, attempt: 5 + attempt * 3,
        )
    except urllib.error.HTTPError:
        return None


def parse_rows(html: str) -> list[dict[str, str]]:
    """Parse the paper-list HTML table into row dicts.

    Row identity is the OpenReview forum id when the table links one; some
    venues leave it empty (ICCV 2023), in which case ``forum`` is empty and
    stitching keys the row by ``idx``. Titles are unquoted when the table
    wraps them (ECCV) and trailing " -" artifacts are stripped.
    """
    rows: list[dict[str, str]] = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        cells = [_clean(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(cells) < 2 or not cells[1]:
            continue
        forum = re.search(r"forum\?id=([\w-]+)", tr)
        title = re.sub(r"\s*-\s*$", "", cells[1])
        if len(title) > 1 and title.startswith('"') and title.endswith('"'):
            title = title[1:-1].strip()
        rows.append(
            {
                "forum": forum.group(1) if forum else "",
                "idx": cells[0],
                "title": title,
                "session": cells[2] if len(cells) > 2 else "",
                "decision": cells[3] if len(cells) > 3 else "",
                "abstract": cells[4] if len(cells) > 4 else "",
                "keywords": cells[5] if len(cells) > 5 else "",
                "rating": cells[6] if len(cells) > 6 else "",
            }
        )
    return rows


def row_key(row: dict[str, str]) -> str:
    """Stable row identity across batches: forum id, else the row index."""
    return row.get("forum") or f"idx:{row.get('idx', '')}"


def stitch(raw_dir: str | Path, output_csv: str | Path) -> dict[str, Any]:
    """Merge every cached batch by row identity and write the stitched CSV."""
    raw_dir = Path(raw_dir)
    merged: dict[str, dict[str, str]] = {}
    for path in sorted(raw_dir.glob("batch_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for row in parse_rows(data.get("html", "")):
            merged[row_key(row)] = row

    def _idx(row: dict[str, str]) -> int:
        try:
            return int(row.get("idx") or 0)
        except ValueError:
            return 0

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in sorted(merged.values(), key=_idx):
        writer.writerow({column: row.get(column, "") for column in CSV_COLUMNS})
    atomic_write_text(Path(output_csv), buffer.getvalue())
    decisions = Counter(row.get("decision", "") for row in merged.values())
    return {"unique": len(merged), "decisions": dict(decisions), "csv": str(output_csv)}


def harvest_paperlist(
    conf: str,
    year: str | int,
    *,
    track: str = "main",
    mode: str = "detail",
    raw_dir: str | Path,
    output_csv: str | Path | None = None,
    sleep_seconds: float = DEFAULT_SLEEP_S,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    log: Callable[[str], Any] = print,
    fetch: Callable[..., dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Poll batches until ``has_more`` is false, caching each raw response."""
    conf = resolve_conf(conf)
    fetch = fetch or fetch_batch  # resolved at call time so patching fetch_batch works
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    batch = 0
    while True:
        path = raw_dir / f"batch_{batch:04d}.json"
        cached = path.exists()
        if cached:
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = fetch(batch, conf=conf, year=year, track=track, mode=mode, timeout=timeout, retries=retries)
            if data is None:
                log(f"batch {batch}: fetch failed, stop")
                return {"unique": 0, "failed_batch": batch, "decisions": {}}
            atomic_write_json(path, data)
        row_count = data.get("count")
        has_more = data.get("has_more")
        if isinstance(has_more, str):
            has_more = has_more.strip().lower() not in ("", "0", "false", "no")
        log(
            f"batch {batch}: rows={row_count} offset={data.get('offset')} "
            f"loaded_to={data.get('loaded_to')} has_more={has_more} "
            f"total={data.get('total')}"
        )
        if not has_more:
            break
        batch += 1
        if not cached and sleep_seconds > 0:
            time.sleep(sleep_seconds)
    if output_csv is None:
        output_csv = raw_dir / "paperlist_rows.csv"
    summary = stitch(raw_dir, output_csv)
    summary["batches"] = batch + 1
    return summary


def run(args: Any) -> int:
    """`harvest-papercopilot`: resumable batch poll -> stitched CSV."""
    raw_dir = Path(args.raw_dir)
    summary = harvest_paperlist(
        args.conf,
        args.year,
        track=getattr(args, "track", "main"),
        mode=getattr(args, "mode", "detail"),
        raw_dir=raw_dir,
        output_csv=Path(args.output) if getattr(args, "output", None) else None,
        sleep_seconds=float(getattr(args, "sleep_seconds", DEFAULT_SLEEP_S)),
        timeout=float(getattr(args, "timeout", DEFAULT_TIMEOUT_S)),
        retries=int(getattr(args, "retries", DEFAULT_RETRIES)),
    )
    if summary.get("failed_batch") is not None:
        print(f"failed at batch {summary['failed_batch']}; cached batches kept", file=sys.stderr)
        return 1
    print(f"DONE: {summary['unique']} unique forums -> {summary.get('csv', '')}")
    print("decisions:", summary.get("decisions", {}))
    return 0
