"""Tests for embodied_learning.knowledge.paper_identity — 身份解析/互认/缓存（网络全 mock）。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from embodied_learning.knowledge import paper_identity as pi  # noqa: E402
from tests._entry import FakeFetcher, arxiv_atom  # noqa: E402

CONF_BIB = (
    "[1] Jonathan T. Barron, Ben Mildenhall, Dor Verbin, Pratul P. Srinivasan, and Peter Hedman. "
    "Mip-nerf 360: Unbounded anti-aliased neural radiance fields. In IEEE/CVF Conference on Computer "
    "Vision and Pattern Recognition, CVPR 2022, New Orleans, LA, USA, June 18-24, 2022 , pages 5460-5469. "
    "IEEE, 2022."
)
ARXIV_BIB = (
    "[4] Zhiwen Fan, Kevin Wang, Kairun Wen, Zehao Zhu, Dejia Xu, and Zhangyang Wang. "
    "LightGaussian: Unbounded 3D Gaussian Compression with 15x Reduction and 200+ FPS, 2023. "
    "arXiv:2311.17245 [cs.CV]; NeurIPS 2024 Spotlight."
)


def dblp_hit(title, authors, year, venue, key, doi="", ee=()):
    return {
        "info": {
            "title": title,
            "authors": {"author": [{"text": a} for a in authors]},
            "year": year,
            "venue": venue,
            "key": key,
            "doi": doi,
            "ee": list(ee),
        }
    }


def dblp_payload(hits):
    return json.dumps({"result": {"hits": {"hit": hits}}}).encode()


def s2_paper(title, authors, year, venue, external=None, oa=None):
    return {
        "title": title,
        "authors": [{"name": a} for a in authors],
        "year": year,
        "venue": venue,
        "externalIds": external or {},
        "openAccessPdf": {"url": oa} if oa else None,
    }


def s2_search_payload(papers):
    return json.dumps({"data": papers}).encode()


def crossref_work(title, authors, year, venue, doi):
    return {
        "title": [title],
        "author": [{"given": a.split()[0], "family": " ".join(a.split()[1:])} for a in authors],
        "DOI": doi,
        "container-title": [venue],
        "issued": {"date-parts": [[int(year)]]},
        "link": [],
    }


def crossref_payload(works):
    return json.dumps({"message": {"items": works}}).encode()


def openalex_work(title, authors, year, venue, doi, arxiv_twin=""):
    locations = []
    if arxiv_twin:
        locations.append({"landing_page_url": f"https://arxiv.org/abs/{arxiv_twin}", "pdf_url": ""})
    return {
        "title": title,
        "doi": f"https://doi.org/{doi}" if doi else None,
        "publication_year": int(year),
        "primary_location": {"source": {"display_name": venue}},
        "locations": locations,
        "authorships": [{"author": {"display_name": a}} for a in authors],
    }


def openalex_payload(works):
    return json.dumps({"results": works}).encode()


class BibParseTest(unittest.TestCase):
    def test_conference_entry_splits_authors_title_venue(self):
        hints = pi.parse_bib_entry(CONF_BIB)
        self.assertIn("Barron", hints["authors"])
        self.assertTrue(hints["title"].startswith("Mip-nerf 360"))
        self.assertIn("CVPR 2022", hints["venue_hint"])
        self.assertEqual(hints["year_hint"], "2022")
        self.assertEqual(hints["arxiv_id"], "")

    def test_initials_are_not_title_splits(self):
        hints = pi.parse_bib_entry(ARXIV_BIB)
        self.assertTrue(hints["title"].startswith("LightGaussian"))
        self.assertEqual(hints["arxiv_id"], "2311.17245")

    def test_literal_arxiv_and_doi_extracted(self):
        hints = pi.parse_bib_entry(
            "[9] A. Author. Title here. In CVPR, 2021. arXiv:2101.00001; doi:10.1109/CVPR.2021.00001."
        )
        self.assertEqual(hints["arxiv_id"], "2101.00001")
        self.assertEqual(hints["doi"], "10.1109/CVPR.2021.00001")

    def test_last_names_and_overlap(self):
        self.assertEqual(pi.author_last_names("Jonathan T. Barron, and Peter Hedman"), {"barron", "hedman"})
        self.assertEqual(pi.author_last_names(["Eric Brachmann", "Victor Adrian Prisacariu"]), {"brachmann", "prisacariu"})
        self.assertGreaterEqual(pi.author_overlap("J. Barron, P. Hedman", ["Jonathan Barron", "Peter Hedman", "Dor Verbin"]), 0.9)


class SameWorkTest(unittest.TestCase):
    def test_title_author_year_agree(self):
        a = {"title": "Mip-NeRF 360: Unbounded Anti-Aliased Neural Radiance Fields", "authors": ["Jonathan T. Barron"], "year": "2022"}
        b = {"title": "Mip-nerf 360: Unbounded anti-aliased neural radiance fields", "authors": [{"name": "Jonathan T. Barron"}], "year": "2022"}
        # normalize authors via the string/list helpers inside same_work
        b["authors"] = ["Jonathan T. Barron"]
        self.assertTrue(pi.same_work(a, b))

    def test_year_outside_tolerance_rejected(self):
        a = {"title": "Same Title", "authors": ["A B"], "year": "2020"}
        b = {"title": "Same Title", "authors": ["A B"], "year": "2023"}
        self.assertFalse(pi.same_work(a, b))

    def test_different_titles_rejected(self):
        a = {"title": "SuGaR: Surface-aligned Gaussian splatting", "authors": ["Antoine Guédon"], "year": "2024"}
        b = {"title": "2D Gaussian Splatting for Geometrically Accurate Radiance Fields", "authors": ["Binbin Huang"], "year": "2024"}
        self.assertFalse(pi.same_work(a, b))


class ResolveReferenceTest(unittest.TestCase):
    def test_dblp_s2_agree_resolves_published_version_and_twin(self):
        fetcher = FakeFetcher(
            [
                (
                    "dblp.org",
                    dblp_payload(
                        [
                            dblp_hit(
                                "Mip-NeRF 360: Unbounded Anti-Aliased Neural Radiance Fields.",
                                ["Jonathan T. Barron", "Ben Mildenhall", "Dor Verbin", "Pratul P. Srinivasan", "Peter Hedman"],
                                "2022",
                                "CVPR",
                                "conf/cvpr/BarronMSVH22",
                                ee=["https://openaccess.thecvf.com/content/CVPR2022/papers/Barron_Mip-NeRF_360_Unbounded_Anti-Aliased_Neural_Radiance_Fields_CVPR_2022_paper.pdf"],
                            )
                        ]
                    ),
                ),
                (
                    "semanticscholar.org",
                    s2_search_payload(
                        [
                            s2_paper(
                                "Mip-NeRF 360: Unbounded Anti-Aliased Neural Radiance Fields",
                                ["Jonathan T. Barron", "Ben Mildenhall", "Dor Verbin", "Pratul P. Srinivasan", "Peter Hedman"],
                                2022,
                                "2022 IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)",
                                external={"ArXiv": "2111.12077", "DBLP": "conf/cvpr/BarronMSVH22"},
                            )
                        ]
                    ),
                ),
            ]
        )
        identity = pi.resolve_reference({"id": "bib.bib1", "text": CONF_BIB}, fetcher=fetcher)
        self.assertEqual(identity.resolution, "resolved")
        self.assertEqual(identity.id_type, "dblp")
        self.assertEqual(identity.key, "conf/cvpr/BarronMSVH22")
        self.assertEqual(identity.preprint_id, "2111.12077")
        self.assertEqual(identity.year, "2022")
        self.assertIn("dblp", identity.sources)
        self.assertIn("s2", identity.sources)

    def test_literal_arxiv_always_resolves(self):
        fetcher = FakeFetcher(
            [
                ("export.arxiv.org", arxiv_atom("LightGaussian: Unbounded 3D Gaussian Compression", ["Zhiwen Fan", "Kevin Wang"], "2023", "2311.17245")),
                ("paper/arXiv", json.dumps(s2_paper(
                    "LightGaussian: Unbounded 3D Gaussian Compression",
                    ["Zhiwen Fan", "Kevin Wang"], 2023, "NeurIPS 2024",
                    external={"ArXiv": "2311.17245", "DBLP": "conf/nips/FanW24"},
                )).encode()),
            ]
        )
        identity = pi.resolve_reference({"id": "bib.bib4", "text": ARXIV_BIB}, fetcher=fetcher)
        self.assertEqual(identity.resolution, "resolved")
        # Literal ID confirms existence; the identity still prefers the
        # published version when the S2 crosswalk agrees (P-D5).
        self.assertEqual(identity.preprint_id, "2311.17245")
        self.assertEqual(identity.id_type, "dblp")
        self.assertEqual(identity.key, "conf/nips/FanW24")
        self.assertIn("arxiv", identity.sources)

    def test_single_source_is_ambiguous_with_candidates(self):
        fetcher = FakeFetcher(
            [
                (
                    "dblp.org",
                    dblp_payload(
                        [
                            dblp_hit(
                                "Mini-Splatting: Representing Scenes with a Constrained Number of Gaussians.",
                                ["Guangchi Fang", "Bing Wang"],
                                "2024",
                                "ECCV",
                                "conf/eccv/FangW24",
                            )
                        ]
                    ),
                ),
                ("semanticscholar.org", s2_search_payload([])),
            ]
        )
        identity = pi.resolve_reference(
            {
                "id": "bib.bib5",
                "text": "[5] Guangchi Fang and Bing Wang. Mini-Splatting: Representing Scenes with a Constrained Number of Gaussians. In Computer Vision - ECCV 2024 , pages 165-181.",
            },
            fetcher=fetcher,
        )
        self.assertEqual(identity.resolution, "ambiguous")
        self.assertTrue(identity.candidates)
        self.assertEqual(identity.candidates[0]["source"], "dblp")

    def test_zero_candidates_is_unresolved_with_trace(self):
        fetcher = FakeFetcher(
            [("dblp.org", dblp_payload([])), ("semanticscholar.org", s2_search_payload([]))]
        )
        identity = pi.resolve_reference(
            {"id": "bib.x", "text": "[7] A. Nobody. Completely Unknown Paper Title. In Nowhere 2020."},
            fetcher=fetcher,
        )
        self.assertEqual(identity.resolution, "unresolved")
        self.assertEqual(identity.id_type, "unresolved")

    def test_query_failure_degrades_not_raises(self):
        fetcher = FakeFetcher(
            [
                ("dblp.org", RuntimeError("429 too many requests")),
                ("semanticscholar.org", RuntimeError("429 too many requests")),
                ("crossref.org", RuntimeError("429 too many requests")),
                ("openalex.org", RuntimeError("429 too many requests")),
            ]
        )
        identity = pi.resolve_reference(
            {"id": "bib.x", "text": "[7] A. Nobody. Some Title Here. In Somewhere 2021."}, fetcher=fetcher
        )
        self.assertEqual(identity.resolution, "unresolved")
        errors = [c for c in identity.candidates if c.get("error")]
        self.assertEqual(len(errors), 4)  # every failing source is traced

    def test_conflicting_sources_never_merge(self):
        fetcher = FakeFetcher(
            [
                (
                    "dblp.org",
                    dblp_payload(
                        [dblp_hit("PoseNet: A Convolutional Network for Real-Time 6-DoF Camera Relocalization.", ["Alex Kendall", "Matthew Grimes", "Roberto Cipolla"], "2015", "IROS", "conf/iros/KendallGC15")]
                    ),
                ),
                (
                    "semanticscholar.org",
                    s2_search_payload(
                        [s2_paper("NeRF: Representing Scenes as Neural Radiance Fields for View Synthesis", ["Ben Mildenhall"], 2020, "ECCV", external={"ArXiv": "2003.08934"})]
                    ),
                ),
            ]
        )
        identity = pi.resolve_reference(
            {
                "id": "bib.bib16",
                "text": "[16] Alex Kendall, Matthew Grimes, and Roberto Cipolla. PoseNet: A convolutional network for real-time 6-dof camera relocalization. In Proceedings of the IEEE International Conference on Computer Vision , pages 2938-2946, 2015.",
            },
            fetcher=fetcher,
        )
        self.assertNotEqual(identity.resolution, "resolved")
        self.assertEqual(identity.preprint_id, "")

    def test_crossref_openalex_agree_resolves_with_twin(self):
        # The field-real pair (2026-10-30): DBLP bot-walled, S2 429 — Crossref
        # + OpenAlex alone must resolve, and OpenAlex locations carry the
        # arXiv twin crosswalk.
        fetcher = FakeFetcher(
            [
                (
                    "crossref.org/works?",
                    crossref_payload(
                        [
                            crossref_work(
                                "Mip-NeRF 360: Unbounded Anti-Aliased Neural Radiance Fields",
                                ["Jonathan T. Barron", "Ben Mildenhall", "Dor Verbin"],
                                "2022",
                                "2022 IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)",
                                "10.1109/CVPR52688.2022.00539",
                            )
                        ]
                    ),
                ),
                (
                    "openalex.org",
                    openalex_payload(
                        [
                            openalex_work(
                                "Mip-NeRF 360: Unbounded Anti-Aliased Neural Radiance Fields",
                                ["Jonathan T. Barron", "Ben Mildenhall", "Dor Verbin"],
                                "2022",
                                "IEEE Computer Society Conference on Computer Vision and Pattern Recognition",
                                "10.1109/CVPR52688.2022.00539",
                                arxiv_twin="2111.12077",
                            )
                        ]
                    ),
                ),
            ]
        )
        identity = pi.resolve_reference({"id": "bib.bib1", "text": CONF_BIB}, fetcher=fetcher)
        self.assertEqual(identity.resolution, "resolved")
        self.assertEqual(identity.id_type, "doi")
        self.assertEqual(identity.key, "10.1109/CVPR52688.2022.00539")
        self.assertEqual(identity.preprint_id, "2111.12077")
        self.assertEqual(identity.year, "2022")
        self.assertIn("crossref", identity.sources)
        self.assertIn("openalex", identity.sources)

    def test_doi_literal_confirmed_via_crossref(self):
        fetcher = FakeFetcher(
            [
                (
                    "crossref.org/works/",
                    json.dumps(
                        {
                            "message": crossref_work(
                                "Deep Residual Learning for Image Recognition",
                                ["Kaiming He", "Xiangyu Zhang"],
                                "2016",
                                "2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR)",
                                "10.1109/CVPR.2016.90",
                            )
                        }
                    ).encode(),
                ),
            ]
        )
        identity = pi.resolve_reference(
            {
                "id": "bib.d",
                "text": "[9] Kaiming He and Xiangyu Zhang. Deep residual learning for image recognition. "
                "In CVPR, 2016. doi:10.1109/CVPR.2016.90.",
            },
            fetcher=fetcher,
        )
        self.assertEqual(identity.resolution, "resolved")
        self.assertEqual(identity.id_type, "doi")
        self.assertEqual(identity.doi, "10.1109/CVPR.2016.90")

    def test_doi_literal_mismatch_never_merges(self):
        fetcher = FakeFetcher(
            [
                (
                    "crossref.org/works/",
                    json.dumps(
                        {
                            "message": crossref_work(
                                "Completely Different Paper Title",
                                ["Someone Else"],
                                "2020",
                                "Some Venue 2020",
                                "10.1109/CVPR.2016.90",
                            )
                        }
                    ).encode(),
                ),
            ]
        )
        identity = pi.resolve_reference(
            {
                "id": "bib.d",
                "text": "[9] Kaiming He. Deep residual learning for image recognition. "
                "In CVPR, 2016. doi:10.1109/CVPR.2016.90.",
            },
            fetcher=fetcher,
        )
        self.assertNotEqual(identity.resolution, "resolved")
        errors = [c for c in identity.candidates if c.get("error")]
        self.assertTrue(any("mismatch" in str(e.get("error")) for e in errors))

    def test_cache_hit_makes_zero_network_calls(self):
        route = [
            (
                "dblp.org",
                dblp_payload([dblp_hit("SuGaR: Surface-Aligned Gaussian Splatting for Efficient 3D Mesh Reconstruction and High-Quality Mesh Rendering.", ["Antoine Guédon", "Vincent Lepetit"], "2024", "CVPR", "conf/cvpr/GuedonL24")]),
            ),
            (
                "semanticscholar.org",
                s2_search_payload([s2_paper("SuGaR: Surface-Aligned Gaussian Splatting for Efficient 3D Mesh Reconstruction and High-Quality Mesh Rendering", ["Antoine Guédon", "Vincent Lepetit"], 2024, "CVPR", external={"ArXiv": "2311.12775"})]),
            ),
        ]
        cache: dict = {}
        ref = {"id": "bib.bib7", "text": "[7] Antoine Guédon and Vincent Lepetit. SuGaR: Surface-aligned gaussian splatting for efficient 3d mesh reconstruction and high-quality mesh rendering. In CVPR , 2024."}
        first = pi.resolve_reference(ref, cache=cache, fetcher=FakeFetcher(route))
        self.assertEqual(first.resolution, "resolved")
        second_fetcher = FakeFetcher(route)
        second = pi.resolve_reference(ref, cache=cache, fetcher=second_fetcher)
        self.assertEqual(second_fetcher.calls, [])
        self.assertEqual(second.key, first.key)

    def test_cache_roundtrip_file(self):
        import tempfile

        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        tmp = Path(tmpdir.name) / "identity-cache.json"
        cache = {"abc": {"id_type": "dblp", "key": "conf/x", "resolution": "resolved"}}
        pi.save_cache(tmp, cache)
        self.assertEqual(pi.load_cache(tmp)["abc"]["key"], "conf/x")
        self.assertEqual(pi.load_cache(tmp.parent / "missing.json"), {})


class FetchPlanTest(unittest.TestCase):
    def test_ladder_order_arxiv_then_cvf_then_oa(self):
        identity = pi.PaperIdentity(
            id_type="dblp",
            key="conf/cvpr/BarronMSVH22",
            title="Mip-NeRF 360",
            authors=("Jonathan T. Barron",),
            venue="CVPR 2022",
            year="2022",
            preprint_id="2111.12077",
            doi="",
            sources=("dblp", "s2"),
            resolution="resolved",
            candidates=(
                {"source": "dblp", "urls": ["https://openaccess.thecvf.com/content/CVPR2022/papers/x.pdf"]},
                {"source": "s2", "urls": ["https://some.other/paper.pdf"]},
            ),
        )
        ladder = pi.fetch_plan(identity)
        self.assertEqual(ladder[0], "arxiv:2111.12077")
        self.assertTrue(ladder[1].startswith("cvf:https://openaccess.thecvf.com"))
        self.assertTrue(ladder[2].startswith("oa:https://some.other"))

    def test_empty_ladder_when_nothing_known(self):
        identity = pi.PaperIdentity(
            id_type="unresolved", key="", title="", authors=(), venue="", year="",
            preprint_id="", doi="", sources=(), resolution="unresolved", candidates=(),
        )
        self.assertEqual(pi.fetch_plan(identity), [])


if __name__ == "__main__":
    unittest.main()
