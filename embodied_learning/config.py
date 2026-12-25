"""Central constants and review-mode default parameters.

Single home for the fixed vocabularies, mode tables and TUNABLE POLICY KNOBS
that used to be copy-pasted across modules (floors, stance caps, style
contracts, screen / deep-read limits, agent timeouts, extraction caps, lock
and retry budgets). Import from here — do not re-declare.

What belongs here: a number or table an operator would adjust (limits,
timeouts, thresholds, caps, budgets, pacing). What does NOT: compiled regexes,
tag sets, lookup tables that document structure, and path derivations — those
stay next to the code that interprets them.

Evidence discipline note: the floor numbers are part of the review contract
(rapid/scoping/systematic). Changing a value here changes every gate that
counts against it, so treat edits as contract changes (see docs/adr/0002).
"""

from __future__ import annotations

# ---- review modes ------------------------------------------------------------

REVIEW_MODES: tuple[str, ...] = ("rapid", "scoping", "systematic")

# Retrieval-strategy vocabulary (driver --search-strategy).
SEARCH_STRATEGIES: tuple[str, ...] = ("smart", "fast", "seeds")

# Deep-read queue selection vocabulary (driver --selection-strategy).
# ``keywords`` keeps the legacy term-matching screen-candidates path.
# ``smart`` and ``smart-jev`` are the two model-driven variants: the first uses
# the execution model of the run (claude one-shot), the second a decision model
# (System One / jev) through the harness's second binding.
SELECTION_STRATEGIES: tuple[str, ...] = ("keywords", "influence", "bm25", "smart", "smart-jev")

# Default deep-read queue selection. ``smart-jev`` is the decision model: it
# answers one typed per-paper question in seconds instead of spending minutes
# on an execution-model pass, and the strict "core contribution" wording keeps
# precision at ~80% at threshold 0.60 (2026-10-20 A/B, 455 candidates).
# It fails fast when the System One channel is unconfigured; ``smart`` (the
# execution model) stays available as the explicit fallback.
DEFAULT_SELECTION_STRATEGY: str = "smart-jev"

# Accepted-evidence floor per review mode (deep-read / evidence sufficiency).
EVIDENCE_FLOORS: dict[str, int] = {"rapid": 8, "scoping": 15, "systematic": 30}

# Distinct cited-paper floor per review mode (finalize gate).
CITED_PAPER_FLOORS: dict[str, int] = {"rapid": 6, "scoping": 10, "systematic": 15}

# Deep-read queue limit per review mode (driver deep-read stage). This is the
# ONLY truncation in the funnel: selection queues every paper the strategy
# judges relevant and extraction recovers all of them (2026-10-20: the old
# SCREEN_LIMITS cap duplicated this cut and stranded 232 of 352 relevant
# papers before extraction). Deep-read throughput is the real review breadth
# (screening only triages). Sized so BOTH paper floors clear at the observed
# ~70% skeleton-audit pass rate: the cited-paper floor AND the evidence floor.
# It is a FIRST-PASS budget, not the stopping rule — when audited passes fall
# short, the driver pulls 候补 from the rest of the extracted queue until the
# evidence floor is met.
DEEP_READ_LIMITS: dict[str, int] = {"rapid": 12, "scoping": 22, "systematic": 43}

# Soft deep-read budget offset above the evidence floor (check-deep-read-budget).
DEEP_READ_BUDGET_OFFSET: int = 10

# Per-layer paper-id cap in funnel.json (runaway guard for a pathological
# registry). Truncation is recorded (``truncated: true``) and logged, never
# silent; normal runs sit far below it (largest observed registry: 308).
FUNNEL_LAYER_PAPER_CAP: int = 5000

# Per-query retrieval cap by review mode (search-arxiv --max-results, driver
# passes the mode's value). This is a *discovery* budget, not a corpus census:
# n_queries x this value is why every topic's initial retrieval lands near a
# few hundred papers. Retrieval is relevance-ranked (not newest-first), so a
# wider window surfaces seminal and highly-related work instead of just the
# latest submissions — raise the mode's value for a wider pool rather than
# piling on more queries.
SEARCH_MAX_RESULTS_PER_QUERY: dict[str, int] = {"rapid": 25, "scoping": 35, "systematic": 45}

# ---- writer contract ---------------------------------------------------------

# Settled-scope style -> deliverable file (the reduced-scope settle contract;
# mirrors check_run_bundle). `slide-deck` ships the compiled HTML; `survey` is
# the packet-only scope.
STYLE_TO_FILE: dict[str, str] = {
    "scientific-memo": "scientific-memo_keyan.md",
    "expert-explainer": "zhihu-explainer_zhihu.md",
    "kol-thread": "xiaohongshu-post_xiaohongshu.md",
    "slide-deck": "slide-deck_report.html",
    "survey": "review-packet.md",
}
STYLE_TO_ARTICLE: dict[str, str] = STYLE_TO_FILE

