#!/usr/bin/env python3
"""Industry-intel CLI: multi-source industry and competitive research pipeline.

One entry point, one subcommand per stage. Argparse lives only here; the
business logic lives in ``embodied_learning.industry.*`` as ``run(args) -> int``
(see docs/adr/0005 and docs/adr/0006).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from embodied_learning.config import INDUSTRY_PROFILES, REVIEW_MODES  # noqa: E402

_COMMANDS: dict[str, tuple[str, str]] = {
    "sources": ("embodied_learning.industry.source_cmd", "list or probe the 18 fixed source families"),
    "init": ("embodied_learning.industry.plan", "create a run folder + run.json"),
    "plan": ("embodied_learning.industry.plan", "write source-plan.json (18 families + query terms)"),
    "discover": ("embodied_learning.industry.discover", "fan out web searches + Wikipedia categories to expand companies"),
    "collect": ("embodied_learning.industry.collect", "run adapters, persist snapshots and per-family status"),
    "wechat-media": ("embodied_learning.industry.wechat", "WeChat official-account media sweep -> Markdown snapshots + KB media store"),
    "foreign-media": ("embodied_learning.industry.foreign_media", "foreign robotics/tech media sweep -> Markdown snapshots + KB media store"),
    "jpkr-media": ("embodied_learning.industry.jpkr_media", "Japan/Korea robotics media sweep -> Markdown snapshots + KB media store"),
    "registry": ("embodied_learning.industry.registry", "build companies.jsonl (conservative merge) + suspects.jsonl"),
    "index": ("embodied_learning.industry.index", "per-company search fan-out -> verifiable URL index records"),
    "extract-facts": ("embodied_learning.industry.facts", "extract and validate fact events, conflicts and inference"),
    "coverage": ("embodied_learning.industry.coverage", "compute coverage-report.json against profile targets"),
    "packet": ("embodied_learning.industry.packet", "write industry-brief.md + writing-brief.md"),
    "render": ("embodied_learning.industry.deliver", "render companies.csv, deliverables.xlsx, report.html"),
    "audit-facts": ("embodied_learning.industry.audit", "fact provenance/tier/conflict gate"),
    "audit-report": ("embodied_learning.industry.audit", "report citation gate"),
    "check-bundle": ("embodied_learning.industry.audit", "bundle-completeness gate"),
    "pipeline": ("embodied_learning.industry.pipeline", "mechanical stages driver (plan->collect->...->render)"),
    "status": ("embodied_learning.industry.pipeline", "one-shot run digest"),
    "finalize": ("embodied_learning.industry.pipeline", "settle into the KB evidence dir + register catalog"),
    "launch": ("embodied_learning.industry.launch", "headless end-to-end launcher (init->pipeline->writer->gates->finalize)"),
}



def _sources_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sources")
    parser.add_argument("--list", dest="list_only", action="store_true", help="List the 18 families.")
    parser.add_argument("--probe", action="store_true", help="Probe the first base URL of each family.")
    return parser


def _init_parser(prog: str = "init") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("--topic", required=True)
    parser.add_argument("--kb-root", default=None)
    parser.add_argument("--profile", choices=sorted(INDUSTRY_PROFILES), default="rapid")
    parser.add_argument("--run-dir", default=None)
    return parser


def _plan_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="plan")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--term", action="append", default=[])
    parser.add_argument("--seed-file", default=None, help="JSON list of seed companies (name/website/country/cik/ats/ats_token).")
    parser.add_argument("--limit", type=int, default=None)
    return parser


def _run_dir_parser(name: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=name)
    parser.add_argument("--run-dir", required=True)
    if name == "pipeline":
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--agent-extract", action="store_true")
    if name == "collect":
        parser.add_argument("--source", action="append", default=[])
        parser.add_argument("--force", action="store_true")
    if name == "extract-facts":
        parser.add_argument("--agent-extract", action="store_true")
        parser.add_argument("--max-records", type=int, default=None)
    if name == "index":
        parser.add_argument("--limit", type=int, default=None)
        parser.add_argument("--per-company", type=int, default=None)
    if name in ("wechat-media", "foreign-media", "jpkr-media"):
        parser.add_argument("--days", type=int, default=None)
        if name == "wechat-media":
            parser.add_argument("--account", action="append", default=[])
        if name in ("wechat-media", "foreign-media"):
            parser.add_argument("--topic", action="append", default=[])
        parser.add_argument("--per-query", type=int, default=None)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--kb-root", default=None)
    if name == "check-bundle":
        parser.add_argument("--pre-settle", action="store_true")
    if name == "finalize":
        parser.add_argument("--kb-root", default=None)
    if name == "status":
        parser.add_argument("--json", action="store_true")
    return parser


def _launch_parser() -> argparse.ArgumentParser:
    parser = _init_parser("launch")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--agent-extract", action="store_true")
    return parser


def _parser_for(name: str) -> argparse.ArgumentParser:
    if name == "sources":
        return _sources_parser()
    if name == "init":
        return _init_parser()
    if name == "plan":
        return _plan_parser()
    if name == "launch":
        return _launch_parser()
    return _run_dir_parser(name)


def usage() -> str:
    lines = ["usage: intel.py <subcommand> [options]", "", "subcommands:"]
    for name, (_, help_text) in _COMMANDS.items():
        lines.append(f"  {name:<14} {help_text}")
    return "\n".join(lines)


def dispatch(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if not args_list or args_list[0] in {"-h", "--help"}:
        print(usage())
        return 0
    name = args_list[0]
    if name not in _COMMANDS:
        print(f"unknown subcommand: {name}\n\n{usage()}", file=sys.stderr)
        return 2
    parser = _parser_for(name)
    args = parser.parse_args(args_list[1:])
    args.intel_command = name
    import importlib

    module = importlib.import_module(_COMMANDS[name][0])
    return int(module.run(args) or 0)


if __name__ == "__main__":
    raise SystemExit(dispatch())
