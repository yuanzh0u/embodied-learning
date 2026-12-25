"""Headless end-to-end launcher: init -> mechanical pipeline -> writer agent
-> audit gates -> finalize. Resumable through ``.launch/`` markers."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Callable

from embodied_learning import atomicio
from embodied_learning.config import INDUSTRY_WRITER_RETRIES, INDUSTRY_WRITER_TIMEOUT_S
from embodied_learning.harness import claude, prompt
from embodied_learning.industry import audit, pipeline, plan
from embodied_learning.industry.runfiles import kb_root_for, utc_now


def _marker(run_dir: Path, name: str) -> bool:
    return (run_dir / ".launch" / f"{name}.done").exists()


def _mark(run_dir: Path, name: str, detail: dict[str, Any] | None = None) -> None:
    atomicio.atomic_write_json(
        run_dir / ".launch" / f"{name}.done",
        {"name": name, "finished_at": utc_now(), "detail": detail or {}},
    )


def _log(run_dir: Path, message: str) -> None:
    log_path = run_dir / "launch.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(f"[{utc_now()}] {message}\n")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _default_writer(run_dir: Path) -> str:
    brief = _read_text(run_dir / "industry-brief.md") or _read_text(run_dir / "writing-brief.md")
    events_text = _read_text(run_dir / "writing-brief.md")
    kb_root = kb_root_for(run_dir)
    return claude.complete(
        prompt.build_industry_writer_prompt(brief, events_text),
        timeout_s=INDUSTRY_WRITER_TIMEOUT_S,
        cwd=str(kb_root),
        label=f"industry-writer-{run_dir.name}",
    ).stdout


def write_report(
    run_dir: Path,
    *,
    writer_fn: Callable[[Path], str] | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    writer = writer_fn or _default_writer
    problems: list[str] = []
    for attempt in range(1, 1 + INDUSTRY_WRITER_RETRIES):
        text = writer(run_dir)
        if text and text.strip():
            atomicio.atomic_write_text(run_dir / "industry-report.md", text.strip() + "\n")
        problems = audit.audit_report(run_dir)
        if not problems:
            _mark(run_dir, "writer", {"attempt": attempt})
            _log(run_dir, f"writer passed on attempt {attempt}")
            return {"ok": True, "attempt": attempt}
        _log(run_dir, f"writer attempt {attempt} failed audit: {problems[:5]}")
        # Append the gate feedback so the next attempt can fix the issues.
        brief_path = run_dir / "writing-brief.md"
        if brief_path.exists():
            feedback = "\n\n## 上一轮审计问题（必须修复）\n" + "\n".join(f"- {p}" for p in problems[:30]) + "\n"
            atomicio.atomic_write_text(brief_path, _read_text(brief_path) + feedback)
    return {"ok": False, "attempt": INDUSTRY_WRITER_RETRIES, "problems": problems}


def launch(
    topic: str,
    kb_root: Path,
    *,
    profile: str = "rapid",
    run_dir: Path | None = None,
    resume: bool = False,
    force: bool = False,
    writer_fn: Callable[[Path], str] | None = None,
    use_agent_facts: bool = False,
) -> dict[str, Any]:
    kb_root = Path(kb_root).expanduser()
    if run_dir is None:
        run_dir = plan.init_run(topic, kb_root, profile=profile)
    else:
        run_dir = Path(run_dir)
        if not (run_dir / "run.json").exists():
            plan.init_run(topic, kb_root, profile=profile, run_dir=run_dir)
    _log(run_dir, f"launch start topic={topic!r} profile={profile} resume={resume}")

    pipeline.run_pipeline(run_dir, force=force, use_agent=use_agent_facts)

    if resume and _marker(run_dir, "writer"):
        writer_result = {"ok": True, "skipped": True}
    else:
        writer_result = write_report(run_dir, writer_fn=writer_fn)
    if not writer_result.get("ok"):
        _log(run_dir, f"writer failed: {writer_result.get('problems', [])[:5]}")
        return {"run_dir": str(run_dir), "stage": "writer", "ok": False, "writer": writer_result}

    # Re-render so the HTML picks up the report link, then run gates.
    pipeline.stage_render(run_dir, force=True)
    fact_problems = audit.audit_facts(run_dir)
    bundle_problems = audit.check_bundle(run_dir, pre_settle=True)
    report_problems = audit.audit_report(run_dir)
    if fact_problems or bundle_problems or report_problems:
        _log(run_dir, f"gates failed: facts={len(fact_problems)} bundle={len(bundle_problems)} report={len(report_problems)}")
        return {
            "run_dir": str(run_dir), "stage": "gates", "ok": False,
            "problems": {"facts": fact_problems[:20], "bundle": bundle_problems[:20], "report": report_problems[:20]},
        }

    result = pipeline.finalize_run(run_dir, kb_root)
    _log(run_dir, f"finalize ok evidence_dir={result['evidence_dir']}")
    return {"run_dir": str(run_dir), "stage": "settled", "ok": True, "finalize": result}


def run(args: argparse.Namespace) -> int:
    kb_root = Path(args.kb_root).expanduser() if getattr(args, "kb_root", None) else Path.cwd()
    result = launch(
        args.topic,
        kb_root,
        profile=getattr(args, "profile", "rapid"),
        run_dir=Path(args.run_dir) if getattr(args, "run_dir", None) else None,
        resume=bool(getattr(args, "resume", False)),
        force=bool(getattr(args, "force", False)),
        use_agent_facts=bool(getattr(args, "agent_extract", False)),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1
