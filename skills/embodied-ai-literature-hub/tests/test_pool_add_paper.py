#!/usr/bin/env python3

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path


import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from embodied_learning.knowledge.pool import (  # noqa: E402
    PaperPool,
    dir_name_for,
    load_json,
    paper_identity,
)


def extraction_json(tmp: Path, **overrides: object) -> Path:
    payload: dict = {
        "paper_id": "2403.12550",
        "available": True,
        "source_format": "tex",
        "extraction_method": "tex-pandoc",
        "title": "RGBD GS-ICP SLAM",
        "text": "# RGBD GS-ICP SLAM\n\nConverted body text.",
        "quality": {"grade": "high", "text_chars": 4000},
    }
    payload.update(overrides)
    path = tmp / "extraction.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


EXTRACTION_KEYS = {"paper_id", "available", "source_format", "extraction_method", "title", "text", "quality", "doi"}


def make_pool(tmp: Path, **overrides: object) -> PaperPool:
    return PaperPool(str(tmp / "pool"))


def add_kwargs(tmp: Path, **overrides: object) -> dict:
    """Keyword arguments for PaperPool.add, mirroring the old CLI arg namespace."""
    content_overrides = {key: value for key, value in overrides.items() if key in EXTRACTION_KEYS}
    extraction_path = extraction_json(tmp, **content_overrides)
    note = overrides.get("note")
    return {
        "extraction": load_json(extraction_path),
        "metadata": None,
        "note": Path(note).read_text(encoding="utf-8") if note else None,
        "note_json": None,
        "html": overrides.get("html"),
        "force": bool(overrides.get("force", False)),
    }


class AddTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_add_creates_per_paper_layout_and_index(self) -> None:
        self.assertEqual(make_pool(self.tmp).add(**add_kwargs(self.tmp)), 0)
        entry = self.tmp / "pool" / "arxiv-2403.12550"
        self.assertTrue((entry / "paper.md").is_file())
        self.assertTrue((entry / "extraction.json").is_file())
        self.assertTrue((entry / "meta.json").is_file())
        index = [json.loads(line) for line in (self.tmp / "pool" / "index.jsonl").read_text().splitlines()]
        self.assertEqual(len(index), 1)
        self.assertEqual(index[0]["arxiv_id"], "2403.12550")
        self.assertEqual(index[0]["quality"], "high")

    def test_re_add_is_idempotent_without_force(self) -> None:
        make_pool(self.tmp).add(**add_kwargs(self.tmp))
        make_pool(self.tmp).add(**add_kwargs(self.tmp))
        index = (self.tmp / "pool" / "index.jsonl").read_text().splitlines()
        self.assertEqual(len(index), 1)

    def test_force_refreshes_entry(self) -> None:
        make_pool(self.tmp).add(**add_kwargs(self.tmp))
        make_pool(self.tmp).add(**add_kwargs(self.tmp, force=True))
        index = (self.tmp / "pool" / "index.jsonl").read_text().splitlines()
        self.assertEqual(len(index), 1)

    def test_note_is_archived(self) -> None:
        note = self.tmp / "note.md"
        note.write_text("# Reading note", encoding="utf-8")
        make_pool(self.tmp).add(**add_kwargs(self.tmp, note=str(note)))
        self.assertIn("Reading note", (self.tmp / "pool" / "arxiv-2403.12550" / "note.md").read_text())

    def test_unavailable_extraction_is_refused(self) -> None:
        with self.assertRaises(SystemExit):
            make_pool(self.tmp).add(**add_kwargs(self.tmp, available=False))

    def test_textless_extraction_is_refused(self) -> None:
        with self.assertRaises(SystemExit):
            make_pool(self.tmp).add(**add_kwargs(self.tmp, text=""))

    def test_page_shaped_pdf_extraction_is_accepted(self) -> None:
        """pdf-text extractions carry `pages[].text` and no flat `text`; they are
        still full-text extractions. Regression: pool refused them
        ("extraction carries no `text`") and the paper was then reported
        downstream as 全文未恢复 (2026-10-08, 2507.15186)."""
        payload = {
            "paper_id": "2507.15186",
            "available": True,
            "source_format": "pdf",
            "extraction_method": "pdf-text",
            "title": "Model Simplification through refinement",
            "quality": {"grade": "high"},
            "pages": [
                {"page": 1, "text": "Intro page text."},
                {"page": 2, "text": "Method page text."},
            ],
        }
        path = self.tmp / "extraction-pages.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        kwargs = add_kwargs(self.tmp)
        kwargs["extraction"] = payload

        self.assertEqual(make_pool(self.tmp).add(**kwargs), 0)
        entry = self.tmp / "pool" / "arxiv-2507.15186"
        body = (entry / "paper.md").read_text()
        self.assertIn("Intro page text.", body)
        self.assertIn("Method page text.", body)
        meta = json.loads((entry / "meta.json").read_text())
        self.assertEqual(meta["text_chars"], len(body.rstrip("\n")))

    def test_doi_fallback_naming(self) -> None:
        metadata = self.tmp / "meta.json"
        metadata.write_text(json.dumps({"doi": "10.1000/xyz", "title": "No-arXiv paper"}), encoding="utf-8")
        extraction = self.tmp / "ex.json"
        extraction.write_text(json.dumps({
            "paper_id": "", "available": True, "source_format": "html",
            "extraction_method": "html-latexml", "title": "No-arXiv paper",
            "text": "body", "quality": {"grade": "high", "text_chars": 900},
        }), encoding="utf-8")
        kwargs = add_kwargs(self.tmp)
        kwargs["extraction"] = load_json(extraction)   # empty paper_id -> DOI fallback
        kwargs["metadata"] = load_json(metadata)
        make_pool(self.tmp).add(**kwargs)
        self.assertTrue((self.tmp / "pool" / "doi-10.1000%2Fxyz" / "meta.json").is_file())


