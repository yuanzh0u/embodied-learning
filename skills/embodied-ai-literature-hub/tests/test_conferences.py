#!/usr/bin/env python3
"""Tests for the venue catalog (search/conferences.py) and multi-venue harvest.

Covers the non-ICLR conference support: papercopilot slug mapping, the
OpenReview invitation template for the venues that have one (ICLR, 3DV), the
refusal for PaperPlaza-only venues, and venue-specific table
quirks (empty forum ids, quoted titles).
"""

from __future__ import annotations

import io
import importlib.util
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

from embodied_learning.search import conferences, openreview, papercopilot  # noqa: E402

SEARCH_ENTRY = _REPO_ROOT / "skills" / "embodied-ai-literature-hub" / "scripts" / "search.py"


def _load_search_entry():
    spec = importlib.util.spec_from_file_location("hub_search_entry_conferences", SEARCH_ENTRY)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class ConferenceCatalogTest(unittest.TestCase):
    def test_requested_venues_are_registered(self) -> None:
        for conf_id in ("cvpr", "iccv", "eccv", "3dv", "iros", "icra"):
            conf = conferences.get_conference(conf_id)
            self.assertIsNotNone(conf, conf_id)
            self.assertTrue(conf.papercopilot_conf, conf_id)

    def test_openreview_invitation_templates(self) -> None:
        self.assertEqual(conferences.invitation_for("iclr", 2027), "ICLR.cc/2027/Conference/-/Submission")
        self.assertEqual(conferences.invitation_for("3DV", "2025"), "3DV/2025/Conference/-/Submission")
        self.assertEqual(conferences.invitation_for("cvpr", 2027), "thecvf.com/CVPR/2027/Conference/-/Submission")
        self.assertEqual(conferences.invitation_for("ICCV", 2025), "thecvf.com/ICCV/2025/Conference/-/Submission")
        self.assertEqual(conferences.invitation_for("eccv", 2026), "thecvf.com/ECCV/2026/Conference/-/Submission")

    def test_siggraph_venues_use_papercopilot_and_referer_slug(self) -> None:
        self.assertEqual(conferences.get_conference("siggraph").papercopilot_conf, "siggraph")
        self.assertEqual(conferences.get_conference("siggraph-asia").papercopilot_conf, "siggraphasia")
        self.assertIsNone(conferences.get_conference("siggraph").openreview_invitation)
        self.assertEqual(papercopilot.resolve_conf("SIGGRAPH-ASIA"), "siggraphasia")
        self.assertIn("siggraph-asia-paper-list", papercopilot.referer_url("siggraphasia", 2024))

    def test_paperplaza_venues_refuse_openreview_with_a_clear_message(self) -> None:
        for conf_id in ("iros", "icra"):
            with self.assertRaises(ValueError) as ctx:
                conferences.invitation_for(conf_id, 2024)
            self.assertIn("harvest-papercopilot", str(ctx.exception))

    def test_unknown_conference_raises(self) -> None:
        with self.assertRaises(ValueError):
            conferences.invitation_for("nope", 2025)

    def test_list_conferences_cli_json(self) -> None:
        module = _load_search_entry()
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = module.main(["list-conferences", "--format", "json"])
        self.assertEqual(code, 0)
        rows = json.loads(buffer.getvalue())
        self.assertTrue({row["id"] for row in rows} >= {"iclr", "cvpr", "iccv", "eccv", "3dv", "iros", "icra"})
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(by_id["3dv"]["openreview_invitation"], "3DV/{year}/Conference/-/Submission")
        self.assertEqual(by_id["cvpr"]["openreview_invitation"], "thecvf.com/CVPR/{year}/Conference/-/Submission")
        self.assertIsNone(by_id["iros"]["openreview_invitation"])


