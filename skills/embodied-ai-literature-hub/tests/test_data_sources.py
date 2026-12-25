#!/usr/bin/env python3
"""Tests for the external source catalog (embodied_learning/sources.py).

The catalog is the single host/endpoint/rate-group index; pacing is still the
machine-wide gate. Network is never touched: probes and group lookups are
exercised with mocked urlopen and a tmp rate-limit state directory.
"""

from __future__ import annotations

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

from embodied_learning import config, ratelimit, sources  # noqa: E402


class FakeResponse:
    status = 200

    def read(self, size: int = -1) -> bytes:
        return b"ok"

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class SourceCatalogTest(unittest.TestCase):
    def test_every_rate_group_has_a_default_interval(self) -> None:
        for spec in sources.list_sources():
            self.assertIn(spec.rate_group, config.DEFAULT_INTERVALS, spec.id)

    def test_source_for_url_matches_host_suffix(self) -> None:
        cases = {
            "https://export.arxiv.org/api/query?search_query=all:x": "arxiv",
            "https://arxiv.org/pdf/2402.10329": "arxiv",
            "https://api.semanticscholar.org/graph/v1/paper/search": "semanticscholar",
            "https://arxiv2md.org/api/markdown?url=2402.10329": "arxiv2md",
            "https://raw.githubusercontent.com/o/r/main/README.md": "github",
            "https://api2.openreview.net/notes/search?term=x": "openreview",
            "https://openreview.net/forum?id=abc": "openreview",
            "https://papercopilot.com/wp-admin/admin-ajax.php?action=load_paperlist": "papercopilot",
        }
        for url, expected in cases.items():
            found = sources.source_for_url(url)
            self.assertIsNotNone(found, url)
            self.assertEqual(found.id, expected, url)

    def test_unknown_host_has_no_source(self) -> None:
        self.assertIsNone(sources.source_for_url("https://notarxiv.org/x"))
        self.assertIsNone(sources.source_for_url("https://example.com/x"))

    def test_ratelimit_group_for_url_reads_the_catalog(self) -> None:
        self.assertEqual(ratelimit.group_for_url("https://api2.openreview.net/notes/search"), "openreview")
        self.assertEqual(ratelimit.group_for_url("https://papercopilot.com/wp-admin/admin-ajax.php"), "papercopilot")
        self.assertEqual(ratelimit.group_for_url("https://example.com/x"), "example.com")

    def test_list_sources_filter_and_unknown(self) -> None:
        chosen = sources.list_sources(["openreview", "papercopilot"])
        self.assertEqual([spec.id for spec in chosen], ["openreview", "papercopilot"])
        with self.assertRaises(KeyError):
            sources.list_sources(["nope"])


class ListSourcesCommandTest(unittest.TestCase):
    def _run(self, args: Namespace) -> str:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = sources.run(args)
        self.assertEqual(code, 0)
        return buffer.getvalue()

    def test_text_listing_has_all_sources(self) -> None:
        output = self._run(Namespace(source=[], probe=False, format="text", timeout=8.0))
        lines = output.strip().splitlines()
        self.assertEqual(len(lines), len(sources.SOURCES))
        self.assertTrue(any(line.startswith("openreview\tapi\topenreview") for line in lines))

    def test_json_listing_filters_one_source(self) -> None:
        output = self._run(Namespace(source=["papercopilot"], probe=False, format="json", timeout=8.0))
        rows = json.loads(output)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "papercopilot")
        self.assertEqual(rows[0]["access"], "ajax")

    def test_probe_reports_http_status(self) -> None:
        with mock.patch.object(ratelimit, "gated_urlopen", return_value=FakeResponse()):
            output = self._run(Namespace(source=["openreview"], probe=True, format="text", timeout=2.0))
        row = json.loads(output)[0]
        self.assertEqual(row["probe"], "http_200")

    def test_probe_without_endpoint(self) -> None:
        with mock.patch.object(ratelimit, "gated_urlopen") as gated:
            output = self._run(Namespace(source=["systemone"], probe=True, format="text", timeout=2.0))
        self.assertEqual(json.loads(output)[0]["probe"], "no_endpoint")
        gated.assert_not_called()


class SearchDispatcherTest(unittest.TestCase):
    def test_search_cli_routes_list_sources(self) -> None:
        import importlib.util

        entry = _REPO_ROOT / "skills" / "embodied-ai-literature-hub" / "scripts" / "search.py"
        spec = importlib.util.spec_from_file_location("hub_search_entry_sources", entry)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = module.main(["list-sources", "--format", "json", "--source", "openreview"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buffer.getvalue())[0]["id"], "openreview")


if __name__ == "__main__":
    unittest.main()
