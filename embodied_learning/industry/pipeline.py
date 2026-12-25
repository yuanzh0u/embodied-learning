"""Mechanical stage driver for an industry-intel run (idempotent, resumable)."""

from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path
from typing import Any

from embodied_learning import atomicio, locks
from embodied_learning.industry import audit, collect, coverage, deliver, discover, facts, index, packet, plan, registry, wechat
from embodied_learning.industry.runfiles import read_json, record_stage, utc_now


def _stage_done(run_dir: Path, stage: str) -> bool:
    return (run_dir / ".stages" / f"{stage}.done").exists()


def _mark_done(run_dir: Path, stage: str, detail: dict[str, Any] | None = None) -> None:
    marker = run_dir / ".stages" / f"{stage}.done"
    payload = {"stage": stage, "finished_at": utc_now(), "detail": detail or {}}
    atomicio.atomic_write_json(marker, payload)


def stage_plan(run_dir: Path, *, force: bool = False) -> dict[str, Any]:
    if not force and (run_dir / "source-plan.json").exists():
        if not _stage_done(run_dir, "plan"):
            _mark_done(run_dir, "plan", {"preserved": True})
        return {"skipped": True, "preserved": True}
    source_plan = plan.write_source_plan(run_dir)
    detail = {"families": len(source_plan["sources"])}
    _mark_done(run_dir, "plan", detail)
    record_stage(run_dir, "plan", True, detail)
    return detail


def stage_discover(run_dir: Path, *, force: bool = False) -> dict[str, Any]:
    if _stage_done(run_dir, "discover") and not force:
        return {"skipped": True}
    detail = discover.discover(run_dir)
    record_stage(run_dir, "discover", True, detail)
    return detail


def stage_collect(run_dir: Path, *, force: bool = False, families: list[str] | None = None) -> dict[str, Any]:
    if families:
        summary = collect.collect_all(run_dir, families=families, force=force)
        record_stage(run_dir, "collect", True, summary)
        return summary
    if _stage_done(run_dir, "collect") and not force:
        return {"skipped": True}
    summary = collect.collect_all(run_dir, force=force)
    _mark_done(run_dir, "collect", summary)
    record_stage(run_dir, "collect", True, summary)
    return summary


def stage_wechat_media(run_dir: Path, *, force: bool = False, kb_root: Path | None = None) -> dict[str, Any]:
    if _stage_done(run_dir, "wechat_media") and not force:
        return {"skipped": True}
    detail = wechat.collect_wechat_media(run_dir, kb_root=kb_root)
    record_stage(run_dir, "wechat_media", True, detail)
    return detail


def stage_registry(run_dir: Path, *, force: bool = False) -> dict[str, Any]:
    if _stage_done(run_dir, "registry") and not force:
        return {"skipped": True}
    entities, suspects = registry.write_registry(run_dir)
    detail = {"companies": len(entities), "suspects": len(suspects)}
    _mark_done(run_dir, "registry", detail)
    record_stage(run_dir, "registry", True, detail)
    return detail


def stage_index(run_dir: Path, *, force: bool = False, limit: int | None = None) -> dict[str, Any]:
    if _stage_done(run_dir, "index") and not force:
        return {"skipped": True}
    detail = index.index_companies(run_dir, limit=limit)
    record_stage(run_dir, "index", True, detail)
    return detail


def stage_facts(run_dir: Path, *, force: bool = False, use_agent: bool = False) -> dict[str, Any]:
    if _stage_done(run_dir, "facts") and not force:
        return {"skipped": True}
    entities = registry.load_entities(run_dir)
    events, conflicts, rejected = facts.extract_facts(run_dir, entities, use_agent=use_agent)
    detail = {"facts": len(events), "conflicts": len(conflicts), "rejected": len(rejected)}
    _mark_done(run_dir, "facts", detail)
    record_stage(run_dir, "facts", True, detail)
    return detail


def stage_coverage(run_dir: Path, *, force: bool = False) -> dict[str, Any]:
    report = coverage.compute_coverage(run_dir)
    detail = {"passed": report["passed"], "gaps": report["gaps"]}
    _mark_done(run_dir, "coverage", detail)
    record_stage(run_dir, "coverage", bool(report["passed"]), detail)
    return detail


def stage_packet(run_dir: Path, *, force: bool = False) -> dict[str, Any]:
    if _stage_done(run_dir, "packet") and not force:
        return {"skipped": True}
    detail = packet.write_briefs(run_dir)
    _mark_done(run_dir, "packet", detail)
    record_stage(run_dir, "packet", True, detail)
    return detail


def stage_render(run_dir: Path, *, force: bool = False) -> dict[str, Any]:
    detail = deliver.render_all(run_dir)
    _mark_done(run_dir, "render", detail)
    record_stage(run_dir, "render", True, detail)
    return detail


def run_pipeline(run_dir: Path, *, force: bool = False, use_agent: bool = False) -> dict[str, Any]:
    run_dir = Path(run_dir)
    results: dict[str, Any] = {}
    steps = [
        ("plan", lambda: stage_plan(run_dir, force=force)),
        ("discover", lambda: stage_discover(run_dir, force=force)),
        ("collect", lambda: stage_collect(run_dir, force=force)),
        ("wechat_media", lambda: stage_wechat_media(run_dir, force=force)),
        ("registry", lambda: stage_registry(run_dir, force=force)),
        ("index", lambda: stage_index(run_dir, force=force)),
        ("facts", lambda: stage_facts(run_dir, force=force, use_agent=use_agent)),
        ("coverage", lambda: stage_coverage(run_dir, force=force)),
        ("packet", lambda: stage_packet(run_dir, force=force)),
        ("render", lambda: stage_render(run_dir, force=force)),
    ]
    for name, fn in steps:
        started = time.time()
        results[name] = fn()
        results[name]["seconds"] = round(time.time() - started, 2)
    return results


