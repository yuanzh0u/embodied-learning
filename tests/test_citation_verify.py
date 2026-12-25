"""Tests for embodied_learning.knowledge.citation_verify — 两级判定/词表/重放（LLM 与网络全 mock）。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from embodied_learning.config import EXISTENCE_VERDICTS, FIDELITY_VERDICTS  # noqa: E402
from embodied_learning.knowledge import citation_verify as cv  # noqa: E402
from embodied_learning.knowledge.paper_identity import PaperIdentity  # noqa: E402


def make_identity(resolution="resolved", preprint_id="", doi="", id_type="dblp", key="conf/x"):
    return PaperIdentity(
        id_type=id_type,
        key=key,
        title="T",
        authors=("A B",),
        venue="CVPR 2024",
        year="2024",
        preprint_id=preprint_id,
        doi=doi,
        sources=("dblp", "s2"),
        resolution=resolution,
    )


CITED_TEXT = (
    "Our method LightGaussian achieves a 15x reduction in storage size with 200+ FPS rendering. "
    "Table 2 shows PSNR improves from 27.21 to 27.70 at 25x compression on the Mip-NeRF360 dataset. "
    "We prune Gaussians with a learned importance score and recover quality via knowledge distillation."
)


class ExistenceVerdictTest(unittest.TestCase):
    def test_literal_arxiv_confirmed(self):
        ref = {"id": "bib.bib4", "text": "[4] A. B. LightGaussian, 2023. arXiv:2311.17245."}
        identity = make_identity(resolution="resolved", preprint_id="2311.17245", id_type="dblp", key="conf/nips/X")
        self.assertEqual(cv.existence_verdict(ref, identity), "resolved-arxiv")

    def test_literal_doi_confirmed(self):
        ref = {"id": "bib.d", "text": "[9] A. B. Title here. In CVPR, 2021. doi:10.1109/CVPR.2021.00001."}
        identity = make_identity(resolution="resolved", doi="10.1109/CVPR.2021.00001")
        self.assertEqual(cv.existence_verdict(ref, identity), "resolved-doi")

    def test_title_agreement_is_resolved_title(self):
        ref = {"id": "bib.bib1", "text": "[1] J. Barron. Mip-nerf 360. In CVPR, 2022."}
        identity = make_identity(resolution="resolved", preprint_id="2111.12077")
        self.assertEqual(cv.existence_verdict(ref, identity), "resolved-title")

    def test_ambiguous_and_unresolved_map(self):
        ref = {"id": "bib.x", "text": "[7] A. Nobody. Unknown. In Nowhere, 2020."}
        self.assertEqual(cv.existence_verdict(ref, make_identity(resolution="ambiguous")), "ambiguous")
        self.assertEqual(cv.existence_verdict(ref, make_identity(resolution="unresolved")), "unresolved")

    def test_verdicts_stay_in_vocabulary(self):
        ref = {"id": "bib.x", "text": "[7] A. Nobody. Unknown. In Nowhere, 2020."}
        for resolution in ("resolved", "ambiguous", "unresolved"):
            self.assertIn(cv.existence_verdict(ref, make_identity(resolution=resolution)), EXISTENCE_VERDICTS)


class TierATest(unittest.TestCase):
    def test_visibility_pass_is_supported(self):
        sentence = "LightGaussian achieves a 15x reduction in storage size with 200+ FPS rendering."
        verdict, _, rationale = cv.tier_a(sentence, CITED_TEXT)
        self.assertEqual(verdict, "supported")
        self.assertIn("visibility", rationale)

    def test_number_pattern_conflict_is_contradicted(self):
        sentence = "LightGaussian achieves a 30x reduction in storage size."
        verdict, _, rationale = cv.tier_a(sentence, CITED_TEXT)
        self.assertEqual(verdict, "contradicted")
        self.assertIn("conflict", rationale)

    def test_weak_visibility_hands_to_tier_b(self):
        sentence = "Their method outperforms all baselines on every benchmark by a large margin."
        verdict, _, rationale = cv.tier_a(sentence, CITED_TEXT)
        self.assertIsNone(verdict)
        self.assertIn("Tier B", rationale)

    def test_invisible_number_with_high_visibility_hands_to_tier_b(self):
        sentence = "We prune Gaussians with a learned importance score and 99.9% sparsity."
        verdict, _, _ = cv.tier_a(sentence, CITED_TEXT)
        self.assertIsNone(verdict)


class TierBTest(unittest.TestCase):
    def test_quote_hit_keeps_verdict(self):
        def complete_fn(prompt):
            return json.dumps(
                {
                    "verdict": "supported",
                    "quote": "We prune Gaussians with a learned importance score",
                    "rationale": "method described verbatim",
                }
            )

        result, judgment = cv.tier_b("importance score pruning", CITED_TEXT, complete_fn=complete_fn)
        self.assertEqual(result.verdict, "supported")
        self.assertEqual(result.tier, "llm")
        self.assertIn("sentence", judgment.inputs)
        self.assertIn("passages", judgment.inputs)

    def test_quote_miss_degrades_to_unverifiable(self):
        def complete_fn(prompt):
            return json.dumps(
                {
                    "verdict": "supported",
                    "quote": "this sentence does not exist in the cited paper at all",
                    "rationale": "hallucinated",
                }
            )

        result, _ = cv.tier_b("anything", CITED_TEXT, complete_fn=complete_fn)
        self.assertEqual(result.verdict, "unverifiable")
        self.assertEqual(result.quote, "")
        self.assertIn("downgraded", result.rationale)

    def test_unknown_verdict_degrades(self):
        def complete_fn(prompt):
            return json.dumps({"verdict": "probably-fine", "quote": "", "rationale": ""})

        result, _ = cv.tier_b("anything", CITED_TEXT, complete_fn=complete_fn)
        self.assertEqual(result.verdict, "unverifiable")

    def test_verdict_vocabulary_exhaustive(self):
        self.assertEqual(
            set(FIDELITY_VERDICTS),
            {"supported", "overstated", "contradicted", "not-found", "unverifiable"},
        )


class ReplayTest(unittest.TestCase):
    def _judgment(self):
        def complete_fn(prompt):
            return json.dumps({"verdict": "supported", "quote": "", "rationale": "ok"})

        _, judgment = cv.tier_b("claim sentence", CITED_TEXT, complete_fn=complete_fn)
        return judgment

    def test_replay_consistent_marks_true(self):
        judgment = self._judgment()

        def complete_fn(prompt):
            return json.dumps({"verdict": "supported", "quote": "", "rationale": "again"})

        replayed, mismatches = cv.replay_judgments([judgment], complete_fn=complete_fn)
        self.assertEqual(mismatches, [])
        self.assertTrue(replayed[0].replayed)

    def test_replay_mismatch_reports(self):
        judgment = self._judgment()

        def complete_fn(prompt):
            return json.dumps({"verdict": "contradicted", "quote": "", "rationale": "changed"})

        replayed, mismatches = cv.replay_judgments([judgment], complete_fn=complete_fn)
        self.assertEqual(len(mismatches), 1)
        self.assertFalse(replayed[0].replayed)

    def test_judgments_file_roundtrip(self):
        import tempfile

        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        path = Path(tmpdir.name) / "judgments.jsonl"
        judgment = self._judgment()
        cv.save_judgments(path, [judgment])
        loaded = cv.load_judgments(path)
        self.assertEqual(loaded[0].input_digest, judgment.input_digest)
        self.assertEqual(loaded[0].inputs["sentence"], "claim sentence")


class VerifyFidelityTest(unittest.TestCase):
    def test_surface_pass_still_goes_to_llm_and_limit_honored(self):
        extraction = {
            "citation_contexts": [
                {"sentence": "LightGaussian achieves a 15x reduction in storage size with 200+ FPS rendering.", "bib_keys": ["bib.bib4"]},
                {"sentence": "Their method outperforms everything everywhere by large margins.", "bib_keys": ["bib.bib4"]},
                {"sentence": "LightGaussian achieves a 15x reduction in storage size with 200+ FPS rendering.", "bib_keys": ["bib.bib4"]},
            ]
        }
        identities = {"bib.bib4": make_identity(preprint_id="2311.17245")}
        calls = []

        def complete_fn(prompt):
            calls.append(prompt)
            return json.dumps({"verdict": "overstated", "quote": "We prune Gaussians", "rationale": "r"})

        results, judgments = cv.verify_fidelity(
            extraction,
            identities,
            limit=2,
            complete_fn=complete_fn,
            cited_text_fn=lambda identity: CITED_TEXT,
        )
        self.assertEqual(len(results), 2)  # limit honored
        # word overlap proves topicality, not faithful attribution — even a
        # clean surface pass is the semantic tier's call when an LLM exists
        self.assertEqual(results[0].tier, "llm")
        self.assertEqual(results[0].verdict, "overstated")
        self.assertEqual(results[1].tier, "llm")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(judgments), 2)

    def test_numeric_conflict_short_circuits_before_llm(self):
        extraction = {
            "citation_contexts": [
                {"sentence": "LightGaussian achieves a 30x reduction in storage size.", "bib_keys": ["bib.bib4"]},
            ]
        }
        identities = {"bib.bib4": make_identity(preprint_id="2311.17245")}
        calls = []

        def complete_fn(prompt):
            calls.append(prompt)
            return json.dumps({"verdict": "supported", "quote": "We prune Gaussians", "rationale": "r"})

        results, judgments = cv.verify_fidelity(
            extraction, identities, limit=5, complete_fn=complete_fn, cited_text_fn=lambda identity: CITED_TEXT
        )
        self.assertEqual(results[0].verdict, "contradicted")
        self.assertEqual(results[0].tier, "deterministic")
        self.assertEqual(calls, [])  # deterministic conflict never burns an LLM call
        self.assertEqual(judgments, [])

    def test_no_llm_channel_falls_back_to_surface_verdict(self):
        extraction = {
            "citation_contexts": [
                {"sentence": "LightGaussian achieves a 15x reduction in storage size.", "bib_keys": ["bib.bib4"]},
                {"sentence": "Totally unrelated gossip about weather and lunch menus.", "bib_keys": ["bib.bib4"]},
            ]
        }
        identities = {"bib.bib4": make_identity(preprint_id="2311.17245")}
        results, judgments = cv.verify_fidelity(
            extraction, identities, limit=5, complete_fn=None, cited_text_fn=lambda identity: CITED_TEXT
        )
        self.assertEqual(results[0].verdict, "supported")  # surface pass, labeled deterministic
        self.assertEqual(results[0].tier, "deterministic")
        self.assertEqual(results[1].verdict, "not-found")  # surface miss without an LLM
        self.assertEqual(judgments, [])

    def test_unfetchable_cited_text_is_unverifiable_not_failure(self):
        extraction = {"citation_contexts": [{"sentence": "Anything at all with numbers 12x faster.", "bib_keys": ["bib.bib4"]}]}
        identities = {"bib.bib4": make_identity(preprint_id="2311.17245")}
        results, judgments = cv.verify_fidelity(
            extraction,
            identities,
            limit=5,
            complete_fn=lambda prompt: "",
            cited_text_fn=lambda identity: "",
        )
        self.assertEqual(results[0].verdict, "unverifiable")
        self.assertIn("EC-1", results[0].rationale)
        self.assertEqual(judgments, [])

    def test_unresolved_identity_contexts_skipped(self):
        extraction = {"citation_contexts": [{"sentence": "Some sentence with 3x faster.", "bib_keys": ["bib.x"]}]}
        identities = {"bib.x": make_identity(resolution="ambiguous")}
        results, judgments = cv.verify_fidelity(
            extraction, identities, limit=5, complete_fn=lambda prompt: "", cited_text_fn=lambda identity: CITED_TEXT
        )
        self.assertEqual(results, [])


class FidelityLimitTest(unittest.TestCase):
    """``--fidelity-limit`` translation: 0/None = config default, not unlimited."""

    def test_zero_and_none_mean_config_default(self):
        from embodied_learning.config import FIDELITY_DEFAULT_LIMIT

        self.assertEqual(cv.resolve_fidelity_limit(0), FIDELITY_DEFAULT_LIMIT)
        self.assertEqual(cv.resolve_fidelity_limit(None), FIDELITY_DEFAULT_LIMIT)

    def test_explicit_quota_passes_through(self):
        self.assertEqual(cv.resolve_fidelity_limit(25), 25)


class PoolCitedTextTest(unittest.TestCase):
    """Pool-first cited-text lookup — network re-fetch is the fallback, not the habit."""

    def _pool(self):
        import tempfile

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def test_pooled_text_is_read_offline(self):
        root = self._pool()
        entry = root / "arxiv-2311.17245"
        entry.mkdir()
        (entry / "extraction.json").write_text(
            json.dumps({"available": True, "paper_id": "2311.17245", "text": "pooled full text body"}),
            encoding="utf-8",
        )
        identity = make_identity(preprint_id="2311.17245")
        self.assertEqual(cv.pool_cited_text(identity, root), "pooled full text body")

    def test_pool_miss_returns_empty(self):
        identity = make_identity(preprint_id="2311.17245")
        self.assertEqual(cv.pool_cited_text(identity, self._pool()), "")

    def test_fetch_result_is_pooled_for_next_time(self):
        root = self._pool()
        identity = make_identity(preprint_id="2311.17245")
        payload = {"available": True, "paper_id": "2311.17245", "text": "fetched body"}
        original = cv.fetch_cited_extraction
        cv.fetch_cited_extraction = lambda _identity: payload
        self.addCleanup(setattr, cv, "fetch_cited_extraction", original)
        self.assertEqual(cv.pooled_cited_text(identity, root), "fetched body")
        self.assertTrue((root / "arxiv-2311.17245" / "extraction.json").is_file())
        # next call is served from the pool — a fetch would now be waste
        cv.fetch_cited_extraction = lambda _identity: (_ for _ in ()).throw(AssertionError("should not fetch"))
        self.assertEqual(cv.pooled_cited_text(identity, root), "fetched body")

    def test_unpoolable_payload_still_serves_the_run(self):
        root = self._pool()
        identity = make_identity()  # key=conf/x, no arXiv id, no DOI → pool refuses
        original = cv.fetch_cited_extraction
        cv.fetch_cited_extraction = lambda _identity: {"available": True, "paper_id": "some-slug", "text": "slug body"}
        self.addCleanup(setattr, cv, "fetch_cited_extraction", original)
        self.assertEqual(cv.pooled_cited_text(identity, root), "slug body")
        self.assertEqual(list(root.iterdir()), [])  # nothing persisted, nothing crashed


class RenderReportTest(unittest.TestCase):
    def test_report_lists_both_tiers_and_trace(self):
        extraction = {
            "title": "G2ARD-GS",
            "citation_contexts": [{"sentence": "Gaussian splatting renders in real time [4]."}],
        }
        rows = [
            {
                "ref_id": "bib.bib1",
                "ref_text": "[1] ...",
                "verdict": "resolved-title",
                "identity": make_identity(preprint_id="2111.12077"),
            },
            {
                "ref_id": "bib.x",
                "ref_text": "[9] ...",
                "verdict": "ambiguous",
                "identity": make_identity(resolution="ambiguous"),
            },
        ]
        fidelity = [
            cv.FidelityResult(context_id="bib.bib4#0", verdict="supported", tier="deterministic", quote="", locator="", rationale="visibility 0.5"),
        ]
        report = cv.render_report(extraction, rows, fidelity)
        self.assertIn("resolved-title", report)
        self.assertIn("检索留痕", report)
        self.assertIn("需整改问题", report)
        self.assertIn("bib.bib4#0", report)

    def test_review_summary_joins_sentence_and_lists_attention(self):
        extraction = {
            "paper_id": "2608.05704",
            "title": "G2ARD-GS",
            "citation_contexts": [
                {"sentence": "LightGaussian achieves a 30x reduction in memory [2]."},
                {"sentence": "Another sentence that is fine [3]."},
            ],
        }
        rows = [
            {
                "ref_id": "bib.bib2",
                "ref_text": "[2] LightGaussian",
                "verdict": "resolved-title",
                "identity": make_identity(),
            },
        ]
        fidelity = [
            cv.FidelityResult(
                context_id="bib.bib2#0",
                verdict="contradicted",
                tier="deterministic",
                quote="we achieve a 15x reduction",
                locator="",
                rationale="numeric pattern conflict in cited text",
            ),
            cv.FidelityResult(
                context_id="bib.bib2#1",
                verdict="supported",
                tier="deterministic",
                quote="",
                locator="",
                rationale="token visibility 0.90",
            ),
        ]
        report = cv.render_report(extraction, rows, fidelity)
        # review summary first, with the audited sentence and cited quote joined
        self.assertIn("校验结论", report)
        self.assertIn("需要人工关注 1 项", report)
        self.assertIn("numeric pattern conflict", report)
        self.assertIn("LightGaussian achieves a 30x reduction", report)
        self.assertIn("被引原文", report)
        self.assertIn("we achieve a 15x reduction", report)
        # defects section before the supported table; remediation advice closes
        self.assertLess(report.index("2.1 归因失真"), report.index("归因无问题"))
        self.assertIn("整改方向", report)
        self.assertIn("综合整改意见", report)
        self.assertIn("Another sentence that is fine", report)
        self.assertIn("contradicted 1，supported 1", report)

    def test_unverifiable_goes_to_secondary_section_not_defects(self):
        extraction = {
            "paper_id": "p",
            "citation_contexts": [
                {"sentence": "Claim citing an unfetchable paper [9]."},
                {"sentence": "Claim citing a paper with a narrow search window [8]."},
            ],
        }
        fidelity = [
            cv.FidelityResult(
                context_id="bib.bib9#0",
                verdict="unverifiable",
                tier="deterministic",
                quote="",
                locator="",
                rationale="EC-1: cited full text unavailable (paywall/withdrawn/unfetchable)",
                blocked_reason="ec1",
            ),
            cv.FidelityResult(
                context_id="bib.bib8#1",
                verdict="unverifiable",
                tier="llm",
                quote="",
                locator="",
                rationale="检索窗口未覆盖该章节，无法判定",
            ),
        ]
        report = cv.render_report(extraction, [], fidelity)
        self.assertIn("无法判定（次要", report)
        self.assertIn("3.1 被引全文不可得", report)
        self.assertIn("3.2 检索窗口", report)
        self.assertIn("不构成缺陷证据", report)
        # secondary grouping is announced as such in the summary
        self.assertIn("次要：无法判定 2", report)


if __name__ == "__main__":
    unittest.main()
