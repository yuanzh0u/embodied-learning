"""引文核验核：存在性判定 + 两级归因一致性（specs/001-evidence-apps D2/D3）。

Shared by both consumer programs: ``audit_paper_reliability`` audits another
paper's references, ``paper_writing_desk`` reuses the same checks against a
draft's citations. This module NEVER edits its inputs — it renders verdicts.

Two-tier attribution check (D2, hard constraint): Tier A is deterministic
(token-visibility gate + number-pattern conflict, reusing claim_support's
normalization primitives); Tier B is an LLM judgment whose ``quote`` must hit
the cited full text after normalization or the verdict degrades to
``unverifiable`` (never trust an uncited quote). The report always lists the
two tiers separately.

Library contract (ADR 0005): no argparse, no prompt text (wording lives in
``harness/prompt.py``), no policy constants (knobs in ``config.py``).
``run(args) -> int`` is program one's orchestrator; the dispatcher
``skills/embodied-ai-paper-reader/scripts/audit.py`` owns the flag table.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from embodied_learning.atomicio import atomic_write_text
from embodied_learning.config import (
    EXISTENCE_VERDICTS,
    FIDELITY_DEFAULT_LIMIT,
    FIDELITY_FETCH_TIMEOUT_S,
    FIDELITY_LLM_TIMEOUT_S,
    FIDELITY_TOPK_PASSAGES,
    FIDELITY_TOKEN_VISIBLE_RATIO,
    FIDELITY_VERDICTS,
)
from embodied_learning.knowledge.claim_support import meaningful_tokens, normalize
from embodied_learning.utils.arxiv_id import normalize_arxiv_id
from embodied_learning.knowledge.paper_identity import (
    Fetcher,
    PaperIdentity,
    fetch_plan,
    parse_bib_entry,
    resolve_reference,
    load_cache,
    save_cache,
)

# (prompt, raw completion) -> verdict dict. Tests inject canned completions.
CompleteFn = Callable[[str], str]
# identity -> cited full text (""/None when unverifiable). Tests inject texts.
CitedTextFn = Callable[[PaperIdentity], str | None]


# ---------------------------------------------------------------------------
# existence verdicts
# ---------------------------------------------------------------------------


def existence_verdict(ref: dict, identity: PaperIdentity) -> str:
    """How the reference's existence was established (AC-1 vocabulary).

    Literal persistent IDs that were confirmed report ``resolved-arxiv`` /
    ``resolved-doi``; title-agreement resolutions report ``resolved-title`` —
    including arXiv-literal references whose literal ID did NOT confirm but a
    registry title match did (existence is the question here, not the key).
    """
    hints = parse_bib_entry(str(ref.get("text") or ""))
    literal_arxiv = str(ref.get("arxiv_id") or "") or hints.get("arxiv_id") or ""
    literal_doi = hints.get("doi") or ""
    if identity.resolution == "resolved":
        if literal_arxiv and identity.preprint_id == normalize_arxiv_id(literal_arxiv):
            return "resolved-arxiv"
        if literal_doi and identity.doi:
            return "resolved-doi"
        return "resolved-title"
    if identity.resolution == "ambiguous":
        return "ambiguous"
    return "unresolved"


# ---------------------------------------------------------------------------
# Tier A — deterministic pre-screen
# ---------------------------------------------------------------------------

_NUMBER_MULTIPLIER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[x×]\s*(reduction|speedup|faster|improvement|fps)", re.I)
_NUMBER_RANGE_RE = re.compile(r"from\s+(\d+(?:\.\d+)?)\s+to\s+(\d+(?:\.\d+)?)", re.I)
_PLAIN_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")


def sentence_numbers(sentence: str) -> list[str]:
    return _PLAIN_NUM_RE.findall(str(sentence or ""))


def _pattern_claims(sentence: str) -> list[tuple[str, tuple[str, ...]]]:
    """Structured numeric claims ('15x reduction', 'from 21.27 to 29.03')."""
    claims = []
    for match in _NUMBER_MULTIPLIER_RE.finditer(sentence):
        claims.append(("multiplier:" + match.group(2).lower(), (match.group(1),)))
    for match in _NUMBER_RANGE_RE.finditer(sentence):
        claims.append(("range", (match.group(1), match.group(2))))
    return claims


def _pattern_conflict(sentence: str, cited_text: str) -> tuple[bool, bool]:
    """(has_conflict, has_support) for structured numeric claims."""
    conflict = support = False
    for kind, values in _pattern_claims(sentence):
        pattern_name = kind.split(":")[0]
        if pattern_name == "multiplier":
            topic = kind.split(":", 1)[1]
            cited_values = re.findall(
                rf"(\d+(?:\.\d+)?)\s*[x×]\s*{re.escape(topic)}", cited_text, re.I
            )
        else:
            cited_values = [
                m for match in _NUMBER_RANGE_RE.finditer(cited_text) for m in match.groups()
            ]
        if not cited_values:
            continue
        if all(v in cited_values for v in values):
            support = True
        elif not any(v in cited_values for v in values):
            conflict = True
    return conflict, support


def top_passages(
    query: str,
    cited_text: str,
    k: int = FIDELITY_TOPK_PASSAGES,
    *,
    norm_text: str | None = None,
) -> list[str]:
    """Sliding windows ranked by claim-token overlap — the locator fallback
    surface when the cited content cannot be pinpointed (EC-3).

    ``norm_text`` lets a caller that already normalized ``cited_text`` reuse it
    (the same full text is normalized once per cited paper, not once per context).
    """
    text = norm_text if norm_text is not None else normalize(cited_text)
    if not text:
        return []
    query_tokens = meaningful_tokens(query)
    words = text.split()
    window = 80
    step = 40
    scored: list[tuple[int, str]] = []
    for start in range(0, max(1, len(words) - window + 1), step):
        chunk = " ".join(words[start : start + window])
        score = len(query_tokens & meaningful_tokens(chunk))
        scored.append((score, chunk))
    scored.sort(key=lambda item: (-item[0], item[1]))
    seen: list[str] = []
    for _, chunk in scored:
        if chunk not in seen:
            seen.append(chunk)
        if len(seen) >= k:
            break
    return seen


def tier_a(
    sentence: str,
    cited_text: str,
    *,
    norm_text: str | None = None,
) -> tuple[str | None, str, str]:
    """Deterministic pre-screen: (verdict|None, quote, rationale).

    Conservative by design (D2): only a clean visibility pass yields
    ``supported`` and only a same-pattern number conflict yields
    ``contradicted``; everything else hands the judgment to Tier B.
    """
    visible_surface = norm_text if norm_text is not None else normalize(cited_text)
    if not visible_surface:
        return None, "", "cited full text unavailable"
    tokens = meaningful_tokens(sentence)
    numbers = sentence_numbers(sentence)
    visible_tokens = {t for t in tokens if t in visible_surface}
    visible_numbers = [n for n in numbers if normalize(n) in visible_surface]
    token_ratio = len(visible_tokens) / max(1, len(tokens))
    conflict, pattern_support = _pattern_conflict(sentence, cited_text)
    if conflict:
        return "contradicted", "", f"numeric pattern conflict in cited text (token visibility {token_ratio:.2f})"
    number_ok = (not numbers) or bool(visible_numbers)
    if token_ratio >= FIDELITY_TOKEN_VISIBLE_RATIO and number_ok:
        return (
            "supported",
            "",
            f"token visibility {token_ratio:.2f} >= {FIDELITY_TOKEN_VISIBLE_RATIO}"
            + (f", numbers visible {visible_numbers}" if numbers else "")
            + (", pattern support" if pattern_support else ""),
        )
    return (
        None,
        "",
        f"handed to Tier B (token visibility {token_ratio:.2f}, numbers visible {len(visible_numbers)}/{len(numbers)})",
    )


# ---------------------------------------------------------------------------
# Tier B — LLM judgment with quote hard-check
# ---------------------------------------------------------------------------


@dataclass
class Judgment:
    prompt_version: str
    input_digest: str
    output: dict
    inputs: dict = field(default_factory=dict)  # {"sentence", "passages"} — replay surface (AC-3)
    replayed: bool = False

    def to_dict(self) -> dict:
        return {
            "prompt_version": self.prompt_version,
            "input_digest": self.input_digest,
            "output": dict(self.output),
            "inputs": dict(self.inputs),
            "replayed": self.replayed,
        }


@dataclass
class FidelityResult:
    context_id: str  # "<ref_id>#<ctx_index>"
    verdict: str
    tier: str  # "deterministic" | "llm"
    quote: str
    locator: str
    rationale: str
    judgment: dict = field(default_factory=dict)
    blocked_reason: str = ""  # machine grouping code for unverifiable rows ("ec1" = full text unfetchable)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


def parse_verdict(raw: str) -> dict:
    """LLM completion → verdict dict (fenced/stray-text tolerant JSON)."""
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        payload = json.loads(match.group(0)) if match else {}
    return payload if isinstance(payload, dict) else {}


def _llm_judgment(
    sentence: str,
    passages: list[str],
    *,
    complete_fn: CompleteFn,
    cited_text: str | None = None,
    norm_text: str | None = None,
) -> tuple[FidelityResult, Judgment]:
    """One LLM judgment from a fixed (sentence, passages) input pair.

    The prompt input is recorded in the Judgment so ``--replay`` re-runs the
    exact same input (AC-3). When ``cited_text`` is given, the quote must hit
    it after normalization or the verdict degrades to ``unverifiable``.
    """
    from embodied_learning.harness import prompt as prompt_mod

    version = prompt_mod.FIDELITY_PROMPT_VERSION
    prompt = prompt_mod.fidelity_judgment_prompt(sentence, passages)
    raw = complete_fn(prompt)
    output = parse_verdict(raw)
    verdict = str(output.get("verdict") or "unverifiable")
    if verdict not in FIDELITY_VERDICTS:
        verdict = "unverifiable"
    quote = str(output.get("quote") or "")
    rationale = str(output.get("rationale") or "")
    digest = hashlib.sha256(
        (version + "\n" + normalize(sentence) + "\n" + "\n".join(normalize(p) for p in passages)).encode("utf-8")
    ).hexdigest()
    judgment = Judgment(
        prompt_version=version,
        input_digest=digest,
        output=dict(output),
        inputs={"sentence": sentence, "passages": list(passages)},
    )
    if quote and cited_text is not None:
        haystack = norm_text if norm_text is not None else normalize(cited_text)
        if normalize(quote) not in haystack:
            verdict = "unverifiable"
            rationale = (rationale + " | quote not found in cited text — downgraded").strip(" |")
            quote = ""
    result = FidelityResult(
        context_id="",
        verdict=verdict,
        tier="llm",
        quote=quote,
        locator=passages[0][:80] if passages else "",
        rationale=rationale,
        judgment=judgment.to_dict(),
    )
    return result, judgment


def tier_b(
    sentence: str,
    cited_text: str,
    *,
    complete_fn: CompleteFn,
    norm_text: str | None = None,
) -> tuple[FidelityResult, Judgment]:
    """LLM judgment over freshly retrieved top-k passages (quote hard-check on)."""
    passages = top_passages(sentence, cited_text, norm_text=norm_text)
    return _llm_judgment(
        sentence, passages, complete_fn=complete_fn, cited_text=cited_text, norm_text=norm_text
    )


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------


def load_extraction(paper: str, pool_root: Path) -> dict:
    """Resolve --paper: an extraction.json path, a pool dir name, or a paper id."""
    from embodied_learning.knowledge.pool import dir_name_for

    direct = Path(paper).expanduser()
    if direct.is_file() and direct.name.endswith(".json"):
        return json.loads(direct.read_text(encoding="utf-8"))
    candidates = [
        pool_root / paper / "extraction.json",
        pool_root / dir_name_for(paper) / "extraction.json",
    ]
    bare = normalize_arxiv_id(paper)
    if bare != paper:
        candidates.append(pool_root / dir_name_for(bare) / "extraction.json")
    for path in candidates:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    raise FileNotFoundError(f"no extraction for {paper!r} under {pool_root}")


def pool_cited_text(identity: PaperIdentity, pool_root: Path) -> str:
    """Cited full text already in the local pool — '' = not pooled.

    First rung of the fetch ladder: any paper a prior run pooled (or deep-read)
    carries its full text here, and re-fetching it over the network is pure
    waste (2026-11-02: the 2608.05704 audit re-fetched ~30 cited papers while
    the pool held texts from earlier runs and the fetch cache was /tmp-volatile).
    """
    from embodied_learning.knowledge.claim_support import extraction_text
    from embodied_learning.knowledge.pool import dir_name_for

    root = Path(pool_root)
    for key in (identity.preprint_id, identity.key):
        if not key:
            continue
        path = root / dir_name_for(key) / "extraction.json"
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            text, _by_page = extraction_text(payload)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if text.strip():
            return text
    return ""


def fetch_cited_extraction(identity: PaperIdentity) -> dict:
    """Cited full-text extraction via the P-D4 ladder. {} = EC-1 (unfetchable).

    Returns the full extraction payload, not just its text, so callers can
    persist it (pool add) instead of stranding it in the /tmp fetch cache.
    """
    from embodied_learning.fetch.chain import ContentOptions, extract_content

    for step in fetch_plan(identity):
        kind, _, target = step.partition(":")
        try:
            if kind == "arxiv":
                options = ContentOptions(
                    paper_id=target,
                    include_full_text=True,
                    preferred_source="auto",
                    timeout=FIDELITY_FETCH_TIMEOUT_S,
                )
            else:
                slug = re.sub(r"[^A-Za-z0-9._-]+", "-", identity.key or identity.title)[:60] or "cited"
                options = ContentOptions(
                    paper_id=slug,
                    pdf_url=target,
                    include_full_text=True,
                    preferred_source="html",
                    timeout=FIDELITY_FETCH_TIMEOUT_S,
                )
            output = extract_content(options)
            if str(output.get("text") or "").strip():
                if identity.doi:
                    output.setdefault("doi", identity.doi)
                return output
        except Exception:
            continue
    return {}


def pooled_cited_text(identity: PaperIdentity, pool_root: Path) -> str:
    """Pool first, fetch second, persist on the way back.

    A fetched extraction is added to the pool (best-effort — a payload the pool
    refuses, e.g. no arXiv id and no DOI, still serves this run) so the next
    audit reads it offline instead of re-downloading. The fetch ladder itself
    is ``fetch_cited_extraction`` (returns the full payload); the pool-only
    rung is ``pool_cited_text``.
    """
    from embodied_learning.knowledge.pool import PaperPool

    text = pool_cited_text(identity, pool_root)
    if text.strip():
        return text
    output = fetch_cited_extraction(identity)
    text = str(output.get("text") or "")
    if text.strip():
        try:
            PaperPool(pool_root).add(extraction=output)
        except (SystemExit, ValueError, OSError):
            pass  # persistence is best-effort; never an audit failure
    return text


def verify_fidelity(
    extraction: dict,
    identities: dict[str, PaperIdentity],
    *,
    limit: int = FIDELITY_DEFAULT_LIMIT,
    complete_fn: CompleteFn | None = None,
    cited_text_fn: CitedTextFn | None = None,
) -> tuple[list[FidelityResult], list[Judgment]]:
    """Citation contexts → per-context two-tier fidelity verdicts (AC-2).

    Tier routing matches ``writing_desk.check_consistency``: Tier A only
    short-circuits a deterministic ``contradicted`` (numeric-pattern conflict);
    without an LLM channel its surface verdict is the best available judge,
    but with a channel **every** reachable context goes to Tier B — word
    overlap with the cited paper proves topicality, not faithful attribution,
    and overstatement/misattribution is exactly what the semantic tier must
    catch (2026-11-02: 64/64 surface passes were NOT evidence of correctness).
    """
    get_text = cited_text_fn or (lambda identity: str(fetch_cited_extraction(identity).get("text") or ""))
    contexts = extraction.get("citation_contexts") or []
    text_cache: dict[str, str] = {}
    norm_cache: dict[str, str] = {}
    results: list[FidelityResult] = []
    judgments: list[Judgment] = []
    for index, ctx in enumerate(contexts):
        if limit and len(results) >= limit:
            break
        sentence = str(ctx.get("sentence") or "")
        for ref_id in ctx.get("bib_keys") or []:
            if limit and len(results) >= limit:
                break
            identity = identities.get(ref_id)
            if identity is None or identity.resolution != "resolved":
                continue
            key = identity.key
            if key not in text_cache:
                text_cache[key] = get_text(identity) or ""
                norm_cache[key] = normalize(text_cache[key])
            cited_text = text_cache[key]
            norm = norm_cache[key]
            context_id = f"{ref_id}#{index}"
            verdict = quote = rationale = locator = ""
            tier = "deterministic"
            blocked_reason = ""
            judgment: Judgment | None = None
            if not norm:
                verdict = "unverifiable"
                blocked_reason = "ec1"
                rationale = "EC-1: cited full text unavailable (paywall/withdrawn/unfetchable)"
            else:
                surface_verdict, quote, rationale = tier_a(sentence, cited_text, norm_text=norm)
                if surface_verdict == "contradicted":
                    verdict = surface_verdict
                elif complete_fn is None:
                    verdict = surface_verdict or "not-found"
                    rationale = rationale or "surface check only (no LLM channel)"
                else:
                    result, judgment = tier_b(sentence, cited_text, complete_fn=complete_fn, norm_text=norm)
                    verdict, tier = result.verdict, result.tier
                    quote, locator, rationale = result.quote, result.locator, result.rationale
                    judgments.append(judgment)
            results.append(
                FidelityResult(
                    context_id=context_id,
                    verdict=verdict,
                    tier=tier,
                    quote=quote,
                    locator=locator,
                    rationale=rationale,
                    judgment=judgment.to_dict() if judgment else {},
                    blocked_reason=blocked_reason,
                )
            )
    return results, judgments


# ---------------------------------------------------------------------------
# judgment replay (AC-3)
# ---------------------------------------------------------------------------


def replay_judgments(
    judgments: list[Judgment],
    *,
    complete_fn: CompleteFn,
) -> tuple[list[Judgment], list[str]]:
    """Re-run every recorded judgment on its stored input; diff verdicts (AC-3)."""
    replayed: list[Judgment] = []
    mismatches: list[str] = []
    for judgment in judgments:
        inputs = judgment.inputs or {}
        if not inputs.get("sentence"):
            mismatches.append(f"{judgment.input_digest[:12]}: input not reconstructible")
            continue
        fresh, fresh_judgment = _llm_judgment(
            str(inputs["sentence"]),
            list(inputs.get("passages") or []),
            complete_fn=complete_fn,
        )
        same_input = fresh_judgment.input_digest == judgment.input_digest
        same_verdict = str(fresh_judgment.output.get("verdict") or "") == str(
            judgment.output.get("verdict") or ""
        )
        ok = same_input and (same_verdict or fresh.verdict == "unverifiable")
        if not ok:
            mismatches.append(
                f"{judgment.input_digest[:12]}: {judgment.output.get('verdict')} != {fresh_judgment.output.get('verdict')}"
            )
        replayed.append(dataclasses.replace(judgment, replayed=ok))
    return replayed, mismatches


def load_judgments(path: Path) -> list[Judgment]:
    if not path.is_file():
        return []
    out: list[Judgment] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        payload = json.loads(line)
        out.append(
            Judgment(
                prompt_version=payload.get("prompt_version", ""),
                input_digest=payload.get("input_digest", ""),
                output=payload.get("output", {}),
                inputs=payload.get("inputs", {}),
                replayed=bool(payload.get("replayed")),
            )
        )
    return out


def save_judgments(path: Path, judgments: list[Judgment]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        path,
        "".join(json.dumps(j.to_dict(), ensure_ascii=False) + "\n" for j in judgments),
    )


# ---------------------------------------------------------------------------
# program-one orchestrator (run(args); flags live in the dispatcher)
# ---------------------------------------------------------------------------


def render_report(
    extraction: dict,
    rows: list[dict],
    fidelity: list[FidelityResult],
) -> str:
    """Human-reviewable audit report: verdict summary first, then details.

    Layout follows what a reviewer acts on: attribution defects (contradicted /
    overstated / not-found) are the headline — each expanded into sentence,
    cited quote, problem, and remediation direction; ``unverifiable`` rows are
    a separate secondary section (a blocked check is not a defect); the report
    closes with aggregate remediation advice. Fidelity rows are joined back to
    their citation-context sentences (via the ``<ref>#<ctx-index>`` context_id)
    so a reviewer reads the audited claim, not just the verdict label.
    """
    title = str(extraction.get("title") or extraction.get("paper_id") or "paper")
    paper_id = str(extraction.get("paper_id") or "")
    contexts = extraction.get("citation_contexts") or []

    def sentence_for(context_id: str) -> str:
        _, _, idx = str(context_id).partition("#")
        try:
            return str((contexts[int(idx)] or {}).get("sentence") or "")
        except (ValueError, IndexError, TypeError, AttributeError):
            return ""

    def _cell(text: str, width: int = 72) -> str:
        text = " ".join(str(text).split())
        return (text[:width] + "…") if len(text) > width else text

    def _expand(
        item: FidelityResult,
        with_fix: bool = True,
        quote_width: int = 200,
        tag: str = "",
    ) -> list[str]:
        block = [f"- **{item.context_id}** `{item.verdict}`（{item.tier}）{tag}"]
        sentence = sentence_for(item.context_id)
        if sentence:
            block.append(f"  - 原文：「{sentence}」")
        if item.quote:
            block.append(f"  - 被引原文：“{_cell(item.quote, quote_width)}”")
        block.append(f"  - 证据/总结：{item.rationale}")
        if with_fix:
            block.append(f"  - 整改方向：{fix_direction[item.verdict]}")
        return block

    existence_counts: dict[str, int] = {}
    for row in rows:
        existence_counts[row["verdict"]] = existence_counts.get(row["verdict"], 0) + 1
    fidelity_counts: dict[str, int] = {}
    for item in fidelity:
        fidelity_counts[item.verdict] = fidelity_counts.get(item.verdict, 0) + 1

    defects = sorted(
        (i for i in fidelity if i.verdict in ("contradicted", "overstated")),
        key=lambda i: 0 if i.verdict == "contradicted" else 1,
    )
    ungrounded = [i for i in fidelity if i.verdict == "not-found"]
    blocked = [i for i in fidelity if i.verdict == "unverifiable"]
    ok = [i for i in fidelity if i.verdict == "supported"]
    blocked_fulltext = [i for i in blocked if i.blocked_reason == "ec1"]
    blocked_window = [i for i in blocked if i.blocked_reason != "ec1"]
    ambiguous = [r for r in rows if r["verdict"] in ("ambiguous", "unresolved")]

    # remediation direction per verdict class — mechanical, but written to be
    # directly actionable at the writing desk
    fix_direction = {
        "contradicted": "更正归因或更换引文：被引论文的实际表述与行文断言冲突，按原文改述（见被引原文），或改引至真正支撑该断言的文献。",
        "overstated": "降调至被引原文范围：删去/弱化超出被引陈述的断言（机制解释、后果列举、范围限定），或改述为本文推断并去引。",
        "not-found": "补支撑或去引：断言在被引文中无依据——若属对领域现状的归纳，改述为「本文归纳」并去引或改挂综述性文献；若属具体方法归因，核对是否引错篇目，换引或删断言。",
    }

    lines = [f"# 引文可靠性校验报告：{title}", ""]
    if paper_id:
        lines += [f"**校验对象**：`{paper_id}`", ""]
    lines.append(
        "**判定口径**：存在性 = 引用身份取发表版（Crossref+OpenAlex 双源互认，字面 ID 单源权威）；"
        "归因一致性 = 两级判定（确定性预筛 → LLM 语义层），`tier` 分列入档。"
    )
    lines += ["", "## 校验结论", ""]
    ex_parts = "，".join(f"{k} {v}" for k, v in sorted(existence_counts.items())) or "（无）"
    fi_parts = "，".join(f"{k} {v}" for k, v in sorted(fidelity_counts.items())) or "（无）"
    lines.append(f"- **引文存在性**：{len(rows)} 条 → {ex_parts}")
    lines.append(f"- **归因一致性**：{len(fidelity)} 条（引用语境 × 被引文）→ {fi_parts}")
    attention: list[str] = []
    for item in defects + ungrounded:
        section = "§2.1" if item.verdict in ("contradicted", "overstated") else "§2.2"
        attention.extend(_expand(item, with_fix=False, quote_width=160, tag=f"〔{section}〕"))
    for row in ambiguous:
        identity = row["identity"]
        attention.append(
            f"- **{row['ref_id']}** `{row['verdict']}` — "
            f"{_cell(identity.title or row.get('ref_text') or '', 70)}〔§1.2〕"
        )
    secondary: list[str] = []
    for item in blocked:
        secondary.extend(_expand(item, with_fix=False, quote_width=160, tag="〔§3〕"))
    if attention or secondary:
        headline = len(defects) + len(ungrounded)
        lines.append(
            f"- **需要人工关注 {headline + len(blocked) + len(ambiguous)} 项**"
            f"（重点：归因失真 {len(defects)} + 引用无依据 {len(ungrounded)}"
            f" + 身份未解析 {len(ambiguous)}；次要：无法判定 {len(blocked)}）："
        )
        lines.extend("  " + a for a in attention)
        if secondary:
            lines.append("  - —— 以下为次要项（无法判定，不构成缺陷证据）——")
            lines.extend("  " + a for a in secondary)
    else:
        lines.append("- 无需人工关注项。")

    lines += ["", "## 1. 引文存在性（引用身份 = 发表版；预印本只作抓取源）", ""]
    lines.append("| ref | 被引文献 | 发表版身份 | venue | 孪生 | 判定 | 互认来源 |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in rows:
        identity = row["identity"]
        cited = _cell(identity.title or row.get("ref_text") or "", 48)
        lines.append(
            f"| {row['ref_id']} | {cited} | {identity.id_type}:{_cell(identity.key, 40)} | "
            f"{_cell(str(identity.venue) + ' ' + str(identity.year), 30)} | {identity.preprint_id or '—'} | "
            f"**{row['verdict']}** | {'+'.join(identity.sources) or '—'} |"
        )
    if ambiguous:
        lines += ["", "### 1.2 检索留痕（ambiguous/unresolved）", ""]
        for row in ambiguous:
            identity = row["identity"]
            lines.append(f"- **{row['ref_id']}** {row['verdict']}: {identity.title or (row.get('ref_text') or '')[:60]}")
            for cand in identity.candidates[:6]:
                if cand.get("error"):
                    lines.append(f"  - query error ({cand.get('source')}): {cand['error']}")
                else:
                    lines.append(
                        f"  - {cand.get('source')}: {cand.get('title')} ({cand.get('year')}) {cand.get('venue')}"
                    )
    if fidelity:
        lines += ["", "## 2. 归因一致性：需整改问题（重点）", ""]
        if defects:
            lines += [f"### 2.1 归因失真（contradicted / overstated，{len(defects)} 条，最高优先）", ""]
            for item in defects:
                lines.extend(_expand(item))
                lines.append("")
        if ungrounded:
            lines += [f"### 2.2 引用无依据（not-found，{len(ungrounded)} 条）", ""]
            for item in ungrounded:
                lines.extend(_expand(item))
                lines.append("")

    if blocked:
        lines += ["", "## 3. 无法判定（次要；不构成缺陷证据）", ""]
        if blocked_fulltext:
            lines += [f"### 3.1 被引全文不可得（EC-1，{len(blocked_fulltext)} 条）", ""]
            for item in blocked_fulltext:
                lines.extend(_expand(item, with_fix=False))
                lines.append("  - 处置：人工获取被引全文（付费墙/撤稿/抓取失败）后复核归因，当前不计入缺陷。")
                lines.append("")
        if blocked_window:
            lines += [f"### 3.2 检索窗口 / 引文锚不足（{len(blocked_window)} 条）", ""]
            for item in blocked_window:
                lines.extend(_expand(item, with_fix=False))
                lines.append("  - 处置：补充论文章节号/表号等引文锚或扩大检索窗口后重跑，当前不计入缺陷。")
                lines.append("")

    if ok:
        lines += ["", f"## 4. 归因无问题（supported，{len(ok)} 条）", ""]
        lines.append("| 引用语境 | 引用 | 判定 | 依据 |")
        lines.append("|---|---|---|---|")
        for item in ok:
            lines.append(
                f"| {_cell(sentence_for(item.context_id))} | {item.context_id} | "
                f"`{item.verdict}`（{item.tier}） | {item.rationale} |"
            )

    if fidelity:
        lines += ["", "## 5. 综合整改意见", ""]
        n_def, n_un, n_blk = len(defects), len(ungrounded), len(blocked)
        lines.append(
            f"**总体**：{len(fidelity)} 条归因判定中 {n_def + n_un} 条需整改"
            f"（归因失真 {n_def}、引用无依据 {n_un}），另有 {n_blk} 条无法判定（次要）。按优先级处置："
        )
        lines.append("")
        if n_def:
            lines.append(
                f"1. **P0/P1 归因失真（{n_def} 条）**：行文断言超出甚至违背被引论文的实际陈述，属学术规范问题，逐条见 §2.1。"
                "contradicted 类先更正归因（修正分组/换引），overstated 类降调至被引原文范围或改述为本文推断并去引；定稿前应全部清零。"
            )
        if n_un:
            lines.append(
                f"2. **P2 引用无依据（{n_un} 条）**：断言在被引文中找不到依据，逐条见 §2.2。"
                "若属对领域现状的归纳句挂引，改述为「本文归纳」并去引或改挂综述性文献；"
                "若属具体方法归因，核对是否引错篇目——换引真正支撑的文献或删断言。"
            )
        if ambiguous:
            refs = "、".join(str(r["ref_id"]) for r in ambiguous)
            lines.append(
                f"3. **P3 引文条目整改（存在性侧 {len(ambiguous)} 条）**：{refs} 身份未解析（§1.2）。"
                "常见根因：条目缺正式出版信息（arXiv 自注格式）、导出残留（如 OpenReview「20xxb」后缀混入 venue）、同篇双条目重复。"
                "补全出版信息、清理格式、合并重复条目后重跑存在性核验。"
            )
        if n_blk:
            lines.append(
                f"4. **P4 无法判定（{n_blk} 条，次要）**：见 §3——{len(blocked_fulltext)} 条被引全文不可得，"
                f"人工获取全文后复核；{len(blocked_window)} 条检索窗口/引文锚不足，提供章节号/表号后可提高定位精度重跑。"
            )
        if not (n_def or n_un or ambiguous):
            lines.append("无需整改项；无法判定项按 §3 处置即可。" if n_blk else "无需整改项。")
    return "\n".join(lines) + "\n"


def resolve_fidelity_limit(raw: int | None) -> int:
    """CLI quota translation: ``--fidelity-limit`` 0/None = config default.

    The dispatcher flag documents "0 = config default FIDELITY_DEFAULT_LIMIT";
    ``verify_fidelity``'s own ``limit`` treats 0 as unlimited, so the translation
    happens here — a bare run gets the quota, not the whole corpus.
    """
    return int(raw or 0) or FIDELITY_DEFAULT_LIMIT


def run(args: Any) -> int:
    """audit_paper_reliability orchestrator (AC-1/AC-2/AC-3)."""
    from embodied_learning.knowledge.pool import DEFAULT_POOL_ROOT

    pool_root = Path(getattr(args, "pool_root", DEFAULT_POOL_ROOT)).expanduser()
    extraction = load_extraction(str(args.paper), pool_root)
    cache_path = Path(getattr(args, "identity_cache", "") or (pool_root.parent / "work" / "identity-cache.json"))
    cache = load_cache(cache_path)
    rows: list[dict] = []
    identities: dict[str, PaperIdentity] = {}
    for ref in extraction.get("references") or []:
        identity = resolve_reference(ref, cache=cache, no_cache=bool(getattr(args, "no_cache", False)))
        identities[str(ref.get("id"))] = identity
        rows.append(
            {
                "ref_id": str(ref.get("id")),
                "ref_text": str(ref.get("text") or ""),
                "verdict": existence_verdict(ref, identity),
                "identity": identity,
            }
        )
    save_cache(cache_path, cache)

    fidelity: list[FidelityResult] = []
    judgments: list[Judgment] = []
    replay_mismatches: list[str] = []
    if getattr(args, "fidelity", False):
        from embodied_learning.harness import claude as harness

        complete_fn: CompleteFn = lambda prompt: harness.complete(
            prompt, timeout_s=FIDELITY_LLM_TIMEOUT_S, label="fidelity"
        ).stdout
        if getattr(args, "replay", False):
            judgments = load_judgments(cache_path.parent / "judgments.jsonl")
            judgments, replay_mismatches = replay_judgments(judgments, complete_fn=complete_fn)
            save_judgments(cache_path.parent / "judgments.jsonl", judgments)
            for index, judgment in enumerate(judgments):
                fidelity.append(
                    FidelityResult(
                        context_id=f"replay#{index}",
                        verdict=str(judgment.output.get("verdict") or "unverifiable"),
                        tier="llm",
                        quote=str(judgment.output.get("quote") or ""),
                        locator="",
                        rationale=str(judgment.output.get("rationale") or "")
                        + (" | replay ok" if judgment.replayed else " | replay MISMATCH"),
                        judgment=judgment.to_dict(),
                    )
                )
        else:
            fidelity, judgments = verify_fidelity(
                extraction,
                identities,
                limit=resolve_fidelity_limit(getattr(args, "fidelity_limit", None)),
                complete_fn=complete_fn,
                cited_text_fn=lambda identity: pooled_cited_text(identity, pool_root),
            )
            save_judgments(cache_path.parent / "judgments.jsonl", judgments)

    report = render_report(extraction, rows, fidelity)
    output = getattr(args, "output", None)
    if output:
        Path(output).expanduser().write_text(report, encoding="utf-8")
    else:
        print(report)
    if getattr(args, "json", False):
        payload = {
            "existence": [
                {"ref_id": r["ref_id"], "verdict": r["verdict"], "identity": r["identity"].to_dict()}
                for r in rows
            ],
            "fidelity": [f.to_dict() for f in fidelity],
            "judgments": [j.to_dict() for j in judgments],
        }
        json_path = Path(output).with_suffix(".json") if output else cache_path.parent / "reliability-audit.json"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    bad_existence = any(r["verdict"] in ("ambiguous", "unresolved") for r in rows)
    contradicted = any(f.verdict == "contradicted" for f in fidelity)
    vocab_violations = [
        r for r in rows if r["verdict"] not in EXISTENCE_VERDICTS
    ] + [f for f in fidelity if f.verdict not in FIDELITY_VERDICTS]
    if vocab_violations:
        raise ValueError("verdict vocabulary violation")  # programming error, never a report outcome
    if bad_existence or contradicted or replay_mismatches:
        return 1
    return 0
