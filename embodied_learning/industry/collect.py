"""Collection stage: run the 18 adapters, persist snapshots and explicit
per-family status, and extract company candidates.

Idempotent and resumable: a family with a done marker is skipped unless
explicitly selected or forced; snapshots are content-addressed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from embodied_learning import atomicio, ratelimit
from concurrent.futures import ThreadPoolExecutor

from embodied_learning.config import (
    INDUSTRY_COLLECT_RETRIES,
    INDUSTRY_COLLECT_TIMEOUT_S,
    INDUSTRY_COLLECT_WORKERS,
    INDUSTRY_SNAPSHOT_MAX_BYTES,
    INDUSTRY_WEB_AGENT_TIMEOUT_S,
)
from embodied_learning.harness import claude, prompt
from embodied_learning.industry import tools
from embodied_learning.industry.adapters.http_source import FetchError
from embodied_learning.industry.models import CollectQuery, SourceRecord
from embodied_learning.industry.runfiles import kb_root_for, read_json, read_jsonl, utc_now, write_jsonl
from embodied_learning.industry.sources import (
    SOURCE_SPECS, CollectContext, CollectResult, adapter_for, query_for_family,
)

_DEFAULT_UA = "Mozilla/5.0 (compatible; embodied-learning-industry-intel/0.1)"


def http_fetch_bytes(url: str, group: str, headers: dict[str, str] | None, timeout_s: float) -> bytes:
    merged = {"User-Agent": _DEFAULT_UA, "Accept": "*/*", "Accept-Encoding": "identity"}
    merged.update(headers or {})
    last_exc: Exception | None = None
    for attempt in range(1, 1 + INDUSTRY_COLLECT_RETRIES):
        request = urllib.request.Request(url, headers=merged)
        try:
            with ratelimit.gated_urlopen(request, group=group, timeout=timeout_s) as response:
                return response.read(INDUSTRY_SNAPSHOT_MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in {401, 403, 451, 429}:
                raise FetchError("blocked", f"HTTP {exc.code}") from exc
            if attempt < INDUSTRY_COLLECT_RETRIES:
                time.sleep(0.5 * attempt)
                continue
            raise FetchError("unreachable", f"HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < INDUSTRY_COLLECT_RETRIES:
                time.sleep(0.5 * attempt)
                continue
            raise FetchError("unreachable", str(exc)) from exc
    raise FetchError("unreachable", str(last_exc or "request failed"))


def build_context(
    run_dir: Path,
    *,
    fetch_text_fn: Callable[[str, str, dict[str, str] | None], str] | None = None,
    fetch_json_fn: Callable[[str, str, dict[str, str] | None], Any] | None = None,
    agent_search_fn: Callable[[str, str, int], list[dict[str, Any]]] | None = None,
) -> CollectContext:
    run_dir = Path(run_dir)
    snapshot_dir = run_dir / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    kb_root = kb_root_for(run_dir)

    def default_fetch_text(url: str, group: str, headers: dict[str, str] | None) -> str:
        data = http_fetch_bytes(url, group, headers, INDUSTRY_COLLECT_TIMEOUT_S)
        return data[:_max_bytes()].decode("utf-8", errors="replace")

    def default_fetch_json(url: str, group: str, headers: dict[str, str] | None) -> Any:
        merged = {"Accept": "application/json"}
        merged.update(headers or {})
        data = http_fetch_bytes(url, group, merged, INDUSTRY_COLLECT_TIMEOUT_S)
        return json.loads(data[:_max_bytes()].decode("utf-8", errors="replace"))

    def default_fetch_page(url: str, group: str, headers: dict[str, str] | None) -> tuple[str, str]:
        try:
            return default_fetch_text(url, group, headers), "direct"
        except FetchError:
            if not tools.available():
                raise
            fetched = tools.fetch(url)
            content = fetched.get("content") or ""
            if not content.strip():
                raise FetchError("unreachable", "tool_fetch_empty")
            return content, "dmx-tool-fetch"

    def default_agent_search(query_text: str, family: str, limit: int) -> list[dict[str, Any]]:
        if tools.available():
            try:
                results = tools.search(query_text, limit, need_content=False)
                if results:
                    return results
            except Exception:  # noqa: BLE001 - fall through to the agent channel
                pass
        text = claude.complete(
            prompt.build_industry_web_research_prompt(query_text, family, limit),
            timeout_s=INDUSTRY_WEB_AGENT_TIMEOUT_S,
            allowed_tools="WebSearch,WebFetch",
            cwd=str(kb_root),
            label=f"industry-web-{family}",
        ).stdout
        return prompt.read_industry_web_output(text)

    def save_snapshot(text: str, ext: str, meta: dict[str, Any]) -> tuple[str, str]:
        raw = text.encode("utf-8", errors="replace")
        if len(raw) > INDUSTRY_SNAPSHOT_MAX_BYTES:
            raw = raw[:INDUSTRY_SNAPSHOT_MAX_BYTES]
        sha = hashlib.sha256(raw).hexdigest()
        rel = f"snapshots/{sha}.{ext}"
        target = run_dir / rel
        if not target.exists():
            atomicio.atomic_write_bytes(target, raw)
        meta_path = run_dir / f"snapshots/{sha}.meta.json"
        if not meta_path.exists():
            atomicio.atomic_write_json(meta_path, {"sha256": sha, "ext": ext, "bytes": len(raw), **meta})
        return rel, sha

    return CollectContext(
        run_dir=run_dir,
        snapshot_dir=snapshot_dir,
        settings={},
        fetch_text=fetch_text_fn or default_fetch_text,
        fetch_json=fetch_json_fn or default_fetch_json,
        agent_search=agent_search_fn or default_agent_search,
        save_snapshot=save_snapshot,
        now=utc_now,
        fetch_page=default_fetch_page if fetch_text_fn is None else None,
    )


def _max_bytes() -> int:
    return INDUSTRY_SNAPSHOT_MAX_BYTES


def candidates_from_records(records: list[dict[str, Any]], seed_companies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for seed in seed_companies:
        if not isinstance(seed, dict) or not str(seed.get("name") or "").strip():
            continue
        item = dict(seed)
        item.setdefault("seed_sources", [])
        item.setdefault("seed_url", str(seed.get("website") or ""))
        item["from_seed"] = True
        candidates.append(item)
    for rec in records:
        payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
        found = []
        if isinstance(payload.get("entity"), dict):
            found.append(payload["entity"])
        if isinstance(payload.get("entities"), list):
            found.extend(e for e in payload["entities"] if isinstance(e, dict))
        if not found and payload.get("owner"):
            found.append({
                "name": str(payload.get("owner")),
                "website": str(payload.get("homepage") or ""),
                "domains": [str(payload.get("homepage") or "")],
            })
        if not found and payload.get("seller"):
            found.append({"name": str(payload.get("seller"))})
        for entity in found:
            name = str(entity.get("name") or "").strip()
            if not name:
                continue
            candidates.append({
                "name": name,
                "name_zh": str(entity.get("name_zh") or ""),
                "website": str(entity.get("website") or ""),
                "domains": list(entity.get("domains") or []),
                "country": str(entity.get("country") or ""),
                "aliases": list(entity.get("aliases") or []),
                "chain_segments": list(entity.get("chain_segments") or []),
                "identifiers": dict(entity.get("identifiers") or {}),
                "seed_sources": [str(rec.get("source_id") or "")],
                "seed_url": str(rec.get("url") or ""),
            })
    return candidates


def collect_family(
    run_dir: Path, family: str, plan: dict[str, Any], ctx: CollectContext,
) -> CollectResult:
    query = query_for_family(plan, family)
    try:
        result = adapter_for(family)(query, ctx)
    except FetchError as exc:
        return CollectResult(family, status=exc.kind if exc.kind in {"blocked", "needs_key"} else "unreachable",
                             reason=str(exc), errors=[str(exc)])
    except Exception as exc:  # noqa: BLE001 - one family must not sink the run
        return CollectResult(family, status="unreachable", reason=f"adapter_error: {exc}", errors=[str(exc)])
    if not result.records:
        if result.errors:
            result.status = "unreachable" if result.status == "ok" else result.status
            result.reason = result.reason or result.errors[0]
        elif result.status == "ok":
            result.status = "partial"
            result.reason = result.reason or "no_matching_records"
    if result.status != "ok" and not str(result.reason or "").strip():
        result.reason = (result.errors[0] if result.errors else f"{result.status}_without_detail")
    return result


def collect_all(
    run_dir: Path,
    *,
    families: list[str] | None = None,
    force: bool = False,
    ctx: CollectContext | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    plan = read_json(run_dir / "source-plan.json", {})
    if not isinstance(plan, dict) or not plan.get("sources"):
        raise ValueError(f"{run_dir}: source-plan.json missing or empty (run plan stage first)")
    ctx = ctx or build_context(run_dir)
    selected = list(families) if families else list(SOURCE_SPECS)
    for family in selected:
        if family not in SOURCE_SPECS:
            raise ValueError(f"unknown source family: {family}")

    stages_dir = run_dir / ".stages"
    stages_dir.mkdir(parents=True, exist_ok=True)
    records_path = run_dir / "source-records.jsonl"
    existing_rows = read_jsonl(records_path)
    records_by_id = {str(r.get("source_id") or ""): r for r in existing_rows if r.get("source_id")}
    status_path = run_dir / "source-status.json"
    statuses: dict[str, Any] = read_json(status_path, {})
    if not isinstance(statuses, dict):
        statuses = {}

    pending: list[str] = []
    for family in selected:
        done_marker = stages_dir / f"collect-{family}.done"
        explicitly_selected = bool(families and family in families)
        if done_marker.exists() and not force and not explicitly_selected:
            continue
        pending.append(family)

    def _run(family: str) -> tuple[str, CollectResult]:
        return family, collect_family(run_dir, family, plan, ctx)

    workers = max(1, min(INDUSTRY_COLLECT_WORKERS, len(pending) or 1))
    completed: list[str] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for family, result in pool.map(_run, pending):
            for rec in result.records:
                records_by_id[rec.source_id] = rec.to_dict()
            entry = result.to_status()
            entry["tier"] = SOURCE_SPECS[family].tier
            entry["updated_at"] = utc_now()
            statuses[family] = entry
            completed.append(family)

    all_records = list(records_by_id.values())
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in all_records:
        grouped.setdefault(str(row.get("family") or ""), []).append(row)
    for family, entry in statuses.items():
        fam_records = grouped.get(family, [])
        entry["records"] = len(fam_records)
        entry["links"] = len({str(r.get("url") or "") for r in fam_records if r.get("url")})
    write_jsonl(records_path, all_records)
    atomicio.atomic_write_json(status_path, statuses)
    for family in completed:
        atomicio.atomic_write_text(stages_dir / f"collect-{family}.done", utc_now() + "\n")

    seeds = plan.get("seed_companies") if isinstance(plan.get("seed_companies"), list) else []
    candidates = candidates_from_records(all_records, seeds)
    write_jsonl(run_dir / "company-candidates.jsonl", candidates)

    links = {str(r.get("url") or "") for r in all_records if r.get("url")}
    summary = {
        "families": len(selected),
        "records": len(all_records),
        "links": len(links),
        "ok": sum(1 for s in statuses.values() if s.get("status") == "ok"),
        "partial": sum(1 for s in statuses.values() if s.get("status") == "partial"),
        "blocked": sum(1 for s in statuses.values() if s.get("status") in {"blocked", "unreachable", "needs_key"}),
    }
    return summary


def run(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    summary = collect_all(
        run_dir,
        families=list(args.source or []) or None,
        force=bool(getattr(args, "force", False)),
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0