# The standard review triplet every full bundle ships (three prose faces).
STANDARD_ARTICLES: tuple[str, ...] = (
    "scientific-memo_keyan.md",
    "zhihu-explainer_zhihu.md",
    "xiaohongshu-post_xiaohongshu.md",
)

# Writer stance caps: max events per stance in the brief/appendix.
DEFAULT_WRITER_STANCE_CAPS: dict[str, int] = {
    "support": 8,
    "limit": 6,
    "conditional": 6,
    "gap": 4,
}

# ---- agent / network defaults -----------------------------------------------

TERMS_AGENT_TIMEOUT_S: float = 180.0
DYNAMIC_AGENT_TIMEOUT_S: float = 480.0
# Total tries for the dynamic-query agent on parse/exit failures (a timeout
# does not retry: that budget is already spent). The completion channel
# occasionally truncates the response head or drops JSON quoting
# (2026-10-13/14/15 runs); a second call almost always lands.
DYNAMIC_AGENT_ATTEMPTS: int = 2
# Total tries for the deep-read skeleton agent on parse/exit failures AND
# timeouts. Deep reads run several agents concurrently, so an upstream stall
# under load frequently surfaces as a timeout rather than a clean error; the
# 2026-10-16 强化学习 run lost 20/43 deep reads to skeleton calls that died on
# truncated streams. One extra timeout budget per paper is the cheaper side of
# that trade (a retried paper costs ~2x one read; a lost paper costs evidence).
SKELETON_AGENT_ATTEMPTS: int = 2
# Whole-queue retry passes after the first deep-read pass: papers that still
# failed but DO have full text are re-read once more (transient upstream
# failures dominate under parallel load). Papers without an extraction are
# never retried here — the bottleneck is the fetch, not the model.
DEEP_READ_RETRY_PASSES: int = 1
S2_BUDGET_S: float = 480.0
DEFAULT_AGENT_TIMEOUT_S: float = 900.0
DEFAULT_AGENTS_PARALLEL: int = 5
DEFAULT_EXTRACTION_WORKERS: int = 4
# One smart-selection chunk is ONE agent call; chunks are packed by rendered
# candidate length (SMART_CANDIDATE_CHARS_PER_CALL). The 2026-10-14 时空智能体
# run lost its whole older half (2024-01..2026-08) to a 900s chunk timeout, which
# then starved the full-text and accepted-paper floors. Keep this generous.
SELECTION_TIMEOUT_S: float = 3600.0

# ---- network: retry, pacing, circuit breaking -------------------------------

# Codes that extend the machine-wide cooldown (gated_urlopen).
TRANSIENT_HTTP_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})

# Policy groups: one shared slot/cooldown file per group. arXiv's official
# politeness rate is 1 request / 3 s for API+export; S2 429s aggressively
# without an API key; arxiv2md publishes 30 req/min per IP.
DEFAULT_INTERVALS: dict[str, float] = {
    "arxiv": 3.0,
    "semanticscholar": 1.0,
    # Identity-resolution traffic (specs/001-evidence-apps): DBLP asks for
    # <1 req/s politeness; CVF open-access hosting tolerates bursts but we
    # keep sibling runs from stampeding it.
    "dblp": 1.0,
    "cvf": 1.0,
    # Crossref/OpenAlex are the reliable identity authorities in the field
    # (DBLP bot-walled, S2 anonymous pool 429s); both tolerate ~1 req/s.
    "crossref": 1.0,
    "openalex": 1.0,
    "arxiv2md": 2.0,
    "mymemory": 1.0,
    # Decision-model (System One) traffic: 1200 req/min upstream, so a light
    # machine-wide spacing is plenty and keeps sibling runs from stampeding.
    "systemone": 0.25,
    # OpenReview's notes/search: the 2026-12 ICLR harvest paced 14 calls/62s
    # (~4.4s); deep offsets are slow anyway, 4s keeps the gate conservative.
    "openreview": 4.0,
    # papercopilot admin-ajax batch poll (the ICLR harvest slept 1.2s per batch).
    "papercopilot": 1.5,
    "paperswithcode": 1.0,
    # SpringerLink article pages (abstract backfill for Springer journals).
    "springer": 1.0,
    # Industry-intel source families (specs/003): each family has its own
    # pacing group so one slow site cannot stall the rest.
    "github": 1.0,
    "sec": 0.2,
    "crunchbase": 2.0,
    "patents": 1.0,
    "industry_site": 1.0,
    "app_store": 1.0,
    "dmxapi": 0.3,
}

# S2 request pacing passed to expand-via-citations (driver --sleep-seconds).
S2_SLEEP_S: float = 3.0

