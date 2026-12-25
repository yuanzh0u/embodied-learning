# Evidence Schema

## Source record (`source-records.jsonl`)

| field | meaning |
|---|---|
| `source_id` | `sr-<sha256[:12]>` over family + url + published_at |
| `family` | one of the 18 fixed families |
| `url` / `title` / `tier` / `kind` | external link, title, tier A–D, page/api/rss/patent/… |
| `published_at` / `retrieved_at` | ISO dates; UTC timestamp |
| `snapshot_path` / `snapshot_sha256` | content-addressed snapshot under `snapshots/` |
| `content_type` / `via` | `text/html`, `application/json`, …; `direct` / `api` / `agent-web` |
| `payload` | adapter-normalized fields (e.g. `entity`, `facts[]`, `filings[]`) |

## Company entity (`companies.jsonl`)

`company_id`, `canonical_name`, `name_zh`, `aliases[]`, `country`, `region`, `website`, `domains[]`,
`founded_year`, `status`, `chain_segments[]`, `product_categories[]`, `funding_stage`,
`identifiers{cik,uscc,ticker,wikidata}`, `seed_sources[]`, `confidence`, `merged_into`.

Merging rules (conservative):

1. Strong keys equal — CIK / USCC / ticker / Wikidata / official domain — auto-merge.
2. Same name but different domains/keys are **not** merged; they go to `suspects.jsonl`.

## Fact event (`facts.jsonl`)

| field | rule |
|---|---|
| `event_id` | `IR-<prefix>-<year>-<seq>` (6 digits), globally unique |
| `entity_id` / `entity_name` | must exist in `companies.jsonl` |
| `fact_type` | one of `taxonomy.FACT_TYPES` |
| `value` | structured value (amount, currency, round, valuation, period, units, …) |
| `statement` | Chinese one-line statement |
| `source_id` / `source_url` / `locator` / `quote` | provenance; quote must be locatable in the snapshot |
| `snapshot_path` / `snapshot_sha256` / `retrieved_at` | snapshot binding |
| `source_tier` | A/B/C/D from the family |
| `confidence` | `direct` (single A/B) / `corroborated` (≥2 independent A/B families agree) / `reported` (single C, non-numeric) / `inference` |
| `fact_status` | `accepted` / `conflicting` / `rejected` / `superseded` |
| `conflict_group` | shared id when same comparable field has differing values |
| `derivation` | for `inference`: `{algorithm, input_event_ids, currency}` |

## Gates

- `audit-facts`: required fields, quote locatable in snapshot, tier rules (numeric → A/B; D rejected),
  inference derivation, conflict groups well-formed, entity/fact_type vocabularies.
- `audit-report`: every numeric/key claim carries `[IR-...](facts.jsonl#IR-...)`; links resolve;
  numeric claims with currency/quantity units must be linked.
- `check-bundle --pre-settle`: 18 statuses present, every non-ok status has a reason, snapshot hashes match,
  counts in `run.json` / `coverage-report.json` agree with files, deliverables present.
