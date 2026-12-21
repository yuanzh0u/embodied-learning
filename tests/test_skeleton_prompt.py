#!/usr/bin/env python3
"""Tests for harness.prompt build_skeleton_prompt — AC-7 池目录渲染。

pool_dir_name 为必填：池命名归池层（dir_name_for），prompt 层不再内置
arxiv-<id> 兜底（对 DOI 论文会静默键错目录，specs/001-evidence-apps §4.6）。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from embodied_learning.harness.prompt import (  # noqa: E402
    SKELETON_PROMPT,
    build_skeleton_prompt,
    read_skeleton_output,
)


class SkeletonPromptTest(unittest.TestCase):
    def test_arxiv_pool_dir_renders(self) -> None:
        text = build_skeleton_prompt(
            "2403.12550", Path("/kb/pool"), pool_dir_name="arxiv-2403.12550"
        )
        self.assertIn("/kb/pool/arxiv-2403.12550/paper.md", text)
        self.assertIn("/kb/pool/arxiv-2403.12550/extraction.json", text)

    def test_explicit_pool_dir_name_renders_doi_dir(self) -> None:
        text = build_skeleton_prompt(
            "10.1109/CVPR52688.2022.00539",
            Path("/kb/pool"),
            pool_dir_name="doi-10.1109%2FCVPR52688.2022.00539",
        )
        self.assertIn("/kb/pool/doi-10.1109%2FCVPR52688.2022.00539/paper.md", text)
        self.assertNotIn("arxiv-10.1109", text)

    def test_render_is_byte_identical_to_template_format(self) -> None:
        legacy = SKELETON_PROMPT.format(
            id="2403.12550", pool_root="/kb/pool", pool_dir="arxiv-2403.12550"
        )
        self.assertEqual(
            legacy,
            build_skeleton_prompt(
                "2403.12550", Path("/kb/pool"), pool_dir_name="arxiv-2403.12550"
            ),
        )


class ReadSkeletonOutputTest(unittest.TestCase):
    def test_plain_json_object_parses(self) -> None:
        raw = '{"arxiv_id": "2403.12550", "cards": [{"claim": "c", "quote": "q"}]}'
        payload = read_skeleton_output(raw)
        self.assertEqual(payload["arxiv_id"], "2403.12550")

    def test_fenced_json_with_trailing_braces_parses(self) -> None:
        # 2026-11-03 MatrixCity: greedy \{.*\} swallowed the tail brace of a
        # post-fence remark and the whole parse died.
        raw = (
            "```json\n"
            '{"arxiv_id": "1702.04405", "cards": [{"claim": "c", "quote": "q"}]}\n'
            "```\n"
            "速读卡完成！{尾部注释}"
        )
        payload = read_skeleton_output(raw)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["arxiv_id"], "1702.04405")

    def test_braces_inside_strings_do_not_break_pairing(self) -> None:
        raw = '{"arxiv_id": "x", "cards": [{"claim": "a{b}c", "quote": "q"}]}'
        payload = read_skeleton_output(raw)
        self.assertEqual(payload["cards"][0]["claim"], "a{b}c")

    def test_schema_drift_fields_are_renamed(self) -> None:
        raw = (
            '{"paper_id": "2107.04286", "relevance": "r", "summary": "m", '
            '"key_claims": [{"statement": "s", "evidence": "e", "locator": "Method"}]}'
        )
        payload = read_skeleton_output(raw)
        self.assertEqual(payload["arxiv_id"], "2107.04286")
        self.assertEqual(payload["relevance_reason"], "r")
        self.assertEqual(payload["method_summary"], "m")
        card = payload["cards"][0]
        self.assertEqual(card["claim"], "s")
        self.assertEqual(card["quote"], "e")
        self.assertEqual(card["locator_hint"], "Method")

    def test_bare_string_claims_are_not_cards(self) -> None:
        # Claim strings carry no verbatim quote: fail parsing rather than
        # let card-less claims into the evidence set.
        raw = '{"arxiv_id": "x", "key_claims": ["claim one", "claim two"]}'
        self.assertIsNone(read_skeleton_output(raw))

    def test_dict_shaped_cards_are_coerced_to_list(self) -> None:
        # 2026-11-03 MatrixCity: {"C01": {...}} sailed into note_assembly's
        # [:max] slice and crashed build-paper-note ("unhashable type: slice").
        raw = (
            '{"arxiv_id": "x", "cards": '
            '{"C01": {"claim": "s", "quote": "q"}, "note": "stray value"}}'
        )
        payload = read_skeleton_output(raw)
        self.assertEqual(payload["cards"], [{"claim": "s", "quote": "q"}])

    def test_truncated_object_returns_none(self) -> None:
        self.assertIsNone(read_skeleton_output('{"arxiv_id": "x", "cards": ['))

    def test_prose_without_json_returns_none(self) -> None:
        self.assertIsNone(read_skeleton_output("速读卡完成，没有 JSON。"))


if __name__ == "__main__":
    unittest.main()
