#!/usr/bin/env python3
"""Program-one dispatcher: ``audit_paper_reliability`` (specs/001-evidence-apps).

对外审计一篇论文的引文可靠性：存在性（引用身份 = 发表版）+ 归因一致性
（两级判定，LLM 判定可 --replay 重放）。Flag 表在此；编排在
``embodied_learning.knowledge.citation_verify.run(args)``（ADR 0005）。
只读审计：不改任何输入文件。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
for _root in (_HERE.parents[3], _HERE.parents[1]):
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from embodied_learning.knowledge import citation_verify  # noqa: E402
from embodied_learning.knowledge.pool import DEFAULT_POOL_ROOT  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit_paper_reliability",
        description=(
            "Audit one paper's citation reliability: reference existence "
            "(published-version identity) and attribution fidelity (two-tier)."
        ),
    )
    parser.add_argument(
        "--paper",
        required=True,
        help="arXiv ID / DOI / pool dir name / local extraction.json path",
    )
    parser.add_argument(
        "--pool-root",
        default=str(DEFAULT_POOL_ROOT),
        help=f"local paper pool root (default: {DEFAULT_POOL_ROOT})",
    )
    parser.add_argument(
        "--fidelity",
        action="store_true",
        help="run the two-tier attribution-fidelity checks on citation contexts",
    )
    parser.add_argument(
        "--fidelity-limit",
        type=int,
        default=0,
        help="fidelity-check quota (0 = config default FIDELITY_DEFAULT_LIMIT)",
    )
    parser.add_argument("--output", help="report path (default: stdout)")
    parser.add_argument(
        "--json",
        action="store_true",
        help="also write machine-readable JSON (existence + fidelity + all judgments)",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="re-run recorded judgments on their stored inputs and diff verdicts (AC-3)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="bypass the identity cache (fresh registry queries)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(citation_verify.run(args) or 0)


# Console-script alias (pyproject [project.scripts]).
def audit_reliability_main() -> int:
    return main()


if __name__ == "__main__":
    raise SystemExit(main())
