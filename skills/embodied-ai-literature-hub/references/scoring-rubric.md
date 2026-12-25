# Scoring Rubric

`search.py rank-influential-papers` scores every 1-hop neighbor of a root paper with a
weighted composite in `[0, 1]`. Each dimension is normalized independently so no
single raw magnitude (e.g. a 10,000-citation paper) can swamp the others.

## Dimensions and default weights

| Dimension | Weight | Raw signal (source) | Normalization | Bounded as |
|---|---|---|---|---|
| citation | 0.40 | citations/year = `citationCount / age` (Semantic Scholar) | `0.6·cohort_pct + 0.4·log1p(v)/log1p(max_v)` (default) | 0..1 |
| venue | 0.25 | `venue` string → tier | tier1=1.0, tier2=0.66, tier3=0.33 | preprint 0.0, unknown 0.5 |
| author | 0.20 | `authors[].hIndex` (Semantic Scholar batch) | `log1p(h) / log1p(100)` | unknown → 0.5 |
| code | 0.15 | code availability signal (see below) | link-strength tiers 1.00 / 0.92 / 0.80 / 0.45 / 0.50 | neutral when absent |

Override with `--weights citation=…,venue=…,author=…,code=…` (renormalized to sum 1).

## Why each signal is bounded this way

- **Citation combines a within-cohort percentile with a pool-wide log velocity.**
  Raw count alone systematically over-credits older papers. Age is now computed
  from a **precise date**, not the calendar-year difference (see below), so
  `v = citationCount / age` is comparable across same-year papers. The default
  `cohort` model then mixes two views:
  - `cohort_pct` — the paper's velocity **percentile among papers of the same
    publication year** (0..1, average-rank ties), so a young fast-rising paper
    is judged against its own cohort rather than against a decade-old giant;
  - `log1p(v) / log1p(max_v_in_pool)` — the pool-wide log-normalized velocity,
    which breaks ties across years.

  `citation_sub = 0.6·cohort_pct + 0.4·log_term` (weight
  `INFLUENCE_CITATION_COHORT_W` in `config.py`). `--citation-model log` restores
  the pre-2026 pure log-normalized velocity (`pct` ignored, `cohort_pct: null`)
  for A/B; the JSON always records which model produced the ranking
  (`citation_model`). As with any count, velocity is power-law distributed, so
  the log term compresses the tail.
- **Age is precise, not `year − year`.** `age_years` parses `YYYY-MM-DD`; a bare
  `YYYY` (all Semantic Scholar gives when `publicationDate` is missing) is
  anchored to `-07-01` so the error is at most half a year. Age is floored at
  `INFLUENCE_MIN_AGE_YEARS` (0.10 y) so a paper posted days ago cannot read as
  thousands of citations/year. **Undated papers** are excluded from every cohort
  (`cohort_pct: null`, 0.6 term counts as 0, the log term still applies) and
  counted in `unknown_year_count` — they sort last, never silently promoted.
- **A single-paper cohort scores 0.5**, not 1.0: a lone paper has no peer to beat,
  and a perfect percentile would contradict the all-zero cohort case where every
  member scores 0.5.
- **`cohort_pct` is pool-relative.** The cohort is "papers in *this* run's
  candidate set with the same year", so `--min-year` / `--require-terms` filters
  change the percentiles. Compare two rankings only when their pools match.
- **Venue is ordinal, not cardinal.** A tier is a coarse prestige band. The
  three-tier scheme deliberately avoids pretending we can rank "CVPR vs ICCV vs
  ECCV" — they are peers. An **empty** venue means "preprint" (scores below any
  peer-reviewed venue). An **unmappable** non-empty venue scores a neutral 0.5
  rather than guessing low (a missed venue is our failure, not the paper's).
- **Author standing is a log-scale proxy.** `hIndex` also grows slowly; cap the
  reference at 100 so an h-index of 100+ saturates the score. `--author-strategy
  max-hindex` (default) credits the most established author; `first-author`
  credits the lead author, which is a different (often fairer) signal for
  student-led work. Authors missing an hIndex are treated as *unknown* (0.5),
  not zero.
- **Code availability is a link-strength signal** — see the next section.

## Code availability (weight 0.15)

There is no single reliable arXiv→code crosswalk, so `abstract` mode (the
default) classifies the **strength of the release signal** in title + abstract
(+ `comments` when a snapshot supplies them). Five tiers, strongest first:

| Tier | Detected by | Score |
|---|---|---|
| `repo` | `github.com/<org>/<repo>` or `gitlab.com/...` | 1.00 |
| `page` | self-hosted project page: `*.github.io`, `*.inria.fr`, `*.co.uk`, `*.mpg.de`, `/projects/` | 0.92 |
| `url` | any other `http(s)://` link | 0.80 |
| `verbal` | prose promise only ("code will be released", "source code", "project page") | 0.45 |
| `missing` | no code signal | 0.50 |

The tier scores are the single source in `config.INFLUENCE_CODE_TIERS`; the
patterns are `CODE_TIER_PATTERNS` in `influence.py`. `missing` is **neutral**
(0.5) — absence of a sentence is not absence of a repo. Without a snapshot,
`comments` is usually empty, so a "code released in the comments" paper degrades
to `missing`; `--snapshot-db` recovers it.

- `pwc`: query PapersWithCode for `num_repositories`. Confirmed repo → 1.0,
  confirmed zero → 0.0, unreachable/non-JSON → unknown 0.5. Best-effort;
  PapersWithCode's API has been observed serving HTML instead of JSON, in which
  case the dimension quietly degrades to neutral.
- `none`: always neutral 0.5 (drop the dimension effectively).

Because the weight is the smallest and the signal degrades to neutral rather
than failing, a bad code source cannot corrupt a ranking — it can only cost the
dimension's discrimination.

## Venue tiers

Normalization matches Semantic Scholar's shortened venue strings (substring,
case-insensitive), more-specific-first:

