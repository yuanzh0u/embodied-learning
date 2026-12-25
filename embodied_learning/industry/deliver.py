"""Mechanical deliverables: CSV, JSONL-backed workbook (stdlib OOXML) and a
single-file offline interactive HTML.

All three are generated from the evidence files only; no agent writes here.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from embodied_learning import atomicio
from embodied_learning.industry.runfiles import read_json, read_jsonl
from embodied_learning.industry.taxonomy import (
    FACT_TYPES, SEGMENT_LABELS, country_centroid,
)


def _value_text(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


# ---- XLSX (stdlib zip + minimal OOXML) --------------------------------------

def _col_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(65 + rem) + name
    return name


def _cell_xml(ref: str, value: Any, style: int = 0) -> str:
    if value is None or value == "":
        return f'<c r="{ref}" s="{style}"/>'
    if isinstance(value, bool):
        return f'<c r="{ref}" t="b" s="{style}"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
    text = xml_escape(str(value))
    return f'<c r="{ref}" t="inlineStr" s="{style}"><is><t xml:space="preserve">{text}</t></is></c>'


def _sheet_xml(headers: list[str], rows: list[list[Any]]) -> str:
    widths = []
    for i, header in enumerate(headers):
        longest = len(str(header))
        for row in rows[:200]:
            if i < len(row):
                longest = max(longest, min(len(str(row[i])), 60))
        widths.append(min(max(longest + 2, 10), 60))
    cols = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
        for i, w in enumerate(widths)
    )
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>',
        f"<cols>{cols}</cols>" if cols else "",
        "<sheetData>",
    ]
    header_cells = "".join(_cell_xml(f"{_col_name(i)}1", h, 1) for i, h in enumerate(headers))
    parts.append(f'<row r="1">{header_cells}</row>')
    for r_idx, row in enumerate(rows, start=2):
        cells = "".join(_cell_xml(f"{_col_name(c)} {r_idx}".replace(" ", ""), row[c] if c < len(row) else "")
                        for c in range(len(headers)))
        parts.append(f'<row r="{r_idx}">{cells}</row>')
    parts += ["</sheetData>", "</worksheet>"]
    return "".join(parts)


def write_xlsx(path: Path, sheets: list[tuple[str, list[str], list[list[Any]]]]) -> None:
    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for i in range(1, len(sheets) + 1):
        content_types.append(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    content_types.append("</Types>")

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    sheet_entries = []
    workbook_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    for i, (name, _, _) in enumerate(sheets, start=1):
        sheet_entries.append(f'<sheet name="{xml_escape(name)[:31]}" sheetId="{i}" r:id="rId{i}"/>')
        workbook_rels.append(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
        )
    styles_id = len(sheets) + 1
    workbook_rels.append(
        f'<Relationship Id="rId{styles_id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    )
    workbook_rels.append("</Relationships>")
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{''.join(sheet_entries)}</sheets></workbook>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
        '<borders count="1"><border/></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyFont="1"><alignment wrapText="1"/></xf></cellXfs>'
        "</styleSheet>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "".join(content_types))
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", "".join(workbook_rels))
        zf.writestr("xl/styles.xml", styles)
        for i, (_, headers, rows) in enumerate(sheets, start=1):
            zf.writestr(f"xl/worksheets/sheet{i}.xml", _sheet_xml(headers, rows))
    atomicio.atomic_write_bytes(path, buffer.getvalue())


# ---- tables shared by XLSX / CSV / HTML -------------------------------------

def _build_tables(run_dir: Path) -> dict[str, Any]:
    manifest = read_json(run_dir / "run.json", {})
    coverage = read_json(run_dir / "coverage-report.json", {})
    companies = read_jsonl(run_dir / "companies.jsonl")
    facts = read_jsonl(run_dir / "facts.jsonl")
    conflicts = read_json(run_dir / "conflicts.json", [])
    statuses = read_json(run_dir / "source-status.json", {})
    from embodied_learning.industry.sources import SOURCE_SPECS

    facts_by_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fact in facts:
        facts_by_entity[str(fact.get("entity_id") or "")].append(fact)

    company_rows = []
    companies_by_id: dict[str, dict[str, Any]] = {}
    for company in sorted(companies, key=lambda c: str(c.get("canonical_name") or "").casefold()):
        cid = str(company.get("company_id") or "")
        cfacts = facts_by_entity.get(cid, [])
        companies_by_id[cid] = company
        company_rows.append({
            "company_id": cid,
            "canonical_name": company.get("canonical_name") or "",
            "name_zh": company.get("name_zh") or "",
            "aliases": "、".join(company.get("aliases") or []),
            "country": company.get("country") or "",
            "region": company.get("region") or "",
            "website": company.get("website") or "",
            "domains": ", ".join(company.get("domains") or []),
            "chain_segments": ", ".join(company.get("chain_segments") or []),
            "funding_stage": company.get("funding_stage") or "",
            "founded_year": company.get("founded_year") or "",
            "status": company.get("status") or "",
            "identifiers": json.dumps(company.get("identifiers") or {}, ensure_ascii=False),
            "fact_count": len(cfacts),
            "source_count": len({str(f.get("source_id") or "") for f in cfacts if f.get("source_id")}),
        })

    funding_rows = []
    product_rows = []
    fact_rows = []
    for fact in sorted(facts, key=lambda f: str(f.get("event_id") or "")):
        value = fact.get("value") or {}
        row = {
            "event_id": fact.get("event_id") or "",
            "entity_id": fact.get("entity_id") or "",
            "company": fact.get("entity_name") or "",
            "fact_type": fact.get("fact_type") or "",
            "fact_label": FACT_TYPES.get(str(fact.get("fact_type") or ""), str(fact.get("fact_type") or "")),
            "statement": fact.get("statement") or "",
            "value": _value_text(value),
            "round": value.get("round") or "",
            "amount": value.get("amount") if isinstance(value.get("amount"), (int, float)) else "",
            "currency": value.get("currency") or "",
            "valuation": value.get("valuation") or "",
            "period": value.get("period") or fact.get("published_at") or "",
            "confidence": fact.get("confidence") or "",
            "status": fact.get("fact_status") or "",
            "source_tier": fact.get("source_tier") or "",
            "source_id": fact.get("source_id") or "",
            "source_url": fact.get("source_url") or "",
            "locator": fact.get("locator") or "",
            "quote": fact.get("quote") or "",
            "snapshot_path": fact.get("snapshot_path") or "",
            "published_at": fact.get("published_at") or "",
            "retrieved_at": fact.get("retrieved_at") or "",
            "conflict_group": fact.get("conflict_group") or "",
        }
        fact_rows.append(row)
        if row["fact_type"] in {"funding_round", "valuation", "total_funding"}:
            funding_rows.append(row)
        if row["fact_type"] in {"products", "customers_deployments", "sales_orders", "partnerships", "awards", "hiring"}:
            product_rows.append(row)

    source_rows = []
    for family, spec in SOURCE_SPECS.items():
        entry = statuses.get(family) if isinstance(statuses.get(family), dict) else {}
        source_rows.append({
            "family": family,
            "label": spec.label,
            "tier": entry.get("tier") or spec.tier,
            "status": entry.get("status") or "not_attempted",
            "records": int(entry.get("records") or 0),
            "links": int(entry.get("links") or 0),
            "reason": entry.get("reason") or "",
            "fallback": entry.get("fallback") or "",
        })

    methodology_rows = [
        ["source_tier", "A=结构化/权威一手（官方 API、文件）；B=企业/机构一手公开；C=二手媒体/演示；D=社区与公共知识（仅发现校准，不支撑事实）"],
        ["confidence", "direct=单一 A/B 源明确 locator；corroborated=≥2 独立 A/B 源同值；reported=单一 C 源的非数值事件；inference=派生推断（附 derivation）"],
        ["tier 规则", "数值/财务/融资/销量事实必须 ≥1 个 A/B 源；C 单源不收录数值事实；D 永不单独支撑 accepted 事实"],
        ["冲突", "同字段多源不一致时并列保留（fact_status=conflicting + conflict_group），不取平均、不静默覆盖"],
        ["未披露", "股权穿透、销量等无公开来源时只显示“未披露”并记 gap，不做无来源推测"],
        ["链接计数", "去重后的外部可核验 URL（sources.jsonl 中每条带快照与 sha256）"],
    ]
    return {
        "manifest": manifest,
        "coverage": coverage,
        "companies": company_rows,
        "companies_by_id": companies_by_id,
        "facts": fact_rows,
        "funding": funding_rows,
        "products": product_rows,
        "sources": source_rows,
        "conflicts": conflicts if isinstance(conflicts, list) else [],
        "methodology": methodology_rows,
    }


def write_csv(run_dir: Path, tables: dict[str, Any]) -> Path:
    headers = [
        "company_id", "canonical_name", "name_zh", "aliases", "country", "region",
        "website", "domains", "chain_segments", "funding_stage", "founded_year",
        "status", "identifiers", "fact_count", "source_count",
    ]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=headers, extrasaction="ignore")
    writer.writeheader()
    for row in tables["companies"]:
        writer.writerow(row)
    target = Path(run_dir) / "companies.csv"
    atomicio.atomic_write_bytes(target, ("\ufeff" + buffer.getvalue()).encode("utf-8"))
    return target


def write_workbook(run_dir: Path, tables: dict[str, Any]) -> Path:
    sheets = [
        ("公司总表",
         ["company_id", "规范名", "中文名", "别名", "国家", "地区", "官网", "域名",
          "产业链环节", "融资阶段", "成立年份", "状态", "强标识符", "事实数", "来源数"],
         [[r["company_id"], r["canonical_name"], r["name_zh"], r["aliases"], r["country"],
           r["region"], r["website"], r["domains"], r["chain_segments"], r["funding_stage"],
           r["founded_year"], r["status"], r["identifiers"], r["fact_count"], r["source_count"]]
          for r in tables["companies"]]),
        ("融资记录",
         ["event_id", "公司", "轮次", "金额", "币种", "估值", "期间/日期", "置信度", "来源层", "来源链接", "陈述"],
         [[r["event_id"], r["company"], r["round"], r["amount"], r["currency"], r["valuation"],
           r["period"], r["confidence"], r["source_tier"], r["source_url"], r["statement"]]
          for r in tables["funding"]]),
        ("产品与部署",
         ["event_id", "公司", "类型", "陈述", "值", "日期", "置信度", "来源链接"],
         [[r["event_id"], r["company"], r["fact_label"], r["statement"], r["value"],
           r["published_at"], r["confidence"], r["source_url"]] for r in tables["products"]]),
        ("关键事实",
         ["event_id", "公司", "事实类型", "陈述", "值", "置信度", "状态", "来源层", "来源链接", "定位", "快照", "发布日期"],
         [[r["event_id"], r["company"], r["fact_label"], r["statement"], r["value"],
           r["confidence"], r["status"], r["source_tier"], r["source_url"], r["locator"],
           r["snapshot_path"], r["published_at"]] for r in tables["facts"]]),
        ("数据源",
         ["family", "名称", "tier", "状态", "记录数", "链接数", "原因", "降级通道"],
         [[r["family"], r["label"], r["tier"], r["status"], r["records"], r["links"],
           r["reason"], r["fallback"]] for r in tables["sources"]]),
        ("口径说明", ["口径项", "说明"], tables["methodology"]),
    ]
    target = Path(run_dir) / "deliverables.xlsx"
    write_xlsx(target, sheets)
    return target


# ---- single-file offline HTML ------------------------------------------------

def _html_payload(run_dir: Path, tables: dict[str, Any]) -> dict[str, Any]:
    manifest = tables["manifest"]
    coverage = tables["coverage"]
    facts_by_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fact in tables["facts"]:
        facts_by_entity[fact["entity_id"]].append(fact)
    companies = []
    for row in tables["companies"]:
        facts = facts_by_entity.get(row["company_id"], [])
        companies.append({
            "id": row["company_id"],
            "name": row["canonical_name"],
            "name_zh": row["name_zh"],
            "aliases": row["aliases"],
            "country": row["country"],
            "region": row["region"],
            "website": row["website"],
            "segment_ids": [s.strip() for s in row["chain_segments"].split(",") if s.strip()],
            "segments": [SEGMENT_LABELS.get(s.strip(), s.strip()) for s in row["chain_segments"].split(",") if s.strip()],
            "funding_stage": row["funding_stage"],
            "founded_year": row["founded_year"],
            "status": row["status"],
            "identifiers": row["identifiers"],
            "fact_count": row["fact_count"],
            "source_count": row["source_count"],
            "fact_ids": [f["event_id"] for f in facts],
        })
    countries = []
    for name, count in (coverage.get("geographies") or {}).items():
        centroid = country_centroid(name) or (0.0, 20.0)
        countries.append({"name": name, "count": count, "lon": centroid[0], "lat": centroid[1]})
    segments = []
    for seg, count in (coverage.get("segments") or {}).items():
        segments.append({
            "id": seg, "label": SEGMENT_LABELS.get(seg, seg), "count": count,
            "company_ids": [c["id"] for c in companies if seg in c["segment_ids"]],
        })
    counts = {
        "companies": len(companies),
        "links": coverage.get("counts", {}).get("links", 0),
        "facts": len(tables["facts"]),
        "sources_ok": sum(1 for s in tables["sources"] if s["status"] in {"ok", "partial"}),
        "sources_total": len(tables["sources"]),
        "countries": len(countries),
        "segments": len(segments),
        "conflicts": len(tables["conflicts"]),
    }
    return {
        "meta": {
            "topic": manifest.get("topic") or "",
            "profile": manifest.get("profile") or "",
            "run_id": manifest.get("id") or "",
            "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "coverage_passed": bool(coverage.get("passed")),
            "gaps": coverage.get("gaps") or [],
            "counts": counts,
        },
        "companies": companies,
        "facts": tables["facts"],
        "funding": tables["funding"],
        "products": tables["products"],
        "sources": tables["sources"],
        "conflicts": tables["conflicts"],
        "segments": segments,
        "countries": countries,
        "methodology": tables["methodology"],
    }


_HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%%TITLE%%</title>
<style>
:root{--bg:#f6f7f9;--panel:#ffffff;--ink:#17202a;--muted:#5f6b7a;--line:#dfe4ea;--accent:#0f766e;--accent-soft:#e6f4f1;--warn:#b45309;--bad:#b91c1c;--chip:#eef2f7;--shadow:0 1px 2px rgba(15,23,42,.06)}
@media (prefers-color-scheme:dark){:root{--bg:#0b1220;--panel:#111a2b;--ink:#e6edf7;--muted:#94a3b8;--line:#22304a;--accent:#2dd4bf;--accent-soft:#102b2a;--warn:#fbbf24;--bad:#f87171;--chip:#1a2740;--shadow:none}}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
a{color:var(--accent)}
.hero{padding:34px 28px 26px;background:linear-gradient(135deg,var(--panel),var(--bg));border-bottom:1px solid var(--line)}
.hero .eyebrow{letter-spacing:.14em;text-transform:uppercase;font-size:11px;color:var(--muted);font-weight:700}
.hero h1{margin:8px 0 6px;font-size:28px;line-height:1.2}
.hero .lead{color:var(--muted);max-width:820px;margin:0 0 16px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{background:var(--chip);border:1px solid var(--line);border-radius:999px;padding:4px 11px;font-size:12px}
.chip b{color:var(--accent)}
.spine{margin-top:14px;color:var(--muted);font-size:12px;display:flex;flex-wrap:wrap;gap:6px 14px}
.spine b{color:var(--ink)}
.layout{display:grid;grid-template-columns:212px minmax(0,1fr);gap:0;max-width:1380px;margin:0 auto}
nav.side{position:sticky;top:0;align-self:start;height:100vh;padding:22px 14px;border-right:1px solid var(--line);overflow:auto}
nav.side a{display:flex;gap:8px;align-items:baseline;padding:8px 10px;border-radius:8px;text-decoration:none;color:var(--muted);font-size:13px;margin-bottom:2px}
nav.side a .n{font-variant-numeric:tabular-nums;font-size:11px;font-weight:700;color:var(--accent)}
nav.side a.active{background:var(--accent-soft);color:var(--ink);font-weight:600}
main{padding:26px 28px 80px;min-width:0}
section{margin:0 0 46px;scroll-margin-top:18px}
section h2{font-size:21px;margin:0 0 6px;letter-spacing:-.01em}
section .sub{color:var(--muted);font-size:12px;margin-bottom:16px}
.grid{display:grid;gap:12px}
.g4{grid-template-columns:repeat(4,minmax(0,1fr))}
.g2{grid-template-columns:repeat(2,minmax(0,1fr))}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;box-shadow:var(--shadow);min-width:0}
.kpi .v{font-size:24px;font-weight:750;font-variant-numeric:tabular-nums}
.kpi .l{color:var(--muted);font-size:12px;margin-top:2px}
.card h3{margin:0 0 8px;font-size:14px}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:650;background:var(--bg);position:sticky;top:0}
.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:12px;background:var(--panel);max-height:520px}
.tag{display:inline-block;padding:1px 7px;border-radius:999px;background:var(--chip);font-size:11px;white-space:nowrap}
.tag.ok{background:var(--accent-soft);color:var(--accent)}
.tag.warn{color:var(--warn)}
.tag.bad{color:var(--bad)}
.tag.c{color:var(--warn)} .tag.d{color:var(--bad)}
.btn{border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:8px;padding:6px 10px;font:inherit;font-size:12px;cursor:pointer}
.btn:hover{border-color:var(--accent)}
input,select{background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:6px 9px;font:inherit;font-size:12.5px;max-width:100%}
.toolbar{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px;align-items:center}
.chips-filter{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 12px}
.chips-filter .btn.active{background:var(--accent-soft);border-color:var(--accent);color:var(--ink);font-weight:600}
.map-wrap{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:10px;overflow:auto}
svg#world{width:100%;height:auto;min-width:560px;display:block}
svg#world .grid-line{stroke:var(--line);stroke-width:.6}
svg#world .bubble{fill:var(--accent);fill-opacity:.55;stroke:var(--accent);cursor:pointer}
svg#world .bubble.active{fill-opacity:.95}
svg#world text{fill:var(--muted);font-size:9px;pointer-events:none}
.muted{color:var(--muted)}
.note{border-left:3px solid var(--warn);background:var(--panel);padding:10px 12px;border-radius:0 10px 10px 0;font-size:12.5px;margin:10px 0}
.compare-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px}
.company-card{border:1px solid var(--line);border-radius:10px;padding:12px;background:var(--panel)}
.company-card h4{margin:0 0 4px;font-size:14px}
.fact{border-top:1px solid var(--line);padding:7px 0;font-size:12px}
.fact:first-child{border-top:0}
.fact .meta{color:var(--muted);font-size:11px}
.row-actions{white-space:nowrap}
.drawer{position:fixed;right:0;top:0;width:min(460px,100vw);height:100vh;background:var(--panel);border-left:1px solid var(--line);box-shadow:-12px 0 30px rgba(0,0,0,.15);transform:translateX(102%);transition:transform .18s ease;z-index:50;padding:18px;overflow:auto}
.drawer.open{transform:none}
.drawer .close{position:absolute;right:12px;top:10px}
.legend{display:flex;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin-top:8px}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--accent);margin-right:4px}
@media (max-width:920px){
  .layout{grid-template-columns:1fr}
  nav.side{position:sticky;top:0;z-index:30;height:auto;border-right:0;border-bottom:1px solid var(--line);display:flex;overflow-x:auto;padding:8px 12px;background:var(--bg)}
  nav.side a{white-space:nowrap;margin:0}
  .g4{grid-template-columns:repeat(2,minmax(0,1fr))}
  .g2{grid-template-columns:1fr}
  main{padding:18px 16px 70px}
  .hero{padding:24px 16px 20px}
}
</style>
</head>
<body>
<header class="hero">
  <div class="eyebrow">INDUSTRY INTELLIGENCE · 多源产业调研</div>
  <h1 id="hero-title"></h1>
  <p class="lead" id="hero-lead"></p>
  <div class="chips" id="hero-chips"></div>
  <div class="spine" id="hero-spine"></div>
</header>
<div class="layout">
  <nav class="side" id="nav" aria-label="章节导航"></nav>
  <main id="main">
    <section id="overview">
      <h2>总览</h2>
      <div class="sub">规模、来源覆盖与关键结论入口</div>
      <div class="grid g4" id="kpis"></div>
      <div class="grid g2" style="margin-top:12px">
        <div class="card"><h3>产业链环节分布</h3><div id="overview-segments"></div></div>
        <div class="card"><h3>地域分布 Top</h3><div id="overview-countries"></div></div>
      </div>
      <div class="card" style="margin-top:12px"><h3>数据源状态与缺口</h3><div id="overview-sources"></div></div>
    </section>

    <section id="chain">
      <h2>产业链与全球格局</h2>
      <div class="sub">世界分布（气泡按公司数）+ 产业链环节筛选</div>
      <div class="card">
        <div class="toolbar"><span class="muted" style="font-size:12px">点击气泡筛选国家 / 点击环节筛选公司</span>
          <button class="btn" id="clear-filters">清除筛选</button></div>
        <div class="map-wrap"><svg id="world" viewBox="0 0 720 360" role="img" aria-label="世界公司分布气泡图"></svg></div>
        <div class="legend"><span><i class="dot"></i>气泡大小 = 公司数量</span><span>横轴经度、纵轴纬度（等距圆柱投影）</span></div>
      </div>
      <div class="chips-filter" id="segment-chips"></div>
      <div class="grid g2" id="segment-cards"></div>
    </section>

    <section id="companies">
      <h2>公司名录与竞品对比</h2>
      <div class="sub">搜索、筛选、查看事实来源，并并排对比最多 3 家公司</div>
      <div class="toolbar">
        <input id="company-search" placeholder="搜索公司 / 别名 / 国家" aria-label="搜索公司">
        <select id="country-filter" aria-label="国家筛选"></select>
        <select id="segment-filter" aria-label="环节筛选"></select>
        <select id="company-sort" aria-label="排序">
          <option value="facts">按事实数</option>
          <option value="name">按名称</option>
          <option value="country">按国家</option>
        </select>
        <span class="muted" id="company-count" style="font-size:12px"></span>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>公司</th><th>国家</th><th>产业链环节</th><th>融资阶段</th><th>事实</th><th>官网</th><th></th></tr></thead>
        <tbody id="company-body"></tbody>
      </table></div>
      <div class="card" style="margin-top:14px">
        <h3>竞品并排对比</h3>
        <div class="toolbar" id="compare-selects"></div>
        <div class="compare-grid" id="compare-grid"></div>
      </div>
    </section>

    <section id="finance">
      <h2>融资、销量与股权</h2>
      <div class="sub">仅展示有公开来源的事实；冲突并列保留，未披露显式标注</div>
      <div class="note" id="disclosure-note"></div>
      <div class="card"><h3>融资与估值记录</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>公司</th><th>类型</th><th>轮次/金额/估值</th><th>日期</th><th>置信度</th><th>来源</th></tr></thead>
          <tbody id="funding-body"></tbody>
        </table></div>
      </div>
      <div class="card" style="margin-top:12px"><h3>销量、订单、产品与部署</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>公司</th><th>类型</th><th>陈述</th><th>值</th><th>置信度</th><th>来源</th></tr></thead>
          <tbody id="product-body"></tbody>
        </table></div>
      </div>
      <div class="card" style="margin-top:12px"><h3>冲突记录（并列保留）</h3><div id="conflict-box"></div></div>
    </section>

    <section id="sources">
      <h2>数据源与核验方法</h2>
      <div class="sub">18 个数据源家族的采集状态、证据口径与下载入口</div>
      <div class="table-wrap"><table>
        <thead><tr><th>family</th><th>数据源</th><th>tier</th><th>状态</th><th>记录</th><th>链接</th><th>原因 / 降级</th></tr></thead>
        <tbody id="source-body"></tbody>
      </table></div>
      <div class="grid g2" style="margin-top:12px">
        <div class="card"><h3>口径说明</h3><div id="methodology"></div></div>
        <div class="card"><h3>下载与核验</h3>
          <p class="muted" style="font-size:12.5px">本页数据内嵌且离线可用；下列文件位于同目录：</p>
          <p><a href="deliverables.xlsx">deliverables.xlsx</a> · <a href="companies.csv">companies.csv</a> · <a href="facts.jsonl">facts.jsonl</a> · <a href="industry-report.md">industry-report.md</a></p>
          <p class="muted" style="font-size:12.5px">每条事实的来源链接均可点击回到原始页面；快照与 sha256 存于 run 目录 snapshots/。</p>
        </div>
      </div>
    </section>
  </main>
</div>
<div class="drawer" id="drawer" aria-hidden="true">
  <button class="btn close" id="drawer-close">关闭</button>
  <div id="drawer-body"></div>
</div>
<script id="industry-data" type="application/json">%%DATA%%</script>
<script>
(function(){
  const DATA = JSON.parse(document.getElementById('industry-data').textContent);
  const $ = (s, root=document) => root.querySelector(s);
  const $$ = (s, root=document) => Array.from(root.querySelectorAll(s));
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt = (v) => Number(v).toLocaleString('zh-CN');
  const state = {query:'', country:'', segment:'', sort:'facts', compare:[]};
  const factsById = new Map(DATA.facts.map(f => [f.event_id, f]));
  const sections = [
    ['overview','总览'], ['chain','产业链与全球格局'], ['companies','公司名录与竞品对比'],
    ['finance','融资、销量与股权'], ['sources','数据源与核验方法']
  ];

  // hero
  $('#hero-title').textContent = DATA.meta.topic || '产业调研';
  const c = DATA.meta.counts;
  $('#hero-lead').textContent = '基于 ' + c.sources_total + ' 个数据源家族的多源产业调研：公司台账、可核验链接、事实事件、冲突与覆盖。';
  $('#hero-chips').innerHTML = [
    [c.companies,'家公司'], [fmt(c.links),'条可核验链接'], [c.facts,'条事实事件'],
    [c.sources_ok + '/' + c.sources_total,'数据源有产出'], [c.countries,'个国家/地区']
  ].map(([v,l]) => '<span class="chip"><b>'+esc(v)+'</b> '+esc(l)+'</span>').join('');
  $('#hero-spine').innerHTML = sections.map(([id,label],i) => '<span><b>'+String(i+1).padStart(2,'0')+'</b> '+esc(label)+'</span>').join('');

  // nav
  const nav = $('#nav');
  nav.innerHTML = sections.map(([id,label],i) =>
    '<a href="#'+id+'" data-target="'+id+'"><span class="n">'+String(i+1).padStart(2,'0')+'</span><span>'+esc(label)+'</span></a>'
  ).join('');

  // overview
  const kpis = [
    [fmt(c.companies),'公司台账'], [fmt(c.links),'可核验链接'], [fmt(c.facts),'事实事件'],
    [DATA.meta.coverage_passed ? '通过' : '未通过','覆盖门禁'],
    [fmt(c.segments),'产业链环节'], [fmt(c.countries),'国家/地区'],
    [fmt(c.conflicts),'冲突组'], [DATA.meta.profile || '—','运行 profile']
  ];
  $('#kpis').innerHTML = kpis.map(([v,l]) => '<div class="card kpi"><div class="v">'+esc(v)+'</div><div class="l">'+esc(l)+'</div></div>').join('');
  const segList = DATA.segments.slice().sort((a,b)=>b.count-a.count);
  $('#overview-segments').innerHTML = segList.map(s =>
    '<div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--line)"><span>'+esc(s.label)+'</span><b>'+fmt(s.count)+'</b></div>'
  ).join('') || '<span class="muted">暂无</span>';
  const ctryList = DATA.countries.slice().sort((a,b)=>b.count-a.count).slice(0,10);
  $('#overview-countries').innerHTML = ctryList.map(x =>
    '<div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--line)"><span>'+esc(x.name)+'</span><b>'+fmt(x.count)+'</b></div>'
  ).join('') || '<span class="muted">暂无</span>';
  $('#overview-sources').innerHTML = DATA.sources.map(s => {
    const cls = s.status === 'ok' ? 'ok' : (s.status === 'partial' ? 'warn' : 'bad');
    return '<div style="display:flex;gap:8px;flex-wrap:wrap;padding:4px 0;border-bottom:1px solid var(--line);font-size:12px">'
      + '<span class="tag '+cls+'">'+esc(s.status)+'</span><b style="min-width:120px">'+esc(s.family)+'</b>'
      + '<span class="muted">'+esc(s.label)+'</span>'
      + (s.reason ? '<span class="muted">· '+esc(s.reason)+'</span>' : '')
      + '<span class="muted" style="margin-left:auto">'+s.records+' rec · '+s.links+' links</span></div>';
  }).join('');

  // world map
  function renderMap(){
    const svg = $('#world');
    svg.innerHTML = '';
    const NS = 'http://www.w3.org/2000/svg';
    for (let lon=-180; lon<=180; lon+=30) {
      const x = (lon+180)*2;
      const line = document.createElementNS(NS,'line');
      line.setAttribute('x1',x); line.setAttribute('y1',0); line.setAttribute('x2',x); line.setAttribute('y2',360);
      line.setAttribute('class','grid-line'); svg.appendChild(line);
    }
    for (let lat=-60; lat<=80; lat+=20) {
      const y = (90-lat)*2;
      const line = document.createElementNS(NS,'line');
      line.setAttribute('x1',0); line.setAttribute('y1',y); line.setAttribute('x2',720); line.setAttribute('y2',y);
      line.setAttribute('class','grid-line'); svg.appendChild(line);
    }
    const maxCount = Math.max(1, ...DATA.countries.map(x=>x.count));
    DATA.countries.forEach(item => {
      const x = (item.lon+180)*2, y = (90-item.lat)*2;
      const r = 4 + 16*Math.sqrt(item.count/maxCount);
      const circle = document.createElementNS(NS,'circle');
      circle.setAttribute('cx',x); circle.setAttribute('cy',y); circle.setAttribute('r',r);
      circle.setAttribute('class','bubble' + (state.country === item.name ? ' active' : ''));
      circle.setAttribute('data-country', item.name);
      const title = document.createElementNS(NS,'title');
      title.textContent = item.name + '：' + item.count + ' 家';
      circle.appendChild(title);
      circle.addEventListener('click', () => {
        state.country = state.country === item.name ? '' : item.name;
        state.query = ''; $('#company-search').value = '';
        state.segment = ''; $('#segment-filter').value = '';
        $('#country-filter').value = state.country;
        renderMap(); renderCompanies(); renderSegmentCards();
        document.getElementById('companies').scrollIntoView({behavior:'smooth'});
      });
      svg.appendChild(circle);
      if (item.count >= Math.max(2, maxCount*0.18)) {
        const t = document.createElementNS(NS,'text');
        t.setAttribute('x', Math.min(650, x + r + 3)); t.setAttribute('y', y + 3);
        t.textContent = item.name + ' ' + item.count;
        svg.appendChild(t);
      }
    });
  }

  // segment chips + cards
  function renderSegmentChips(){
    $('#segment-chips').innerHTML = '<button class="btn' + (!state.segment ? ' active' : '') + '" data-seg="">全部环节</button>'
      + DATA.segments.map(s => '<button class="btn' + (state.segment === s.id ? ' active' : '') + '" data-seg="'+esc(s.id)+'">'+esc(s.label)+' · '+s.count+'</button>').join('');
    $$('#segment-chips .btn').forEach(b => b.addEventListener('click', () => {
      state.segment = b.dataset.seg || '';
      $('#segment-filter').value = state.segment;
      renderSegmentChips(); renderSegmentCards(); renderCompanies(); renderMap();
    }));
  }
  function renderSegmentCards(){
    const segs = DATA.segments.filter(s => !state.segment || s.id === state.segment);
    $('#segment-cards').innerHTML = segs.map(s => {
      const companies = DATA.companies.filter(x => s.company_ids.includes(x.id));
      const sample = companies.slice().sort((a,b)=>b.fact_count-a.fact_count).slice(0,5)
        .map(x => '<span class="tag">'+esc(x.name)+'</span>').join(' ');
      return '<div class="card"><h3>'+esc(s.label)+' <span class="muted">· '+s.count+' 家</span></h3><div>'+ (sample || '<span class="muted">暂无公司</span>') +'</div></div>';
    }).join('') || '<div class="card muted">暂无环节数据</div>';
  }

  // filters
  const countries = Array.from(new Set(DATA.companies.map(x=>x.country).filter(Boolean))).sort();
  $('#country-filter').innerHTML = '<option value="">全部国家/地区</option>' + countries.map(x=>'<option>'+esc(x)+'</option>').join('');
  const allSegments = DATA.segments.slice().sort((a,b)=>a.label.localeCompare(b.label));
  $('#segment-filter').innerHTML = '<option value="">全部产业链环节</option>' + allSegments.map(s=>'<option value="'+esc(s.id)+'">'+esc(s.label)+'</option>').join('');
  $('#country-filter').addEventListener('change', e => { state.country = e.target.value; renderMap(); renderCompanies(); renderSegmentCards(); });
  $('#segment-filter').addEventListener('change', e => { state.segment = e.target.value; renderSegmentChips(); renderSegmentCards(); renderCompanies(); renderMap(); });
  $('#company-search').addEventListener('input', e => { state.query = e.target.value.trim().toLowerCase(); renderCompanies(); });
  $('#company-sort').addEventListener('change', e => { state.sort = e.target.value; renderCompanies(); });
  $('#clear-filters').addEventListener('click', () => {
    state.query=''; state.country=''; state.segment='';
    $('#company-search').value=''; $('#country-filter').value=''; $('#segment-filter').value='';
    renderMap(); renderSegmentChips(); renderSegmentCards(); renderCompanies();
  });

  function filteredCompanies(){
    return DATA.companies.filter(x => {
      if (state.country && x.country !== state.country) return false;
      if (state.segment && !x.segment_ids.includes(state.segment)) return false;
      if (state.query) {
        const hay = [x.name, x.name_zh, x.aliases, x.country, x.segments.join(' ')].join(' ').toLowerCase();
        if (!hay.includes(state.query)) return false;
      }
      return true;
    }).sort((a,b) => {
      if (state.sort === 'name') return a.name.localeCompare(b.name);
      if (state.sort === 'country') return (a.country||'').localeCompare(b.country||'') || b.fact_count-a.fact_count;
      return b.fact_count - a.fact_count || a.name.localeCompare(b.name);
    });
  }
  function renderCompanies(){
    const rows = filteredCompanies();
    $('#company-count').textContent = '显示 ' + rows.length + ' / ' + DATA.companies.length + ' 家';
    $('#company-body').innerHTML = rows.slice(0, 300).map(x =>
      '<tr><td><b>'+esc(x.name)+'</b>'+(x.name_zh ? '<div class="muted">'+esc(x.name_zh)+'</div>' : '')+'</td>'
      + '<td>'+esc(x.country||'—')+'</td><td>'+ (x.segments.map(s=>'<span class="tag">'+esc(s)+'</span>').join(' ') || '—') +'</td>'
      + '<td>'+esc(x.funding_stage||'—')+'</td><td>'+x.fact_count+'</td>'
      + '<td>'+(x.website ? '<a href="'+esc(x.website)+'" target="_blank" rel="noopener">官网</a>' : '—')+'</td>'
      + '<td class="row-actions"><button class="btn" data-detail="'+esc(x.id)+'">详情</button> '
      + '<button class="btn" data-compare="'+esc(x.id)+'">对比</button></td></tr>'
    ).join('') || '<tr><td colspan="7" class="muted">无匹配公司</td></tr>';
    $$('#company-body [data-detail]').forEach(b => b.addEventListener('click', () => openCompany(b.dataset.detail)));
    $$('#company-body [data-compare]').forEach(b => b.addEventListener('click', () => addCompare(b.dataset.compare)));
  }

  // company detail drawer
  function sourceLink(f){
    if (!f.source_url) return '<span class="muted">推断/派生</span>';
    return '<a href="'+esc(f.source_url)+'" target="_blank" rel="noopener">'+esc(f.source_url.slice(0,60))+'</a>';
  }
  function factHtml(f){
    return '<div class="fact"><b>'+esc(f.fact_label || f.fact_type)+'</b> <span class="tag">'+esc(f.confidence)+'</span>'
      + (f.status === 'conflicting' ? ' <span class="tag bad">冲突</span>' : '')
      + '<div>'+esc(f.statement)+'</div>'
      + '<div class="muted">值：'+esc(f.value)+'</div>'
      + '<div class="meta">'+sourceLink(f)+' · locator '+esc(f.locator||'—')+' · 发布 '+esc(f.published_at||'—')+'</div></div>';
  }
  function openCompany(id){
    const x = DATA.companies.find(c => c.id === id);
    if (!x) return;
    const facts = x.fact_ids.map(id => factsById.get(id)).filter(Boolean);
    $('#drawer-body').innerHTML = '<h3>'+esc(x.name)+'</h3>'
      + '<div class="muted" style="font-size:12px">'+esc([x.name_zh, x.country, x.funding_stage].filter(Boolean).join(' · '))+'</div>'
      + (x.website ? '<p><a href="'+esc(x.website)+'" target="_blank" rel="noopener">'+esc(x.website)+'</a></p>' : '')
      + '<p>'+x.segments.map(s=>'<span class="tag">'+esc(s)+'</span>').join(' ')+'</p>'
      + '<p class="muted" style="font-size:12px">强标识符：'+esc(x.identifiers || '—')+'</p>'
      + '<h4>事实事件（'+facts.length+'）</h4>' + (facts.map(factHtml).join('') || '<p class="muted">暂无事实事件</p>');
    const drawer = $('#drawer'); drawer.classList.add('open'); drawer.setAttribute('aria-hidden','false');
  }
  $('#drawer-close').addEventListener('click', () => { const d=$('#drawer'); d.classList.remove('open'); d.setAttribute('aria-hidden','true'); });

  // compare
  function renderCompareSelects(){
    const selects = [0,1,2].map(i => {
      const id = state.compare[i] || '';
      return '<select data-compare-slot="'+i+'"><option value="">选择公司 '+(i+1)+'</option>'
        + DATA.companies.slice().sort((a,b)=>b.fact_count-a.fact_count).map(x =>
          '<option value="'+esc(x.id)+'"'+(x.id===id?' selected':'')+'>'+esc(x.name)+' ('+x.fact_count+')</option>').join('')
        + '</select>';
    }).join('');
    $('#compare-selects').innerHTML = selects + '<button class="btn" id="compare-clear">清空对比</button>';
    $$('#compare-selects [data-compare-slot]').forEach(sel => sel.addEventListener('change', () => {
      state.compare[Number(sel.dataset.compareSlot)] = sel.value; renderCompare();
    }));
    $('#compare-clear').addEventListener('click', () => { state.compare = []; renderCompareSelects(); renderCompare(); });
  }
  function addCompare(id){
    if (state.compare.includes(id)) return;
    const empty = state.compare.findIndex(x => !x);
    if (empty >= 0) state.compare[empty] = id; else state.compare[2] = id;
    renderCompareSelects(); renderCompare();
    document.getElementById('companies').scrollIntoView({behavior:'smooth'});
  }
  function companyValue(x, type){
    const facts = x.fact_ids.map(id=>factsById.get(id)).filter(f=>f && f.fact_type===type);
    if (!facts.length) return '<span class="muted">未披露</span>';
    return facts.map(f => '<div>'+esc(f.value)+(f.status==='conflicting'?' <span class="tag bad">冲突</span>':'')+'</div>').join('');
  }
  function renderCompare(){
    const chosen = state.compare.filter(Boolean).map(id => DATA.companies.find(c=>c.id===id)).filter(Boolean);
    if (!chosen.length) { $('#compare-grid').innerHTML = '<p class="muted" style="font-size:12px">从公司名录点击「对比」加入 2~3 家公司。</p>'; return; }
    const rows = [
      ['国家/地区', x => esc(x.country||'—')],
      ['产业链环节', x => x.segments.map(s=>'<span class="tag">'+esc(s)+'</span>').join(' ') || '—'],
      ['融资阶段', x => esc(x.funding_stage||'—')],
      ['成立年份', x => esc(x.founded_year||'—')],
      ['累计融资', x => companyValue(x,'total_funding')],
      ['融资轮次', x => companyValue(x,'funding_round')],
      ['估值', x => companyValue(x,'valuation')],
      ['销量/订单', x => companyValue(x,'sales_orders')],
      ['收入', x => companyValue(x,'revenue')],
      ['员工规模', x => companyValue(x,'employees')],
      ['股权结构', x => companyValue(x,'equity_chain')],
      ['产品', x => companyValue(x,'products')],
      ['事实数', x => x.fact_count+' 条（'+x.source_count+' 个来源）'],
      ['官网', x => x.website ? '<a href="'+esc(x.website)+'" target="_blank" rel="noopener">访问</a>' : '—']
    ];
    $('#compare-grid').innerHTML = chosen.map(x =>
      '<div class="company-card"><h4>'+esc(x.name)+'</h4>'
      + '<table>' + rows.map(([label, fn]) => '<tr><th style="position:static;background:transparent;width:88px">'+label+'</th><td>'+fn(x)+'</td></tr>').join('') + '</table>'
      + '<button class="btn" data-detail="'+esc(x.id)+'" style="margin-top:8px">查看全部事实</button></div>'
    ).join('');
    $$('#compare-grid [data-detail]').forEach(b => b.addEventListener('click', () => openCompany(b.dataset.detail)));
  }

  // finance section
  function renderFinance(){
    $('#funding-body').innerHTML = (DATA.funding.length ? DATA.funding : []).slice(0, 400).map(f =>
      '<tr><td><b>'+esc(f.company)+'</b></td><td>'+esc(f.fact_label)+'</td>'
      + '<td>'+esc([f['round'], f.amount, f.currency, f.valuation].filter(Boolean).join(' · ') || f.value)+'</td>'
      + '<td>'+esc(f.period||'—')+'</td><td><span class="tag">'+esc(f.confidence)+'</span>'+(f.status==='conflicting'?' <span class="tag bad">冲突</span>':'')+'</td>'
      + '<td>'+sourceLink(f)+'</td></tr>'
    ).join('') || '<tr><td colspan="6" class="muted">暂无公开融资记录</td></tr>';
    $('#product-body').innerHTML = DATA.products.slice(0, 400).map(f =>
      '<tr><td><b>'+esc(f.company)+'</b></td><td>'+esc(f.fact_label)+'</td><td>'+esc(f.statement)+'</td>'
      + '<td>'+esc(f.value)+'</td><td><span class="tag">'+esc(f.confidence)+'</span></td><td>'+sourceLink(f)+'</td></tr>'
    ).join('') || '<tr><td colspan="6" class="muted">暂无公开产品/销量记录</td></tr>';
    const hasEquity = DATA.facts.some(f => f.fact_type === 'equity_chain');
    const hasSales = DATA.facts.some(f => f.fact_type === 'sales_orders');
    $('#disclosure-note').innerHTML = '公开披露范围：'
      + (hasSales ? '销量/订单有来源事件。' : '销量/订单暂无可用公开来源，相关字段显示“未披露”。')
      + (hasEquity ? '股权结构有来源事件。' : '股权穿透暂无可用公开来源，相关字段显示“未披露”。')
      + ' 数值事实均由至少一个 Tier A/B 来源支撑。';
    const conflicts = DATA.conflicts || [];
    $('#conflict-box').innerHTML = conflicts.length ? conflicts.map(cg =>
      '<div style="border-bottom:1px solid var(--line);padding:8px 0"><b>'+esc(cg.entity_name)+' · '+esc(cg.fact_type)+'</b>'
      + cg.values.map(v => '<div class="muted" style="font-size:12px">'+esc(v.event_id)+'：'+esc(JSON.stringify(v.value))+'（'+esc(v.source_tier)+' · '+esc(v.source_url)+'）</div>').join('')
      + '</div>'
    ).join('') : '<p class="muted">未发现需要并列保留的冲突记录。</p>';
  }

  // sources section
  function renderSources(){
    $('#source-body').innerHTML = DATA.sources.map(s => {
      const cls = s.status === 'ok' ? 'ok' : (s.status === 'partial' ? 'warn' : 'bad');
      return '<tr><td><code>'+esc(s.family)+'</code></td><td>'+esc(s.label)+'</td><td><span class="tag '+cls+'">'+esc(s.tier)+'</span></td>'
        + '<td><span class="tag '+cls+'">'+esc(s.status)+'</span></td><td>'+s.records+'</td><td>'+s.links+'</td>'
        + '<td>'+esc(s.reason||'—')+(s.fallback?' · fallback '+esc(s.fallback):'')+'</td></tr>';
    }).join('');
    $('#methodology').innerHTML = DATA.methodology.map(([k,v]) =>
      '<div style="padding:5px 0;border-bottom:1px solid var(--line);font-size:12px"><b>'+esc(k)+'</b>：'+esc(v)+'</div>'
    ).join('');
  }

  // scroll spy with bottom clamp (last section offsetTop > max scroll)
  const links = $$('#nav a');
  let ticking = false;
  function activeSection(){
    const scrollY = window.scrollY || document.documentElement.scrollTop;
    const docH = document.documentElement.scrollHeight;
    const atBottom = scrollY + window.innerHeight >= docH - 2;
    let active = sections[0][0];
    if (atBottom) active = sections[sections.length-1][0];
    else {
      for (const [id] of sections) {
        const el = document.getElementById(id);
        if (el && el.offsetTop <= scrollY + 120) active = id;
      }
    }
    links.forEach(a => a.classList.toggle('active', a.dataset.target === active));
  }
  window.addEventListener('scroll', () => {
    if (!ticking) { requestAnimationFrame(() => { activeSection(); ticking = false; }); ticking = true; }
  }, {passive:true});
  window.addEventListener('resize', activeSection);
  links.forEach(a => a.addEventListener('click', () => {
    setTimeout(activeSection, 350);
  }));

  renderMap(); renderSegmentChips(); renderSegmentCards(); renderCompanies();
  renderCompareSelects(); renderCompare(); renderFinance(); renderSources(); activeSection();
})();
</script>
</body>
</html>
"""


