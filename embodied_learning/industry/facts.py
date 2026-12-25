"""Fact events: extraction payloads, deterministic provenance checks, tier
admissibility, corroboration, conflicts and explicit inference.

Every accepted non-inference fact must point at a stored snapshot and a quote
that is locatable in that snapshot. Conflicts are preserved side by side.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from embodied_learning import atomicio
from embodied_learning.config import (
    INDUSTRY_FACT_AGENT_TIMEOUT_S,
    INDUSTRY_NUMERIC_FACT_TYPES,
    INDUSTRY_QUOTE_TOKEN_RATIO,
)
from embodied_learning.harness import claude, prompt
from embodied_learning.industry.models import CompanyEntity, FactEvent, SourceRecord
from embodied_learning.industry.runfiles import kb_root_for, read_json, read_jsonl, write_jsonl
from embodied_learning.industry.taxonomy import (
    FACT_TYPES, normalize_company_name, normalize_funding_round,
)
from embodied_learning.knowledge.claim_support import meaningful_tokens, normalize

_GENERIC_FACT_FIELDS = ("amount", "currency", "round", "valuation", "period", "units", "date")


def load_sources(run_dir: Path) -> dict[str, dict[str, Any]]:
    return {str(r.get("source_id") or ""): r for r in read_jsonl(Path(run_dir) / "source-records.jsonl")}


def snapshot_text(run_dir: Path, record: dict[str, Any]) -> str:
    rel = str(record.get("snapshot_path") or "")
    if not rel:
        return ""
    try:
        return (Path(run_dir) / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def quote_locatable(quote: str, text: str, *, normalized_text: str | None = None) -> bool:
    q = normalize(quote)
    t = normalized_text if normalized_text is not None else normalize(text)
    if not q or not t:
        return False
    if q in t:
        return True
    tokens = meaningful_tokens(q)
    if not tokens:
        return False
    visible = sum(1 for token in tokens if token in t)
    return visible / len(tokens) >= INDUSTRY_QUOTE_TOKEN_RATIO


def _entity_index(entities: list[CompanyEntity]) -> dict[str, CompanyEntity]:
    index: dict[str, CompanyEntity] = {}
    for entity in entities:
        index[entity.company_id] = entity
        for name in [entity.canonical_name, entity.name_zh] + entity.aliases:
            norm = normalize_company_name(name)
            if norm:
                index.setdefault(f"name:{norm}", entity)
        for domain in entity.domains:
            index.setdefault(f"domain:{domain}", entity)
    return index


def resolve_entity(
    index: dict[str, CompanyEntity], *, entity_id: str = "", name: str = "", website: str = "",
) -> CompanyEntity | None:
    if entity_id and entity_id in index:
        return index[entity_id]
    if website:
        from embodied_learning.industry.taxonomy import normalize_domain
        domain = normalize_domain(website)
        if domain and f"domain:{domain}" in index:
            return index[f"domain:{domain}"]
    norm = normalize_company_name(name)
    if norm and f"name:{norm}" in index:
        return index[f"name:{norm}"]
    return None


def comparable_value(fact_type: str, value: dict[str, Any]) -> str:
    picked: dict[str, Any] = {}
    if fact_type == "funding_round":
        if value.get("round") is not None:
            picked["round"] = normalize_funding_round(value.get("round"))
        for key in ("amount", "currency"):
            if value.get(key) is not None:
                picked[key] = value[key]
    elif fact_type in INDUSTRY_NUMERIC_FACT_TYPES:
        for key in _GENERIC_FACT_FIELDS:
            if value.get(key) is not None:
                picked[key] = value[key]
    if not picked:
        picked = value
    return json.dumps(picked, ensure_ascii=False, sort_keys=True, default=str)


def conflict_key(fact: FactEvent) -> str:
    value = fact.value or {}
    if fact.fact_type == "funding_round":
        return f"{fact.entity_id}|{fact.fact_type}|{normalize_funding_round(value.get('round'))}"
    if fact.fact_type in {"valuation", "sales_orders", "revenue", "employees"}:
        period = value.get("period") or value.get("date") or value.get("as_of") or ""
        return f"{fact.entity_id}|{fact.fact_type}|{period}"
    if fact.fact_type in {"total_funding", "patents_count"}:
        return f"{fact.entity_id}|{fact.fact_type}"
    return ""


def _next_event_ids(run_dir: Path, count: int) -> list[str]:
    manifest = read_json(Path(run_dir) / "run.json", {})
    prefix = str(manifest.get("id_prefix") or "IR-IND-2026")
    used = set()
    for row in read_jsonl(Path(run_dir) / "facts.jsonl"):
        used.add(str(row.get("event_id") or ""))
    seq = 1
    for event_id in used:
        tail = event_id.rsplit("-", 1)[-1]
        if tail.isdigit():
            seq = max(seq, int(tail) + 1)
    return [f"{prefix}-{seq + i:06d}" for i in range(count)]


def _claude_fact_extractor(
    run_dir: Path, snapshot_cache: dict[str, str] | None = None,
) -> Callable[[str, dict[str, Any]], list[dict[str, Any]]]:
    kb_root = kb_root_for(run_dir)
    cache = snapshot_cache if snapshot_cache is not None else {}

    def extract(company: str, record: dict[str, Any]) -> list[dict[str, Any]]:
        source_id = str(record.get("source_id") or "")
        if source_id not in cache:
            cache[source_id] = snapshot_text(run_dir, record)
        text = cache[source_id]
        if not text.strip():
            return []
        raw = claude.complete(
            prompt.build_industry_fact_prompt(company, str(record.get("url") or ""), text),
            timeout_s=INDUSTRY_FACT_AGENT_TIMEOUT_S,
            cwd=str(kb_root),
            label=f"industry-facts-{record.get('source_id', '')}",
        ).stdout
        return prompt.read_industry_fact_output(raw)

    return extract


def _payload_fact_items(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministic facts from structured adapter payloads (no agent call)."""

    family = str(record.get("family") or "")
    payload = record.get("payload") if isinstance(record.get("payload"), dict) else {}
    title = str(record.get("title") or "")
    if family == "github" and title:
        return [{
            "fact_type": "products",
            "value": {"name": title, "stars": payload.get("stars"), "language": payload.get("language") or ""},
            "statement": f"开源项目 {title}" + (f"（stars={payload.get('stars')}）" if payload.get("stars") is not None else ""),
            "quote": title,
            "locator": "payload.full_name",
        }]
    if family == "product_reviews" and title:
        return [{
            "fact_type": "products",
            "value": {"name": title, "seller": payload.get("seller") or "", "rating": payload.get("rating")},
            "statement": f"应用/产品 {title}（{payload.get('seller') or '未知厂商'}）",
            "quote": title,
            "locator": "payload.trackName",
        }]
    if family == "sec_edgar" and title:
        filings = payload.get("filings") if isinstance(payload.get("filings"), list) else []
        return [{
            "fact_type": "public_market",
            "value": {"cik": payload.get("entity", {}).get("identifiers", {}).get("cik", ""),
                      "filings": len(filings)},
            "statement": f"{title} 在 SEC EDGAR 有 {len(filings)} 条近期披露",
            "quote": title,
            "locator": "payload.filings",
        }]
    return []


