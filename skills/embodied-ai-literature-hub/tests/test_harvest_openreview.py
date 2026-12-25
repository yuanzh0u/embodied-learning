#!/usr/bin/env python3
"""Tests for the OpenReview term-fanout harvester (search/openreview.py).

Network is mocked (no live OpenReview calls); the rate-limit state dir is
redirected so gate files never touch the user's real state.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

os.environ.setdefault("EMBODIED_RATELIMIT_DIR", tempfile.mkdtemp(prefix="ratelimit-test-"))
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from embodied_learning import ratelimit  # noqa: E402
from embodied_learning.search import openreview  # noqa: E402


class FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class SearchNotesTest(unittest.TestCase):
    def test_request_carries_term_invitation_and_offset(self) -> None:
        captured = {}

        def fake_gated(request, **kwargs):
            captured["url"] = request.full_url
            captured["group"] = kwargs.get("group")
            return FakeResponse({"notes": [{"id": "n1"}], "count": 1})

        with mock.patch.object(ratelimit, "gated_urlopen", side_effect=fake_gated):
            page = openreview.search_notes("agent", "ICLR.cc/2027/Conference/-/Submission", limit=50, offset=50)

        self.assertEqual(page["notes"], [{"id": "n1"}])
        self.assertIn("term=agent", captured["url"])
        self.assertIn("offset=50", captured["url"])
        self.assertIn("limit=50", captured["url"])
        self.assertIn("ICLR.cc%2F2027%2FConference%2F-%2FSubmission", captured["url"])
        self.assertEqual(captured["group"], "openreview")

    def test_400_means_end_of_term(self) -> None:
        error = urllib.error.HTTPError("https://api2.openreview.net/notes/search", 400, "bad", None, None)
        with mock.patch.object(ratelimit, "gated_urlopen", side_effect=error):
            page = openreview.search_notes("agent", "INV", retries=1)
        self.assertEqual(page, {"notes": [], "count": 0})

    def test_transient_500_is_retried(self) -> None:
        error = urllib.error.HTTPError("https://api2.openreview.net/notes/search", 500, "err", None, None)
        responses = [error, FakeResponse({"notes": [{"id": "n1"}], "count": 1})]

        def fake_gated(*args, **kwargs):
            item = responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with mock.patch.object(ratelimit, "gated_urlopen", side_effect=fake_gated), \
             mock.patch("time.sleep"):
            page = openreview.search_notes("agent", "INV", retries=2)
        self.assertEqual(page["notes"], [{"id": "n1"}])

    def test_exhausted_retries_returns_none(self) -> None:
        error = urllib.error.HTTPError("https://api2.openreview.net/notes/search", 500, "err", None, None)
        with mock.patch.object(ratelimit, "gated_urlopen", side_effect=error), \
             mock.patch("time.sleep"):
            page = openreview.search_notes("agent", "INV", retries=2)
        self.assertIsNone(page)


class TermHelpersTest(unittest.TestCase):
    def test_normalise_dedupes_and_lowercases(self) -> None:
        self.assertEqual(openreview.normalise_terms(["Agent", " agent ", "graph", "", "Graph"]), ["agent", "graph"])

    def test_vocabulary_has_no_duplicates(self) -> None:
        terms = openreview.BROAD_TERM_VOCABULARY
        self.assertEqual(len(terms), len(set(terms)))
        self.assertIn("agent", terms)

    def test_load_terms_accepts_lines_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lines = Path(tmp) / "terms.txt"
            lines.write_text("# comment\nagent\nmemory\n", encoding="utf-8")
            self.assertEqual(openreview.load_terms(lines), ["agent", "memory"])
            array = Path(tmp) / "terms.json"
            array.write_text('["agent", "memory"]', encoding="utf-8")
            self.assertEqual(openreview.load_terms(array), ["agent", "memory"])


class HarvestNotesTest(unittest.TestCase):
    def test_paginates_dedupes_and_resumes(self) -> None:
        pages = {
            ("alpha", 0): {"notes": [{"id": "1"}, {"id": "2"}], "count": 4},
            ("alpha", 2): {"notes": [{"id": "2"}, {"id": "3"}], "count": 4},
            ("beta", 0): None,  # failed term: must not be marked done
        }

        def fake_fetch(term, invitation, *, limit, offset, timeout, retries):
            return pages.get((term, offset))

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "notes.jsonl"
            progress_path = Path(tmp) / "harvest_progress.json"
            summary = openreview.harvest_notes(
                "INV", ["alpha", "beta"], output=output, progress_path=progress_path,
                limit=2, max_offset=2, fetch=fake_fetch, log=lambda _msg: None,
            )
            self.assertEqual(summary["unique"], 3)
            self.assertEqual(summary["terms_done"], 1)
            progress = json.loads(progress_path.read_text(encoding="utf-8"))
            self.assertEqual(progress["done_terms"], ["alpha"])
            self.assertEqual(progress["last_term"], "beta")
            stored = [json.loads(line)["id"] for line in output.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(sorted(stored), ["1", "2", "3"])

            # Resume: alpha is skipped, beta's page now succeeds.
            pages[("beta", 0)] = {"notes": [{"id": "4"}], "count": 1}
            seen_terms = []

            def resume_fetch(term, invitation, *, limit, offset, timeout, retries):
                seen_terms.append(term)
                return pages.get((term, offset))

            summary = openreview.harvest_notes(
                "INV", ["alpha", "beta"], output=output, progress_path=progress_path,
                limit=2, max_offset=2, fetch=resume_fetch, log=lambda _msg: None,
            )
            self.assertEqual(seen_terms, ["beta"])
            self.assertEqual(summary["unique"], 4)
            self.assertEqual(summary["terms_done"], 2)


class RunCommandTest(unittest.TestCase):
    def test_run_writes_notes_from_terms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "notes.jsonl"
            args = Namespace(
                invitation="INV", term=["agent"], terms_file=None, use_vocabulary=False,
                output=str(output), progress=None, limit=1000, max_offset=1000,
                timeout=1.0, retries=1,
            )
            with mock.patch.object(
                openreview, "search_notes",
                return_value={"notes": [{"id": "n1"}], "count": 1},
            ), redirect_stdout(io.StringIO()) as stdout:
                code = openreview.run(args)
            self.assertEqual(code, 0)
            self.assertIn("unique=1", stdout.getvalue())
            self.assertTrue(output.exists())
            self.assertTrue((Path(tmp) / "notes.progress.json").exists())

    def test_run_without_terms_exits_2(self) -> None:
        args = Namespace(
            invitation="INV", term=[], terms_file=None, use_vocabulary=False,
            output="notes.jsonl", progress=None, limit=1000, max_offset=1000,
            timeout=1.0, retries=1,
        )
        with redirect_stdout(io.StringIO()):
            code = openreview.run(args)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
