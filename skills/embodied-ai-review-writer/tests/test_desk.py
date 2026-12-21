#!/usr/bin/env python3
"""Dispatcher contract for desk.py (paper_writing_desk, specs/001-evidence-apps).

两子命令 flag 表与委托契约（ADR 0005：flag 在 dispatcher，业务在 library run(args)）。
行为测试在 tests/test_writing_desk.py；此处只锁壳。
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


def load_desk():
    spec = importlib.util.spec_from_file_location("desk_dispatcher", ROOT / "scripts" / "desk.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


desk = load_desk()

from embodied_learning.writer import writing_desk  # noqa: E402


class FlagTableTest(unittest.TestCase):
    def test_audit_flags_present(self):
        parser = desk.build_parser()
        args = parser.parse_args(["audit", "--draft", "d.md", "--evidence-jsonl", "e.jsonl"])
        self.assertEqual(args.command, "audit")
        self.assertEqual(args.draft, ["d.md"])
        self.assertEqual(args.evidence_jsonl, ["e.jsonl"])
        for dest in ("bib", "output", "json", "no_llm"):
            self.assertIn(dest, vars(args))

    def test_material_flags_present(self):
        parser = desk.build_parser()
        args = parser.parse_args(["material", "--evidence-jsonl", "e.jsonl", "--topic", "T"])
        self.assertEqual(args.command, "material")
        for dest in ("topic", "stance", "paper", "query", "limit", "attach", "output"):
            self.assertIn(dest, vars(args))

    def test_subcommand_required(self):
        with self.assertRaises(SystemExit):
            desk.build_parser().parse_args([])

    def test_console_alias_exists(self):
        self.assertTrue(callable(desk.writing_desk_main))


class DelegationTest(unittest.TestCase):
    def test_audit_delegates_with_exit_passthrough(self):
        seen: dict = {}
        original = writing_desk.run

        def fake_run(args):
            seen["args"] = args
            return 1

        writing_desk.run = fake_run
        self.addCleanup(lambda: setattr(writing_desk, "run", original))
        code = desk.main(
            ["audit", "--draft", "d.md", "--evidence-jsonl", "e.jsonl", "--no-llm"]
        )
        self.assertEqual(code, 1)  # exit code passes through untouched
        self.assertEqual(seen["args"].command, "audit")
        self.assertTrue(seen["args"].no_llm)

    def test_material_delegates(self):
        seen: dict = {}
        original = writing_desk.run

        def fake_run(args):
            seen["args"] = args
            return 0

        writing_desk.run = fake_run
        self.addCleanup(lambda: setattr(writing_desk, "run", original))
        self.assertEqual(desk.main(["material", "--evidence-jsonl", "e.jsonl", "--limit", "5"]), 0)
        self.assertEqual(seen["args"].command, "material")
        self.assertEqual(seen["args"].limit, 5)


if __name__ == "__main__":
    unittest.main()