# MyMemory bootstrap translation (pure-Chinese topic → English query terms).
TRANSLATE_TIMEOUT_S: float = 15.0
# Anonymous MyMemory requests cap q at 500 bytes; stay well under.
TRANSLATE_MAX_CHARS: int = 400

DEFAULT_RETRY_BASE_SECONDS: float = 20.0
# Cap on a 429/503 cooldown recorded machine-wide. Deliberately far below
# EXTRACTION_PAPER_TIMEOUT_S (600s): when both were 600 a single long
# ``Retry-After`` turned into a full per-paper hard timeout — every fetch
# worker blocked in the gate until the subprocess was killed (2026-10-20
# 视频流式重建 run: 5 papers x 600s, 4 of them recovered instantly on retry).
DEFAULT_RETRY_CAP_SECONDS: float = 120.0
MAX_RETRIES: int = 3
LOCK_POLL_SECONDS: float = 0.05

# How long one fetch may block in the machine-wide gate before giving up and
# letting the extraction queue's retry pass try again. Must stay below the
# per-paper extraction budget so a cooldown becomes a fast HELD (seconds),
# not a burned subprocess slot.
FETCH_GATE_MAX_WAIT_S: float = 60.0

# Consecutive connection-level failures before the extraction queue gives up
# on a dead channel instead of spending every paper's full budget on it.
CHANNEL_DOWN_LIMIT: int = 6

# ---- HTML download phase (two-step extraction, step 1) -----------------------
# 批量 HTML 下载阶段（download-content-html）：单请求超时、显式重试与整段预算。
# Step 2 (extract-content-queue) reuses the cache and only touches the network
# for the tex/pdf fallback tier, so this budget is download-only.
HTML_DOWNLOAD_TIMEOUT_S: float = 30.0
HTML_DOWNLOAD_RETRIES: int = 3
HTML_DOWNLOAD_RETRY_BASE_S: float = 2.0
HTML_DOWNLOAD_STAGE_TIMEOUT_S: float = 1800.0

# ---- extraction caps ---------------------------------------------------------

MAX_TERM_MATCHES: int = 120
MAX_CITATION_CONTEXTS: int = 200
MAX_REFERENCE_HINTS: int = 80
MAX_EXTRACT_BYTES: int = 512 * 1024 * 1024
MAX_MEMBERS: int = 20000
MAX_WORKERS: int = 16
FETCH_TIMEOUT_S: float = 45.0
MAX_HTML_BYTES: int = 12_000_000
MAX_FILE_BYTES: int = 2_000_000
MAX_EXCERPT_CHARS: int = 300
DEFAULT_MAX_SECTION_CHARS: int = 4000

# ---- agent / chat timeouts ---------------------------------------------------

