"""Gates for an industry-intel run: bundle completeness, fact provenance,
report citation audit, and coverage sanity."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from embodied_learning.config import (
    INDUSTRY_CONFIDENCE, INDUSTRY_FACT_STATUSES, INDUSTRY_NUMERIC_FACT_TYPES,
    INDUSTRY_SOURCE_FAMILIES, INDUSTRY_SOURCE_STATUSES,
)
from embodied_learning.industry.facts import quote_locatable, snapshot_text
from embodied_learning.industry.runfiles import read_json, read_jsonl
from embodied_learning.industry.sources import SOURCE_SPECS
from embodied_learning.industry.taxonomy import FACT_TYPES
from embodied_learning.knowledge.claim_support import normalize

_REQUIRED_FILES = (
    "source-plan.json", "source-records.jsonl", "source-status.json",
    "companies.jsonl", "facts.jsonl", "coverage-report.json",
    "report.html", "deliverables.xlsx", "companies.csv", "industry-report.md",
)
_EVENT_LINK_RE = re.compile(r"\[(IR-[A-Za-z0-9\-]+)\]\(facts\.jsonl#(IR-[A-Za-z0-9\-]+)\)")
_NUMBER_RE = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:%|万|亿|百万|千万|美元|元|million|billion|USD|CNY|RMB|台|套|人|家|笔|轮|倍)",
    re.IGNORECASE,
)


def check_bundle(run_dir: Path, *, pre_settle: bool = False) -> list[str]:
    run_dir = Path(run_dir)
    problems: list[str] = []
    manifest_path = run_dir / "run.json"
    if not manifest_path.exists():
        return [f"run.json missing in {run_dir}"]
    manifest = read_json(manifest_path, {})
    if not isinstance(manifest, dict):
        return ["run.json is not an object"]
    if not pre_settle and manifest.get("status") != "settled":
        problems.append(f"run not settled (status={manifest.get('status')!r})")
    for key in ("topic", "profile", "id", "files"):
        if key not in manifest:
            problems.append(f"run.json missing required field: {key}")
    for name in _REQUIRED_FILES:
        if not (run_dir / name).exists():
            problems.append(f"missing deliverable/evidence file: {name}")

    statuses = read_json(run_dir / "source-status.json", {})
    if not isinstance(statuses, dict) or len(statuses) != INDUSTRY_SOURCE_FAMILIES:
        problems.append(
            f"source-status.json must cover {INDUSTRY_SOURCE_FAMILIES} families, got "
            f"{len(statuses) if isinstance(statuses, dict) else 0}"
        )
    if isinstance(statuses, dict):
        for family, entry in statuses.items():
            if family not in SOURCE_SPECS:
                problems.append(f"unknown source family in status: {family}")
            if not isinstance(entry, dict):
                problems.append(f"source status for {family} is not an object")
                continue
            status = str(entry.get("status") or "")
            if status not in INDUSTRY_SOURCE_STATUSES:
                problems.append(f"invalid source status for {family}: {status}")
            if status != "ok" and not str(entry.get("reason") or "").strip():
                problems.append(f"non-ok source {family} has no reason")

    records = read_jsonl(run_dir / "source-records.jsonl")
    sha_cache: dict[str, str] = {}
    missing_reported: set[str] = set()
    for rec in records:
        rel = str(rec.get("snapshot_path") or "")
        sha = str(rec.get("snapshot_sha256") or "")
        path = run_dir / rel if rel else None
        if not rel or path is None or not path.exists():
            if rel not in missing_reported:
                missing_reported.add(rel)
                problems.append(f"record {rec.get('source_id')}: snapshot missing ({rel})")
            continue
        if rel not in sha_cache:
            sha_cache[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        if sha_cache[rel] != sha:
            problems.append(f"record {rec.get('source_id')}: snapshot sha mismatch")

    companies = read_jsonl(run_dir / "companies.jsonl")
    facts = read_jsonl(run_dir / "facts.jsonl")
    coverage = read_json(run_dir / "coverage-report.json", {})
    counts = manifest.get("counts") if isinstance(manifest.get("counts"), dict) else {}
    if int(counts.get("companies") or 0) != len(companies):
        problems.append(f"run.json counts.companies={counts.get('companies')} != {len(companies)}")
    if int(counts.get("facts") or 0) != len(facts):
        problems.append(f"run.json counts.facts={counts.get('facts')} != {len(facts)}")
    links = {str(r.get("url") or "") for r in records if r.get("url")}
    if int(counts.get("links") or 0) != len(links):
        problems.append(f"run.json counts.links={counts.get('links')} != {len(links)}")
    if isinstance(coverage, dict) and coverage.get("counts"):
        if int(coverage["counts"].get("companies") or 0) != len(companies):
            problems.append("coverage-report companies count drift")
        if int(coverage["counts"].get("facts") or 0) != len(facts):
            problems.append("coverage-report facts count drift")

    report = run_dir / "industry-report.md"
    if report.exists() and not report.read_text(encoding="utf-8").strip():
        problems.append("industry-report.md is empty")
    return problems


def audit_facts(run_dir: Path) -> list[str]:
    run_dir = Path(run_dir)
    problems: list[str] = []
    records = {str(r.get("source_id") or ""): r for r in read_jsonl(run_dir / "source-records.jsonl")}
    companies = {str(c.get("company_id") or "") for c in read_jsonl(run_dir / "companies.jsonl")}
    seen_ids: set[str] = set()
    snapshot_cache: dict[str, str] = {}
    normalized_cache: dict[str, str] = {}
    for fact in read_jsonl(run_dir / "facts.jsonl"):
        eid = str(fact.get("event_id") or "")
        if not eid:
            problems.append("fact event missing event_id")
            continue
        if eid in seen_ids:
            problems.append(f"duplicate event_id: {eid}")
        seen_ids.add(eid)
        status = str(fact.get("fact_status") or "")
        if status not in INDUSTRY_FACT_STATUSES:
            problems.append(f"{eid}: invalid fact_status {status!r}")
        if str(fact.get("entity_id") or "") not in companies:
            problems.append(f"{eid}: unknown entity_id {fact.get('entity_id')!r}")
        if str(fact.get("fact_type") or "") not in FACT_TYPES:
            problems.append(f"{eid}: unknown fact_type {fact.get('fact_type')!r}")
        confidence = str(fact.get("confidence") or "")
        if confidence not in INDUSTRY_CONFIDENCE:
            problems.append(f"{eid}: invalid confidence {confidence!r}")
        if status == "rejected":
            continue
        if confidence == "inference":
            derivation = fact.get("derivation") if isinstance(fact.get("derivation"), dict) else {}
            if not derivation.get("input_event_ids") or not derivation.get("algorithm"):
                problems.append(f"{eid}: inference fact missing derivation")
            continue
        tier = str(fact.get("source_tier") or "")
        if tier not in {"A", "B", "C"}:
            problems.append(f"{eid}: accepted fact has invalid source tier {tier!r}")
        if tier == "D":
            problems.append(f"{eid}: tier D cannot support an accepted fact")
        if str(fact.get("fact_type") or "") in INDUSTRY_NUMERIC_FACT_TYPES and tier not in {"A", "B"}:
            problems.append(f"{eid}: numeric fact requires tier A/B, got {tier!r}")
        source_id = str(fact.get("source_id") or "")
        record = records.get(source_id)
        if record is None:
            problems.append(f"{eid}: source_id {source_id!r} not in source-records")
            continue
        for key in ("source_url", "locator", "quote", "snapshot_path", "snapshot_sha256", "retrieved_at"):
            if not str(fact.get(key) or "").strip():
                problems.append(f"{eid}: missing {key}")
        if source_id not in snapshot_cache:
            snapshot_cache[source_id] = snapshot_text(run_dir, record)
        if source_id not in normalized_cache:
            normalized_cache[source_id] = normalize(snapshot_cache[source_id])
        if not quote_locatable(str(fact.get("quote") or ""), snapshot_cache[source_id],
                               normalized_text=normalized_cache[source_id]):
            problems.append(f"{eid}: quote not locatable in snapshot")
    conflicts = read_json(run_dir / "conflicts.json", [])
    if isinstance(conflicts, list):
        for group in conflicts:
            if not isinstance(group, dict) or not group.get("conflict_group") or len(group.get("values") or []) < 2:
                problems.append("malformed conflict group")
    return problems


def audit_report(run_dir: Path) -> list[str]:
    run_dir = Path(run_dir)
    problems: list[str] = []
    report_path = run_dir / "industry-report.md"
    if not report_path.exists():
        return ["industry-report.md missing"]
    text = report_path.read_text(encoding="utf-8")
    facts = {str(f.get("event_id") or ""): f for f in read_jsonl(run_dir / "facts.jsonl")}
    companies = {str(c.get("canonical_name") or "").casefold() for c in read_jsonl(run_dir / "companies.jsonl")}
    links = _EVENT_LINK_RE.findall(text)
    if not links:
        problems.append("report has no event-ID links")
    for label, target in links:
        if label != target:
            problems.append(f"event link label/target mismatch: [{label}](...{target})")
        if target not in facts:
            problems.append(f"dead event link: {target}")
    linked_ids = {target for _, target in links}
    # Paragraphs (headings excluded) containing numbers must carry at least one link.
    for block in re.split(r"\n\s*\n", text):
        stripped = block.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("|"):
            continue
        if stripped.startswith("- [") and "](facts.jsonl#" in stripped:
            continue
        if _NUMBER_RE.search(stripped) and not _EVENT_LINK_RE.search(stripped):
            problems.append(f"numeric claim without event link: {stripped[:80]}")
    # Every linked event's entity should be mentioned somewhere in the report.
    text_cf = text.casefold()
    for event_id in sorted(linked_ids):
        fact = facts.get(event_id) or {}
        name = str(fact.get("entity_name") or "")
        if name and name.casefold() not in text_cf and name.casefold() not in companies:
            problems.append(f"linked event {event_id} entity not found: {name}")
    return problems


def run(args: argparse.Namespace) -> int:
    command = getattr(args, "intel_command", "")
    run_dir = Path(args.run_dir)
    if command == "check-bundle":
        problems = check_bundle(run_dir, pre_settle=bool(getattr(args, "pre_settle", False)))
    elif command == "audit-facts":
        problems = audit_facts(run_dir)
    elif command == "audit-report":
        problems = audit_report(run_dir)
    else:
        raise ValueError(f"unsupported audit command: {command}")
    if problems:
        print(json.dumps({"ok": False, "problems": problems[:50], "total": len(problems)},
                         ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({"ok": True, "problems": []}, ensure_ascii=False))
    return 0