- **tier1 (1.0)**: CVPR, ICCV, ECCV, NeurIPS, ICML, ICLR, TPAMI, IJCV,
  Nature/Science, RSS.
- **tier2 (0.66)**: ICRA, IROS, CoRL, AAAI, IJCAI, JMLR, TMLR, RA-L, T-RO,
  SIGGRAPH.
- **tier3 (0.33)**: WACV, ACCV, BMVC, ACMMM.
- **preprint (0.0)**: empty venue.
- **unknown (0.5)**: non-empty but unmappable.

The mapping is a single `VENUE_RULES` list in the script; edit it there if a
venue misclassifies, and add a `classify_venue` test.

## Non-scored context flags

These are emitted for the reviewer but do **not** directly enter the composite:

- `citation_count` — raw S2 count, for transparency. The *score* uses velocity
  (`citation_count / age`), which is derived from it.
- `citations_per_year` — the rounded velocity display value (`count / age`).
- `cohort_pct` — the same-year velocity percentile (0..1) or `null` when the
  paper has no parseable date; under `--citation-model log` always `null`.
- `published_source` — how `published` was determined: `s2-publicationDate`,
  `s2-year` (bare year anchored mid-year), or `snapshot-v1` (arXiv first-version
  date from `--snapshot-db`). Audit this before trusting a cohort assignment.
- `is_survey` / `is_dataset` — title heuristic. Surveys, reviews, and
  dataset/benchmark papers attract citations that do not signal method
  influence; they are flagged so the reviewer can read the ranking with that
  distortion in mind, not penalized.
- `direction` — whether the paper is a `references` neighbor (foundation) or a
  `citations` neighbor (descendant), or both.

Run-level fields on the output JSON: `citation_model` (`cohort`/`log`),
`as_of` (the date ages were computed against), `snapshot_db` (path or null),
`pool_mode` (`seed-neighborhood`/`whole-pool`), `unknown_year_count` (papers
ranked with `cohort_pct: null`), `chunk_error_count` (S2 enrichment batches that
failed after chunk retries).

## Snapshot dates and whole-pool mode

- `--snapshot-db <sqlite>` reads an arXiv metadata snapshot read-only
  (`mode=ro&immutable=1`). If a paper's first-version date (`v1_date`) is known
  it **overrides** S2's `publicationDate` (`published_source="snapshot-v1"`), a
  blank abstract is filled (`abstract_source="snapshot-fill"`), and `comments`
  feed the code classifier. Use it when S2 omits publication dates (the common
  cause of `published_source="s2-year"` and inflated year-capped ages). Do
  **not** rebuild the database while a run reads it.
- **Whole-pool mode**: pass `--paper-id-file` without `--seed-id` to rank an
  explicit ID list (no citation neighborhood walk). `pool_mode="whole-pool"`
  marks it; the markdown omits the now-meaningless `Dir` column.

## External field throttling (not built in)

`rank-influential-papers` intentionally has **no domain/field quota flags** —
the field taxonomy is a caller's content, not library policy. The output already
carries `title` + `abstract`, so a caller can classify and slice top-n per field
itself. Example rules (Python `re`, negative lookahead keeps the match precise):

```python
FIELD_RULES = {
    "human":  r"\bhuman\b(?![- ](?:computer|robot))",   # human video, not HCI/HRC
    "body":   r"(?<!soft-)(?<!rigid-)\bbody\b",          # body model, not soft/rigid body
    "scene":  r"\b(?:scene|environment) reconstruction\b",
}
```

Filter the ranking rows by these, then cap each field's share before presenting.
This is a presentation-layer concern; the composite stays field-agnostic.

## Worked example

Root `2104.07905` (Ego-Exo, CVPR 2021, 128 citations). Its neighborhood mixes
highly-cited descendants (Ego4D-style egocentric works) and foundational
references (EPIC-Kitchens, SlowFast, representation distillation). A paper that
is itself a CVPR/NeurIPS paper, with 1,000+ citations and a Grauman/Malik-level
co-author, scores high on all of citation, venue, and author — and will outrank
a preprint with a code repo but 30 citations, even though the preprint wins the
code dimension.
