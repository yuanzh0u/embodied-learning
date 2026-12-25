#!/usr/bin/env python3
"""Tests for the OpenAlex journal harvester and journal catalog.

No network: pages are supplied by a fake fetcher; the rate-limit state dir is
redirected so gate files stay out of the user's cache.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

os.environ.setdefault("EMBODIED_RATELIMIT_DIR", tempfile.mkdtemp(prefix="ratelimit-test-"))
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from embodied_learning.search import journals, openalex  # noqa: E402


class AbstractTest(unittest.TestCase):
    def test_reconstruct_abstract_orders_positions(self) -> None:
        index = {"world": [1], "hello": [0], "again": [2]}
        self.assertEqual(openalex.reconstruct_abstract(index), "hello world again")

    def test_reconstruct_empty(self) -> None:
        self.assertEqual(openalex.reconstruct_abstract(None), "")
        self.assertEqual(openalex.reconstruct_abstract({}), "")

    def test_normalise_work(self) -> None:
        work = {
            "id": "https://openalex.org/W123",
            "doi": "https://doi.org/10.1109/tpami.2024.1",
            "title": "A  Paper",
            "publication_year": 2024,
            "type": "article",
            "abstract_inverted_index": {"a": [0], "b": [1]},
            "authorships": [{"author": {"display_name": "A Author"}}],
        }
        record = openalex.normalise_work(work, "tpami")
        self.assertEqual(record["openalex_id"], "W123")
        self.assertEqual(record["doi"], "10.1109/tpami.2024.1")
        self.assertEqual(record["abstract"], "a b")
        self.assertEqual(record["abstract_source"], "openalex")
        self.assertEqual(record["authors"], "A Author")


class HarvestJournalTest(unittest.TestCase):
    def _page(self, ids, count=3):
        return {
            "meta": {"count": count},
            "results": [
                {
                    "id": f"https://openalex.org/{wid}",
                    "title": f"Title {wid}",
                    "publication_year": 2024,
                    "abstract_inverted_index": {"abs": [0]},
                    "type": "article",
                }
                for wid in ids
            ],
        }

    def test_page_paging_and_resume(self) -> None:
        pages = {
            1: self._page(["W1", "W2"], count=3),
            2: self._page(["W2", "W3"], count=3),
        }
        calls = []

        def fake_fetch(source_id, *, page, **kwargs):
            calls.append(page)
            return pages.get(page)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "works.jsonl"
            prog = Path(tmp) / "works.progress.json"
            summary = openalex.harvest_journal(
                "tpami", "S1", from_date="2024-01-01", to_date="2026-12-31",
                output=out, progress_path=prog, per_page=2,
                fetch=fake_fetch, log=lambda _m: None,
            )
            self.assertTrue(summary["done"])
            self.assertEqual(summary["unique"], 3)
            self.assertEqual(calls, [1, 2])
            records = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["openalex_id"] for r in records], ["W1", "W2", "W3"])

            # Already complete: must not refetch.
            calls.clear()
            summary = openalex.harvest_journal(
                "tpami", "S1", from_date="2024-01-01", to_date="2026-12-31",
                output=out, progress_path=prog, per_page=2,
                fetch=fake_fetch, log=lambda _m: None,
            )
            self.assertTrue(summary["done"])
            self.assertEqual(summary["unique"], 3)
            self.assertEqual(calls, [])

    def test_failed_page_keeps_progress(self) -> None:
        def fake_fetch(source_id, *, page, **kwargs):
            return None

        with tempfile.TemporaryDirectory() as tmp:
            summary = openalex.harvest_journal(
                "ijcv", "S2", from_date="2024-01-01", to_date="2026-12-31",
                output=Path(tmp) / "w.jsonl", progress_path=Path(tmp) / "w.progress.json",
                fetch=fake_fetch, log=lambda _m: None,
            )
            self.assertFalse(summary["done"])


class JournalCatalogTest(unittest.TestCase):
    def test_requested_journals_present(self) -> None:
        for ident in ("tpami", "ijcv", "tog", "ral"):
            journal = journals.get_journal(ident)
            self.assertIsNotNone(journal, ident)
            self.assertTrue(journal.openalex_source_id.startswith("S"))

    def test_list_journals_cli_json(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = journals.run(Namespace(format="json"))
        self.assertEqual(code, 0)
        rows = json.loads(buffer.getvalue())
        self.assertTrue({row["id"] for row in rows} >= {"tpami", "ijcv", "tog", "ral"})

    def test_run_rejects_unknown_journal(self) -> None:
        args = Namespace(journal="nope", from_date="2024-01-01", to_date="2026-12-31")
        err = io.StringIO()
        with redirect_stderr(err):
            code = openalex.run(args)
        self.assertEqual(code, 2)
        self.assertIn("unknown journal", err.getvalue())


if __name__ == "__main__":
    unittest.main()
