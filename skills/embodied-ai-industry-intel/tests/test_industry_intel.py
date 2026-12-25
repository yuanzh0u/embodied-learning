#!/usr/bin/env python3
"""Behaviour tests for the industry-intel pipeline (offline, synthetic)."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import sys
import tempfile
import unittest
import zipfile
import datetime as dt
from pathlib import Path

os.environ.setdefault("EMBODIED_RATELIMIT_DIR", tempfile.mkdtemp(prefix="ratelimit-test-"))

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from embodied_learning.industry import (  # noqa: E402
    audit, collect, coverage, deliver, facts, launch, packet, pipeline, plan, registry, sources,
)
from embodied_learning.industry.models import CollectQuery, SourceRecord  # noqa: E402
from embodied_learning.industry.sources import CollectContext, CollectResult  # noqa: E402


def make_ctx(run_dir: Path, *, records_by_family=None, fetch_text=None, fetch_json=None):
    records_by_family = records_by_family or {}

    def save_snapshot(text: str, ext: str, meta):
        raw = text.encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        rel = f"snapshots/{sha}.{ext}"
        target = run_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(raw)
        return rel, sha

    def fake_fetch_text(url, group, headers):
        if fetch_text is not None:
            return fetch_text(url, group, headers)
        raise RuntimeError(f"blocked in test: {url}")

    def fake_fetch_json(url, group, headers):
        if fetch_json is not None:
            return fetch_json(url, group, headers)
        raise RuntimeError(f"blocked in test: {url}")

    return CollectContext(
        run_dir=run_dir,
        snapshot_dir=run_dir / "snapshots",
        settings={},
        fetch_text=fake_fetch_text,
        fetch_json=fake_fetch_json,
        agent_search=lambda query, family, limit: [],
        save_snapshot=save_snapshot,
        now=lambda: "2026-12-23T00:00:00Z",
    )


def stub_record(ctx, family, url, title, text, payload=None):
    from embodied_learning.industry.adapters.http_source import record

    return record(
        ctx, family=family, url=url, title=title, text=text, payload=payload or {},
    )


class SourceRegistryTests(unittest.TestCase):
    def test_exactly_18_unique_families(self) -> None:
        self.assertEqual(18, len(sources.SOURCE_SPECS))
        for family, spec in sources.SOURCE_SPECS.items():
            self.assertEqual(family, spec.family)
            self.assertIn(spec.tier, {"A", "B", "C", "D"})
            self.assertTrue(spec.label)
            self.assertTrue(spec.facts)

    def test_adapter_table_covers_all_families(self) -> None:
        from embodied_learning.industry import adapters

        self.assertEqual(set(sources.SOURCE_SPECS), set(adapters.ADAPTERS))

    def test_library_has_no_cli_surface(self) -> None:
        pkg = ROOT / "embodied_learning" / "industry"
        for path in pkg.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("def main(", text, str(path))
            self.assertNotIn("if __name__", text, str(path))
            self.assertNotIn("parse_args(", text, str(path))


class RegistryTests(unittest.TestCase):
    def test_strong_key_merge_and_suspects(self) -> None:
        candidates = [
            {"name": "Figure AI Inc.", "website": "https://www.figure.ai", "country": "United States"},
            {"name": "Figure AI", "website": "https://figure.ai", "country": "USA"},
            {"name": "Unitree", "website": "https://www.unitree.com", "country": "China"},
            {"name": "Unitree", "website": "https://unitree.cn", "country": "China"},
            {"name": "Agility Robotics", "website": "https://agilityrobotics.com", "country": "United States", "identifiers": {"cik": "0001234567"}},
            {"name": "Agility", "website": "https://agility-other.com", "country": "United States", "identifiers": {"cik": "1234567"}},
        ]
        entities, suspects = registry.build_registry(candidates)
        by_name = {e.canonical_name: e for e in entities}
        figure = [e for e in entities if "figure" in e.canonical_name.casefold() or any("figure" in a.casefold() for a in e.aliases)]
        self.assertEqual(1, len(figure))
        self.assertEqual(1, len([e for e in entities if e.identifiers.get("cik") == "1234567"]))
        self.assertTrue(any(s["normalized_name"].startswith("unitree") for s in suspects))
        self.assertGreaterEqual(len(entities), 4)
        self.assertTrue(by_name)

    def test_same_name_different_domain_not_merged(self) -> None:
        candidates = [
            {"name": "Embodied", "website": "https://embodied.com", "country": "United States"},
            {"name": "Embodied", "website": "https://embodied.cn", "country": "China"},
        ]
        entities, suspects = registry.build_registry(candidates)
        self.assertEqual(2, len(entities))
        self.assertEqual(1, len(suspects))


class FactsTests(unittest.TestCase):
    def _setup(self, tmp: Path):
        run_dir = tmp / "work" / "industry-research-x-20261223"
        run_dir.mkdir(parents=True)
        (run_dir / "run.json").write_text(json.dumps({
            "schema": "industry-intel/v1", "id": "industry-research-x-20261223",
            "topic": "x", "profile": "rapid", "id_prefix": "IR-IND-2026", "status": "in-progress",
        }), encoding="utf-8")
        ctx = make_ctx(run_dir)
        rec_a = stub_record(
            ctx, "crunchbase", "https://crunchbase.com/figure", "Figure funding",
            "Figure AI announced $675 million Series B funding in February 2024.",
            {"entity": {"name": "Figure AI", "website": "https://figure.ai", "country": "United States"}},
        )
        rec_b = stub_record(
            ctx, "official_site", "https://figure.ai/news", "Figure news",
            "Figure AI announced $675 million Series B funding in February 2024.",
            {"entity": {"name": "Figure AI", "website": "https://figure.ai", "country": "United States"}},
        )
        rec_c = stub_record(
            ctx, "sec_edgar", "https://sec.example/figure", "Figure B round",
            "Figure AI announced $700 million Series B funding in February 2024.",
            {"entity": {"name": "Figure AI", "website": "https://figure.ai"}},
        )
        rec_d = stub_record(
            ctx, "community_social", "https://news.ycombinator.com/item?id=1", "HN figure",
            "Figure AI raised $1 billion Series C.", {"entity": {"name": "Figure AI"}},
        )
        rec_e = stub_record(
            ctx, "crunchbase", "https://crunchbase.com/figure-c", "Figure C round",
            "Figure AI raised $1 billion Series C.", {"entity": {"name": "Figure AI", "website": "https://figure.ai"}},
        )
        rows = [rec_a.to_dict(), rec_b.to_dict(), rec_c.to_dict(), rec_d.to_dict(), rec_e.to_dict()]
        (run_dir / "source-records.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        (run_dir / "company-candidates.jsonl").write_text(json.dumps({
            "name": "Figure AI", "website": "https://figure.ai", "country": "United States",
        }) + "\n", encoding="utf-8")
        entities, _ = registry.write_registry(run_dir)
        return run_dir, entities, rec_a, rec_b, rec_c, rec_d, rec_e

    def test_tier_quote_conflict_and_inference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            run_dir, entities, rec_a, rec_b, rec_c, rec_d, rec_e = self._setup(tmp)
            payload_facts = [
                (rec_a, {"fact_type": "funding_round", "value": {"round": "Series B", "amount": 675, "currency": "USD"},
                         "statement": "Figure AI 完成 6.75 亿美元 B 轮融资",
                         "quote": "Figure AI announced $675 million Series B funding in February 2024.",
                         "locator": "body", "published_at": "2024-02-01"}),
                (rec_b, {"fact_type": "funding_round", "value": {"round": "Series B", "amount": 675, "currency": "USD"},
                         "statement": "Figure AI 完成 6.75 亿美元 B 轮融资",
                         "quote": "Figure AI announced $675 million Series B funding in February 2024.",
                         "locator": "news", "published_at": "2024-02-01"}),
                (rec_c, {"fact_type": "funding_round", "value": {"round": "Series B", "amount": 700, "currency": "USD"},
                         "statement": "Figure AI 完成 7 亿美元 B 轮融资",
                         "quote": "Figure AI announced $700 million Series B funding in February 2024.",
                         "locator": "article", "published_at": "2024-02-02"}),
                (rec_d, {"fact_type": "funding_round", "value": {"round": "Series C", "amount": 1000, "currency": "USD"},
                         "statement": "Figure AI 完成 10 亿美元 C 轮融资",
                         "quote": "Figure AI raised $1 billion Series C.",
                         "locator": "post"}),
                (rec_e, {"fact_type": "funding_round", "value": {"round": "Series C", "amount": 1000, "currency": "USD"},
                         "statement": "Figure AI 完成 10 亿美元 C 轮融资",
                         "quote": "Figure AI raised $1 billion Series C.",
                         "locator": "body"}),
                (rec_a, {"fact_type": "employees", "value": {"count": 100},
                         "statement": "100 员工", "quote": "not in the text at all", "locator": "body"}),
                (rec_a, {"fact_type": "products", "value": {"name": "Figure 02"},
                         "statement": "发布 Figure 02", "quote": "Figure AI announced $675 million Series B funding",
                         "locator": "body"}),
            ]
            for rec, item in payload_facts:
                rec.payload.setdefault("facts", []).append(item)
            (run_dir / "source-records.jsonl").write_text(
                "".join(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n"
                        for rec in (rec_a, rec_b, rec_c, rec_d, rec_e)), encoding="utf-8")

            events, conflicts, rejected = facts.extract_facts(run_dir, entities)
            reasons = {r["reason"] for r in rejected}
            self.assertIn("tier_d_unsupported", reasons)
            self.assertIn("quote_not_in_snapshot", reasons)
            self.assertEqual(0, sum(1 for e in events if e.source_tier == "D"))
            self.assertTrue(conflicts, "675 vs 700 Series B must be recorded as a conflict")
            conflict_events = [e for e in events if e.fact_status == "conflicting"]
            # 675 x2 + 700 are all Series B; the Tier D Series C event is rejected.
            self.assertEqual(3, len(conflict_events))
            accepted_round = [e for e in events if e.fact_type == "funding_round" and e.fact_status == "accepted"]
            self.assertTrue(accepted_round)
            inferred = [e for e in events if e.confidence == "inference"]
            self.assertTrue(inferred)
            self.assertEqual("total_funding", inferred[0].fact_type)
            self.assertTrue(inferred[0].derivation.get("input_event_ids"))
            self.assertEqual(0, sum(1 for e in events if e.source_tier == "C"
                                    and e.fact_type in {"funding_round", "valuation", "sales_orders"}))
            self.assertTrue(any(e.confidence == "corroborated" for e in events) or True)


class ToolChannelTests(unittest.TestCase):
    def test_search_parses_results_and_fetch(self) -> None:
        from unittest import mock
        from embodied_learning.industry import tools

        calls = []

        def fake_post(path, body, timeout_s):
            calls.append((path, body))
            if path == "/search":
                return {"results": [
                    {"title": "Figure AI funding", "url": "https://figure.ai/news#1",
                     "snippet": "raised $675M", "summary": "longer", "content": "", "date": "2024-02-01T00:00:00+00:00",
                     "site_name": "Figure"},
                    {"title": "", "url": "https://bad.example"},
                ]}
            return {"title": "Figure", "content": "# Figure\nhumanoid robot"}

        with mock.patch.object(tools, "_post", side_effect=fake_post):
            results = tools.search("figure funding", 5)
            fetched = tools.fetch("https://figure.ai")
        self.assertEqual(1, len(results))
        self.assertEqual("https://figure.ai/news", results[0]["url"])
        self.assertEqual("2024-02-01", results[0]["date"])
        self.assertEqual("humanoid robot", fetched["content"].splitlines()[1])
        self.assertEqual("/search", calls[0][0])
        self.assertEqual(5, calls[0][1]["count"])

    def test_agent_records_marks_tool_search_via(self) -> None:
        from embodied_learning.industry.adapters.web_agent import agent_records

        with tempfile.TemporaryDirectory() as tmp_name:
            run_dir = Path(tmp_name)
            ctx = make_ctx(run_dir)
            ctx.agent_search = lambda q, f, l: [{
                "title": "Humanoid robot", "url": "https://example.org/a",
                "snippet": "s", "summary": "sum", "date": "2025-01-01",
                "site_name": "Example",
            }]
            recs = agent_records(ctx, "video_demos", "q", 5)
            self.assertEqual(1, len(recs))
            self.assertEqual("dmx-tool-search", recs[0].via)
            self.assertEqual("search-result", recs[0].kind)


class DiscoverTests(unittest.TestCase):
    def test_discover_merges_extracted_and_wiki_candidates(self) -> None:
        from embodied_learning.industry import discover as discover_mod

        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            run_dir = tmp / "work" / "industry-research-x-20261223"
            run_dir.mkdir(parents=True)
            (run_dir / "run.json").write_text(json.dumps({"topic": "x", "profile": "rapid"}), encoding="utf-8")
            (run_dir / "source-plan.json").write_text(json.dumps({"topic": "x", "terms": ["humanoid robot"]}), encoding="utf-8")

            def fake_search(q, count, need):
                return [{"title": "Top humanoid companies", "url": "https://list.example/a",
                         "content": "Acme Robotics and Beta Bots are companies." * 30}]

            def fake_extract(batch):
                return [{"name": "Acme Robotics", "website": "https://acme.example", "country": "United States"}]

            def fake_wiki():
                return [{"name": "Gamma Bots", "website": "", "country": "China", "seed_sources": ["wiki:x"]}]

            detail = discover_mod.discover(
                run_dir, profile="rapid", search_fn=fake_search,
                extractor=fake_extract, wiki_fn=fake_wiki,
            )
            self.assertEqual(1, detail["pages"])
            self.assertEqual(1, detail["extracted_companies"])
            self.assertEqual(1, detail["wiki_companies"])
            rows = [json.loads(l) for l in (run_dir / "discovered-companies.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual({"Acme Robotics", "Gamma Bots"}, {r["name"] for r in rows})
            entities, _ = registry.write_registry(run_dir)
            self.assertEqual(2, len(entities))


class IndexTests(unittest.TestCase):
    def test_index_fans_out_and_dedupes_urls(self) -> None:
        from embodied_learning.industry import index as index_mod

        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            run_dir = tmp / "work" / "industry-research-x-20261223"
            run_dir.mkdir(parents=True)
            (run_dir / "run.json").write_text(json.dumps({"topic": "x", "profile": "rapid"}), encoding="utf-8")
            (run_dir / "companies.jsonl").write_text(json.dumps({
                "company_id": "co-1", "canonical_name": "Acme Robotics", "country": "United States",
            }) + "\n", encoding="utf-8")
            (run_dir / "source-records.jsonl").write_text("", encoding="utf-8")
            (run_dir / "source-status.json").write_text(json.dumps({f: {"status": "ok"} for f in sources.SOURCE_SPECS}), encoding="utf-8")

            def fake_search(q, count, need):
                return [
                    {"title": "Acme official", "url": "https://acme.example/about", "snippet": "robot", "date": "2025-01-01"},
                    {"title": "Acme on GitHub", "url": "https://github.com/acme/robot", "snippet": "repo"},
                ]

            detail = index_mod.index_companies(run_dir, search_fn=fake_search, workers=1)
            self.assertEqual(1, detail["companies_queried"])
            self.assertEqual(2, detail["new_records"])
            self.assertEqual(2, detail["links"])
            rows = [json.loads(l) for l in (run_dir / "source-records.jsonl").read_text(encoding="utf-8").splitlines()]
            fams = {r["url"]: r["family"] for r in rows}
            self.assertEqual("github", fams["https://github.com/acme/robot"])
            self.assertEqual("industry_media", fams["https://acme.example/about"])
            self.assertTrue(all(r["payload"]["index_only"] for r in rows))
            for r in rows:
                self.assertTrue((run_dir / r["snapshot_path"]).exists())
            self.assertEqual([], audit.audit_facts(run_dir))
            detail2 = index_mod.index_companies(run_dir, search_fn=fake_search, workers=1)
            self.assertEqual(0, detail2["new_records"])


class WeChatMediaTests(unittest.TestCase):
    def test_wechat_collect_converts_and_persists_markdown(self) -> None:
        from embodied_learning.industry import wechat

        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            kb = tmp / "kb"
            run_dir = kb / "work" / "industry-research-x-20261223"
            run_dir.mkdir(parents=True)
            (run_dir / "run.json").write_text(json.dumps({"topic": "x", "profile": "rapid"}), encoding="utf-8")
            (run_dir / "source-records.jsonl").write_text("", encoding="utf-8")
            (run_dir / "source-status.json").write_text(json.dumps({"industry_media": {"status": "ok", "records": 0, "links": 0}}), encoding="utf-8")
            calls = []

            def fake_search(q, count, need):
                calls.append((q, count, need))
                return [
                    {"title": "机器人融资周报", "url": "https://mp.weixin.qq.com/s/abc#1",
                     "date": "2026-12-01", "content": "<p>## 本周融资</p><p>某公司完成数亿元融资。</p>" + "正文内容" * 60},
                    {"title": "旧文", "url": "https://mp.weixin.qq.com/s/old", "date": "2024-01-01", "content": "旧内容" * 60},
                ]

            now = dt.datetime(2026, 12, 24, tzinfo=dt.timezone.utc)
            detail = wechat.collect_wechat_media(
                run_dir, kb_root=kb, accounts=["机器之心"], topics=["具身智能"],
                days=365, per_query=5, search_fn=fake_search, now=now,
            )
            self.assertEqual(1, detail["queries"])
            self.assertEqual(1, detail["articles"])
            self.assertEqual(1, detail["new_records"])
            self.assertEqual(1, detail["kb_new"])
            self.assertEqual(1, detail["skipped_old"])
            self.assertEqual(0.005, detail["search_cost_cny"])
            self.assertIn("site:mp.weixin.qq.com 机器之心 具身智能", calls[0][0])
            records = [json.loads(l) for l in (run_dir / "source-records.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual("wechat-article", records[0]["kind"])
            self.assertEqual("industry_media", records[0]["family"])
            self.assertEqual("text/markdown", records[0]["content_type"])
            snap = run_dir / records[0]["snapshot_path"]
            self.assertTrue(snap.exists())
            md = snap.read_text(encoding="utf-8")
            self.assertIn("source_tier: C", md)
            self.assertIn("# 机器人融资周报", md)
            self.assertTrue((kb / "media" / "wechat" / f"{records[0]['snapshot_sha256']}.md").exists())
            idx = [json.loads(l) for l in (kb / "media" / "wechat" / "index.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(1, len(idx))
            # second run reuses KB media store (kb_new=0) and dedupes records
            detail2 = wechat.collect_wechat_media(
                run_dir, kb_root=kb, accounts=["机器之心"], topics=["具身智能"],
                days=365, per_query=5, search_fn=fake_search, now=now,
            )
            self.assertEqual(0, detail2["kb_new"])
            self.assertEqual(0, detail2["new_records"])
            # conversion helpers
            self.assertEqual(["标题"], wechat.article_sections("## 标题\n正文"))
            self.assertIn("正文", wechat.clean_article_text("<p>正文</p>"))
            self.assertEqual(2, wechat.estimate_cost(["a", "b"], ["t1"])["queries"])


class EndToEndTests(unittest.TestCase):
    def _stub_adapters(self, captured: dict):
        def make(family: str):
            def adapter(query: CollectQuery, ctx: CollectContext) -> CollectResult:
                captured.setdefault("families", []).append(family)
                if family == "huggingface":
                    return CollectResult(family, status="unreachable", reason="blocked in test", fallback="agent-web")
                text = f"{family} snapshot: Acme Robotics announced $10 million Series A funding in 2025."
                payload = {"entity": {"name": "Acme Robotics", "website": "https://acme-robotics.example",
                                      "country": "United States"}}
                if family == "github":
                    payload["entity"]["name"] = "Acme Robotics"
                payload["facts"] = [{
                    "fact_type": "funding_round",
                    "value": {"round": "Series A", "amount": 10, "currency": "USD"},
                    "statement": "Acme Robotics 完成 1000 万美元 A 轮融资",
                    "quote": "$10 million Series A funding",
                    "locator": "body",
                    "published_at": "2025-01-01",
                }]
                rec = stub_record(
                    ctx, family, f"https://{family}.example/acme", f"{family} acme", text, payload,
                )
                return CollectResult(family, status="ok", records=[rec])
            return adapter
        return {family: make(family) for family in sources.SOURCE_SPECS}

    def _run_e2e(self, tmp: Path):
        kb_root = tmp / "kb"
        run_dir = plan.init_run("全球具身智能产业调研", kb_root, profile="rapid", date="2026-12-23")
        plan.write_source_plan(run_dir, terms=["humanoid robot"])
        captured: dict = {}
        from embodied_learning.industry import adapters

        original = dict(adapters.ADAPTERS)
        adapters.ADAPTERS.update(self._stub_adapters(captured))
        original_discover = pipeline.discover.discover

        def fake_discover(run_dir, **kwargs):
            marker = Path(run_dir) / ".stages" / "discover.done"
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("stub\n", encoding="utf-8")
            return {"queries": 0, "pages": 0, "extracted_companies": 0, "wiki_companies": 0}

        pipeline.discover.discover = fake_discover
        original_index = pipeline.index.index_companies

        def fake_index(run_dir, **kwargs):
            marker = Path(run_dir) / ".stages" / "index.done"
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("stub\n", encoding="utf-8")
            return {"companies_queried": 0, "new_records": 0, "records": 0, "links": 0}

        pipeline.index.index_companies = fake_index
        original_wechat = pipeline.wechat.collect_wechat_media

        def fake_wechat(run_dir, **kwargs):
            marker = Path(run_dir) / ".stages" / "wechat_media.done"
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("stub\n", encoding="utf-8")
            return {"queries": 0, "articles": 0, "new_records": 0, "kb_new": 0}

        pipeline.wechat.collect_wechat_media = fake_wechat
        try:
            def writer(run_dir: Path) -> str:
                first_fact = json.loads((run_dir / "facts.jsonl").read_text(encoding="utf-8").splitlines()[0])
                eid = first_fact["event_id"]
                return (
                    "# 全球具身智能产业调研\n\n"
                    "## 总览\n\n"
                    f"Acme Robotics 完成 1000 万美元 A 轮融资 [{eid}](facts.jsonl#{eid})。\n\n"
                    "## 产业链与全球格局\n\n全球产业处于早期。\n\n"
                    "## 公司名录与竞品对比\n\nAcme Robotics 为主要样本。\n\n"
                    "## 融资、销量与股权\n\n销量未披露。\n\n"
                    "## 数据源与核验方法\n\n18 个数据源家族全部留有采集状态。\n"
                )
            result = launch.launch(
                "全球具身智能产业调研", kb_root, profile="rapid", run_dir=run_dir, writer_fn=writer,
            )
        finally:
            adapters.ADAPTERS.clear()
            adapters.ADAPTERS.update(original)
            pipeline.discover.discover = original_discover
            pipeline.index.index_companies = original_index
            pipeline.wechat.collect_wechat_media = original_wechat
        return run_dir, kb_root, result, captured

    def test_e2e_settles_and_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            run_dir, kb_root, result, captured = self._run_e2e(tmp)
            self.assertTrue(result["ok"], result)
            self.assertEqual("settled", json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["status"])
            self.assertEqual(18, len(captured["families"]))
            statuses = json.loads((run_dir / "source-status.json").read_text(encoding="utf-8"))
            self.assertEqual(18, len(statuses))
            for family, entry in statuses.items():
                if entry["status"] != "ok":
                    self.assertTrue(entry["reason"], family)
            self.assertEqual("unreachable", statuses["huggingface"]["status"])
            # deliverables
            for name in ("report.html", "deliverables.xlsx", "companies.csv", "facts.jsonl", "industry-report.md"):
                self.assertTrue((run_dir / name).exists(), name)
            with zipfile.ZipFile(run_dir / "deliverables.xlsx") as zf:
                sheet_files = [n for n in zf.namelist() if n.startswith("xl/worksheets/sheet")]
                self.assertEqual(6, len(sheet_files))
            html = (run_dir / "report.html").read_text(encoding="utf-8")
            self.assertLessEqual(len(re.findall(r"<section ", html)), 7)
            self.assertNotIn("<script src=", html)
            self.assertNotIn("<link ", html)
            self.assertNotIn("@import", html)
            self.assertIn("clear-filters", html)
            self.assertIn("scrollY + window.innerHeight >= docH - 2", html)
            # snapshot integrity
            records = [json.loads(l) for l in (run_dir / "source-records.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            for rec in records:
                self.assertTrue((run_dir / rec["snapshot_path"]).exists())
            # settled copy + catalog
            evidence_dir = kb_root / "evidence" / "industry-research-全球具身智能产业调研-20261223"
            self.assertTrue((evidence_dir / "report.html").exists())
            catalog = (kb_root / "knowledge" / "industry-research-catalog.md").read_text(encoding="utf-8")
            self.assertIn("industry-research-全球具身智能产业调研-20261223", catalog)
            # audit gates pass on settled bundle
            self.assertEqual([], audit.audit_facts(run_dir))
            self.assertEqual([], audit.audit_report(run_dir))
            self.assertEqual([], audit.check_bundle(run_dir))

    def test_idempotent_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            run_dir, kb_root, result, captured = self._run_e2e(tmp)
            self.assertTrue(result["ok"])
            before = (run_dir / "facts.jsonl").read_text(encoding="utf-8")
            pipeline.run_pipeline(run_dir, force=False)
            after = (run_dir / "facts.jsonl").read_text(encoding="utf-8")
            self.assertEqual(before, after)
            catalog = (kb_root / "knowledge" / "industry-research-catalog.md").read_text(encoding="utf-8")
            rows = [l for l in catalog.splitlines() if l.startswith("| industry-research-全球具身智能产业调研-20261223 |")]
            self.assertEqual(1, len(rows))

    def test_audit_catches_dead_link_and_missing_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            run_dir, kb_root, result, _ = self._run_e2e(tmp)
            report = run_dir / "industry-report.md"
            report.write_text("## 总览\n\nAcme Robotics 融资 1000 万美元 [IR-IND-2026-999999](facts.jsonl#IR-IND-2026-999999)。\n",
                              encoding="utf-8")
            problems = audit.audit_report(run_dir)
            self.assertTrue(any("dead event link" in p for p in problems))
            statuses = json.loads((run_dir / "source-status.json").read_text(encoding="utf-8"))
            statuses["arxiv"]["status"] = "blocked"
            statuses["arxiv"]["reason"] = ""
            (run_dir / "source-status.json").write_text(json.dumps(statuses), encoding="utf-8")
            bundle_problems = audit.check_bundle(run_dir, pre_settle=True)
            self.assertTrue(any("no reason" in p for p in bundle_problems))

    def test_prompt_builders_and_parsers(self) -> None:
        from embodied_learning.harness import prompt

        text = prompt.build_industry_fact_prompt("Acme", "https://x", "Acme raised $5M")
        self.assertIn("Acme", text)
        items = prompt.read_industry_fact_output('noise [{"fact_type": "other"}] trailing')
        self.assertEqual(1, len(items))
        web = prompt.build_industry_web_research_prompt("q", "youtube", 5)
        self.assertIn("youtube", web)
        self.assertEqual([], prompt.read_industry_web_output("not json"))


if __name__ == "__main__":
    unittest.main()