class OpenReviewConferenceOptionTest(unittest.TestCase):
    def test_run_resolves_conference_and_year_to_invitation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = Namespace(
                invitation=None, conference="3dv", year="2025",
                term=["surface"], terms_file=None, use_vocabulary=False,
                output=str(Path(tmp) / "notes.jsonl"), progress=None,
                limit=1000, max_offset=1000, timeout=1.0, retries=1,
            )
            with mock.patch.object(openreview, "harvest_notes", return_value={
                "unique": 0, "terms_done": 1, "terms_total": 1,
            }) as harvest, redirect_stdout(io.StringIO()):
                code = openreview.run(args)
        self.assertEqual(code, 0)
        self.assertEqual(harvest.call_args.args[0], "3DV/2025/Conference/-/Submission")

    def test_run_rejects_conference_without_openreview_venue(self) -> None:
        args = Namespace(
            invitation=None, conference="icra", year="2024",
            term=["agent"], terms_file=None, use_vocabulary=False,
            output="notes.jsonl", progress=None,
            limit=1000, max_offset=1000, timeout=1.0, retries=1,
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = openreview.run(args)
        self.assertEqual(code, 2)
        self.assertIn("harvest-papercopilot", stderr.getvalue())


class PapercopilotVenueQuirksTest(unittest.TestCase):
    def test_empty_forum_rows_are_kept_and_keyed_by_index(self) -> None:
        html = """
        <table><tbody>
        <tr><td class="sorted-index"><small>7</small></td>
            <td>Some ICCV Paper<br><span class="pc-paper-links">-</span></td>
            <td class="pc-session-cell"><small></small></td>
            <td class="pc-status-cell"><small></small></td>
            <td>Abstract text</td><td>k</td><td><a href="https://openreview.net/forum?id=">0</a></td></tr>
        <tr><td class="sorted-index"><small>8</small></td>
            <td>Another ICCV Paper<br><span class="pc-paper-links">-</span></td>
            <td class="pc-session-cell"><small></small></td>
            <td class="pc-status-cell"><small>Poster</small></td>
            <td>Abstract text</td><td>k</td><td>0</td></tr>
        </tbody></table>
        """
        rows = papercopilot.parse_rows(html)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["forum"] for row in rows], ["", ""])
        self.assertEqual(papercopilot.row_key(rows[0]), "idx:7")
        self.assertEqual(papercopilot.row_key(rows[1]), "idx:8")
        with tempfile.TemporaryDirectory() as tmp:
            raw_dir = Path(tmp)
            (raw_dir / "batch_0000.json").write_text(json.dumps({"html": html, "has_more": False}), encoding="utf-8")
            summary = papercopilot.stitch(raw_dir, raw_dir / "rows.csv")
            self.assertEqual(summary["unique"], 2)

    def test_quoted_title_is_unquoted(self) -> None:
        html = """
        <table><tr>
        <td>1</td><td>"BK-SDM: A Lightweight Version"<br><span>-</span></td>
        <td>Session</td><td>Poster</td><td>abs</td><td>kw</td><td>0</td>
        <td><a href="https://openreview.net/forum?id=2555">0</a></td>
        </tr></table>
        """
        row = papercopilot.parse_rows(html)[0]
        self.assertEqual(row["title"], "BK-SDM: A Lightweight Version")
        self.assertEqual(row["forum"], "2555")

    def test_resolve_conf_normalises_and_passes_through_unknown(self) -> None:
        self.assertEqual(papercopilot.resolve_conf("CVPR"), "cvpr")
        self.assertEqual(papercopilot.resolve_conf("3dv"), "3dv")
        self.assertEqual(papercopilot.resolve_conf("SomeConf"), "someconf")


class PapercopilotConferenceCliTest(unittest.TestCase):
    def test_conference_alias_reaches_harvester(self) -> None:
        module = _load_search_entry()
        batch = {
            "html": "<table><tr><td>1</td><td>Paper</td><td>S</td><td>Poster</td>"
                    "<td>abs</td><td>kw</td><td>0</td><td><a href='https://openreview.net/forum?id=AAA111'>0</a></td></tr></table>",
            "offset": 0, "loaded_to": 1, "has_more": False, "total": 1,
        }
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(papercopilot, "fetch_batch", return_value=batch):
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = module.main([
                    "harvest-papercopilot", "--conference", "cvpr", "--year", "2026",
                    "--raw-dir", str(Path(tmp) / "raw"), "--output", str(Path(tmp) / "rows.csv"),
                    "--sleep-seconds", "0",
                ])
            self.assertEqual(code, 0)
            self.assertTrue((Path(tmp) / "rows.csv").exists())
            self.assertIn("unique", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
