---
title: Industry Intel As A Fourth Skill
status: accepted
date: 2026-12-23
tags: [adr, skills, industry-research, competitive-intelligence, evidence]
---

# ADR 0006: Industry Intel As A Fourth Skill

## Status

Accepted. Extends [ADR 0003](0003-consolidate-to-three-skills.md) (three literature skills)
and [ADR 0005](0005-library-has-no-cli.md) (library/CLI boundary).

## Context

The three-skill pipeline (hub → reader → writer) owns **paper-level** evidence. Its contracts are
hard-coded to papers: `paper.arxiv_id` is required for deep reading/projection, citation coverage
only recognizes `arxiv.org/abs` links, and finalize floors count papers. Industry and competitive
research needs the same evidence discipline over **companies and business facts** collected from
heterogeneous sources (filings, funding databases, registries, media, patents, hiring, policy…).
Reusing the paper contracts would either reject non-paper evidence or silently weaken the gates.

## Decision

Add a fourth, independent skill and library package:

- Skill `skills/embodied-ai-industry-intel/` with a single dispatcher `scripts/intel.py`
  (`sources / init / plan / collect / registry / extract-facts / coverage / packet / render /
  audit-facts / audit-report / check-bundle / pipeline / status / finalize / launch`).
- Library `embodied_learning/industry/` (pure business layer: no argparse, no `main`, prompts only
  in `harness/prompt.py`, tunable knobs only in `config.py`).
- Fixed 18 source families with tiers A/B/C/D; company registry merged only on strong keys;
  immutable fact events bound to stored snapshots and locatable quotes; explicit conflicts and
  inference; mechanical deliverables (XLSX, CSV, offline interactive HTML) plus an audited
  `industry-report.md`.
- Run namespace `industry-research-<slug>-<date>/`; knowledge outputs live in the local KB
  (`<kb-root>/work`, settled to `<kb-root>/evidence`, catalog `<kb-root>/knowledge/industry-research-catalog.md`).

## Consequences

- The literature-review skills, `run.py`/`wiki.py` gates, `literature-review-*` bundles and catalog
  are untouched.
- Paper vocabularies (`stance`, `confidence`, floors) are not reused; industry vocabularies are
  separate (`source_tier`, `confidence`, `fact_status`, source status).
- New rate-limit groups (`github`, `sec`, `crunchbase`, `patents`, `industry_site`, `app_store`) are
  added to `config.DEFAULT_INTERVALS`.
- Restricted hosts degrade through the gateway's dedicated search/fetch HTTP tools
  (`/v1/tools/search`, `/v1/tools/fetch`, `via="dmx-tool-search"` / `"dmx-tool-fetch"`), with the
  headless WebSearch/WebFetch agent as the last-resort fallback; statuses are never silent.
- ADR 0005's test-inventory boundary remains: the new library passes the no-CLI scan and its tests
  join `make test` and CI.
