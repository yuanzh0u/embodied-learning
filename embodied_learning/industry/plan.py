"""Run birth certificate and source plan for an industry-intel run."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

from embodied_learning import atomicio
from embodied_learning.config import INDUSTRY_PLAN_LIMITS, INDUSTRY_PROFILES, INDUSTRY_SECONDARY_TARGETS
from embodied_learning.industry.sources import SOURCE_SPECS
from embodied_learning.industry.taxonomy import DEFAULT_INDUSTRY_TERMS, CHAIN_SEGMENTS

_SLUG_RE = re.compile(r"[^0-9A-Za-z一-鿿]+")


def slugify(topic: str) -> str:
    slug = _SLUG_RE.sub("-", topic.strip()).strip("-")
    return slug[:60] or "industry"


def run_folder_name(topic: str, date: str) -> str:
    return f"industry-research-{slugify(topic)}-{date.replace('-', '')}"


def init_run(
    topic: str,
    kb_root: Path,
    *,
    profile: str = "rapid",
    run_dir: Path | None = None,
    date: str | None = None,
) -> Path:
    if profile not in INDUSTRY_PROFILES:
        raise ValueError(f"unknown profile: {profile} (choose from {sorted(INDUSTRY_PROFILES)})")
    today = date or dt.date.today().isoformat()
    kb_root = Path(kb_root).expanduser()
    explicit_run_dir = run_dir is not None
    if run_dir is None:
        run_dir = kb_root / "work" / run_folder_name(topic, today)
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = run_dir / "run.json"
    if manifest_path.exists():
        return run_dir
    year = today[:4]
    run_id = run_dir.name if explicit_run_dir else run_folder_name(topic, today)
    manifest = {
        "schema": "industry-intel/v1",
        "id": run_id,
        "topic": topic,
        "profile": profile,
        "knowledge_id": "IND-EMBODIED",
        "id_prefix": f"IR-IND-{year}",
        "date": today,
        "status": "in-progress",
        "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kb_root": str(kb_root),
        "counts": {"companies": 0, "links": 0, "records": 0, "facts": 0},
        "files": {
            "source_plan": "source-plan.json",
            "source_records": "source-records.jsonl",
            "source_status": "source-status.json",
            "companies": "companies.jsonl",
            "facts": "facts.jsonl",
            "coverage_report": "coverage-report.json",
            "conflicts": "conflicts.json",
        },
        "outputs": ["report.html", "deliverables.xlsx", "companies.csv", "industry-report.md"],
    }
    atomicio.atomic_write_json(manifest_path, manifest)
    return run_dir


def build_source_plan(
    topic: str,
    *,
    profile: str = "rapid",
    terms: list[str] | None = None,
    seed_companies: list[dict[str, Any]] | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    base_terms = list(terms or DEFAULT_INDUSTRY_TERMS)
    per_family_limit = limit if limit else INDUSTRY_PLAN_LIMITS[profile]
    sources: dict[str, Any] = {}
    for family, spec in SOURCE_SPECS.items():
        sources[family] = {
            "tier": spec.tier,
            "label": spec.label,
            "limit": per_family_limit,
            "query": {
                "terms": base_terms[:spec.term_cap],
                "segment_hints": list(CHAIN_SEGMENTS)[:6],
                "geography_hints": ["China", "United States", "Japan", "South Korea", "Germany"],
                "limit": per_family_limit,
                "round_index": 1,
                "seed_urls": [],
                "seed_companies": [c.get("name") for c in (seed_companies or [])][:50],
            },
        }
    return {
        "topic": topic,
        "profile": profile,
        "terms": base_terms,
        "seed_companies": list(seed_companies or []),
        "coverage_targets": {
            **INDUSTRY_PROFILES[profile],
            **INDUSTRY_SECONDARY_TARGETS[profile],
        },
        "sources": sources,
    }


def write_source_plan(
    run_dir: Path,
    *,
    terms: list[str] | None = None,
    seed_companies: list[dict[str, Any]] | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    manifest_path = run_dir / "run.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"{run_dir}: run.json missing (run init first)")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    plan = build_source_plan(
        str(manifest.get("topic") or ""),
        profile=str(manifest.get("profile") or "rapid"),
        terms=terms,
        seed_companies=seed_companies,
        limit=limit,
    )
    atomicio.atomic_write_json(run_dir / "source-plan.json", plan)
    return plan


def run(args: argparse.Namespace) -> int:
    command = getattr(args, "intel_command", "")
    if command == "init":
        kb_root = Path(args.kb_root).expanduser() if getattr(args, "kb_root", None) else Path.cwd()
        run_dir = init_run(
            args.topic, kb_root, profile=args.profile,
            run_dir=Path(args.run_dir) if getattr(args, "run_dir", None) else None,
        )
        print(str(run_dir))
        return 0
    if command == "plan":
        seeds = None
        seed_file = getattr(args, "seed_file", None)
        if seed_file:
            raw = json.loads(Path(seed_file).read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw = raw.get("companies") or []
            seeds = [c for c in raw if isinstance(c, dict) and str(c.get("name") or "").strip()]
        run_dir = Path(args.run_dir)
        plan = write_source_plan(
            run_dir,
            terms=list(args.term or []) or None,
            seed_companies=seeds,
            limit=getattr(args, "limit", None),
        )
        (run_dir / ".stages").mkdir(parents=True, exist_ok=True)
        atomicio.atomic_write_text(run_dir / ".stages" / "plan.done", "explicit-plan\n")
        print(json.dumps({"families": len(plan["sources"]), "terms": len(plan["terms"]),
                          "seeds": len(plan.get("seed_companies") or [])}, ensure_ascii=False))
        return 0
    raise ValueError(f"unsupported plan command: {command}")
