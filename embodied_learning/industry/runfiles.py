"""Shared JSON/run-directory helpers for the industry-intel pipeline."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from embodied_learning import atomicio, locks
from embodied_learning.utils.layout import infer_kb_root


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def write_jsonl(path: Path, rows: list[Any]) -> None:
    text = "".join(
        json.dumps(row.to_dict() if hasattr(row, "to_dict") else row, ensure_ascii=False) + "\n"
        for row in rows
    )
    atomicio.atomic_write_text(path, text)


def kb_root_for(run_dir: Path) -> Path:
    """Owning KB root for a run: manifest first, then the work/ layout rule."""
    resolved = Path(run_dir).expanduser().resolve()
    manifest = read_json(resolved / "run.json", {})
    if isinstance(manifest, dict) and manifest.get("kb_root"):
        return Path(str(manifest["kb_root"])).expanduser()
    return infer_kb_root(resolved) or resolved


def record_stage(run_dir: Path, stage: str, ok: bool, detail: dict[str, Any]) -> None:
    manifest_path = Path(run_dir) / "run.json"
    manifest = read_json(manifest_path, {})
    if not isinstance(manifest, dict):
        return
    stages = manifest.get("stages") if isinstance(manifest.get("stages"), dict) else {}
    stages[stage] = {"ok": ok, "at": utc_now(), **detail}
    manifest["stages"] = stages
    atomicio.atomic_write_json(manifest_path, manifest)


def update_source_status(
    run_dir: Path,
    records: list[dict[str, Any]],
    *,
    family: str | None = None,
    families: list[str] | None = None,
    mark_ok: bool = False,
) -> None:
    """Recompute per-family record/link counts in source-status.json."""
    path = Path(run_dir) / "source-status.json"
    statuses = read_json(path, {})
    if not isinstance(statuses, dict):
        statuses = {}
    wanted = list(families or [])
    if family:
        wanted.append(family)
    if wanted:
        from embodied_learning.industry.sources import spec_for

        for fam in wanted:
            if fam not in statuses:
                statuses[fam] = {
                    "family": fam,
                    "status": "ok" if family and fam == family else "not_attempted",
                    "tier": spec_for(fam).tier,
                }
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in records:
        grouped.setdefault(str(row.get("family") or ""), []).append(row)
    for fam, entry in statuses.items():
        if not isinstance(entry, dict):
            continue
        fam_records = grouped.get(fam, [])
        entry["records"] = len(fam_records)
        entry["links"] = len({str(r.get("url") or "") for r in fam_records if r.get("url")})
        if mark_ok and entry.get("status") in {"not_attempted", "unreachable", ""} and fam_records:
            entry["status"] = "ok"
    atomicio.atomic_write_json(path, statuses)


def persist_media_to_kb(
    kb_root: Path,
    *,
    subdir: str,
    lock_name: str,
    url: str,
    sha: str,
    markdown: str,
    meta: dict[str, Any],
) -> bool:
    """Store canonical Markdown in <kb>/media/<subdir> and index a new URL."""
    media_dir = Path(kb_root) / "media" / subdir
    index_path = media_dir / "index.jsonl"
    with locks.kb_lock(Path(kb_root), lock_name):
        rows = read_jsonl(index_path)
        if any(str(r.get("url") or "") == url for r in rows):
            return False
        target = media_dir / f"{sha}.md"
        if not target.exists():
            atomicio.atomic_write_text(target, markdown)
        rows.append({"url": url, "sha256": sha, "file": f"media/{subdir}/{sha}.md", **meta})
        write_jsonl(index_path, rows)
    return True