STOP_GRACE_S: float = 5.0
# Tool-call detail caps for the harness event stream (dialog journal + UI).
# ``command`` is the audit trail for "did the agent pass the right flags?" —
# 120 chars used to cut audit-citations invocations mid-flag and hide real
# flag-guessing retries (2026-10-15). Keep commands whole; path/URL-ish keys
# stay compact so the live status spinner remains readable.
TOOL_DETAIL_MAX_CHARS: int = 120
TOOL_COMMAND_DETAIL_MAX_CHARS: int = 2000
# Why the agent made a mutating call (Edit/Write/...): the stream-json
# tool_use block carries no reason, so the harness attaches the narration
# text that preceded it. Without this the dialog journal shows "Edit：<path>"
# with no way to tell a style fix from a citation fix (2026-10-20 审计门).
TOOL_REASON_MAX_CHARS: int = 300
# Tool stdout/stderr echoed into the dialog (gate results, `status` digests).
# Before this the audit-gate card only showed "正在运行" and its actual
# PASS/ERROR lines never reached the journal or the UI (2026-10-21 审计门).
# Keep the tail: command output puts the verdict on the last lines.
TOOL_OUTPUT_MAX_CHARS: int = 1500
# Tool-call → workflow-stage inference. The agent only prints `[STAGE:*]`
# between phases, so tool lines used to inherit whatever stage was last
# announced — the 2026-10-21 hdmap run filed every Write/Edit and every
# audit-gate Bash under 综述包 because the writing marker arrived only in the
# final message. These regexes classify by the command/file the call actually
# touches; a non-match keeps the announced stage. The EARLIEST match in a
# chained command wins: `audit-citations ... && run.py finalize` is one step
# whose output is gate verdicts first, so it belongs to the audit card (the
# settle card gets the server's own 已落盘 line).
TOOL_STAGE_RULES: tuple[tuple[str, str], ...] = (
    ("settle", r"run\.py\s+finalize|--declare-gate-exception"),
    ("audit", r"check-bundle|audit-citations|audit-article-quality|audit-zhihu-corpus|audit-slide-deck"),
    ("packet", r"write\.py\s+review-packet|build-trace-map|"
               r"review-packet\.md|writing-brief\.md"),
    ("writing", r"project-outline-evidence|writing-outline\.json|"
                r"scientific-memo_keyan\.md|zhihu-explainer_zhihu\.md|"
                r"xiaohongshu-post_xiaohongshu\.md|survey-[\w-]+\.md|"
                # The writer's own contract files. Not the whole skill tree:
                # its scripts/ holds the audit gates (write.py
                # audit-article-quality), and an earlier match would pull
                # those out of 审计门 (2026-10-21 自动化标注).
                r"embodied-ai-review-writer/(?:SKILL\.md|references/)"),
    ("mining", r"run\.py\s+(?:status|pipeline|next-event-id|init)|"
               r"search\.py|fetch\.py|read\.py\s+(?:build-|quick-read|pool-)"),
)
# Only these tools' stdout is echoed into the dialog. Read/Grep results are
# file contents (noise, and often the whole paper); gate output is the point.
TOOL_OUTPUT_TOOLS: tuple[str, ...] = ("Bash", "BashOutput")
# ...and only for these workflow nodes, plus any failed call. A `status`
# digest or a grep result stays in the agent's own reply; audit/finalize
# output is what the dialog was missing.
TOOL_OUTPUT_STAGES: tuple[str, ...] = ("audit", "settle")
# Carried reasons name the previous narration, which may belong to another
# file ("首先是科研备忘录：" attached to zhihu edits) — keep them short and
# explicitly labelled instead of repeating a paragraph of stale recap.
TOOL_REASON_CARRIED_MAX_CHARS: int = 120
# Usage/trace ledger (monica usage-records-format): set to 0/false to disable.
# Every claude invocation writes one JSONL session file directly under the
# machine-local conversation store (``usage-<kind>-*.jsonl``). A parent process
# can point spawned stage scripts at its own run ledger with the env below, so
# subprocess agents append to the same file instead of opening a sibling.
AGENT_SESSION_LOG_ENV: str = "EMBODIED_AGENT_SESSION_LOG"
AGENT_SESSION_LEDGER_ENV: str = "EMBODIED_AGENT_LEDGER"
# Diagnostic event text cap in the ledger (no prompt/response bodies — D9).
SESSION_EVENT_TEXT_MAX_CHARS: int = 300
SKELETON_TIMEOUT_S: float = 900.0
ARTICLE_TIMEOUT_S: float = 600.0
SOURCE_TIMEOUT_S: float = 900.0
DEFAULT_CHAT_TIMEOUT_S: int = 1800
FIRST_EVENT_TIMEOUT_S: float = 240.0
MAX_HISTORY_MESSAGES: int = 40
MAX_PROMPT_CONTEXT_FILES: int = 40
WORKFLOW_AUTO_CONTINUE_ROUNDS: int = 2
WORKFLOW_MIN_TIMEOUT_S: float = 5400.0
WORKFLOW_DRIVER_TIMEOUT_S: float = 10800.0
# Subprocess budgets the wiki server wraps around its skill scripts (速读卡 /
# 汇报 deck / 论文对话准备). A timeout there kills the child and surfaces an
# error to the pane, so they are generous but bounded.
QUICKREAD_TIMEOUT_S: float = 1800.0
RUN_DECK_TIMEOUT_S: float = 1800.0
PAPER_DECK_TIMEOUT_S: float = 3600.0
PAPER_PREP_TIMEOUT_S: float = 2400.0
REFRESH_TIMEOUT_S: float = 300.0
INIT_RUN_TIMEOUT_S: float = 120.0
# Identity probe against the Wiki that already holds the port. A second
# `serve` asks it which KB it serves before deciding reuse-vs-refuse;
# localhost only, so the budget is short.
PORT_PROBE_TIMEOUT_S: float = 5.0
# Hard per-paper full-text extraction budget (queue entry point).
EXTRACTION_PAPER_TIMEOUT_S: float = 600.0
# Whole extraction-queue stage budget (the driver wraps it in one run_stage).
EXTRACTION_STAGE_TIMEOUT_S: float = 5400.0
# Citation-expansion (S2) round budget inside the driver.
CITATION_EXPANSION_TIMEOUT_S: float = 900.0

# ---- ranking / scoring knobs -------------------------------------------------

