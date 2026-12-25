"""Conservative company entity registry.

Strong keys (CIK / USCC / ticker / Wikidata / official domain) auto-merge;
same-name different-domain candidates are never merged — they become
suspects for review.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from embodied_learning import atomicio
from embodied_learning.industry.models import CompanyEntity
from embodied_learning.industry.runfiles import read_jsonl
from embodied_learning.industry.taxonomy import (
    CHAIN_SEGMENTS, classify_segments, normalize_company_name, normalize_domain,
)

_KEY_ORDER = ("cik", "uscc", "ticker", "wikidata", "domain")


def _clean_identifiers(raw: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        k = str(key or "").strip().lower()
        v = str(value or "").strip()
        if not k or not v:
            continue
        if k == "cik":
            v = str(int(v)) if v.isdigit() else v
        elif k == "ticker":
            v = v.upper()
        elif k == "wikidata":
            v = v.upper() if v.upper().startswith("Q") else v
        out[k] = v
    return out


def _normalize_candidate(raw: dict[str, Any]) -> dict[str, Any]:
    name = " ".join(str(raw.get("name") or "").split())
    website = str(raw.get("website") or "").strip()
    domains = {normalize_domain(d) for d in (raw.get("domains") or []) if normalize_domain(d)}
    if website and normalize_domain(website):
        domains.add(normalize_domain(website))
    identifiers = _clean_identifiers(raw.get("identifiers"))
    segments = [s for s in (raw.get("chain_segments") or []) if s in CHAIN_SEGMENTS]
    if not segments:
        segments = classify_segments(" ".join([name, str(raw.get("name_zh") or "")]))
    aliases = [str(a).strip() for a in (raw.get("aliases") or []) if str(a).strip()]
    return {
        "name": name,
        "name_zh": " ".join(str(raw.get("name_zh") or "").split()),
        "website": website,
        "domains": sorted(domains),
        "country": " ".join(str(raw.get("country") or "").split()),
        "region": str(raw.get("region") or ""),
        "aliases": aliases,
        "chain_segments": segments,
        "identifiers": identifiers,
        "seed_sources": list(dict.fromkeys(str(x) for x in (raw.get("seed_sources") or []) if str(x))),
        "founded_year": raw.get("founded_year") if isinstance(raw.get("founded_year"), int) else None,
        "status": str(raw.get("status") or "unknown"),
        "funding_stage": str(raw.get("funding_stage") or ""),
        "product_categories": list(raw.get("product_categories") or []),
        "confidence": str(raw.get("confidence") or ""),
    }


def _strong_keys(candidate: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    ids = candidate["identifiers"]
    for name in ("cik", "uscc", "ticker", "wikidata"):
        if ids.get(name):
            keys.append(f"{name}:{ids[name]}")
    for domain in candidate["domains"]:
        keys.append(f"domain:{domain}")
    return keys


def _primary_key(candidate: dict[str, Any]) -> str:
    for prefix in _KEY_ORDER:
        for key in _strong_keys(candidate):
            if key.startswith(prefix + ":"):
                return key
    return ""


class _UnionFind:
    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def build_registry(candidates: list[dict[str, Any]]) -> tuple[list[CompanyEntity], list[dict[str, Any]]]:
    normalized = [
        c for c in (_normalize_candidate(raw) for raw in candidates if isinstance(raw, dict))
        if c["name"]
    ]
    # Collapse exact duplicates first.
    dedup: list[dict[str, Any]] = []
    seen_exact: set[tuple[str, str]] = set()
    for c in normalized:
        fingerprint = (c["name"].casefold(), ",".join(c["domains"]))
        if fingerprint in seen_exact:
            continue
        seen_exact.add(fingerprint)
        dedup.append(c)
    normalized = dedup

    uf = _UnionFind(len(normalized))
    key_owner: dict[str, int] = {}
    for index, c in enumerate(normalized):
        for key in _strong_keys(c):
            if key in key_owner:
                uf.union(index, key_owner[key])
            else:
                key_owner[key] = index

    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for index, c in enumerate(normalized):
        groups[uf.find(index)].append(c)

    entities: list[CompanyEntity] = []
    by_root: dict[int, CompanyEntity] = {}
    for root, members in sorted(groups.items()):
        keys = sorted({k for m in members for k in _strong_keys(m)})
        primary = ""
        for prefix in _KEY_ORDER:
            match = [k for k in keys if k.startswith(prefix + ":")]
            if match:
                primary = match[0]
                break
        if not primary:
            name_key = normalize_company_name(members[0]["name"])
            country = members[0]["country"].casefold()
            primary = f"name:{name_key}|{country}"
        company_id = "co-" + hashlib.sha256(primary.encode("utf-8")).hexdigest()[:10]

        names = [m["name"] for m in members if m["name"]]
        canonical = max(names, key=lambda n: (len(n), -names.index(n)))
        name_zh = next((m["name_zh"] for m in members if m["name_zh"]), "")
        aliases = sorted({
            a for m in members for a in ([m["name"]] + m["aliases"])
            if a and a != canonical
        })
        domains = sorted({d for m in members for d in m["domains"]})
        website = next((m["website"] for m in members if m["website"]), "")
        if not website and domains:
            website = f"https://{domains[0]}"
        countries = [m["country"] for m in members if m["country"]]
        country = max(set(countries), key=countries.count) if countries else ""
        segments: list[str] = []
        for m in members:
            for seg in m["chain_segments"]:
                if seg not in segments:
                    segments.append(seg)
        identifiers: dict[str, str] = {}
        for m in members:
            for k, v in m["identifiers"].items():
                identifiers.setdefault(k, v)
        seed_sources = list(dict.fromkeys(s for m in members for s in m["seed_sources"] if s))
        entity = CompanyEntity(
            company_id=company_id,
            canonical_name=canonical,
            name_zh=name_zh,
            aliases=aliases,
            country=country,
            region=next((m["region"] for m in members if m["region"]), ""),
            website=website,
            domains=domains,
            founded_year=next((m["founded_year"] for m in members if m["founded_year"]), None),
            status=next((m["status"] for m in members if m["status"] and m["status"] != "unknown"), "unknown"),
            chain_segments=segments,
            product_categories=list(dict.fromkeys(p for m in members for p in m["product_categories"])),
            funding_stage=next((m["funding_stage"] for m in members if m["funding_stage"]), ""),
            identifiers=identifiers,
            seed_sources=seed_sources,
            confidence="corroborated" if len(seed_sources) >= 2 else (next((m["confidence"] for m in members if m["confidence"]), "") or "direct"),
            merged_into="",
        )
        entities.append(entity)
        by_root[root] = entity

    # Same-name different-domain groups stay unmerged and are reported.
    by_name: dict[str, list[CompanyEntity]] = defaultdict(list)
    for entity in entities:
        for alias in [entity.canonical_name] + entity.aliases:
            norm = normalize_company_name(alias)
            if norm:
                by_name[norm].append(entity)
    suspects: list[dict[str, Any]] = []
    seen_suspects: set[tuple[str, tuple[str, ...]]] = set()
    for norm_name, group in sorted(by_name.items()):
        unique = {e.company_id: e for e in group}
        if len(unique) < 2:
            continue
        domains = sorted({d for e in unique.values() for d in e.domains})
        fingerprint = (norm_name, tuple(sorted(unique)))
        if fingerprint in seen_suspects:
            continue
        seen_suspects.add(fingerprint)
        suspects.append({
            "normalized_name": norm_name,
            "company_ids": sorted(unique),
            "names": [e.canonical_name for e in unique.values()],
            "domains": domains,
            "reason": "same_name_different_domain_or_key",
        })
    entities.sort(key=lambda e: e.company_id)
    return entities, suspects


def write_registry(run_dir: Path) -> tuple[list[CompanyEntity], list[dict[str, Any]]]:
    candidates = read_jsonl(run_dir / "company-candidates.jsonl")
    candidates += read_jsonl(run_dir / "discovered-companies.jsonl")
    entities, suspects = build_registry(candidates)
    atomicio.atomic_write_text(
        run_dir / "companies.jsonl",
        "".join(json.dumps(e.to_dict(), ensure_ascii=False) + "\n" for e in entities),
    )
    atomicio.atomic_write_text(
        run_dir / "suspects.jsonl",
        "".join(json.dumps(s, ensure_ascii=False) + "\n" for s in suspects),
    )
    return entities, suspects


def load_entities(run_dir: Path) -> list[CompanyEntity]:
    return [CompanyEntity.from_dict(row) for row in read_jsonl(Path(run_dir) / "companies.jsonl")]


def run(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    entities, suspects = write_registry(run_dir)
    print(json.dumps({"companies": len(entities), "suspects": len(suspects)}, ensure_ascii=False))
    return 0
