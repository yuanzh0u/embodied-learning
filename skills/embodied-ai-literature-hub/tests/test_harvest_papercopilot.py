#!/usr/bin/env python3
"""Tests for the papercopilot conference-table harvester (search/papercopilot.py).

Network is mocked; cached-batch resume and CSV stitching are exercised on a
temp dir, and the rate-limit state dir is redirected away from the user's.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

os.environ.setdefault("EMBODIED_RATELIMIT_DIR", tempfile.mkdtemp(prefix="ratelimit-test-"))
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from embodied_learning import ratelimit  # noqa: E402
from embodied_learning.search import papercopilot  # noqa: E402

HTML_BATCH_0 = """
<table><tbody>
<tr><td>1</td><td>Agent Foo -</td><td>AGENT</td><td>Accept</td>
<td>We study agents.</td><td>agent, llm</td><td>3.0</td>
<td><a href="https://openreview.net/forum?id=AAA111">link</a></td></tr>
</tbody></table>
"""

HTML_BATCH_1 = """
<table><tbody>
<tr><td>2</td><td>Agent Bar</td><td>MEM</td><td>Conditional Accept</td>
<td>Memory matters.</td><td>memory</td><td>2.5</td>
<td><a href="https://openreview.net/forum?id=BBB222">link</a></td></tr>
<tr><td>3</td><td>Agent Baz</td><td>AGENT</td><td>Reject</td>
<td>Rejected work.</td><td>agent</td><td>1.5</td>
<td><a href="https://openreview.net/forum?id=CCC333">link</a></td></tr>
</tbody></table>
"""


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class ParseRowsTest(unittest.TestCase):
    def test_columns_and_strip_artifacts(self) -> None:
        rows = papercopilot.parse_rows(HTML_BATCH_0)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["forum"], "AAA111")
        self.assertEqual(row["idx"], "1")
        self.assertEqual(row["title"], "Agent Foo")
        self.assertEqual(row["session"], "AGENT")
        self.assertEqual(row["decision"], "Accept")
        self.assertEqual(row["abstract"], "We study agents.")
        self.assertEqual(row["keywords"], "agent, llm")
        self.assertEqual(row["rating"], "3.0")

    def test_rows_without_forum_link_are_skipped(self) -> None:
        html = "<table><tr><td>header only</td></tr></table>"
        self.assertEqual(papercopilot.parse_rows(html), [])


class FetchBatchTest(unittest.TestCase):
    def test_request_url_and_headers(self) -> None:
        captured = {}

        def fake_gated(request, **kwargs):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["group"] = kwargs.get("group")
            return FakeResponse({"html": "", "has_more": False})

        with mock.patch.object(ratelimit, "gated_urlopen", side_effect=fake_gated):
            papercopilot.fetch_batch(1, conf="iclr", year=2027)

        self.assertIn("action=load_paperlist", captured["url"])
        self.assertIn("batch=1", captured["url"])
        self.assertIn("conf=iclr", captured["url"])
        self.assertIn("year=2027", captured["url"])
        self.assertIn("mode=detail", captured["url"])
        self.assertIn("track=main", captured["url"])
        self.assertEqual(captured["group"], "papercopilot")
        self.assertEqual(captured["headers"].get("X-requested-with"), "XMLHttpRequest")
        self.assertIn("iclr-2027-paper-list", captured["headers"].get("Referer", ""))


class HarvestPaperlistTest(unittest.TestCase):
    def _pages(self):
        return {
            0: {"html": HTML_BATCH_0, "offset": 0, "loaded_to": 1, "has_more": True, "total": 3},
            1: {"html": HTML_BATCH_1, "offset": 1, "loaded_to": 3, "has_more": False, "total": 3},
        }

    def test_polls_caches_stitches_and_resumes(self) -> None:
        pages = self._pages()
        calls = []

        def fake_fetch(batch, **kwargs):
            calls.append(batch)
            return pages.get(batch)

        with tempfile.TemporaryDirectory() as tmp:
            raw_dir = Path(tmp) / "raw"
            csv_path = Path(tmp) / "rows.csv"
            with mock.patch.object(papercopilot.time, "sleep") as sleep:
                summary = papercopilot.harvest_paperlist(
                    "iclr", "2027", raw_dir=raw_dir, output_csv=csv_path,
                    fetch=fake_fetch, log=lambda _msg: None,
                )
            self.assertEqual(calls, [0, 1])
            sleep.assert_not_called()
            self.assertEqual(summary["unique"], 3)
            self.assertEqual(summary["decisions"], {"Accept": 1, "Conditional Accept": 1, "Reject": 1})
            self.assertTrue((raw_dir / "batch_0000.json").exists())
            self.assertTrue((raw_dir / "batch_0001.json").exists())
            with csv_path.open(encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["forum"] for row in rows], ["AAA111", "BBB222", "CCC333"])

            # Second run must use the cached batches only.
            def fail_fetch(*args, **kwargs):  # pragma: no cover - asserted not called
                raise AssertionError("fetch should not be called when batches are cached")

            summary = papercopilot.harvest_paperlist(
                "iclr", "2027", raw_dir=raw_dir, output_csv=csv_path,
                fetch=fail_fetch, log=lambda _msg: None,
            )
            self.assertEqual(summary["unique"], 3)

    def test_failed_batch_stops_and_keeps_cache(self) -> None:
        def fake_fetch(batch, **kwargs):
            return None

        with tempfile.TemporaryDirectory() as tmp:
            summary = papercopilot.harvest_paperlist(
                "iclr", "2027", raw_dir=Path(tmp) / "raw", output_csv=Path(tmp) / "rows.csv",
                fetch=fake_fetch, log=lambda _msg: None,
            )
            self.assertEqual(summary["failed_batch"], 0)

    def test_run_returns_1_on_failed_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = Namespace(
                conf="iclr", year="2027", track="main", mode="detail",
                raw_dir=str(Path(tmp) / "raw"), output=str(Path(tmp) / "rows.csv"),
                sleep_seconds=0.0, timeout=1.0, retries=1,
            )
            with mock.patch.object(papercopilot, "fetch_batch", return_value=None), \
                 redirect_stdout(io.StringIO()):
                code = papercopilot.run(args)
            self.assertEqual(code, 1)


class StitchTest(unittest.TestCase):
    def test_stitch_merges_every_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw_dir = Path(tmp)
            (raw_dir / "batch_0000.json").write_text(
                json.dumps({"html": HTML_BATCH_0, "has_more": True}), encoding="utf-8"
            )
            (raw_dir / "batch_0001.json").write_text(
                json.dumps({"html": HTML_BATCH_1, "has_more": False}), encoding="utf-8"
            )
            summary = papercopilot.stitch(raw_dir, raw_dir / "rows.csv")
            self.assertEqual(summary["unique"], 3)


if __name__ == "__main__":
    unittest.main()