STANCE_SHARE_THRESHOLD: float = 0.20
MIN_EVENTS_FOR_STANCE_TRIGGER: int = 10
K1: float = 1.5  # BM25 term-frequency saturation
B: float = 0.75  # BM25 length normalisation
DEFAULT_FIELD_WEIGHTS: str = "title=2.0,abstract=1.0,introduction=1.5,related_work=1.5"
# Smart-selection chunk packing: bound ONE agent call by the rendered
# candidate-block size (primary) and by candidate count (secondary ceiling).
# Fixed-count chunks ignored how long abstracts actually run — the 2026-10-16
# 强化学习 run's two chunks (300 / 150 papers) rendered 157KB / 78KB prompts and
# BOTH lost their completion stream mid-response (upstream EOF after 44660 /
# 30074 frames). With SMART_MAX_ABSTRACT_CHARS applied a line runs ~500 chars,
# so 24k ≈ 45 papers: one call's prompt and generation stay short enough to
# land. The count ceiling only bites when lines are tiny (empty abstracts).
SMART_CANDIDATE_CHARS_PER_CALL: int = 24_000
SMART_CANDIDATES_PER_CALL: int = 60
SMART_MAX_ABSTRACT_CHARS: int = 400

# ---- decision model (System One / jev) selection ---------------------------
#
# ``smart-jev`` asks a decision model one typed yes/no question per candidate
# and keeps the papers whose probability clears a threshold. It is NOT a claude
# call: jev speaks TypeSafe's System One protocol, so the harness owns a second
# binding (harness/claude.system_one) beside complete(). One request carries
# many questions (the model answers them in one forward pass), which is why the
# whole registry fits in a handful of calls.
SYSTEM_ONE_MODEL: str = "jev-1.14.0"
# Endpoint is ``<base>/v1/systemone``; the base URL and the key are read from
# the environment ONLY (never written to config): the repo's own vars first,
# then the gateway vars the claude CLI already uses.
SYSTEM_ONE_ENDPOINT_SUFFIX: str = "/v1/systemone"
SYSTEM_ONE_URL_ENV: str = "EMBODIED_SYSTEM_ONE_URL"
SYSTEM_ONE_KEY_ENV: str = "EMBODIED_SYSTEM_ONE_API_KEY"
SYSTEM_ONE_URL_FALLBACK_ENVS: tuple[str, ...] = ("ANTHROPIC_BASE_URL",)
SYSTEM_ONE_KEY_FALLBACK_ENVS: tuple[str, ...] = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
# One request carries up to SMART_JEV_QUESTIONS_PER_CALL questions; the char
# budget below keeps the request body inside System One's 32k state+question cap.
SMART_JEV_QUESTIONS_PER_CALL: int = 60
SMART_JEV_CHARS_PER_CALL: int = 24_000
# Keep a candidate when the Noul probability clears this. 0.60 measured
# precision 0.88 / recall 0.73 against the smart (glm) baseline on the 455-
# candidate 视频流式重建 registry (2026-10-20); lower = more recall, more drift.
SMART_JEV_RELEVANCE_THRESHOLD: float = 0.60
SYSTEM_ONE_TIMEOUT_S: float = 120.0
SYSTEM_ONE_RETRIES: int = 2
SYSTEM_ONE_BACKOFF_BASE: float = 1.5
BATCH_MAX_IDS: int = 500
PAGE_SIZE: int = 100
DEFAULT_MAX_QUERIES: int = 50

# ---- influence ranking (rank-influential-papers) ----------------------------
# Citation sub-score under the default "cohort" model: same-year velocity
# percentile weighted against pool-relative log velocity. The pure-log model
# (``--citation-model log``) is the pre-2026 formula, kept for A/B comparison.
INFLUENCE_CITATION_COHORT_W: float = 0.6
# Under a year old the division would explode (a first-day citation reads as
# 365/yr); 0.10yr is the floor on age, not a cap on velocity.
INFLUENCE_MIN_AGE_YEARS: float = 0.10
# Link strength tiers for the ``abstract`` code source, strongest first. The
# tier regexes live in influence.py; only the ordering and scores live here,
# because tests and the rubric both read these numbers.
INFLUENCE_CODE_TIERS: tuple[tuple[str, float], ...] = (
    ("repo", 1.00),
    ("page", 0.92),
    ("url", 0.80),
    ("verbal", 0.45),
    ("missing", 0.50),
)
# One /paper/batch chunk is one network leg; retrying inside it (not per
# request — http.py already caps that at MAX_RETRIES) keeps a flaky chunk from
# sinking the whole enrichment pass.
INFLUENCE_BATCH_CHUNK_RETRIES: int = 3
INFLUENCE_BATCH_CHUNK_SLEEP_S: float = 5.0

# ---- writing budgets and caps -----------------------------------------------

