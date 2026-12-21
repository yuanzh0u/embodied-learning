#!/usr/bin/env python3
"""Program-two dispatcher: ``paper_writing_desk`` (specs/001-evidence-apps).

对内工作台的两个子命令（P-D10）：
  audit     — 草稿引用有效性（valid/missing/unsupported）+ 证据-行文两级一致性
  material  — 证据事件 → 素材卡随笔，挂接到草稿段落（缺 event_id 拒绝出卡）

Flag 表在此；业务在 ``embodied_learning.writer.writing_desk.run(args)``（ADR 0005）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
for _root in (_HERE.parents[3], _HERE.parents[1]):
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from embodied_learning.writer import writing_desk  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paper_writing_desk",
        description="Draft citation audit and evidence material cards for real paper writing.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    audit = sub.add_parser("audit", help="audit one or more drafts against the evidence set")
    audit.add_argument(
        "--draft",
        action="append",
        required=True,
        help="draft file (Markdown/LaTeX), repeatable",
    )
    audit.add_argument(
        "--evidence-jsonl",
        action="append",
        required=True,
        help="evidence events JSONL, repeatable",
    )
    audit.add_argument("--bib", help="simplified bib table (JSON {key: text} or [{key, text}])")
    audit.add_argument("--output", help="report path (default: stdout)")
    audit.add_argument("--json", action="store_true", help="also write machine-readable JSON")
    audit.add_argument(
        "--no-llm",
        action="store_true",
        help="deterministic tier only (skip the wording-drift LLM check)",
    )

    material = sub.add_parser("material", help="evidence events → material cards (随笔)")
    material.add_argument(
        "--evidence-jsonl",
        action="append",
        required=True,
        help="evidence events JSONL, repeatable",
    )
    material.add_argument("--topic", help="substring over topic/topic_id")
    material.add_argument("--stance", help="exact stance match (support/limit/conditional/gap)")
    material.add_argument("--paper", help="substring over paper title/arxiv_id/identity key")
    material.add_argument("--query", help="substring + token filter over claim/summary/quote")
    material.add_argument("--limit", type=int, default=0, help="max cards (0 = all)")
    material.add_argument("--attach", help="draft file: attach cards to its paragraphs (heading match)")
    material.add_argument("--output", help="report path (default: stdout)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(writing_desk.run(args) or 0)


# Console-script alias (pyproject [project.scripts]).
def writing_desk_main() -> int:
    return main()


if __name__ == "__main__":
    raise SystemExit(main())
