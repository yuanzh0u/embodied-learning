"""Industry brief + writing brief, generated mechanically from evidence.

The writer agent only consumes these briefs; it never reads raw snapshots.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from embodied_learning import atomicio
from embodied_learning.config import INDUSTRY_NUMERIC_FACT_TYPES
from embodied_learning.industry.runfiles import read_json, read_jsonl
from embodied_learning.industry.taxonomy import FACT_TYPES, SEGMENT_LABELS


def _fmt_amount(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:g}"
    return str(value or "")


def build_briefs(run_dir: Path) -> tuple[str, str]:
    run_dir = Path(run_dir)
    manifest = read_json(run_dir / "run.json", {})
    coverage = read_json(run_dir / "coverage-report.json", {})
    companies = read_jsonl(run_dir / "companies.jsonl")
    facts = read_jsonl(run_dir / "facts.jsonl")
    conflicts = read_json(run_dir / "conflicts.json", [])
    topic = str(manifest.get("topic") or "产业调研")

    fact_by_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fact in facts:
        fact_by_entity[str(fact.get("entity_id") or "")].append(fact)
    countries = Counter(str(c.get("country") or "未知") for c in companies)
    segments = Counter()
    for company in companies:
        for seg in company.get("chain_segments") or []:
            segments[seg] += 1
    fact_types = Counter(str(f.get("fact_type") or "") for f in facts)

    lines = [
        f"# {topic} — 产业简报",
        "",
        f"- profile：`{manifest.get('profile', '')}`",
        f"- 公司：{len(companies)} 家；链接：{coverage.get('counts', {}).get('links', 0)} 条；事实事件：{len(facts)} 条",
        f"- 覆盖门：{'通过' if coverage.get('passed') else '未通过'}；缺口：{', '.join(coverage.get('gaps') or []) or '无'}",
        "",
        "## 数据源覆盖",
        "",
        "| family | tier | status | records | links | reason |",
        "|---|---|---|---:|---:|---|",
    ]
    for row in coverage.get("sources") or []:
        lines.append(
            f"| {row.get('family')} | {row.get('tier')} | {row.get('status')} | "
            f"{row.get('records', 0)} | {row.get('links', 0)} | {row.get('reason', '')} |"
        )
    lines += ["", "## 地域分布", ""]
    for country, count in countries.most_common(20):
        lines.append(f"- {country}: {count}")
    lines += ["", "## 产业链环节", ""]
    for seg, count in segments.most_common():
        lines.append(f"- {SEGMENT_LABELS.get(seg, seg)}（{seg}）: {count}")
    lines += ["", "## 事实类型", ""]
    for ftype, count in fact_types.most_common():
        lines.append(f"- {FACT_TYPES.get(ftype, ftype)}（{ftype}）: {count}")
    lines += ["", "## 冲突", ""]
    if conflicts:
        for conflict in conflicts[:20]:
            values = "；".join(
                f"{v.get('event_id')} = {json.dumps(v.get('value'), ensure_ascii=False)}（{v.get('source_tier')}）"
                for v in conflict.get("values") or []
            )
            lines.append(f"- {conflict.get('entity_name')} / {conflict.get('fact_type')}: {values}")
    else:
        lines.append("- 无")
    lines += ["", "## 重点公司", ""]
    ranked = sorted(
        companies,
        key=lambda c: (-len(fact_by_entity.get(str(c.get("company_id")), [])), str(c.get("canonical_name") or "")),
    )[:30]
    for company in ranked:
        cid = str(company.get("company_id") or "")
        efacts = fact_by_entity.get(cid, [])
        lines.append(
            f"- {company.get('canonical_name')}（{cid}，{company.get('country') or '未知'}，"
            f"{', '.join(SEGMENT_LABELS.get(s, s) for s in company.get('chain_segments') or []) or '未分类'}）："
            f"{len(efacts)} 条事实，官网 {company.get('website') or '未披露'}"
        )
    industry_brief = "\n".join(lines) + "\n"

    cap = 160
    event_lines = [
        "# 允许引用的事件列表",
        "",
        "格式：`[event_id](facts.jsonl#event_id) | 公司 | 类型 | 陈述 | 值 | 置信度`",
        "",
    ]
    for fact in facts[:cap]:
        event_lines.append(
            f"- [{fact.get('event_id')}](facts.jsonl#{fact.get('event_id')}) | "
            f"{fact.get('entity_name')} | {fact.get('fact_type')} | "
            f"{fact.get('statement')} | {json.dumps(fact.get('value'), ensure_ascii=False)} | "
            f"{fact.get('confidence')}/{fact.get('source_tier')}"
        )
    writing_brief = "\n".join([
        f"# {topic} — 写作简报",
        "",
        "读者：产业研究员 / 投资与竞品分析。请按以下五章撰写 `industry-report.md`：",
        "1. 总览",
        "2. 产业链与全球格局",
        "3. 公司名录与竞品对比",
        "4. 融资、销量与股权",
        "5. 数据源与核验方法",
        "",
        "硬约束：每个数字/关键断言必须附事件链接 `[IR-...](facts.jsonl#IR-...)`；",
        "缺失信息写“未披露”；不得引入简报外公司或数字。",
        "简报自身的统计数字（公司数、链接数、事实数、数据源个数等）不要在正文写具体数值，改为文字描述。",
        "",
        f"事件上限：{min(cap, len(facts))} 条（共 {len(facts)} 条）。",
        "",
        industry_brief,
        "",
        "\n".join(event_lines),
        "",
    ])
    return industry_brief, writing_brief


def write_briefs(run_dir: Path) -> dict[str, int]:
    run_dir = Path(run_dir)
    industry_brief, writing_brief = build_briefs(run_dir)
    atomicio.atomic_write_text(run_dir / "industry-brief.md", industry_brief)
    atomicio.atomic_write_text(run_dir / "writing-brief.md", writing_brief)
    return {"industry_brief_chars": len(industry_brief), "writing_brief_chars": len(writing_brief)}


def run(args: argparse.Namespace) -> int:
    out = write_briefs(Path(args.run_dir))
    print(json.dumps(out, ensure_ascii=False))
    return 0
