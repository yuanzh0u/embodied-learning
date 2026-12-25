"""Data records for the industry-intel pipeline: source specs, records,
company entities and immutable fact events.

Serialization is plain JSON dicts so the run directory stays inspectable and
diffable. Validation lives in the modules that enforce the gates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SourceSpec:
    family: str
    label: str
    tier: str
    facts: tuple[str, ...]
    access: str
    base_urls: tuple[str, ...]
    rate_group: str
    auth_env: str = ""
    enabled: bool = True
    term_cap: int = 6

    def to_dict(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "label": self.label,
            "tier": self.tier,
            "facts": list(self.facts),
            "access": self.access,
            "base_urls": list(self.base_urls),
            "rate_group": self.rate_group,
            "auth_env": self.auth_env,
            "enabled": self.enabled,
        }


@dataclass(frozen=True)
class CollectQuery:
    topic: str
    terms: tuple[str, ...] = ()
    segment_hints: tuple[str, ...] = ()
    geography_hints: tuple[str, ...] = ()
    limit: int = 20
    seed_urls: tuple[str, ...] = ()
    seed_companies: tuple[dict[str, Any], ...] = ()
    round_index: int = 1
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class SourceRecord:
    source_id: str
    family: str
    url: str
    title: str
    tier: str
    kind: str
    published_at: str
    retrieved_at: str
    snapshot_path: str
    snapshot_sha256: str
    content_type: str = "text/plain"
    via: str = "direct"
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "family": self.family,
            "url": self.url,
            "title": self.title,
            "tier": self.tier,
            "kind": self.kind,
            "published_at": self.published_at,
            "retrieved_at": self.retrieved_at,
            "snapshot_path": self.snapshot_path,
            "snapshot_sha256": self.snapshot_sha256,
            "content_type": self.content_type,
            "via": self.via,
            "payload": self.payload,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SourceRecord":
        return cls(
            source_id=str(data.get("source_id") or ""),
            family=str(data.get("family") or ""),
            url=str(data.get("url") or ""),
            title=str(data.get("title") or ""),
            tier=str(data.get("tier") or ""),
            kind=str(data.get("kind") or ""),
            published_at=str(data.get("published_at") or ""),
            retrieved_at=str(data.get("retrieved_at") or ""),
            snapshot_path=str(data.get("snapshot_path") or ""),
            snapshot_sha256=str(data.get("snapshot_sha256") or ""),
            content_type=str(data.get("content_type") or "text/plain"),
            via=str(data.get("via") or "direct"),
            payload=dict(data.get("payload") or {}) if isinstance(data.get("payload"), dict) else {},
        )


@dataclass
class CompanyEntity:
    company_id: str
    canonical_name: str
    name_zh: str = ""
    aliases: list[str] = field(default_factory=list)
    country: str = ""
    region: str = ""
    website: str = ""
    domains: list[str] = field(default_factory=list)
    founded_year: int | None = None
    status: str = "unknown"
    chain_segments: list[str] = field(default_factory=list)
    product_categories: list[str] = field(default_factory=list)
    funding_stage: str = ""
    identifiers: dict[str, str] = field(default_factory=dict)
    seed_sources: list[str] = field(default_factory=list)
    confidence: str = "direct"
    merged_into: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "company_id": self.company_id,
            "canonical_name": self.canonical_name,
            "name_zh": self.name_zh,
            "aliases": list(self.aliases),
            "country": self.country,
            "region": self.region,
            "website": self.website,
            "domains": list(self.domains),
            "founded_year": self.founded_year,
            "status": self.status,
            "chain_segments": list(self.chain_segments),
            "product_categories": list(self.product_categories),
            "funding_stage": self.funding_stage,
            "identifiers": dict(self.identifiers),
            "seed_sources": list(self.seed_sources),
            "confidence": self.confidence,
            "merged_into": self.merged_into,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CompanyEntity":
        founded = data.get("founded_year")
        return cls(
            company_id=str(data.get("company_id") or ""),
            canonical_name=str(data.get("canonical_name") or ""),
            name_zh=str(data.get("name_zh") or ""),
            aliases=[str(x) for x in data.get("aliases") or [] if str(x)],
            country=str(data.get("country") or ""),
            region=str(data.get("region") or ""),
            website=str(data.get("website") or ""),
            domains=[str(x) for x in data.get("domains") or [] if str(x)],
            founded_year=founded if isinstance(founded, int) else None,
            status=str(data.get("status") or "unknown"),
            chain_segments=[str(x) for x in data.get("chain_segments") or [] if str(x)],
            product_categories=[str(x) for x in data.get("product_categories") or [] if str(x)],
            funding_stage=str(data.get("funding_stage") or ""),
            identifiers={str(k): str(v) for k, v in (data.get("identifiers") or {}).items() if str(v)},
            seed_sources=[str(x) for x in data.get("seed_sources") or [] if str(x)],
            confidence=str(data.get("confidence") or "direct"),
            merged_into=str(data.get("merged_into") or ""),
        )


@dataclass
class FactEvent:
    event_id: str
    entity_id: str
    entity_name: str
    fact_type: str
    value: dict[str, Any]
    statement: str
    source_id: str
    source_url: str
    locator: str
    quote: str
    published_at: str
    retrieved_at: str
    snapshot_path: str
    snapshot_sha256: str
    source_tier: str
    confidence: str
    fact_status: str = "accepted"
    supersedes: str = ""
    conflict_group: str = ""
    derivation: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "entity_id": self.entity_id,
            "entity_name": self.entity_name,
            "fact_type": self.fact_type,
            "value": self.value,
            "statement": self.statement,
            "source_id": self.source_id,
            "source_url": self.source_url,
            "locator": self.locator,
            "quote": self.quote,
            "published_at": self.published_at,
            "retrieved_at": self.retrieved_at,
            "snapshot_path": self.snapshot_path,
            "snapshot_sha256": self.snapshot_sha256,
            "source_tier": self.source_tier,
            "confidence": self.confidence,
            "fact_status": self.fact_status,
            "supersedes": self.supersedes,
            "conflict_group": self.conflict_group,
            "derivation": self.derivation,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FactEvent":
        return cls(
            event_id=str(data.get("event_id") or ""),
            entity_id=str(data.get("entity_id") or ""),
            entity_name=str(data.get("entity_name") or ""),
            fact_type=str(data.get("fact_type") or ""),
            value=dict(data.get("value") or {}) if isinstance(data.get("value"), dict) else {},
            statement=str(data.get("statement") or ""),
            source_id=str(data.get("source_id") or ""),
            source_url=str(data.get("source_url") or ""),
            locator=str(data.get("locator") or ""),
            quote=str(data.get("quote") or ""),
            published_at=str(data.get("published_at") or ""),
            retrieved_at=str(data.get("retrieved_at") or ""),
            snapshot_path=str(data.get("snapshot_path") or ""),
            snapshot_sha256=str(data.get("snapshot_sha256") or ""),
            source_tier=str(data.get("source_tier") or ""),
            confidence=str(data.get("confidence") or ""),
            fact_status=str(data.get("fact_status") or "accepted"),
            supersedes=str(data.get("supersedes") or ""),
            conflict_group=str(data.get("conflict_group") or ""),
            derivation=dict(data.get("derivation") or {}) if isinstance(data.get("derivation"), dict) else {},
        )
