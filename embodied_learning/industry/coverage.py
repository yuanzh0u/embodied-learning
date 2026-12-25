"""Coverage report: source families × companies × geography × chain segment ×
fact types, with explicit gaps and profile floors."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from embodied_learning import atomicio
from embodied_learning.config import (
    INDUSTRY_PROFILES, INDUSTRY_SECONDARY_TARGETS, INDUSTRY_SOURCE_FAMILIES,
)
from embodied_learning.industry.runfiles import read_json, read_jsonl
from embodied_learning.industry.sources import SOURCE_SPECS
from embodied_learning.industry.taxonomy import SEGMENT_LABELS


def compute_coverage(run_dir: Path, *, write: bool = True) -> dict[str, Any]:
    run_dir = Path(run_dir)
    manifest = read_json(run_dir / "run.json", {})
    plan = read_json(run_dir / "source-plan.json", {})
    profile = str(manifest.get("profile") or plan.get("profile") or "rapid")
    targets = plan.get("coverage_targets") if isinstance(plan.get("coverage_targets"), dict) else {}
    base = dict(INDUSTRY_PROFILES.get(profile) or INDUSTRY_PROFILES["rapid"])
    secondary = dict(INDUSTRY_SECONDARY_TARGETS.get(profile) or INDUSTRY_SECONDARY_TARGETS["rapid"])
    targets = {**base, **secondary, **targets}

    statuses = read_json(run_dir / "source-status.json", {})
    if not isinstance(statuses, dict):
        statuses = {}
    records = read_jsonl(run_dir / "source-records.jsonl")
    companies = read_jsonl(run_dir / "companies.jsonl")
    facts = read_jsonl(run_dir / "facts.jsonl")

    links = {str(r.get("url") or "") for r in records if r.get("url")}
    countries = Counter(str(c.get("country") or "").strip() for c in companies if str(c.get("country") or "").strip())
    segments = Counter()
    for company in companies:
        for seg in company.get("chain_segments") or []:
            segments[str(seg)] += 1
    fact_types = Counter(str(f.get("fact_type") or "") for f in facts if f.get("fact_type"))
    source_rows = []
    gaps: list[str] = []
    attempted = 0
    for family in SOURCE_SPECS:
        entry = statuses.get(family) if isinstance(statuses.get(family), dict) else {}
        status = str(entry.get("status") or "not_attempted")
        if status != "not_attempted":
            attempted += 1
        if status not in {"ok", "partial"}:
            gaps.append(f"source:{family}:{status}")
        source_rows.append({
            "family": family,
            "tier": str(entry.get("tier") or SOURCE_SPECS[family].tier),
            "status": status,
            "reason": str(entry.get("reason") or ""),
            "records": int(entry.get("records") or 0),
            "links": int(entry.get("links") or 0),
            "fallback": str(entry.get("fallback") or ""),
        })

    def _check(name: str, covered: int, target: int) -> dict[str, Any]:
        return {"name": name, "covered": covered, "target": target, "passed": covered >= target}

    delivering = sum(1 for r in source_rows if r["status"] in {"ok", "partial"})
    checks = [
        _check("companies", len(companies), int(targets.get("companies") or 0)),
        _check("links", len(links), int(targets.get("links") or 0)),
        _check("sources_attempted", attempted, INDUSTRY_SOURCE_FAMILIES),
        _check("sources_delivering", delivering,
               int(targets.get("sources_delivering") or INDUSTRY_SOURCE_FAMILIES)),
        _check("geographies", len(countries), int(targets.get("geographies") or 0)),
        _check("segments", len(segments), int(targets.get("segments") or 0)),
        _check("fact_types", len(fact_types), int(targets.get("fact_types") or 0)),
    ]
    missing_segments = [key for key in SEGMENT_LABELS if key not in segments]
    conflicts = read_json(run_dir / "conflicts.json", [])
    report = {
        "profile": profile,
        "targets": targets,
        "counts": {
            "companies": len(companies),
            "links": len(links),
            "records": len(records),
            "facts": len(facts),
            "conflicts": read_json(run_dir / "conflicts.json", []).__len__()
            if isinstance(read_json(run_dir / "conflicts.json", []), list) else 0,
        },
        "sources": source_rows,
        "geographies": dict(sorted(countries.items(), key=lambda kv: (-kv[1], kv[0]))),
        "segments": dict(sorted(segments.items(), key=lambda kv: (-kv[1], kv[0]))),
        "missing_segments": missing_segments,
        "fact_types": dict(sorted(fact_types.items(), key=lambda kv: (-kv[1], kv[0]))),
        "checks": checks,
        "gaps": gaps,
        "passed": all(check["passed"] for check in checks),
    }
    if write:
        atomicio.atomic_write_json(run_dir / "coverage-report.json", report)
    return report


def run(args: argparse.Namespace) -> int:
    report = compute_coverage(Path(args.run_dir))
    print(json.dumps({
        "passed": report["passed"],
        "checks": report["checks"],
        "gaps": report["gaps"][:20],
    }, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1
