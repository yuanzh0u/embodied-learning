"""Program two business: draft citation audit + material cards (specs/001-evidence-apps).

对内工作台：真实论文写作的两件事 ——

1. **草稿审计**（AC-4/AC-5）：草稿引用逐条判 `valid` / `missing` / `unsupported`；
   挂证据的句子与事件 claim 做两级一致性核验（确定性数字/范围/立场门 → LLM 措辞
   漂移），偏离报 error、漂移报 warning。
2. **素材卡**（AC-6/D5）：证据事件按主题/论文/立场检索成随笔素材卡，挂接到草稿
   段落；每张卡硬回指 event_id + locator（缺任一拒绝出卡），无命中明示
   （EC-5，非失败）。

Flag 表与子命令在 dispatcher `desk.py`（ADR 0005）；LLM 措辞只出自
``harness/prompt.py`` 的 ``evidence_prose_consistency_prompt``。
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from embodied_learning.config import (
    EVENT_TITLE_SIM_THRESHOLD,
    PROSE_LEVELS,
    VALIDITY_STATES,
)
from embodied_learning.harness.prompt import evidence_prose_consistency_prompt
from embodied_learning.knowledge import citation_verify
from embodied_learning.knowledge.paper_identity import (
    PaperIdentity,
    resolve_reference,
    title_similarity,
)
from embodied_learning.utils.arxiv_id import normalize_arxiv_id

CompleteFn = Callable[[str], str]

_LATEX_RE = re.compile(r"\\cite[a-zA-Z]*\{([^}]+)\}")
_NUMERIC_RE = re.compile(r"\[(\d+(?:\s*[,，]\s*\d+)*)\]")
_AUTHOR_YEAR_RE = re.compile(
    r"\(([A-Z][A-Za-z'’\-]+(?:\s+et al\.?|\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+)?),?\s+((?:19|20)\d{2}[a-z]?)\)"
)
_URL_RE = re.compile(
    r"(?:https?://)?(?:arxiv\.org/abs/|doi\.org/)([^\s)\]}>,;\"']+)", re.IGNORECASE
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(\S.*)$", re.MULTILINE)
_REFERENCES_HEADING_RE = re.compile(r"^#{1,6}\s+.*(?:references|参考文献).*$", re.MULTILINE | re.IGNORECASE)
_SENTENCE_BOUNDARY_RE = re.compile(r"[。！？!?\n]")


# ---------------------------------------------------------------------------
# draft parsing (P-D9)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DraftCitation:
    raw: str
    form: str  # "latex-key" | "numeric" | "author-year" | "url"
    key: str
    span: tuple[int, int]
    sentence: str


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    """Sentence (or line) spans with offsets — the consistency-check unit."""
    spans: list[tuple[int, int, str]] = []
    start = 0
    for match in _SENTENCE_BOUNDARY_RE.finditer(text):
        end = match.end()
        seg = text[start:end].strip()
        if seg:
            spans.append((start, end, seg))
        start = end
    seg = text[start:].strip()
    if seg:
        spans.append((start, len(text), seg))
    return spans


def _sentence_at(spans: list[tuple[int, int, str]], pos: int) -> str:
    for start, end, seg in spans:
        if start <= pos < end:
            return seg
    return ""


def extract_draft_citations(text: str) -> list[DraftCitation]:
    """All four citation forms (P-D9), each with span + containing sentence.

    The References/参考文献 section is bibliography, not prose: its ``[8] …``
    entries and embedded URLs are book info, not citation usages, so the scan
    stops at that heading (the bib table itself still parses it, see
    ``draft_reference_entries``）。
    """
    heading = _REFERENCES_HEADING_RE.search(text)
    if heading:
        text = text[: heading.start()]
    spans = split_sentences(text)
    out: list[DraftCitation] = []

    def add(form: str, key: str, match: re.Match) -> None:
        out.append(
            DraftCitation(
                raw=match.group(0),
                form=form,
                key=key,
                span=match.span(),
                sentence=_sentence_at(spans, match.start()),
            )
        )

    for match in _LATEX_RE.finditer(text):
        for key in match.group(1).split(","):
            key = key.strip()
            if key:
                add("latex-key", key, match)
    for match in _NUMERIC_RE.finditer(text):
        for key in re.split(r"[,，]", match.group(1)):
            key = key.strip()
            if key:
                add("numeric", key, match)
    for match in _AUTHOR_YEAR_RE.finditer(text):
        surname = match.group(1).split(" et")[0].split(" and")[0].split(" &")[0].strip()
        add("author-year", f"{surname.lower()}-{match.group(2)}", match)
    for match in _URL_RE.finditer(text):
        add("url", match.group(1).rstrip("."), match)
    out.sort(key=lambda c: c.span[0])
    return out


def draft_reference_entries(text: str) -> dict[str, str]:
    """Bib entries from the draft's own References/参考文献 section.

    Lines like ``[3] J. Barron. …`` → ``{"3": "J. Barron. …"}``. Only the
    numbered form is auto-parsed; anything richer goes through ``--bib``.
    """
    match = _REFERENCES_HEADING_RE.search(text)
    if not match:
        return {}
    out: dict[str, str] = {}
    for line in text[match.end() :].splitlines():
        entry = re.match(r"^\s*\[(\d+)\]\s+(\S.*)$", line)
        if entry:
            out[entry.group(1)] = entry.group(2).strip()
    return out


def load_bib_table(path: Path | str) -> dict[str, str]:
    """``--bib`` simplified entry table: JSON ``{"key": "text"}`` or
    ``[{"key": …, "text": …}]`` (the plan's 简化条目表 — no .bib parser)."""
    raw = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if isinstance(raw, list):
        return {str(item["key"]): str(item["text"]) for item in raw}
    raise ValueError("--bib must be a JSON object or list of {key, text}")


# ---------------------------------------------------------------------------
# evidence set + paper matching
# ---------------------------------------------------------------------------


def load_evidence_events(paths: list[Path | str]) -> list[dict]:
    """Evidence JSONL loader — same event_id de-dup contract as review packets
    (combining several runs' evidence must not double-count one event)."""
    from embodied_learning.writer.packet import load_events

    return load_events([Path(p).expanduser() for p in paths])


def _event_paper_keys(event: dict) -> set[str]:
    paper = event.get("paper") or {}
    identity = paper.get("identity") or {}
    keys = {
        normalize_arxiv_id(paper.get("arxiv_id") or ""),
        normalize_arxiv_id(paper.get("preprint_id") or ""),
        str(paper.get("doi") or "").lower(),
        str(identity.get("key") or "").lower(),
        normalize_arxiv_id(identity.get("preprint_id") or ""),
    }
    return {k for k in keys if k}


def events_for_identity(events: list[dict], identity: PaperIdentity | None) -> list[dict]:
    """Evidence events whose paper agrees with the citation's identity (AC-4)."""
    if identity is None:
        return []
    wanted = {
        str(identity.key or "").lower(),
        normalize_arxiv_id(identity.preprint_id or ""),
        str(identity.doi or "").lower(),
    }
    wanted = {w for w in wanted if w}
    out = []
    for event in events:
        if wanted & _event_paper_keys(event):
            out.append(event)
            continue
        title = str((event.get("paper") or {}).get("title") or "")
        if identity.title and title and title_similarity(identity.title, title) >= EVENT_TITLE_SIM_THRESHOLD:
            out.append(event)
    return out


# ---------------------------------------------------------------------------
# citation validity (AC-4 / EC-4)
# ---------------------------------------------------------------------------


@dataclass
class CitationEntry:
    citation: DraftCitation
    state: str  # valid | missing | unsupported
    mapped_key: str
    identity: PaperIdentity | None
    suggestion: str = ""
    event_ids: tuple[str, ...] = ()
    matched: tuple[dict, ...] = ()  # the matching events themselves (audit reuses, never re-scans)


@dataclass
class ConsistencyFinding:
    sentence: str
    event_id: str
    level: str  # ok | warning | error
    tier: str  # deterministic | llm
    rationale: str


@dataclass
class DraftAudit:
    entries: list[CitationEntry] = field(default_factory=list)
    findings: list[ConsistencyFinding] = field(default_factory=list)

    def exit_breach(self) -> bool:
        """AC-4/AC-5 exit contract: missing/unsupported/error → 1."""
        if any(e.state in ("missing", "unsupported") for e in self.entries):
            return True
        return any(f.level == "error" for f in self.findings)


def _mapped_bib_key(citation: DraftCitation, bib: dict[str, str]) -> str:
    """Citation → bib table key ('' = 悬空)."""
    key = citation.key
    if citation.form in ("latex-key", "numeric"):
        return key if key in bib else ""
    if citation.form == "author-year":
        if key in bib:
            return key
        surname, _, year = key.rpartition("-")
        for bib_key, text in bib.items():
            if surname and surname.lower() in text.lower() and year in text:
                return bib_key
        return ""
    if citation.form == "url":
        for bib_key, text in bib.items():
            if key.lower() in text.lower():
                return bib_key
        return key  # the URL is its own key (literal identity, no bib needed)
    return ""


def _nearest_keys(key: str, bib: dict[str, str]) -> str:
    """EC-4: nearest candidate keys for a dangling citation."""
    if not bib:
        return ""
    matches = difflib.get_close_matches(key, list(bib), n=2, cutoff=0.4)
    return ", ".join(matches)


def resolve_citation(
    citation: DraftCitation,
    bib: dict[str, str],
    events: list[dict],
    *,
    cache: dict | None = None,
    fetcher: Any = None,
) -> CitationEntry:
    mapped = _mapped_bib_key(citation, bib)
    if not mapped:
        return CitationEntry(
            citation=citation,
            state="missing",
            mapped_key="",
            identity=None,
            suggestion=_nearest_keys(citation.key, bib),
        )
    if citation.form == "url":
        normalized = citation.key
        ref_text = f"arXiv:{normalized}" if "/" not in normalized else f"doi:{normalized}"
    else:
        ref_text = bib.get(mapped, "")
    identity = resolve_reference(
        {"id": mapped, "text": ref_text}, cache=cache, fetcher=fetcher
    )
    if identity.resolution != "resolved":
        return CitationEntry(
            citation=citation,
            state="missing",
            mapped_key=mapped,
            identity=identity,
            suggestion=_nearest_keys(citation.key, bib),
        )
    matched = events_for_identity(events, identity)
    if not matched:
        return CitationEntry(
            citation=citation,
            state="unsupported",
            mapped_key=mapped,
            identity=identity,
        )
    return CitationEntry(
        citation=citation,
        state="valid",
        mapped_key=mapped,
        identity=identity,
        event_ids=tuple(str(e.get("event_id") or "") for e in matched),
        matched=tuple(matched),
    )


# ---------------------------------------------------------------------------
# evidence↔prose consistency (AC-5, two tiers)
# ---------------------------------------------------------------------------


def check_consistency(
    sentence: str,
    event: dict,
    *,
    complete_fn: CompleteFn | None = None,
) -> ConsistencyFinding:
    """Deterministic number/range/stance gate first (P-D6 primitives), then the
    LLM wording-drift tier (evidence_prose_consistency_prompt)."""
    event_id = str(event.get("event_id") or "")
    evidence = event.get("evidence") or {}
    claim_text = "\n".join(
        str(part) for part in (event.get("claim"), evidence.get("summary"), evidence.get("short_quote")) if part
    )
    verdict, _, rationale = citation_verify.tier_a(sentence, claim_text)
    if verdict == "contradicted":
        return ConsistencyFinding(
            sentence=sentence,
            event_id=event_id,
            level="error",
            tier="deterministic",
            rationale=rationale,
        )
    if complete_fn is None:
        return ConsistencyFinding(
            sentence=sentence,
            event_id=event_id,
            level="ok" if verdict == "supported" else "warning",
            tier="deterministic",
            rationale=rationale or "deterministic-only (no LLM channel)",
        )
    raw = complete_fn(evidence_prose_consistency_prompt(sentence, event)) or ""
    level, why = "warning", ""
    payload = citation_verify.parse_verdict(raw)
    candidate = str(payload.get("level") or "").strip().lower()
    why = str(payload.get("rationale") or "")
    if candidate in PROSE_LEVELS:
        level = candidate
    elif payload:
        why = f"unparseable level {candidate!r}; " + why
    else:
        why = "unparseable LLM output; " + raw[:120]
    return ConsistencyFinding(
        sentence=sentence,
        event_id=event_id,
        level=level,
        tier="llm",
        rationale=why,
    )


def audit_draft(
    text: str,
    events: list[dict],
    *,
    bib: dict[str, str] | None = None,
    complete_fn: CompleteFn | None = None,
    cache: dict | None = None,
    fetcher: Any = None,
) -> DraftAudit:
    table = dict(bib or {})
    table.update(draft_reference_entries(text))
    audit = DraftAudit()
    checked: set[tuple[str, str]] = set()
    for citation in extract_draft_citations(text):
        entry = resolve_citation(citation, table, events, cache=cache, fetcher=fetcher)
        audit.entries.append(entry)
        if entry.state != "valid" or not citation.sentence:
            continue
        for event in entry.matched:
            event_id = str(event.get("event_id") or "")
            marker = (citation.sentence, event_id)
            if not event_id or marker in checked:
                continue
            checked.add(marker)
            audit.findings.append(
                check_consistency(citation.sentence, event, complete_fn=complete_fn)
            )
    return audit


# ---------------------------------------------------------------------------
# material cards (AC-6 / D5 / EC-5)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MaterialCard:
    event_id: str
    locator: str
    claim: str
    quote: str
    stance: str
    topic: str


def _matches_query(event: dict, query: str) -> bool:
    evidence = event.get("evidence") or {}
    haystack = "\n".join(
        str(part)
        for part in (event.get("claim"), evidence.get("summary"), evidence.get("short_quote"))
        if part
    ).lower()
    if query.lower() in haystack:
        return True
    tokens = [t for t in re.split(r"\W+", query.lower()) if len(t) > 2]
    if not tokens:
        return False
    visible = sum(1 for t in tokens if t in haystack)
    return visible >= max(1, (len(tokens) + 1) // 2)


def material_cards(
    events: list[dict],
    *,
    topic: str = "",
    stance: str = "",
    paper: str = "",
    query: str = "",
    limit: int = 0,
) -> tuple[list[MaterialCard], int]:
    """Substring + token filter (no LLM). Returns (cards, skipped_no_anchor).
    D5 hard rule: an event without event_id/locator never becomes a card."""
    skipped = 0
    out: list[MaterialCard] = []
    for event in events:
        event_id = str(event.get("event_id") or "")
        evidence = event.get("evidence") or {}
        locator = str(evidence.get("locator") or "")
        if not event_id or not locator:
            skipped += 1
            continue
        paper_obj = event.get("paper") or {}
        if topic:
            blob = f"{event.get('topic') or ''} {event.get('topic_id') or ''}"
            if topic.lower() not in blob.lower():
                continue
        if stance and str(event.get("stance") or "") != stance:
            continue
        if paper:
            blob = f"{paper_obj.get('title') or ''} {paper_obj.get('arxiv_id') or ''}"
            identity = paper_obj.get("identity") or {}
            blob += f" {identity.get('key') or ''}"
            if paper.lower() not in blob.lower():
                continue
        if query and not _matches_query(event, query):
            continue
        out.append(
            MaterialCard(
                event_id=event_id,
                locator=locator,
                claim=str(event.get("claim") or ""),
                quote=str(evidence.get("short_quote") or ""),
                stance=str(event.get("stance") or ""),
                topic=str(event.get("topic") or ""),
            )
        )
        if limit and len(out) >= limit:
            break
    return out, skipped


def draft_headings(text: str) -> list[str]:
    return [m.group(2).strip() for m in _HEADING_RE.finditer(text)]


def attach_cards_to_draft(cards: list[MaterialCard], draft_text: str) -> dict[str, str]:
    """event_id → draft heading (段落标题匹配): first heading sharing a
    meaningful token with the card's topic/claim."""
    headings = draft_headings(draft_text)
    attachments: dict[str, str] = {}
    for card in cards:
        needle = f"{card.topic} {card.claim}".lower()
        for heading in headings:
            tokens = [t for t in re.split(r"\W+", heading.lower()) if len(t) > 1]
            if heading.lower() in needle or any(t in needle for t in tokens):
                attachments[card.event_id] = heading
                break
    return attachments


def render_material_markdown(
    cards: list[MaterialCard],
    attachments: dict[str, str],
    *,
    criteria: str = "",
) -> str:
    """随笔形态素材卡；挂接关系进本报告（AC-6）。"""
    if not cards:
        return "无可用素材（EC-5：检索条件无命中，非失败）\n"
    lines = [f"# 素材卡（{len(cards)} 张）", ""]
    if criteria:
        lines += [f"检索条件：{criteria}", ""]
    lines += ["## 挂接关系", "", "| event_id | 段落锚 |", "|---|---|"]
    attached = [c for c in cards if attachments.get(c.event_id)]
    for card in attached:
        lines.append(f"| {card.event_id} | {attachments[card.event_id]} |")
    if not attached:
        lines.append("| — | 无挂接 |")
    grouped: dict[str, list[MaterialCard]] = {}
    for card in cards:
        grouped.setdefault(attachments.get(card.event_id, ""), []).append(card)
    for heading, group in grouped.items():
        lines += ["", f"## {heading or '未挂接'}", ""]
        for card in group:
            lines += [
                f"- **{card.claim}**",
                f"  - 回指：{card.event_id} @ {card.locator}",
                f"  - stance：{card.stance}｜topic：{card.topic}",
            ]
            if card.quote:
                lines.append(f"  - quote：{card.quote[:200]}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# audit report
# ---------------------------------------------------------------------------


def render_audit_markdown(audits: list[tuple[str, DraftAudit]]) -> str:
    total = sum(len(audit.entries) for _, audit in audits)
    lines = ["# 草稿审计", ""]
    counts: dict[str, int] = {state: 0 for state in VALIDITY_STATES}
    levels: dict[str, int] = {level: 0 for level in PROSE_LEVELS}
    for _, audit in audits:
        for entry in audit.entries:
            counts[entry.state] = counts.get(entry.state, 0) + 1
        for finding in audit.findings:
            levels[finding.level] = levels.get(finding.level, 0) + 1
    lines.append(
        f"引用 {total} 条：valid {counts['valid']} / missing {counts['missing']} / unsupported {counts['unsupported']}。"
    )
    lines.append(
        f"一致性判定 {sum(levels.values())} 条：error {levels['error']} / warning {levels['warning']} / ok {levels['ok']}。"
    )
    for draft_name, audit in audits:
        lines += ["", f"## {draft_name}", "", "| # | 形态 | 引用 | 键 | 状态 | 身份 | 建议 |", "|---|---|---|---|---|---|---|"]
        for index, entry in enumerate(audit.entries, 1):
            identity = entry.identity
            id_text = f"{identity.id_type}:{identity.key}" if identity and identity.resolution == "resolved" else "—"
            lines.append(
                f"| {index} | {entry.citation.form} | {entry.citation.raw[:40]} | "
                f"{entry.mapped_key or '—'} | {entry.state} | {id_text} | {entry.suggestion or '—'} |"
            )
        dangling = [e for e in audit.entries if e.state == "missing"]
        if dangling:
            lines += ["", "### 悬空键建议（EC-4）", ""]
            for entry in dangling:
                lines.append(
                    f"- `{entry.citation.key}` → 最近候选：{entry.suggestion or '无（键表为空）'}"
                )
        if audit.findings:
            lines += ["", "### 证据-行文一致性（两级）", ""]
            for finding in audit.findings:
                lines.append(
                    f"- `{finding.level}`（{finding.tier}，{finding.event_id}）："
                    f"{finding.sentence[:80]} —— {finding.rationale}"
                )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# orchestration (run(args); flags live in desk.py)
# ---------------------------------------------------------------------------


def _default_complete_fn() -> CompleteFn:
    from embodied_learning import config
    from embodied_learning.harness import claude as harness

    def _complete(prompt: str) -> str:
        return harness.complete(
            prompt,
            timeout_s=config.PROSE_CONSISTENCY_TIMEOUT_S,
            label="evidence-prose",
        ).stdout

    return _complete


def _run_audit(args: Any) -> int:
    events = load_evidence_events(list(getattr(args, "evidence_jsonl", None) or []))
    bib: dict[str, str] = {}
    bib_arg = getattr(args, "bib", None)
    if bib_arg:
        bib = load_bib_table(bib_arg)
    complete_fn = getattr(args, "complete_fn", None)
    if complete_fn is None and not getattr(args, "no_llm", False):
        complete_fn = _default_complete_fn()
    cache: dict = {}
    audits: list[tuple[str, DraftAudit]] = []
    for draft in getattr(args, "draft", None) or []:
        text = Path(draft).expanduser().read_text(encoding="utf-8")
        audits.append((Path(draft).name, audit_draft(text, events, bib=bib, complete_fn=complete_fn, cache=cache)))
    report = render_audit_markdown(audits)
    output = getattr(args, "output", None)
    if output:
        Path(output).expanduser().write_text(report, encoding="utf-8")
    else:
        print(report)
    if getattr(args, "json", False):
        payload = {
            "drafts": [
                {
                    "draft": name,
                    "citations": [
                        {
                            "raw": e.citation.raw,
                            "form": e.citation.form,
                            "key": e.citation.key,
                            "state": e.state,
                            "mapped_key": e.mapped_key,
                            "identity": e.identity.to_dict() if e.identity else None,
                            "suggestion": e.suggestion,
                            "event_ids": list(e.event_ids),
                        }
                        for e in audit.entries
                    ],
                    "consistency": [
                        {
                            "sentence": f.sentence,
                            "event_id": f.event_id,
                            "level": f.level,
                            "tier": f.tier,
                            "rationale": f.rationale,
                        }
                        for f in audit.findings
                    ],
                }
                for name, audit in audits
            ]
        }
        json_path = Path(output).with_suffix(".json") if output else Path("draft-audit.json")
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if any(audit.exit_breach() for _, audit in audits) else 0


def _run_material(args: Any) -> int:
    events = load_evidence_events(list(getattr(args, "evidence_jsonl", None) or []))
    cards, skipped = material_cards(
        events,
        topic=str(getattr(args, "topic", "") or ""),
        stance=str(getattr(args, "stance", "") or ""),
        paper=str(getattr(args, "paper", "") or ""),
        query=str(getattr(args, "query", "") or ""),
        limit=int(getattr(args, "limit", 0) or 0),
    )
    attachments: dict[str, str] = {}
    attach = getattr(args, "attach", None)
    if attach and cards:
        draft_text = Path(attach).expanduser().read_text(encoding="utf-8")
        attachments = attach_cards_to_draft(cards, draft_text)
    criteria = " ".join(
        f"{name}={value}"
        for name, value in (
            ("topic", getattr(args, "topic", "")),
            ("stance", getattr(args, "stance", "")),
            ("paper", getattr(args, "paper", "")),
            ("query", getattr(args, "query", "")),
        )
        if value
    )
    report = render_material_markdown(cards, attachments, criteria=criteria)
    if skipped:
        report += f"\n（D5：{skipped} 个事件缺 event_id/locator，拒绝出卡）\n"
    output = getattr(args, "output", None)
    if output:
        Path(output).expanduser().write_text(report, encoding="utf-8")
    else:
        print(report)
    return 0  # EC-5 无命中是明示，非失败


def run(args: Any) -> int:
    """paper_writing_desk orchestrator (AC-4/AC-5/AC-6)."""
    if getattr(args, "command", "") == "material":
        return _run_material(args)
    return _run_audit(args)