FORMAL_SOURCE_THRESHOLD: int = 5
DEFAULT_LOOKBACK_MONTHS: int = 6
DEFAULT_MAX_CLAIM: int = 400
DEFAULT_MAX_SUMMARY: int = 320
DEFAULT_MAX_QUOTE: int = 220
# Per-style prose floors / hard warning ceilings / (min,max) link budgets.
LENGTH_FLOORS: dict[str, int] = {"memo": 1800, "zhihu": 1000, "quickread": 300, "xiaohongshu": 300}
LENGTH_CEILINGS: dict[str, int] = {"zhihu": 4500, "quickread": 1400, "xiaohongshu": 1400}
LINK_BUDGETS: dict[str, tuple[int, int | None]] = {
    "memo": (5, None),
    "zhihu": (3, 12),
    "xiaohongshu": (3, 5),
    "quickread": (1, 1),
}
# Zhihu long-sentence gate. The audit reports EVERY sentence over the limit in
# one pass (longest first): reporting only the single longest made the writer
# whack one mole per round — fix the 93-char sentence and the 76-char one takes
# its place, five audit rounds later the draft still had one at 72 (2026-10-20
# 视频流式重建). The cap keeps one audit message readable; the message names
# how many it withheld.
LONG_SENTENCE_MAX_CHARS: int = 70
LONG_SENTENCE_REPORT_LIMIT: int = 8

# ---- slide / reader rendering caps ------------------------------------------

MIN_SLIDES: int = 5
MAX_BULLETS: int = 7
MAX_FIGS: int = 2
MAX_TABLES: int = 1
MAX_STATS: int = 4
REFS_PER_PAGE: int = 27
BODY_PREVIEW_LIMIT: int = 20000
MAX_JSONL_RECORDS: int = 200

# ---- shared-KB lock policy ---------------------------------------------------
# The KB may live on a flaky CIFS share; these are the O_EXCL lock's patience
# knobs (see scripts/README.md 「共享知识库的并发与锁」).
STEAL_MARKER_MAX_AGE: float = 60.0
PROGRESS_EVERY: float = 10.0
DEFAULT_WAIT: float = 120.0
DEFAULT_STALE: float = 900.0
DEFAULT_POLL: float = 1.0

# ---- paper identity resolution (specs/001-evidence-apps D1) ------------------
# Cross-database agreement for a reference → published-version identity + arXiv
# preprint twin. The three-tuple match thresholds are deliberately strict
# (宁缺毋滥): below threshold the verdict is `ambiguous`, never a silent pick.
# Tuned by the threshold grid A/B in specs/001-evidence-apps phase 1.3.
IDENTITY_TITLE_SIM_THRESHOLD: float = 0.92
# Evidence-event ↔ identity title match (writing_desk.events_for_identity):
# looser than the identity threshold — an event's paper title is a second
# opinion after the ID keys already failed, so a near-miss still counts.
EVENT_TITLE_SIM_THRESHOLD: float = 0.9
IDENTITY_AUTHOR_OVERLAP_THRESHOLD: float = 0.6
IDENTITY_YEAR_TOLERANCE: int = 1
# Distinct sources (dblp / s2 / arxiv) that must agree before a title-based
# resolution counts as `resolved`. A literal persistent ID (arXiv id, DOI)
# confirmed by one authoritative lookup resolves on its own (AC-1 requires
# 12/12 for the literal-arXiv refs) and the agreement rule only governs
# identity *inference* from bare bib text.
IDENTITY_MIN_SOURCES: int = 2
# Per-source candidate cap fed to the matcher (DBLP h=, S2 limit=).
IDENTITY_CANDIDATES_PER_SOURCE: int = 5
IDENTITY_QUERY_TIMEOUT_S: float = 20.0

# ---- citation verification verdicts (specs/001-evidence-apps D3) -------------
# Three separate vocabularies, never merged: existence verdicts map from
# identity resolution, fidelity verdicts come only from the two-tier
# attribution check, and stance/confidence keep their own vocab elsewhere.
EXISTENCE_VERDICTS: tuple[str, ...] = (
    "resolved-arxiv",
    "resolved-doi",
    "resolved-title",
    "ambiguous",
    "unresolved",
)
FIDELITY_VERDICTS: tuple[str, ...] = (
    "supported",
    "overstated",
    "contradicted",
    "not-found",
    "unverifiable",
)
# Program-two (paper_writing_desk) vocabularies — same contract as the two above.
VALIDITY_STATES: tuple[str, ...] = ("valid", "missing", "unsupported")
PROSE_LEVELS: tuple[str, ...] = ("ok", "warning", "error")
# Identity-layer display vocabulary (paper_identity / paper_note); kept apart
# from the fidelity/stance vocabularies (D3 keeps them apart).
ID_TYPES: tuple[str, ...] = ("arxiv", "doi", "dblp", "unresolved")
RESOLUTIONS: tuple[str, ...] = ("resolved", "ambiguous", "unresolved")
# Fidelity batch quota (citation contexts per paper) and Tier A / Tier B sizes.
FIDELITY_DEFAULT_LIMIT: int = 10
FIDELITY_TOPK_PASSAGES: int = 5
# Deterministic pre-screen visibility gate: how much of a citing sentence's
# numeric/entity token set must be visible in the cited full text (claim_support
# reuses the same ratio for quote acceptance).
FIDELITY_TOKEN_VISIBLE_RATIO: float = 0.34
FIDELITY_FETCH_TIMEOUT_S: float = 45.0
# One-shot `claude -p` budget for a single fidelity judgment (program one's
# Tier B); a judgment is one prompt + one completion, so this is headroom over
# spawn overhead, not a reading budget.
FIDELITY_LLM_TIMEOUT_S: float = 900.0
# One-shot `claude -p` budget for a single evidence↔prose wording-drift verdict
# (paper_writing_desk AC-5). The prompt is tiny (claim + quote + one sentence),
# so this is spawn-overhead headroom, not a reading budget.
PROSE_CONSISTENCY_TIMEOUT_S: float = 300.0