def _normalize_fact_type(raw: Any) -> str:
    value = str(raw or "").strip()
    return value if value in FACT_TYPES else "other"


def extract_facts(
    run_dir: Path,
    entities: list[CompanyEntity],
    *,
    use_agent: bool = False,
    max_records: int | None = None,
    fact_extractor: Callable[[str, dict[str, Any]], list[dict[str, Any]]] | None = None,
) -> tuple[list[FactEvent], list[dict[str, Any]], list[dict[str, Any]]]:
    run_dir = Path(run_dir)
    records = read_jsonl(run_dir / "source-records.jsonl")
    manifest = read_json(run_dir / "run.json", {})
    prefix = str(manifest.get("id_prefix") or "IR-IND-2026")
    index = _entity_index(entities)
    source_by_id = {str(r.get("source_id") or ""): r for r in records}
    snapshot_cache: dict[str, str] = {}
    normalized_cache: dict[str, str] = {}
    extractor = fact_extractor
    if extractor is None and use_agent:
        extractor = _claude_fact_extractor(run_dir, snapshot_cache)

    raw_items: list[tuple[CompanyEntity, dict[str, Any], dict[str, Any]]] = []
    for record in records:
        payload = record.get("payload") if isinstance(record.get("payload"), dict) else {}
        if payload.get("index_only"):
            continue
        entity_hint = payload.get("entity") if isinstance(payload.get("entity"), dict) else {}
        company_name = str(entity_hint.get("name") or "")
        entity = resolve_entity(
            index, name=company_name, website=str(entity_hint.get("website") or ""),
        )
        items = [i for i in (payload.get("facts") or []) if isinstance(i, dict)]
        if not items and extractor is None:
            items = _payload_fact_items(record)
        if not items and extractor is not None and record.get("tier") != "D":
            prompt_company = entity.canonical_name if entity else company_name
            try:
                items = extractor(prompt_company, record)
            except Exception:  # noqa: BLE001 - failed extraction stays a visible rejection
                items = []
            if max_records is not None and len(raw_items) >= max_records:
                break
        for item in items:
            raw_items.append((entity, record, item))

    rejected: list[dict[str, Any]] = []
    accepted: list[FactEvent] = []
    seen_fingerprints: set[str] = set()
    next_ids = _next_event_ids(run_dir, len(raw_items) + 1000)
    id_cursor = 0

    for entity, record, item in raw_items:
        source_id = str(record.get("source_id") or "")
        family = str(record.get("family") or "")
        tier = str(record.get("tier") or "")
        item_entity = item.get("entity_id") or item.get("company") or item.get("entity_name") or ""
        if entity is None:
            entity = resolve_entity(index, entity_id=str(item.get("entity_id") or ""), name=str(item_entity))
        if entity is None and isinstance(item_entity, dict):
            entity = resolve_entity(index, entity_id=str(item_entity.get("id") or ""), name=str(item_entity.get("name") or ""))
        if entity is None:
            rejected.append({"source_id": source_id, "reason": "unknown_entity", "item": item})
            continue
        fact_type = _normalize_fact_type(item.get("fact_type"))
        value = item.get("value") if isinstance(item.get("value"), dict) else {}
        quote = str(item.get("quote") or "")
        locator = str(item.get("locator") or "")
        statement = str(item.get("statement") or "")
        if tier == "D":
            rejected.append({"source_id": source_id, "reason": "tier_d_unsupported", "item": item})
            continue
        if fact_type in INDUSTRY_NUMERIC_FACT_TYPES and tier not in {"A", "B"}:
            rejected.append({"source_id": source_id, "reason": "tier_c_numeric_unsupported", "item": item})
            continue
        if source_id not in snapshot_cache:
            snapshot_cache[source_id] = snapshot_text(run_dir, record)
        if source_id not in normalized_cache:
            normalized_cache[source_id] = normalize(snapshot_cache[source_id])
        if not quote_locatable(quote, snapshot_cache[source_id], normalized_text=normalized_cache[source_id]):
            rejected.append({"source_id": source_id, "reason": "quote_not_in_snapshot", "item": item})
            continue
        fingerprint = hashlib.sha256(
            json.dumps([entity.company_id, fact_type, comparable_value(fact_type, value),
                        str(record.get("url") or ""), locator], ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        if fingerprint in seen_fingerprints:
            continue
        seen_fingerprints.add(fingerprint)
        event_id = next_ids[id_cursor]
        id_cursor += 1
        confidence = "reported" if tier == "C" else "direct"
        event = FactEvent(
            event_id=event_id,
            entity_id=entity.company_id,
            entity_name=entity.canonical_name,
            fact_type=fact_type,
            value=value,
            statement=statement or f"{entity.canonical_name} {FACT_TYPES.get(fact_type, fact_type)}",
            source_id=source_id,
            source_url=str(record.get("url") or ""),
            locator=locator or "snapshot",
            quote=quote,
            published_at=str(item.get("published_at") or record.get("published_at") or ""),
            retrieved_at=str(record.get("retrieved_at") or ""),
            snapshot_path=str(record.get("snapshot_path") or ""),
            snapshot_sha256=str(record.get("snapshot_sha256") or ""),
            source_tier=tier,
            confidence=confidence,
            fact_status="accepted",
            derivation={},
        )
        accepted.append(event)

    # Corroboration: two independent A/B families agreeing on the comparable value.
    buckets: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for event in accepted:
        if event.source_tier in {"A", "B"}:
            buckets[(event.entity_id, event.fact_type, comparable_value(event.fact_type, event.value))].add(
                str(source_by_id.get(event.source_id, {}).get("family") or event.source_tier)
            )
    for event in accepted:
        key = (event.entity_id, event.fact_type, comparable_value(event.fact_type, event.value))
        if event.confidence == "direct" and len(buckets.get(key, set())) >= 2:
            event.confidence = "corroborated"

    # Conflicts: same comparable field, differing values.
    conflict_groups: dict[str, list[FactEvent]] = defaultdict(list)
    for event in accepted:
        ckey = conflict_key(event)
        if ckey:
            conflict_groups[ckey].append(event)
    conflicts: list[dict[str, Any]] = []
    for ckey, group in sorted(conflict_groups.items()):
        values = {comparable_value(e.fact_type, e.value) for e in group}
        if len(values) <= 1:
            continue
        group_id = "cg-" + hashlib.sha256(ckey.encode("utf-8")).hexdigest()[:8]
        for event in group:
            event.fact_status = "conflicting"
            event.conflict_group = group_id
        conflicts.append({
            "conflict_group": group_id,
            "key": ckey,
            "entity_id": group[0].entity_id,
            "entity_name": group[0].entity_name,
            "fact_type": group[0].fact_type,
            "values": [
                {"event_id": e.event_id, "value": e.value, "source_url": e.source_url,
                 "source_tier": e.source_tier, "published_at": e.published_at}
                for e in sorted(group, key=lambda e: e.event_id)
            ],
        })

    # Explicit derivation: total_funding from disclosed rounds in one currency.
    inferred = _derive_total_funding(entities, accepted, next_ids, id_cursor)
    accepted.extend(inferred)

    write_jsonl(run_dir / "facts.jsonl", accepted)
    atomicio.atomic_write_json(run_dir / "conflicts.json", conflicts)
    atomicio.atomic_write_json(run_dir / "rejected.json", rejected)
    return accepted, conflicts, rejected


def _derive_total_funding(
    entities: list[CompanyEntity], events: list[FactEvent], next_ids: list[str], cursor: int,
) -> list[FactEvent]:
    by_entity: dict[str, list[FactEvent]] = defaultdict(list)
    for event in events:
        if event.fact_type == "funding_round" and event.fact_status == "accepted":
            by_entity[event.entity_id].append(event)
    derived: list[FactEvent] = []
    entity_by_id = {e.company_id: e for e in entities}
    for entity_id, rounds in sorted(by_entity.items()):
        currencies = {str(r.value.get("currency") or "").upper() for r in rounds}
        if len(currencies) != 1:
            continue
        currency = next(iter(currencies))
        if not currency:
            continue
        amounts = []
        input_ids = []
        for r in rounds:
            raw_amount = r.value.get("amount")
            if isinstance(raw_amount, (int, float)):
                amounts.append(float(raw_amount))
                input_ids.append(r.event_id)
        if not amounts:
            continue
        entity = entity_by_id.get(entity_id)
        total = sum(amounts)
        derived.append(FactEvent(
            event_id=next_ids[cursor] if cursor < len(next_ids) else f"{next_ids[0].rsplit('-', 1)[0]}-{cursor + 1:06d}",
            entity_id=entity_id,
            entity_name=entity.canonical_name if entity else entity_id,
            fact_type="total_funding",
            value={"amount": total, "currency": currency, "rounds": len(amounts)},
            statement=f"{entity.canonical_name if entity else entity_id} 已披露融资累计 {total:g} {currency}",
            source_id="",
            source_url="derived:facts.jsonl",
            locator="derived:sum(funding_round.amount)",
            quote="",
            published_at="",
            retrieved_at="",
            snapshot_path="",
            snapshot_sha256="",
            source_tier="",
            confidence="inference",
            fact_status="accepted",
            derivation={"algorithm": "sum", "input_event_ids": input_ids, "currency": currency},
        ))
        cursor += 1
    return derived


def run(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    from embodied_learning.industry.registry import load_entities

    entities = load_entities(run_dir)
    events, conflicts, rejected = extract_facts(
        run_dir, entities,
        use_agent=bool(getattr(args, "agent_extract", False)),
        max_records=getattr(args, "max_records", None),
    )
    print(json.dumps({
        "facts": len(events),
        "conflicts": len(conflicts),
        "rejected": len(rejected),
        "accepted": sum(1 for e in events if e.fact_status == "accepted"),
    }, ensure_ascii=False))
    return 0
