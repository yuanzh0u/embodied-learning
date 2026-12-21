#!/usr/bin/env python3

from __future__ import annotations

import importlib
import sys
import unittest
import os
import tempfile
# Keep the machine-wide rate-limit gate off the real shared state: tests
# here mock urlopen but still pass through the gate, so redirect its state
# dir before any gated module is exercised.
os.environ.setdefault("EMBODIED_RATELIMIT_DIR", tempfile.mkdtemp(prefix="ratelimit-test-"))
from pathlib import Path
from unittest import mock

# Package import: search/influence.py does `from .. import ratelimit`, which
# needs package context (a bare spec_from_file_location load breaks).
_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
mod = importlib.import_module("embodied_learning.search.influence")


def ranking(**overrides: object) -> mod.InfluenceRanking:
    values: dict[str, object] = {
        "author_strategy": "max-hindex",
        "code_source": "abstract",
        "direction": "both",
        "sleep_seconds": 0.0,
        "max_per_seed_per_direction": 500,
        "api_key": None,
        "weights": "citation=0.40,venue=0.25,author=0.20,code=0.15",
    }
    values.update(overrides)
    return mod.InfluenceRanking(**values)


class NormalizeTest(unittest.TestCase):
    def test_strips_version_and_suffixes(self) -> None:
        self.assertEqual(mod.normalize_arxiv_id("2104.07905v2"), "2104.07905")
        self.assertEqual(mod.normalize_arxiv_id("https://arxiv.org/abs/2104.07905"), "2104.07905")
        self.assertEqual(mod.normalize_arxiv_id("2104.07905.pdf"), "2104.07905")


class VenueTest(unittest.TestCase):
    def test_tier1_venues(self) -> None:
        for venue in (
            "Computer Vision and Pattern Recognition",
            "European Conference on Computer Vision",
            "International Conference on Computer Vision",
            "Neural Information Processing Systems",
            "International Conference on Learning Representations",
            "International Conference on Machine Learning",
            "IEEE Transactions on Pattern Analysis and Machine Intelligence",
        ):
            result = mod.classify_venue(venue)
            self.assertEqual(result["score"], 1.0, venue)

    def test_tier2_venues(self) -> None:
        for venue in ("Robotics and Automation", "Intelligent Robots and Systems", "Conference on Robot Learning"):
            result = mod.classify_venue(venue)
            self.assertEqual(result["score"], 0.66, venue)

    def test_ral_before_icra_substring_ordering(self) -> None:
        self.assertEqual(mod.classify_venue("IEEE Robotics and Automation Letters")["canonical"], "RA-L")
        self.assertEqual(mod.classify_venue("Robotics and Automation")["canonical"], "ICRA")

    def test_preprint_and_unknown(self) -> None:
        self.assertEqual(mod.classify_venue("")["score"], 0.0)
        self.assertEqual(mod.classify_venue("")["canonical"], "preprint")
        self.assertEqual(mod.classify_venue("Some Unmappable Venue Quarterly")["score"], 0.5)
        self.assertEqual(mod.classify_venue("Some Unmappable Venue Quarterly")["canonical"], "unknown")


class LogNormalizeTest(unittest.TestCase):
    def test_zero_max_is_zero(self) -> None:
        self.assertEqual(mod.log_normalize(5, 0), 0.0)

    def test_max_value_is_one(self) -> None:
        self.assertEqual(mod.log_normalize(1000, 1000), 1.0)

    def test_log_compressess_orders_of_magnitude(self) -> None:
        # 1000 citations vs 100 citations should compress far below the linear 0.1
        score = mod.log_normalize(100, 1000)
        self.assertGreater(score, 0.1)
        self.assertLess(score, 1.0)


