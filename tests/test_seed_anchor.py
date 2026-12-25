"""Seed anchor round: seed arXiv IDs must reach the candidate registry without
depending on a keyword query happening to return them.

The mechanics pinned here: direct snapshot lookup by ID (SQLite row / JSONL
pass, no query matching, no date filter), seed order preserved, unresolved IDs
reported instead of silently dropped, and the driver forcing a resolved seed
the selector left out into the extraction queue.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from embodied_learning.search.arxiv_snapshot_db import build_db  # noqa: E402
from embodied_learning.search.seed_anchor import resolve_seed_papers  # noqa: E402

RECORDS = [
    {
        "id": "2611.32816",
        "title": "SpatialArena: Where Do Geometric Foundation Models Stand?",
        "abstract": "A benchmark evaluating geometric foundation models.",
        "authors": "A. Author, B. Author",
        "categories": "cs.CV",
        "versions": [{"version": "v1", "created": "Tue, 25 Nov 2026 18:00:00 GMT"}],
        "update_date": "2026-11-25",
        "comments": "",
        "journal-ref": "",
    },
    {
        "id": "2611.36099",
        "title": "Reconsolidatable Streaming 3D Reconstruction",
        "abstract": "Streaming reconstruction with reconsolidation.",
        "authors": "C. Author",
        "categories": "cs.CV",
        "versions": [{"version": "v1", "created": "Mon, 30 Nov 2026 12:00:00 GMT"}],
        "update_date": "2026-11-30",
        "comments": "",
        "journal-ref": "",
    },
]


def build_snapshot(tmp: Path) -> Path:
    jsonl = tmp / "snapshot.jsonl"
    jsonl.write_text(
        "".join(json.dumps(record) + "\n" for record in RECORDS), encoding="utf-8")
    db = tmp / "snapshot.sqlite"
    build_db(str(jsonl), str(db), progress_every=10**9)
    return db


class SeedAnchorResolveTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.tmp = Path(self.tmpdir.name)
        self.db = build_snapshot(self.tmp)

    def test_sqlite_lookup_returns_seed_in_order(self):
        papers, unresolved, notes = resolve_seed_papers(
            ["2611.36099", "2611.32816"], str(self.db))
        self.assertEqual([paper["arxiv_id"] for paper in papers],
                         ["2611.36099", "2611.32816"])
        self.assertEqual(unresolved, [])
        self.assertEqual(notes, [])
        self.assertTrue(papers[0]["title"].startswith("Reconsolidatable"))
        # No date filter: a seed submitted after any run window still resolves.
        self.assertTrue(papers[0]["published"].startswith("2026-11-30"))
        self.assertEqual(papers[0]["query_label"], "seed-anchor")

    def test_unresolved_ids_reported_not_dropped(self):
        papers, unresolved, _ = resolve_seed_papers(
            ["2611.32816", "9999.99999"], str(self.db))
        self.assertEqual([paper["arxiv_id"] for paper in papers], ["2611.32816"])
        self.assertEqual(unresolved, ["9999.99999"])

    def test_jsonl_lookup_matches_sqlite(self):
        papers, unresolved, _ = resolve_seed_papers(
            ["2611.32816"], str(self.tmp / "snapshot.jsonl"))
        self.assertEqual([paper["arxiv_id"] for paper in papers], ["2611.32816"])
        self.assertEqual(unresolved, [])

    def test_missing_or_unreadable_snapshot_degrades(self):
        papers, unresolved, notes = resolve_seed_papers(
            ["2611.32816"], str(self.tmp / "does-not-exist.sqlite"))
        self.assertEqual(papers, [])
        self.assertEqual(unresolved, ["2611.32816"])
        self.assertTrue(notes)
        self.assertEqual(resolve_seed_papers(["2611.32816"], None), ([], ["2611.32816"], []))

    def test_empty_seed_list_is_a_noop(self):
        self.assertEqual(resolve_seed_papers([], str(self.db)), ([], [], []))


class ForceSeedsIntoScreeningTest(unittest.TestCase):
    """A resolved seed the selector left out must still queue for full text —
    otherwise the seed is forced to the front of the deep-read order and then
    fails for lack of extraction."""

    def test_seed_not_selected_is_appended_once(self):
        from embodied_learning.wiki.run import driver

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "search-seeds.json").write_text(json.dumps({
                "papers": [
                    {"arxiv_id": "2611.32816", "title": "SpatialArena"},
                    {"arxiv_id": "2604.14141", "title": "LingBot-Map"},
                ],
            }), encoding="utf-8")
            (run_dir / "screening.json").write_text(json.dumps({
                "selection_rule": {"strategy": "smart-jev", "detail": "x"},
                "candidates": [{"arxiv_id": "2604.14141", "title": "LingBot-Map",
                                "status": "full-text-queued"}],
            }), encoding="utf-8")
            (run_dir / "screening-ids.txt").write_text("2604.14141\n", encoding="utf-8")
            screened = ["2604.14141"]

            added = driver.force_seeds_into_screening(
                run_dir, run_dir / "screening.json", run_dir / "screening-ids.txt",
                run_dir / "search-seeds.json", screened)

            self.assertEqual(added, ["2611.32816"])
            self.assertEqual(screened, ["2604.14141", "2611.32816"])
            ids = (run_dir / "screening-ids.txt").read_text(encoding="utf-8").split()
            self.assertEqual(ids, ["2604.14141", "2611.32816"])
            rows = json.loads((run_dir / "screening.json").read_text(encoding="utf-8"))["candidates"]
            self.assertEqual([row["arxiv_id"] for row in rows],
                             ["2604.14141", "2611.32816"])
            self.assertIn("seed-anchor", rows[1]["selection_detail"])

    def test_no_seed_output_is_a_noop(self):
        from embodied_learning.wiki.run import driver

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "screening-ids.txt").write_text("1\n", encoding="utf-8")
            screened = ["1"]
            self.assertEqual(
                driver.force_seeds_into_screening(
                    run_dir, run_dir / "screening.json", run_dir / "screening-ids.txt",
                    run_dir / "search-seeds.json", screened),
                [])
            self.assertEqual(screened, ["1"])


if __name__ == "__main__":
    unittest.main()