# ---- industry intel (specs/003-industry-intel) ------------------------------
# Multi-source industry / competitive research pipeline. Vocabulary and knobs
# are kept apart from the paper-review contract: the latter's stance/confidence
# and arXiv-only floors must not be reused here (D1/D3, spec 设计约束 1).

# Coverage floors / benchmark targets per profile. `demo` mirrors the
# 2026-12-22 Kimi K3.2 Flash public demo scale; these are targets, never caps.
INDUSTRY_PROFILES: dict[str, dict[str, int]] = {
    "rapid": {"companies": 20, "links": 60},
    "scoping": {"companies": 100, "links": 300},
    "systematic": {"companies": 300, "links": 900},
    "demo": {"companies": 2126, "links": 11495},
}

INDUSTRY_SOURCE_FAMILIES: int = 18
INDUSTRY_CONFIDENCE: tuple[str, ...] = ("direct", "corroborated", "reported", "inference")
INDUSTRY_FACT_STATUSES: tuple[str, ...] = ("accepted", "conflicting", "rejected", "superseded")
INDUSTRY_SOURCE_STATUSES: tuple[str, ...] = (
    "ok", "partial", "blocked", "needs_key", "unreachable", "not_attempted",
)

# A numeric/financial/funding/sales fact needs at least one Tier A or B source;
# Tier C can only carry non-numeric events (as `reported`); Tier D is discovery
# calibration and never supports an accepted fact on its own.
INDUSTRY_NUMERIC_FACT_TYPES: frozenset[str] = frozenset({
    "funding_round", "valuation", "total_funding", "revenue",
    "sales_orders", "employees", "patents_count",
})
INDUSTRY_QUOTE_TOKEN_RATIO: float = 0.8

INDUSTRY_COLLECT_WORKERS: int = 2
INDUSTRY_COLLECT_TIMEOUT_S: float = 20.0
INDUSTRY_COLLECT_RETRIES: int = 2
INDUSTRY_SNAPSHOT_MAX_BYTES: int = 2_000_000
INDUSTRY_FACT_BATCH_SIZE: int = 20
INDUSTRY_FACT_AGENT_TIMEOUT_S: float = 300.0
INDUSTRY_WEB_AGENT_TIMEOUT_S: float = 240.0
INDUSTRY_WRITER_TIMEOUT_S: float = 900.0
INDUSTRY_WRITER_RETRIES: int = 2
INDUSTRY_DISCOVERY_PAGES: dict[str, int] = {"rapid": 8, "scoping": 16, "systematic": 24, "demo": 60}
INDUSTRY_DISCOVERY_QUERIES: dict[str, int] = {"rapid": 4, "scoping": 8, "systematic": 14, "demo": 30}
INDUSTRY_PLAN_LIMITS: dict[str, int] = {"rapid": 8, "scoping": 12, "systematic": 16, "demo": 24}
INDUSTRY_INDEX_COMPANIES: dict[str, int] = {"rapid": 150, "scoping": 2500, "systematic": 4000, "demo": 6000}
INDUSTRY_INDEX_RESULTS_PER_COMPANY: dict[str, int] = {"rapid": 8, "scoping": 10, "systematic": 10, "demo": 10}

# Secondary coverage floors by profile (geographies / chain segments / fact types).
INDUSTRY_SECONDARY_TARGETS: dict[str, dict[str, int]] = {
    "rapid": {"geographies": 2, "segments": 2, "fact_types": 2},
    "scoping": {"geographies": 3, "segments": 4, "fact_types": 3},
    "systematic": {"geographies": 5, "segments": 6, "fact_types": 5},
    "demo": {"geographies": 10, "segments": 10, "fact_types": 8},
}

