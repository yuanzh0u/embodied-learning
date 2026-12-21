#!/usr/bin/env python3
"""Dispatcher contract for audit.py (audit_paper_reliability, specs/001-evidence-apps).

Flag 表与委托契约（ADR 0005：flag 在 dispatcher，编排在 library run(args)）。
行为测试在 tests/test_citation_verify.py；此处只锁壳。
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def load_audit():
    spec = importlib.util.spec_from_file_location("audit_dispatcher", ROOT / "scripts" / "audit.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


audit = load_audit()

from embodied_learning.knowledge import citation_verify  # noqa: E402


class FlagTableTest(unittest.TestCase):
    def test_plan_flags_present(self):
        parser = audit.build_parser()
        flags = {action.dest for action in parser._actions}
        for expected in (
            "paper",
            "pool_root",
            "fidelity",
            "fidelity_limit",
            "output",
            "json",
            "replay",
            "no_cache",
        ):
            self.assertIn(expected, flags)

    def test_paper_is_required(self):
        parser = audit.build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args([])

    def test_console_alias_exists(self):
        self.assertTrue(callable(audit.audit_reliability_main))


class DelegationTest(unittest.TestCase):
    def test_main_delegates_to_library_run(self):
        seen: dict = {}
        original = citation_verify.run

        def fake_run(args):
            seen["args"] = args
            return 7

        citation_verify.run = fake_run
        self.addCleanup(lambda: setattr(citation_verify, "run", original))
        code = audit.main(
            ["--paper", "2608.05704", "--fidelity", "--fidelity-limit", "3", "--no-cache"]
        )
        self.assertEqual(code, 7)  # exit code passes through untouched
        args = seen["args"]
        self.assertEqual(args.paper, "2608.05704")
        self.assertTrue(args.fidelity)
        self.assertEqual(args.fidelity_limit, 3)
        self.assertTrue(args.no_cache)
        self.assertFalse(args.replay)

    def test_defaults_match_plan(self):
        seen: dict = {}
        original = citation_verify.run

        def fake_run(args):
            seen["args"] = args
            return 0

        citation_verify.run = fake_run
        self.addCleanup(lambda: setattr(citation_verify, "run", original))
        self.assertEqual(audit.main(["--paper", "x"]), 0)
        args = seen["args"]
        self.assertEqual(args.fidelity_limit, 0)  # 0 → config default at run() layer
        self.assertFalse(args.fidelity)
        self.assertFalse(args.json)


if __name__ == "__main__":
    unittest.main()