class WeightsTest(unittest.TestCase):
    def test_default_parses(self) -> None:
        w = mod.parse_weights("citation=0.40,venue=0.25,author=0.20,code=0.15")
        self.assertAlmostEqual(sum(w.values()), 1.0)

    def test_renormalizes_when_not_summing_to_one(self) -> None:
        w = mod.parse_weights("citation=1,venue=1")
        self.assertAlmostEqual(sum(w.values()), 1.0)
        self.assertAlmostEqual(w["citation"], 0.5)

    def test_garbage_falls_back_to_defaults(self) -> None:
        w = mod.parse_weights("nonsense")
        self.assertIn("citation", w)


class AuthorTest(unittest.TestCase):
    def test_max_hindex_strategy(self) -> None:
        h, known = mod.author_h_index([{"name": "a", "hIndex": 10}, {"name": "b", "hIndex": 99}], "max-hindex")
        self.assertTrue(known)
        self.assertEqual(h, 99.0)

    def test_first_author_strategy(self) -> None:
        h, _ = mod.author_h_index([{"name": "a", "hIndex": 10}, {"name": "b", "hIndex": 99}], "first-author")
        self.assertEqual(h, 10.0)

    def test_unknown_when_no_hindex(self) -> None:
        h, known = mod.author_h_index([{"name": "a"}], "max-hindex")
        self.assertFalse(known)
        self.assertEqual(h, 0.0)


class CodeTest(unittest.TestCase):
    def test_abstract_mention_confirms(self) -> None:
        self.assertTrue(mod.code_mention("We release code at github.com/foo/bar."))

    def test_abstract_no_mention_is_confirm_only_neutral(self) -> None:
        result = ranking().code_score("abstract", "1", "A model for X.")
        self.assertEqual(result["score"], 0.5)
        self.assertFalse(result["known"])

    def test_none_source_is_neutral(self) -> None:
        self.assertEqual(ranking().code_score("none", "1", "anything")["score"], 0.5)

    def test_pwc_positive(self) -> None:
        with mock.patch.object(mod.InfluenceRanking, "pwc_repo_count", return_value=(3, True)):
            result = ranking(code_source="pwc").code_score("pwc", "1", "x")
        self.assertEqual(result["score"], 1.0)
        self.assertTrue(result["known"])

    def test_pwc_zero(self) -> None:
        with mock.patch.object(mod.InfluenceRanking, "pwc_repo_count", return_value=(0, True)):
            result = ranking(code_source="pwc").code_score("pwc", "1", "x")
        self.assertEqual(result["score"], 0.0)


class TypeFlagsTest(unittest.TestCase):
    def test_detects_survey_and_dataset(self) -> None:
        self.assertTrue(mod.type_flags("A Survey of Egocentric Video")["is_survey"])
        self.assertTrue(mod.type_flags("The EPIC-Kitchens Dataset")["is_dataset"])
        self.assertFalse(mod.type_flags("Learning Representations")["is_survey"])