# ---- industry-intel dedicated search / fetch tool channel --------------------
# Gateway-hosted web search + page fetch (DMXAPI DeepSeek tools). Preferred over
# the slow headless-agent WebSearch fallback when a key is present.
INDUSTRY_TOOL_BASE_URL: str = "https://www.dmxapi.cn/v1/tools"
INDUSTRY_TOOL_API_KEY_ENVS: tuple[str, ...] = ("DMXAPI_API_KEY", "ANTHROPIC_AUTH_TOKEN")
INDUSTRY_TOOL_SEARCH_TIMEOUT_S: float = 30.0
INDUSTRY_TOOL_FETCH_TIMEOUT_S: float = 60.0

# ---- industry-intel WeChat media channel ------------------------------------
# Official-account media watchlist for the industry_media family. WeChat has no
# public article-search API; queries go through the gateway search tool with
# `site:mp.weixin.qq.com <account> <topic>` and full article text is persisted
# as Markdown (Tier C media evidence).
INDUSTRY_WECHAT_SITE: str = "site:mp.weixin.qq.com"
INDUSTRY_WECHAT_ACCOUNTS: tuple[str, ...] = (
    "机器之心", "量子位", "新智元", "智东西", "雷峰网",
    "机器人大讲堂", "高工机器人", "中国机器人网", "具身智能之心", "人形机器人联盟",
    "36氪", "36氪研究院", "投中网", "融中财经", "甲子光年", "晚点LatePost",
    "财联社", "科创板日报", "中国信通院",
)
INDUSTRY_WECHAT_TOPICS: tuple[str, ...] = ("具身智能", "人形机器人", "机器人 融资", "机器人 量产 落地")
INDUSTRY_WECHAT_DAYS: int = 365
INDUSTRY_WECHAT_RESULTS_PER_QUERY: int = 20
INDUSTRY_WECHAT_MIN_CONTENT_CHARS: int = 200
# Gateway tool pricing (CNY per successful call; search/fetch same price).
INDUSTRY_TOOL_PRICE_CNY: float = 0.005

# ---- industry-intel foreign media channel ------------------------------------
# English-language robotics/tech outlets swept with `site:<domain> <topic>`.
INDUSTRY_FOREIGN_MEDIA: tuple[tuple[str, str], ...] = (
    ("The Robot Report", "therobotreport.com"),
    ("IEEE Spectrum", "spectrum.ieee.org"),
    ("TechCrunch", "techcrunch.com"),
    ("Reuters", "reuters.com"),
    ("The Verge", "theverge.com"),
    ("Robotics & Automation News", "roboticsandautomationnews.com"),
    ("Robotics 24/7", "robotics247.com"),
    ("VentureBeat", "venturebeat.com"),
    ("Sifted", "sifted.eu"),
    ("Axios", "axios.com"),
    ("Business Insider", "businessinsider.com"),
    ("Financial Times", "ft.com"),
    ("EE Times", "eetimes.com"),
    ("Design News", "designnews.com"),
    ("Automation World", "automationworld.com"),
)
INDUSTRY_FOREIGN_TOPICS: tuple[str, ...] = (
    "embodied AI", "humanoid robot", "robot funding", "robotics deployment",
)
INDUSTRY_FOREIGN_DAYS: int = 365
INDUSTRY_FOREIGN_RESULTS_PER_QUERY: int = 20
INDUSTRY_FOREIGN_MIN_CONTENT_CHARS: int = 200

# ---- industry-intel Japan / Korea media channel ------------------------------
INDUSTRY_JP_MEDIA: tuple[tuple[str, str], ...] = (
    ("ロボットスタート", "robotstart.info"),
    ("Robot Watch", "robot.watch.impress.co.jp"),
    ("マイナビニュース", "news.mynavi.jp"),
    ("ITmedia", "itmedia.co.jp"),
    ("日経Robotics", "nikkei.com"),
    ("日本ロボット工業会", "jara.jp"),
)
INDUSTRY_KR_MEDIA: tuple[tuple[str, str], ...] = (
    ("로봇신문", "irobotnews.com"),
    ("전자신문", "etnews.com"),
    ("ZDNet Korea", "zdnet.co.kr"),
    ("AI타임스", "aitimes.com"),
    ("조선비즈", "biz.chosun.com"),
    ("한국경제", "hankyung.com"),
    ("매일경제", "mk.co.kr"),
    ("디지털타임스", "dt.co.kr"),
)
INDUSTRY_JP_TOPICS: tuple[str, ...] = ("ヒューマノイドロボット", "ロボット 資金調達", "ロボット 量産")
INDUSTRY_KR_TOPICS: tuple[str, ...] = ("휴머노이드 로봇", "로봇 투자 유치", "로봇 상용화")
INDUSTRY_JPKR_DAYS: int = 365
INDUSTRY_JPKR_RESULTS_PER_QUERY: int = 20
INDUSTRY_JPKR_MIN_CONTENT_CHARS: int = 200
