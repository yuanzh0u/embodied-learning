---
name: embodied-ai-industry-intel
description: Run multi-source industry and competitive research from 18 fixed source families (arXiv, academic graph, GitHub, Hugging Face, official sites, ATS, SEC EDGAR, Crunchbase, CN registry, patents, media, industry reports, policy, app stores, video, community, conferences, public knowledge) into a conservative company registry, provenance-bound fact events, conflict/inference tracking, a workbook, a single-file offline interactive HTML and an audited report. Use for industry landscape research, competitive benchmarking, company registry building, funding/sales/equity evidence collection, or when a deliverable must show verifiable links for every company fact.
---

# Embodied AI Industry Intel

## Purpose

Replicate the paper-review pipeline's evidence discipline for **industry and competitive research**:
instead of paper claims, collect company facts (profile, funding, valuation, products, customers,
sales, employees, leadership, partnerships, patents, policy, awards, equity) from **18 source families**,
bind every accepted fact to a stored snapshot and a locatable quote, and mechanically render
verifiable deliverables.

Pipeline position (independent of the three literature-review skills; see ADR 0006):

`18-source collect -> company registry -> fact events (+ conflicts/inference) -> coverage -> brief -> writer agent -> render (xlsx/csv/html) -> audit -> settle`

## Required inputs

- Topic (e.g. `全球具身智能产业调研`).
- Profile: `rapid` / `scoping` / `systematic` / `demo` (targets, never caps).
- KB root: knowledge outputs belong in the local KB (`~/Documents/arxiv`), never inside the repo.

## Workflow

1. **List or probe the 18 source families**:

```bash
python3 skills/embodied-ai-industry-intel/scripts/intel.py sources --list
python3 skills/embodied-ai-industry-intel/scripts/intel.py sources --probe
```

2. **Start a run** (writes `run.json` under `<kb-root>/work/industry-research-<slug>-<date>/`):

```bash
python3 skills/embodied-ai-industry-intel/scripts/intel.py init \
  --topic "全球具身智能产业调研" --kb-root ~/Documents/arxiv --profile demo
```

3. **Run the mechanical stages** (idempotent, resumable; each stage writes `.stages/<stage>.done`):

```bash
python3 skills/embodied-ai-industry-intel/scripts/intel.py pipeline --run-dir <run-dir>
```

Stages: `plan -> collect -> registry -> facts -> coverage -> packet -> render`.
`collect` runs the 18 adapters with per-family status (`ok / partial / blocked / needs_key / unreachable`),
content-addressed snapshots under `snapshots/` and `company-candidates.jsonl`.
`registry` merges companies only on strong keys (CIK / USCC / ticker / Wikidata / official domain);
same-name different-domain candidates go to `suspects.jsonl` unmerged.
`facts` applies tier rules (numeric/funding/sales facts need ≥1 Tier A/B source; Tier C only non-numeric;
Tier D never), checks quotes against snapshots, records conflicts side by side and derives explicit
`inference` facts with `derivation`.

4. **Write the report and settle headlessly** (init -> pipeline -> writer agent -> gates -> finalize):

```bash
python3 skills/embodied-ai-industry-intel/scripts/intel.py launch \
  --topic "全球具身智能产业调研" --kb-root ~/Documents/arxiv --profile demo
```

The writer agent reads `writing-brief.md` only and must attach `[IR-...](facts.jsonl#IR-...)` to every
number/key claim. `audit-report` rejects dead links and unlinked numeric claims; `audit-facts` re-checks
provenance and tiers; `check-bundle --pre-settle` checks deliverables, 18 source statuses and snapshot hashes.
`finalize` copies the bundle to `<kb-root>/evidence/<run-id>/` and appends a row to
`<kb-root>/knowledge/industry-research-catalog.md`.

5. **Inspect status or individual stages**:

```bash
python3 skills/embodied-ai-industry-intel/scripts/intel.py status --run-dir <run-dir>
python3 skills/embodied-ai-industry-intel/scripts/intel.py collect --run-dir <run-dir> --source github
python3 skills/embodied-ai-industry-intel/scripts/intel.py audit-facts --run-dir <run-dir>
python3 skills/embodied-ai-industry-intel/scripts/intel.py audit-report --run-dir <run-dir>
```

## Evidence rules

- **Fixed vocabularies**: `source_tier ∈ {A,B,C,D}`; `confidence ∈ {direct, corroborated, reported, inference}`;
  `fact_status ∈ {accepted, conflicting, rejected, superseded}`; source status
  `∈ {ok, partial, blocked, needs_key, unreachable, not_attempted}`.
- **No snapshot, no fact**: accepted non-inference facts need `source_id`, `source_url`, `locator`, `quote`,
  `snapshot_path`, `snapshot_sha256`, `retrieved_at`; the quote must be locatable in the snapshot.
- **Tier gate**: numeric/financial/funding/sales facts require ≥1 Tier A/B source; Tier C single-source only
  supports non-numeric `reported` events; Tier D (community/public knowledge) is discovery calibration only.
- **Conflicts are preserved**: differing values for the same comparable field stay side by side with
  `conflict_group`; never averaged or silently overwritten.
- **Explicit inference**: derived totals carry `confidence="inference"` and `derivation.input_event_ids`.
- **Disclosure honesty**: equity penetration / sales with no public source render as “未披露” and remain gaps.
- **Agent fallback**: restricted sources degrade through WebSearch/WebFetch via the harness; results are
  stored as explicit `agent-web` excerpt snapshots and never promoted above their tier.

## References

- [sources.md](references/sources.md) — the 18 source families, tiers, endpoints and degradation.
- [evidence-schema.md](references/evidence-schema.md) — source records, company entity, fact event fields and gates.
- [deliverable-spec.md](references/deliverable-spec.md) — workbook sheets, CSV/JSONL and offline HTML spec.