def finalize_run(run_dir: Path, kb_root: Path | None = None) -> dict[str, Any]:
    run_dir = Path(run_dir)
    manifest_path = run_dir / "run.json"
    manifest = read_json(manifest_path, {})
    if not isinstance(manifest, dict):
        raise ValueError(f"{manifest_path}: unreadable")
    kb = Path(kb_root).expanduser() if kb_root else Path(str(manifest.get("kb_root") or run_dir.parent.parent)).expanduser()
    evidence_dir = kb / "evidence" / str(manifest.get("id") or run_dir.name)
    evidence_dir.parent.mkdir(parents=True, exist_ok=True)
    # Copy evidence + deliverables (not .stages or raw snapshots beyond what facts point to).
    evidence_dir.mkdir(parents=True, exist_ok=True)
    for item in run_dir.iterdir():
        if item.name in {".stages", ".launch", "snapshots"}:
            continue
        if item.is_file():
            shutil.copy2(item, evidence_dir / item.name)
    snapshots_src = run_dir / "snapshots"
    if snapshots_src.is_dir():
        shutil.copytree(snapshots_src, evidence_dir / "snapshots", dirs_exist_ok=True)

    manifest["status"] = "settled"
    manifest["settled_at"] = utc_now()
    manifest["evidence_dir"] = str(evidence_dir)
    atomicio.atomic_write_json(manifest_path, manifest)
    atomicio.atomic_write_json(evidence_dir / "run.json", manifest)

    catalog_path = kb / "knowledge" / "industry-research-catalog.md"
    with locks.kb_lock(kb, "industry-catalog"):
        _append_catalog_row(catalog_path, manifest)
    return {"evidence_dir": str(evidence_dir), "status": "settled"}


def _append_catalog_row(catalog_path: Path, manifest: dict[str, Any]) -> None:
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    run_id = str(manifest.get("id") or "")
    header = (
        "# 产业调研成果目录\n\n"
        "| ID | 主题 | profile | 公司 | 链接 | 事实 | 状态 | 入口 |\n"
        "|---|---|---|---:|---:|---:|---|---|\n"
    )
    existing = catalog_path.read_text(encoding="utf-8") if catalog_path.exists() else header
    counts = manifest.get("counts") if isinstance(manifest.get("counts"), dict) else {}
    row = (
        f"| {run_id} | {manifest.get('topic', '')} | {manifest.get('profile', '')} | "
        f"{counts.get('companies', 0)} | {counts.get('links', 0)} | {counts.get('facts', 0)} | "
        f"{manifest.get('status', '')} | [report.html](../evidence/{run_id}/report.html) · "
        f"[industry-report.md](../evidence/{run_id}/industry-report.md) |"
    )
    lines = existing.splitlines()
    prefix = f"| {run_id} |"
    for index, line in enumerate(lines):
        if line.startswith(prefix):
            lines[index] = row
            atomicio.atomic_write_text(catalog_path, "\n".join(lines) + "\n")
            return
    atomicio.atomic_write_text(catalog_path, existing.rstrip("\n") + "\n" + row + "\n")


def status_digest(run_dir: Path) -> dict[str, Any]:
    run_dir = Path(run_dir)
    manifest = read_json(run_dir / "run.json", {})
    coverage_report = read_json(run_dir / "coverage-report.json", {})
    statuses = read_json(run_dir / "source-status.json", {})
    companies = [line for line in (run_dir / "companies.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()] if (run_dir / "companies.jsonl").exists() else []
    fact_rows = [line for line in (run_dir / "facts.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()] if (run_dir / "facts.jsonl").exists() else []
    return {
        "id": manifest.get("id"),
        "topic": manifest.get("topic"),
        "profile": manifest.get("profile"),
        "status": manifest.get("status"),
        "stages": manifest.get("stages") or {},
        "counts": manifest.get("counts") or {},
        "companies_lines": len(companies),
        "facts_lines": len(fact_rows),
        "coverage": {
            "passed": coverage_report.get("passed"),
            "checks": coverage_report.get("checks") or [],
            "gaps": coverage_report.get("gaps") or [],
        },
        "sources": {
            family: (entry.get("status") if isinstance(entry, dict) else "missing")
            for family, entry in (statuses.items() if isinstance(statuses, dict) else [])
        },
        "outputs": [name for name in ("report.html", "deliverables.xlsx", "companies.csv", "industry-report.md") if (run_dir / name).exists()],
    }


def run(args: argparse.Namespace) -> int:
    command = getattr(args, "intel_command", "")
    run_dir = Path(args.run_dir)
    if command == "pipeline":
        result = run_pipeline(
            run_dir,
            force=bool(getattr(args, "force", False)),
            use_agent=bool(getattr(args, "agent_extract", False)),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if command == "status":
        print(json.dumps(status_digest(run_dir), ensure_ascii=False, indent=2))
        return 0
    if command == "finalize":
        kb = Path(args.kb_root).expanduser() if getattr(args, "kb_root", None) else None
        result = finalize_run(run_dir, kb)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    raise ValueError(f"unsupported pipeline command: {command}")