class IdentityNamingTest(unittest.TestCase):
    """AC-7 池身份命名：paper_identity 透传 venue/preprint_id；dir_name_for
    按 id 形态解析池目录（arXiv → arxiv-<id>，DOI → doi-<urlquoted>）。"""

    DOI = "10.1109/CVPR52688.2022.00539"

    def test_paper_identity_passes_venue_and_preprint_id(self) -> None:
        extraction = {"paper_id": "", "title": "Mip-NeRF 360"}
        metadata = {
            "doi": self.DOI,
            "title": "Mip-NeRF 360",
            "venue": "CVPR 2022",
            "preprint_id": "2111.12077",
        }
        ident = paper_identity(extraction, metadata)
        self.assertEqual("doi", ident["id_type"])
        self.assertEqual(self.DOI, ident["key"])
        self.assertEqual("CVPR 2022", ident["venue"])
        self.assertEqual("2111.12077", ident["preprint_id"])
        self.assertEqual(f"doi-{urllib.parse.quote(self.DOI, safe='')}", ident["dir_name"])

    def test_paper_identity_arxiv_defaults_venue_empty(self) -> None:
        ident = paper_identity({"paper_id": "2403.12550"}, None)
        self.assertEqual("arxiv", ident["id_type"])
        self.assertEqual("", ident["venue"])
        self.assertEqual("", ident["preprint_id"])

    def test_dir_name_for_dispatches_on_id_form(self) -> None:
        self.assertEqual("arxiv-2403.12550", dir_name_for("2403.12550"))
        self.assertEqual(f"doi-{urllib.parse.quote(self.DOI, safe='')}", dir_name_for(self.DOI))
        # paper_identity 的 dir_name 与 dir_name_for 两条命名路径一致。
        self.assertEqual(
            paper_identity({"paper_id": "2403.12550"}, None)["dir_name"],
            dir_name_for("2403.12550"),
        )
        self.assertEqual(
            paper_identity({"paper_id": ""}, {"doi": self.DOI})["dir_name"],
            dir_name_for(self.DOI),
        )

    def test_url_tail_label_never_keys_the_pool_as_arxiv(self) -> None:
        """AC-7：URL 源抽取的 paper_id 是 URL 尾标签（非 arXiv 形态），
        不得进 arxiv-<id> 分支；DOI 元数据兜底决定身份。"""
        extraction = {
            "paper_id": "Barron_Mip-NeRF_360_Unbounded_Anti-Aliased_Neural_Radiance_Fields_CVPR_2022_paper",
            "title": "Mip-NeRF 360",
        }
        metadata = {"doi": self.DOI, "venue": "CVPR 2022", "preprint_id": "2111.12077"}
        ident = paper_identity(extraction, metadata)
        self.assertEqual("doi", ident["id_type"])
        self.assertEqual(self.DOI, ident["key"])
        self.assertEqual("", ident["arxiv_id"])


class ImportExistingTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_migrates_flat_md_files(self) -> None:
        root = self.tmp / "pool"
        root.mkdir()
        (root / "2403.12550.md").write_text("# RGBD GS-ICP SLAM\n\nbody", encoding="utf-8")
        (root / "not-a-paper.md").write_text("# keep me", encoding="utf-8")
        PaperPool(str(root)).import_existing()
        self.assertTrue((root / "arxiv-2403.12550" / "paper.md").is_file())
        self.assertFalse((root / "2403.12550.md").exists())
        self.assertTrue((root / "not-a-paper.md").exists())  # untouched
        meta = json.loads((root / "arxiv-2403.12550" / "meta.json").read_text())
        self.assertEqual(meta["title"], "RGBD GS-ICP SLAM")


class ListGetTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        make_pool(self.tmp).add(**add_kwargs(self.tmp))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_list_json_and_table(self) -> None:
        import contextlib
        import io as _io

        buffer = _io.StringIO()
        with contextlib.redirect_stdout(buffer):
            make_pool(self.tmp).list_papers(as_json=True)
        records = json.loads(buffer.getvalue())
        self.assertEqual(records[0]["arxiv_id"], "2403.12550")

    def test_get_by_arxiv_id(self) -> None:
        import contextlib
        import io as _io

        buffer = _io.StringIO()
        with contextlib.redirect_stdout(buffer):
            make_pool(self.tmp).get("2403.12550")
        meta = json.loads(buffer.getvalue())
        self.assertEqual(meta["dir_name"], "arxiv-2403.12550")

    def test_get_missing_paper_fails(self) -> None:
        with self.assertRaises(SystemExit):
            make_pool(self.tmp).get("9999.99999")


class ConcurrentAddTest(unittest.TestCase):
    """The shared index read-merge-rewrite is the pool's conflict point: two
    concurrent adds (different machines on a CIFS pool, or two processes on
    one machine) must both survive into index.jsonl."""

    def test_threads_adding_different_papers_keep_both_entries(self) -> None:
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            pool = make_pool(Path(tmp))
            errors: list[Exception] = []
            # Build payloads serially: extraction_json reuses one scratch file,
            # so threads must not rewrite it while a sibling reads it.
            payloads = [
                load_json(extraction_json(Path(tmp), paper_id=f"2403.{i:05d}", title=f"P2403.{i:05d}"))
                for i in range(12, 20)
            ]

            def add(payload: dict) -> None:
                try:
                    pool.add(payload)
                except Exception as exc:  # surfaced by the assertions below
                    errors.append(exc)

            threads = [threading.Thread(target=add, args=(payload,)) for payload in payloads]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            self.assertEqual(errors, [])
            index_lines = [
                json.loads(line)
                for line in (Path(tmp) / "pool" / "index.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            self.assertEqual(len(index_lines), 8)
            self.assertEqual(
                {entry["dir_name"] for entry in index_lines},
                {f"arxiv-2403.{i:05d}" for i in range(12, 20)},
            )

    def test_same_paper_force_adds_serialize(self) -> None:
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            pool = make_pool(Path(tmp))
            pool.add(load_json(extraction_json(Path(tmp), title="v1")))
            errors: list[Exception] = []
            payload = load_json(extraction_json(Path(tmp), title="v2"))

            def readd() -> None:
                try:
                    pool.add(dict(payload), force=True)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=readd) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            self.assertEqual(errors, [])
            index_lines = [
                json.loads(line)
                for line in (Path(tmp) / "pool" / "index.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            self.assertEqual(len(index_lines), 1)
            self.assertEqual(index_lines[0]["dir_name"], "arxiv-2403.12550")


if __name__ == "__main__":
    unittest.main()