def write_html(run_dir: Path, tables: dict[str, Any]) -> Path:
    payload = _html_payload(run_dir, tables)
    title = f"{payload['meta']['topic']} · 产业调研"
    data_text = (
        json.dumps(payload, ensure_ascii=False)
        .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    )
    html = _HTML_TEMPLATE.replace("%%TITLE%%", title).replace("%%DATA%%", data_text)
    target = Path(run_dir) / "report.html"
    atomicio.atomic_write_text(target, html)
    return target


def render_all(run_dir: Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    tables = _build_tables(run_dir)
    csv_path = write_csv(run_dir, tables)
    xlsx_path = write_workbook(run_dir, tables)
    html_path = write_html(run_dir, tables)
    manifest = tables["manifest"]
    files = dict(manifest.get("files") or {})
    files.update({
        "companies_csv": csv_path.name,
        "deliverables_xlsx": xlsx_path.name,
        "report_html": html_path.name,
    })
    manifest["files"] = files
    manifest["counts"] = {**(manifest.get("counts") or {}), **tables["coverage"].get("counts", {})}
    atomicio.atomic_write_json(run_dir / "run.json", manifest)
    return {"csv": str(csv_path), "xlsx": str(xlsx_path), "html": str(html_path)}


def run(args: argparse.Namespace) -> int:
    print(json.dumps(render_all(Path(args.run_dir)), ensure_ascii=False))
    return 0
