"""Tests for embodied_learning.writer.writing_desk — 草稿引用/两级一致性/素材卡
（LLM 与网络全 mock，specs/001-evidence-apps AC-4/AC-5/AC-6）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from embodied_learning.writer import writing_desk as wd  # noqa: E402
from tests._entry import FakeFetcher, arxiv_atom  # noqa: E402

ARXIV_BIB_TEXT = "Zhiwen Fan et al. LightGaussian: Unbounded 3D Gaussian Compression, 2023. arXiv:2311.17245."


def make_event(event_id="EA-TEST-2026-0001", claim="", arxiv_id="2311.17245", stance="support", topic="3DGS 压缩"):
    return {
        "event_id": event_id,
        "topic_id": "EA-DATA",
        "topic": topic,
        "paper": {"arxiv_id": arxiv_id, "title": "LightGaussian: Unbounded 3D Gaussian Compression"},
        "claim": claim or "LightGaussian achieves a 15x reduction in storage size with 200+ FPS rendering.",
        "stance": stance,
        "evidence": {
            "summary": "A 15x reduction in storage size while keeping PSNR within 0.5 dB.",
            "locator": "Table 2",
            "short_quote": "we achieve 15x compression with 200+ FPS",
        },
        "confidence": "direct",
    }


class ExtractCitationsTest(unittest.TestCase):
    def test_four_forms_extracted(self):
        text = (
            "LightGaussian\\cite{fan2023} compresses well [3], as noted (Zhang et al., 2026). "
            "See https://arxiv.org/abs/2311.17245 and https://doi.org/10.1109/CVPR.2016.90."
        )
        cits = wd.extract_draft_citations(text)
        forms = {c.form for c in cits}
        self.assertEqual(forms, {"latex-key", "numeric", "author-year", "url"})
        by_form = {c.form: c for c in cits}
        self.assertEqual(by_form["latex-key"].key, "fan2023")
        self.assertEqual(by_form["numeric"].key, "3")
        self.assertEqual(by_form["author-year"].key, "zhang-2026")
        self.assertIn("2311.17245", {c.key for c in cits if c.form == "url"})
        self.assertTrue(all(c.sentence for c in cits))

    def test_cjk_bracket_numbers(self):
        cits = wd.extract_draft_citations("效果见 [3，5] 与 [7]。")
        self.assertEqual([c.key for c in cits], ["3", "5", "7"])

    def test_author_year_variants(self):
        text = "(Zhang and Li, 2026) (Wang, 2024) (Chen et al. 2023)"
        cits = wd.extract_draft_citations(text)
        self.assertEqual([c.key for c in cits], ["zhang-2026", "wang-2024", "chen-2023"])

    def test_spans_are_offsets(self):
        text = "Intro [1] here."
        cits = wd.extract_draft_citations(text)
        self.assertEqual(text[cits[0].span[0] : cits[0].span[1]], "[1]")

    def test_references_entries_are_not_citation_occurrences(self):
        """书目条目不是行文引用：References 段的 [N]/URL 不计引用处，
        一致性检查也不拿书目行当草稿语境（§4.6 / AC-5）。"""
        text = (
            "正文结论见 [8]。\n\n"
            "## References\n"
            "[8] Zhecheng Wang. PUP 3D-GS, 2025. arXiv:2406.10219.\n"
        )
        cits = wd.extract_draft_citations(text)
        self.assertEqual([c.key for c in cits], ["8"])
        self.assertEqual(cits[0].sentence, "正文结论见 [8]。")
        # bib 表仍从 References 段解析数字映射。
        self.assertEqual(
            wd.draft_reference_entries(text),
            {"8": "Zhecheng Wang. PUP 3D-GS, 2025. arXiv:2406.10219."},
        )


class BibTableTest(unittest.TestCase):
    def test_draft_references_section(self):
        text = "Body [3] here.\n\n## References\n[3] J. Barron. Mip-NeRF 360.\n[7] A. Author. Title.\n"
        self.assertEqual(wd.draft_reference_entries(text), {"3": "J. Barron. Mip-NeRF 360.", "7": "A. Author. Title."})

    def test_load_bib_table_both_shapes(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p1 = Path(tmp.name) / "a.json"
        p1.write_text(json.dumps({"k1": "text1"}), encoding="utf-8")
        self.assertEqual(wd.load_bib_table(p1), {"k1": "text1"})
        p2 = Path(tmp.name) / "b.json"
        p2.write_text(json.dumps([{"key": "k2", "text": "text2"}]), encoding="utf-8")
        self.assertEqual(wd.load_bib_table(p2), {"k2": "text2"})


class ValidityTest(unittest.TestCase):
    def test_dangling_key_is_missing_with_suggestion(self):
        # EC-4: 悬空键 → missing + 最近候选。
        cit = wd.extract_draft_citations("See LightGaussian\\cite{fan2023-light} now.")[0]
        entry = wd.resolve_citation(cit, {"fan2023": ARXIV_BIB_TEXT}, [], fetcher=FakeFetcher([]))
        self.assertEqual(entry.state, "missing")
        self.assertEqual(entry.suggestion, "fan2023")

    def test_valid_citation_matches_event(self):
        cit = wd.extract_draft_citations("Compressed well [3].")[0]
        fetcher = FakeFetcher(
            [("export.arxiv.org", arxiv_atom("LightGaussian: Unbounded 3D Gaussian Compression", ["Zhiwen Fan"], "2023", "2311.17245"))]
        )
        entry = wd.resolve_citation(cit, {"3": ARXIV_BIB_TEXT}, [make_event()], fetcher=fetcher)
        self.assertEqual(entry.state, "valid")
        self.assertEqual(entry.event_ids, ("EA-TEST-2026-0001",))

    def test_resolved_without_events_is_unsupported(self):
        cit = wd.extract_draft_citations("Compressed well [3].")[0]
        fetcher = FakeFetcher(
            [("export.arxiv.org", arxiv_atom("LightGaussian", ["Zhiwen Fan"], "2023", "2311.17245"))]
        )
        entry = wd.resolve_citation(cit, {"3": ARXIV_BIB_TEXT}, [], fetcher=fetcher)
        self.assertEqual(entry.state, "unsupported")

    def test_unresolved_identity_is_missing(self):
        cit = wd.extract_draft_citations("Compressed well [3].")[0]
        fetcher = FakeFetcher(
            [
                ("export.arxiv.org", RuntimeError("down")),
                ("crossref.org", RuntimeError("down")),
                ("openalex.org", RuntimeError("down")),
                ("dblp.org", RuntimeError("down")),
                ("semanticscholar.org", RuntimeError("down")),
            ]
        )
        entry = wd.resolve_citation(cit, {"3": "A. Nobody. Unknown Paper. In Nowhere 2020."}, [make_event()], fetcher=fetcher)
        self.assertEqual(entry.state, "missing")

    def test_numeric_maps_via_references_section(self):
        text = "Good results [3].\n\n## References\n[3] " + ARXIV_BIB_TEXT + "\n"
        fetcher = FakeFetcher(
            [("export.arxiv.org", arxiv_atom("LightGaussian", ["Zhiwen Fan"], "2023", "2311.17245"))]
        )
        audit = wd.audit_draft(text, [make_event()], fetcher=fetcher)
        self.assertEqual(audit.entries[0].state, "valid")

    def test_author_year_maps_via_bib_text(self):
        text = "As shown (Fan et al., 2023)."
        fetcher = FakeFetcher(
            [("export.arxiv.org", arxiv_atom("LightGaussian", ["Zhiwen Fan"], "2023", "2311.17245"))]
        )
        audit = wd.audit_draft(text, [make_event()], bib={"lg": ARXIV_BIB_TEXT}, fetcher=fetcher)
        self.assertEqual(audit.entries[0].state, "valid")
        self.assertEqual(audit.entries[0].mapped_key, "lg")


class ConsistencyTest(unittest.TestCase):
    def test_deterministic_number_conflict_is_error(self):
        finding = wd.check_consistency(
            "LightGaussian achieves a 30x reduction in storage size.", make_event()
        )
        self.assertEqual(finding.level, "error")
        self.assertEqual(finding.tier, "deterministic")

    def test_llm_wording_drift_is_warning(self):
        def complete_fn(prompt):
            return json.dumps({"level": "warning", "rationale": "口径变宽"})

        finding = wd.check_consistency(
            "LightGaussian offers strong compression.", make_event(), complete_fn=complete_fn
        )
        self.assertEqual(finding.level, "warning")
        self.assertEqual(finding.tier, "llm")

    def test_llm_error_level_passes_through(self):
        def complete_fn(prompt):
            return json.dumps({"level": "error", "rationale": "立场偏离"})

        finding = wd.check_consistency("It solves everything.", make_event(), complete_fn=complete_fn)
        self.assertEqual(finding.level, "error")

    def test_unparseable_llm_output_degrades_to_warning(self):
        finding = wd.check_consistency(
            "LightGaussian offers strong compression.",
            make_event(),
            complete_fn=lambda prompt: "not json at all",
        )
        self.assertEqual(finding.level, "warning")

    def test_audit_exit_breach_contract(self):
        clean = wd.DraftAudit(
            entries=[wd.CitationEntry(wd.DraftCitation("x", "numeric", "1", (0, 1), "s"), "valid", "1", None)],
            findings=[wd.ConsistencyFinding("s", "e", "warning", "llm", "r")],
        )
        self.assertFalse(clean.exit_breach())
        bad_state = wd.DraftAudit(
            entries=[wd.CitationEntry(wd.DraftCitation("x", "numeric", "1", (0, 1), "s"), "missing", "", None)],
            findings=[],
        )
        self.assertTrue(bad_state.exit_breach())
        bad_level = wd.DraftAudit(
            entries=[],
            findings=[wd.ConsistencyFinding("s", "e", "error", "deterministic", "r")],
        )
        self.assertTrue(bad_level.exit_breach())


class DefaultCompleteFnTest(unittest.TestCase):
    def test_harness_call_carries_config_timeout(self):
        """2026-10-30 回归：_default_complete_fn 漏传 harness.complete 的
        keyword-only timeout_s，全 LLM 审计一进 LLM 通道就 TypeError。"""
        from embodied_learning import config
        from embodied_learning.harness import claude as harness

        captured: dict = {}

        class _Result:
            stdout = '{"level":"ok","rationale":""}'

        def fake_complete(prompt, **kwargs):
            captured.update(kwargs)
            captured["prompt"] = prompt
            return _Result()

        orig = harness.complete
        harness.complete = fake_complete
        try:
            out = wd._default_complete_fn()("hello")
        finally:
            harness.complete = orig
        self.assertEqual(captured["timeout_s"], config.PROSE_CONSISTENCY_TIMEOUT_S)
        self.assertEqual(captured["label"], "evidence-prose")
        self.assertEqual(out, '{"level":"ok","rationale":""}')


class MaterialTest(unittest.TestCase):
    def test_cards_backref_event_id_and_locator(self):
        cards, skipped = wd.material_cards([make_event()], topic="3DGS")
        self.assertEqual(skipped, 0)
        self.assertEqual(cards[0].event_id, "EA-TEST-2026-0001")
        self.assertEqual(cards[0].locator, "Table 2")

    def test_filters_by_stance_paper_query(self):
        events = [make_event(stance="support"), make_event(event_id="EA-TEST-2026-0002", stance="gap")]
        cards, _ = wd.material_cards(events, stance="gap")
        self.assertEqual([c.event_id for c in cards], ["EA-TEST-2026-0002"])
        cards, _ = wd.material_cards(events, paper="LightGaussian")
        self.assertEqual(len(cards), 2)
        cards, _ = wd.material_cards(events, query="PSNR")
        self.assertEqual(len(cards), 2)
        cards, _ = wd.material_cards(events, query="nonexistent-term xyzzy")
        self.assertEqual(cards, [])

    def test_d5_refuses_cards_without_event_id(self):
        event = make_event()
        event["event_id"] = ""
        cards, skipped = wd.material_cards([event])
        self.assertEqual(cards, [])
        self.assertEqual(skipped, 1)

    def test_no_hits_render_is_explicit_not_failure(self):
        report = wd.render_material_markdown([], {}, criteria="query=nothing")
        self.assertIn("无可用素材", report)
        self.assertIn("EC-5", report)

    def test_attach_by_heading_goes_into_report(self):
        cards, _ = wd.material_cards([make_event()], query="15x")
        draft = "# 草稿\n\n## 3DGS 压缩方法\n正文。\n\n## 其他\n"
        attachments = wd.attach_cards_to_draft(cards, draft)
        self.assertEqual(attachments["EA-TEST-2026-0001"], "3DGS 压缩方法")
        report = wd.render_material_markdown(cards, attachments)
        self.assertIn("挂接关系", report)
        self.assertIn("3DGS 压缩方法", report)


class RunDispatchTest(unittest.TestCase):
    def test_run_dispatches_material_subcommand(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        events_path = Path(tmp.name) / "e.jsonl"
        events_path.write_text(json.dumps(make_event()) + "\n", encoding="utf-8")
        out = Path(tmp.name) / "cards.md"

        class Args:
            command = "material"
            evidence_jsonl = [str(events_path)]
            topic = ""
            stance = ""
            paper = ""
            query = "15x"
            limit = 0
            attach = None
            output = str(out)

        self.assertEqual(wd.run(Args()), 0)
        self.assertIn("素材卡", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