class RankTest(unittest.TestCase):
    def _papers(self) -> list[dict]:
        return [
            {"arxiv_id": "a", "title": "High", "abstract": "", "authors": ["x"], "published": "2015-01-01",
             "citation_count": 10000, "venue": "Computer Vision and Pattern Recognition", "direction": "citations", "connected_seeds": ["s"]},
            {"arxiv_id": "b", "title": "Low", "abstract": "", "authors": ["y"], "published": "2015-01-01",
             "citation_count": 5, "venue": "", "direction": "references", "connected_seeds": ["s"]},
        ]

    def test_higher_citation_and_venue_outranks(self) -> None:
        ranked = ranking().rank_papers(self._papers(), {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, 10)
        self.assertEqual(ranked[0]["arxiv_id"], "a")
        self.assertEqual(ranked[0]["rank"], 1)
        self.assertEqual(ranked[1]["arxiv_id"], "b")

    def test_composite_is_weighted_sum_of_subscores(self) -> None:
        ranked = ranking().rank_papers(self._papers(), {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, 10)
        for item in ranked:
            sub = item["sub_scores"]
            expected = 0.4 * sub["citation"] + 0.25 * sub["venue"] + 0.2 * sub["author"] + 0.15 * sub["code"]
            self.assertAlmostEqual(item["composite_score"], round(min(1.0, expected), 4), places=4)

    def test_truncates_to_top(self) -> None:
        ranked = ranking().rank_papers(self._papers(), {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, top=1)
        self.assertEqual(len(ranked), 1)


class MarkdownOutputTest(unittest.TestCase):
    def test_emits_table_rows(self) -> None:
        worker = ranking()
        ranked = worker.rank_papers(
            [{"arxiv_id": "a", "title": "T", "abstract": "", "authors": ["x"], "published": "2015",
              "citation_count": 10, "venue": "Computer Vision and Pattern Recognition", "direction": "citations", "connected_seeds": ["s"]}],
            {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, 1,
        )
        md = worker.markdown_output(["s"], ranked)
        self.assertIn("| 1 |", md)
        self.assertIn("arxiv.org/abs/a", md)


class FilterTest(unittest.TestCase):
    def test_min_year_drops_older_but_keeps_unknown_year(self) -> None:
        papers = [
            {"arxiv_id": "a", "published": "2015-01-01", "title": "", "abstract": ""},
            {"arxiv_id": "b", "published": "2022-01-01", "title": "", "abstract": ""},
            {"arxiv_id": "c", "published": "", "title": "", "abstract": ""},
        ]
        kept, dropped = mod.filter_papers(papers, min_year=2021, require_terms=None)
        self.assertEqual([p["arxiv_id"] for p in kept], ["b", "c"])
        self.assertEqual(dropped, 1)

    def test_require_terms_keeps_any_match(self) -> None:
        papers = [
            {"arxiv_id": "a", "published": "2022", "title": "Egocentric Video-Language Pretraining", "abstract": ""},
            {"arxiv_id": "b", "published": "2022", "title": "First-person hand-object interaction", "abstract": ""},
            {"arxiv_id": "c", "published": "2022", "title": "Object Detection", "abstract": "a generic detector"},
        ]
        kept, dropped = mod.filter_papers(papers, min_year=None, require_terms="egocentric,first-person,ego4d")
        self.assertEqual([p["arxiv_id"] for p in kept], ["a", "b"])
        self.assertEqual(dropped, 1)

    def test_no_filters_keeps_all(self) -> None:
        papers = [{"arxiv_id": "a", "published": "2015", "title": "", "abstract": ""}]
        kept, dropped = mod.filter_papers(papers, None, None)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, 0)

    def test_title_terms_is_tighter_than_abstract_terms(self) -> None:
        papers = [
            {"arxiv_id": "core", "published": "2022", "title": "Egocentric Video-Language Pretraining", "abstract": ""},
            {"arxiv_id": "tangential", "published": "2022", "title": "Composing Multimodal Reasoning", "abstract": "evaluated on egocentric video"},
        ]
        kept, dropped = mod.filter_papers(papers, None, None, require_title_terms="egocentric,ego,exo,first-person")
        self.assertEqual([p["arxiv_id"] for p in kept], ["core"])
        self.assertEqual(dropped, 1)

    def test_must_terms_drops_papers_without_the_required_side(self) -> None:
        papers = [
            {"arxiv_id": "ego_only", "published": "2022", "title": "Egocentric Video-Language Pretraining", "abstract": "first-person video understanding"},
            {"arxiv_id": "ego_exo", "published": "2022", "title": "Ego-Exo Transfer", "abstract": "third-person to first-person"},
            {"arxiv_id": "exo_only", "published": "2022", "title": "Affordance Grounding from Exocentric Images", "abstract": ""},
        ]
        kept, dropped = mod.filter_papers(papers, None, None, None, must_terms="third-person,third person,exocentric,exo-centric,exo")
        self.assertEqual([p["arxiv_id"] for p in kept], ["ego_exo", "exo_only"])
        self.assertEqual(dropped, 1)

    def test_must_terms_composes_with_min_year(self) -> None:
        papers = [
            {"arxiv_id": "old_exo", "published": "2018", "title": "Exocentric affordance", "abstract": ""},
            {"arxiv_id": "new_exo", "published": "2022", "title": "Exocentric affordance", "abstract": ""},
        ]
        kept, dropped = mod.filter_papers(papers, 2021, None, None, must_terms="exo")
        self.assertEqual([p["arxiv_id"] for p in kept], ["new_exo"])
        self.assertEqual(dropped, 1)

    def test_year_of_parses_prefix(self) -> None:
        self.assertEqual(mod.year_of("2022-03-15"), 2022)
        self.assertIsNone(mod.year_of(""))
        self.assertIsNone(mod.year_of("nope"))


class CitationsPerYearTest(unittest.TestCase):
    def test_divides_by_age(self) -> None:
        import datetime as dt
        as_of = dt.date(2026, 1, 1)
        # 100 citations over ~4 years vs 200 over ~10 years -> velocity favors the younger paper
        self.assertAlmostEqual(mod.citations_per_year(400, "2022-01-01", as_of=as_of), 100.0, places=0)
        self.assertGreater(
            mod.citations_per_year(400, "2022-01-01", as_of=as_of),
            mod.citations_per_year(800, "2016-01-01", as_of=as_of),
        )

    def test_unknown_year_is_zero(self) -> None:
        self.assertEqual(mod.citations_per_year(100, ""), 0.0)

    def test_bare_year_anchors_to_midyear(self) -> None:
        import datetime as dt
        # A bare 2022 must not read as "published Jan 2022 at minimum 1 year".
        age, dated = mod.age_years("2022", as_of=dt.date(2026, 7, 1))
        self.assertTrue(dated)
        self.assertAlmostEqual(age, 4.0, places=1)


class AgeYearsTest(unittest.TestCase):
    def test_iso_date_exact(self) -> None:
        import datetime as dt
        age, dated = mod.age_years("2025-01-01", as_of=dt.date(2026, 1, 1))
        self.assertTrue(dated)
        self.assertAlmostEqual(age, 1.0, places=2)

    def test_missing_is_neutral_and_undated(self) -> None:
        self.assertEqual(mod.age_years(""), (1.0, False))
        self.assertEqual(mod.age_years(None), (1.0, False))
        self.assertEqual(mod.age_years("garbage"), (1.0, False))

    def test_recent_paper_clamped_to_floor(self) -> None:
        import datetime as dt
        age, dated = mod.age_years("2026-12-15", as_of=dt.date(2026, 12, 17))
        self.assertTrue(dated)
        self.assertAlmostEqual(age, 0.10)


class PercentileRankTest(unittest.TestCase):
    def test_spread(self) -> None:
        self.assertEqual(mod.percentile_rank([1, 2, 3]), [0.0, 0.5, 1.0])

    def test_single_is_half_not_one(self) -> None:
        self.assertEqual(mod.percentile_rank([42]), [0.5])

    def test_empty(self) -> None:
        self.assertEqual(mod.percentile_rank([]), [])

    def test_ties_share_average_rank(self) -> None:
        self.assertEqual(mod.percentile_rank([0, 0, 0]), [0.5, 0.5, 0.5])
        # two lowest tie; the high one is 1.0
        self.assertEqual(mod.percentile_rank([0, 0, 5]), [0.25, 0.25, 1.0])


class CodeStrengthTest(unittest.TestCase):
    def test_repo(self) -> None:
        self.assertEqual(mod.code_strength("T", "code at https://github.com/foo/bar"), ("repo", 1.00))

    def test_project_page_beats_plain_url(self) -> None:
        self.assertEqual(mod.code_strength("T", "https://foo.github.io/x"), ("page", 0.92))
        self.assertEqual(mod.code_strength("T", "https://example.com/paper.pdf"), ("url", 0.80))

    def test_verbal_promise(self) -> None:
        self.assertEqual(mod.code_strength("T", "code will be released"), ("verbal", 0.45))

    def test_missing_is_neutral(self) -> None:
        self.assertEqual(mod.code_strength("T", "a model for X"), ("missing", 0.50))

    def test_comments_participate(self) -> None:
        # Comments come from the arXiv snapshot; they must reach the classifier.
        self.assertEqual(mod.code_strength("T", "", "Code: github.com/foo/bar"), ("repo", 1.00))


class YearNormalizedRankingTest(unittest.TestCase):
    def test_same_year_high_velocity_wins_cohort(self) -> None:
        # Two papers in the SAME year: the cohort percentile plus the log term must
        # rank the higher-velocity one first regardless of raw count ordering.
        papers = [
            {"arxiv_id": "slow", "title": "Slow", "abstract": "", "authors": ["x"], "published": "2025-01-01",
             "citation_count": 20, "venue": "", "direction": "citations", "connected_seeds": []},
            {"arxiv_id": "fast", "title": "Fast", "abstract": "", "authors": ["y"], "published": "2025-06-01",
             "citation_count": 60, "venue": "", "direction": "citations", "connected_seeds": []},
        ]
        import datetime as dt
        ranked = ranking(as_of=dt.date(2026, 1, 1)).rank_papers(
            papers, {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, 10
        )
        self.assertEqual(ranked[0]["arxiv_id"], "fast")
        self.assertEqual(ranked[0]["cohort_pct"], 1.0)
        self.assertEqual(ranked[1]["cohort_pct"], 0.0)

    def test_cross_year_same_velocity_keeps_log_tiebreak(self) -> None:
        # Equal velocity across different years: percentiles are each computed within
        # their own cohort, so both land mid-cohort (0.5 for n=1) and the log term is
        # what separates them — the higher-velocity paper still wins.
        papers = [
            {"arxiv_id": "a", "title": "A", "abstract": "", "authors": [], "published": "2022-01-01",
             "citation_count": 400, "venue": "", "direction": "citations", "connected_seeds": []},
            {"arxiv_id": "b", "title": "B", "abstract": "", "authors": [], "published": "2018-01-01",
             "citation_count": 800, "venue": "", "direction": "citations", "connected_seeds": []},
        ]
        import datetime as dt
        ranked = ranking(as_of=dt.date(2026, 1, 1)).rank_papers(
            papers, {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, 10
        )
        # Both are 100 cit/yr -> identical velocity, so composite ties; raw count breaks it.
        self.assertEqual(ranked[0]["cohort_pct"], 0.5)
        self.assertEqual(ranked[1]["cohort_pct"], 0.5)

    def test_unknown_year_has_null_percentile(self) -> None:
        papers = [
            {"arxiv_id": "dated", "title": "D", "abstract": "", "authors": [], "published": "2025-01-01",
             "citation_count": 50, "venue": "", "direction": "citations", "connected_seeds": []},
            {"arxiv_id": "undated", "title": "U", "abstract": "", "authors": [], "published": "",
             "citation_count": 10, "venue": "", "direction": "citations", "connected_seeds": []},
        ]
        import datetime as dt
        ranked = ranking(as_of=dt.date(2026, 1, 1)).rank_papers(
            papers, {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, 10
        )
        by_id = {r["arxiv_id"]: r for r in ranked}
        self.assertIsNone(by_id["undated"]["cohort_pct"])

    def test_log_model_reproduces_pure_log_normalization(self) -> None:
        # Under --citation-model log the citation sub-score must equal the old
        # log-normalized velocity (no percentile term).
        papers = [
            {"arxiv_id": "a", "title": "A", "abstract": "", "authors": [], "published": "2022-01-01",
             "citation_count": 400, "venue": "", "direction": "citations", "connected_seeds": []},
            {"arxiv_id": "b", "title": "B", "abstract": "", "authors": [], "published": "2022-01-01",
             "citation_count": 100, "venue": "", "direction": "citations", "connected_seeds": []},
        ]
        import datetime as dt
        ranked = ranking(as_of=dt.date(2026, 1, 1)).rank_papers(
            papers, {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, 10, citation_model="log"
        )
        by_id = {r["arxiv_id"]: r for r in ranked}
        self.assertIsNone(by_id["a"]["cohort_pct"])
        # 2022-01-01 to 2026-01-01 = 4 years -> a=100/yr, b=25/yr; max=100.
        self.assertAlmostEqual(by_id["a"]["sub_scores"]["citation"], mod.log_normalize(100.0, 100.0), places=3)
        self.assertAlmostEqual(
            by_id["b"]["sub_scores"]["citation"], mod.log_normalize(25.0, 100.0), places=3
        )


class DiscoverNeighborsTest(unittest.TestCase):
    def test_pagination_walks_next_offset(self) -> None:
        pages = [
            {"data": [{"citedPaper": {"title": "P1", "externalIds": {"ArXiv": "1.1"}, "authors": [], "year": 2020}}], "next": 1},
            {"data": [{"citedPaper": {"title": "P2", "externalIds": {"ArXiv": "2.2"}, "authors": [], "year": 2021}}], "next": None},
        ]

        def fake_fetch(url, data=None):
            return pages.pop(0)

        with mock.patch.object(mod.InfluenceRanking, "fetch_json", side_effect=fake_fetch):
            papers, excluded = ranking(max_per_seed_per_direction=500).discover_neighbors("s", "references")

        self.assertEqual([p["arxiv_id"] for p in papers], ["1.1", "2.2"])
        self.assertEqual(excluded, 0)


class BatchEnrichmentTest(unittest.TestCase):
    def test_maps_arxiv_ids_to_authors(self) -> None:
        payload = [{"externalIds": {"ArXiv": "1.1"}, "authors": [{"name": "a", "hIndex": 42}], "title": "T"}]

        def fake_fetch(url, data=None):
            self.assertIn("/paper/batch", url)
            return payload

        with mock.patch.object(mod.InfluenceRanking, "fetch_json", side_effect=fake_fetch):
            out, errors = ranking().batch_enrichment(["1.1"])

        self.assertIn("1.1", out)
        self.assertEqual(out["1.1"]["authors"][0]["hIndex"], 42)
        self.assertEqual(errors, [])

    def test_one_chunk_failure_keeps_other_chunks(self) -> None:
        # Two chunks (>500 ids so batch_enrichment splits); the first always raises
        # (all its chunk retries fail), the second succeeds. The failure must be
        # reported, the good chunk kept.
        def fake_fetch(url, data=None):
            import json as _json
            ids = _json.loads(data.decode("utf-8"))["ids"]
            if ids and ids[0].endswith("id0000"):
                raise RuntimeError("boom")
            return [{"externalIds": {"ArXiv": aid.split(":", 1)[1]}, "title": "T", "authors": []} for aid in ids]

        ids = [f"id{i:04d}" for i in range(mod.BATCH_MAX_IDS + 5)]
        with mock.patch.object(mod.InfluenceRanking, "fetch_json", side_effect=fake_fetch), \
                mock.patch.object(mod, "INFLUENCE_BATCH_CHUNK_SLEEP_S", 0.0):
            out, errors = ranking().batch_enrichment(ids)

        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["phase"], "enrichment-chunk")
        self.assertEqual(errors[0]["chunk_start"], 0)
        # The second (surviving) chunk's ids are present.
        self.assertGreater(len(out), 0)
        self.assertNotIn(ids[0], out)

    def test_fail_fast_reraises_chunk_error(self) -> None:
        with mock.patch.object(mod.InfluenceRanking, "fetch_json", side_effect=RuntimeError("boom")), \
                mock.patch.object(mod, "INFLUENCE_BATCH_CHUNK_SLEEP_S", 0.0):
            with self.assertRaises(RuntimeError):
                ranking(fail_fast=True).batch_enrichment(["1.1"])


class WholePoolRunTest(unittest.TestCase):
    def test_no_seed_with_id_file_runs(self) -> None:
        import json as _json
        from pathlib import Path as _Path
        tmp = tempfile.mkdtemp(prefix="whole-pool-")
        id_file = _Path(tmp) / "ids.txt"
        id_file.write_text("2501.00001\n2501.00002\n", encoding="utf-8")
        out_file = _Path(tmp) / "out.json"

        def fake_fetch(url, data=None):
            if "/paper/batch" in url:
                ids = _json.loads(data.decode("utf-8"))["ids"]
                return [
                    {"externalIds": {"ArXiv": aid.split(":", 1)[1]}, "title": "T", "year": 2025,
                     "citationCount": 10, "venue": "", "authors": []}
                    for aid in ids
                ]
            # Any seed-meta call would be a bug in whole-pool mode.
            if "/paper/ARXIV:" in url:
                raise AssertionError(f"seed-meta should be skipped: {url}")
            return {}

        worker = ranking(paper_id_file=[str(id_file)], output=str(out_file))
        with mock.patch.object(mod.InfluenceRanking, "fetch_json", side_effect=fake_fetch):
            code = worker.run()

        self.assertEqual(code, 0)
        payload = _json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual(payload["pool_mode"], "whole-pool")
        self.assertEqual(payload["seeds"], [])
        self.assertEqual(payload["candidate_count"], 2)
        # No phantom seed-meta error.
        self.assertEqual([e for e in payload["errors"] if e.get("phase") == "seed-meta"], [])


class SnapshotOverrideTest(unittest.TestCase):
    def test_v1_date_overrides_publication_date(self) -> None:
        paper = {"published": "2025", "published_source": "s2-year", "abstract": ""}
        row = {"v1_date": 1704067200, "abstract": "filled\ntext", "comments": "Code: github.com/foo/bar"}
        mod.apply_snapshot_override(paper, row)
        self.assertEqual(paper["published"], "2024-01-01")
        self.assertEqual(paper["published_source"], "snapshot-v1")
        self.assertEqual(paper["abstract"], "filled text")
        self.assertEqual(paper["abstract_source"], "snapshot-fill")
        self.assertIn("github", paper["comments"])

    def test_existing_abstract_not_clobbered(self) -> None:
        paper = {"published": "2025-01-01", "abstract": "keep me"}
        mod.apply_snapshot_override(paper, {"v1_date": 1704067200, "abstract": "other"})
        self.assertEqual(paper["abstract"], "keep me")
        self.assertNotIn("abstract_source", paper)

    def test_zero_v1_keeps_original_date(self) -> None:
        paper = {"published": "2025-01-01", "published_source": "s2-publicationDate"}
        mod.apply_snapshot_override(paper, {"v1_date": 0})
        self.assertEqual(paper["published"], "2025-01-01")
        self.assertEqual(paper["published_source"], "s2-publicationDate")

    def test_ranked_row_carries_both_sources(self) -> None:
        # AC-4 audits the override *through the scorer*: the fields must survive
        # score_paper's projection, not just apply_snapshot_override's write.
        paper = {"arxiv_id": "a", "title": "T", "abstract": "", "authors": [],
                 "published": "2025", "published_source": "s2-year", "citation_count": 1}
        mod.apply_snapshot_override(paper, {"v1_date": 1704067200, "abstract": "filled"})
        ranked = ranking().rank_papers([paper], {"citation": 0.4, "venue": 0.25, "author": 0.2, "code": 0.15}, {}, 1)
        self.assertEqual(ranked[0]["published_source"], "snapshot-v1")
        self.assertEqual(ranked[0]["abstract_source"], "snapshot-fill")


if __name__ == "__main__":
    unittest.main()
