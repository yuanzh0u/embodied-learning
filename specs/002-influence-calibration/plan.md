# influence 校准排序 — 实施计划

> 状态：草案 | 创建于 2026-12-17 | 负责：Jimmy
> 上游：[spec.md](spec.md)。**本文是执行清单**：只写"怎么落、按什么顺序、怎么验"——不写背景叙事（那些在 spec）。
> 读者：执行中的自己。每一步应能直接照做，并有明确的完成判据。

## 0. spec 对账

| spec 要求 | 落点 |
|---|---|
| AC-2 cohort 公式 | §4.1（`age_years` / `velocity_of` / `percentile_rank`）+ §4.2（`rank_papers`） |
| AC-1 旧模型逐值不变 | §4.2（`--citation-model log` 分支）+ §7.2 手算样例 |
| AC-3 code 四档 | §4.1（`code_strength`）+ §4.5 config 分档表 |
| AC-4 快照覆盖可审计 | §4.4（`lookup_rows`）+ §4.5（`--snapshot-db`） |
| AC-5 整池模式 | §4.4（`pool_mode="whole-pool"`） |
| AC-6 单块失败继续 | §4.3（`batch_enrichment` 返回 errors、块级重试） |
| EC-1~5 | §5 逐行挂接 |

术语：**cohort** = 同一出版年（`published` 解析出的年份）内的一组论文；**cohort_pct** = 被引速度在本 cohort 内的小数秩分位（0..1）；**整池模式** = 不给 `--seed-id`、只用 `--paper-id-file` 给 ID 清单的排序。

## 1. 拍板的决定

| # | 决定 | 内容 | 理由 |
|---|---|---|---|
| D1 | 模块落点 | 全部纯函数加在 `embodied_learning/search/influence.py`，不新开 `calibration.py` | 新函数只有 `rank_papers` 一个消费者；另开模块必须把 `classify_venue`/`log_normalize`/`year_of` 一并下移才不成环，牵动 20+ 测试引用 |
| D2 | 公式默认值 | citation 默认 cohort，`--citation-model log` 保留旧口径 | 用户 2026-12-17 拍板「默认 cohort，保留旧模型开关」；输出记 `citation_model` |
| D3 | 年龄口径 | 精确日期（`publicationDate` / 快照 `v1_date`），裸 `YYYY` 补 `-07-01`，缺失走中性 1.0 并计数，下限 0.10 年 | `published_value` 在缺 publicationDate 时回落 `str(year)`，不处理会把 2015 年论文算成 1 年 |
| D4 | 未知年份 | 不进任何 cohort，`cohort_pct=null`，输出 `unknown_year_count` | `filter_papers` 明确保留未知年论文，静默垫底不可接受 |
| D5 | 单篇 cohort | `percentile_rank` 在 n=1 时返回 0.5 | 「单篇年份白拿 1.0」与「全 0 引用桶每人 0.5」自相矛盾 |
| D6 | code 分档 | abstract 模式四档链接强度；`pwc`/`none` 不变；comments 仅快照生效时可得 | 旧二值无区分度 |
| D7 | 快照覆盖时机 | 覆盖发生在 `filter_papers` 之前；`--min-year` 按 v1 年过闸；每篇记 `published_source` | 先过滤后覆盖会出现「用会议年过闸、用 v1 年分桶」的裂缝 |
| D8 | 整池模式 | 无 `--seed-id` 但有 `--paper-id-file` 时允许运行，`pool_mode="whole-pool"`，跳过 seed-meta | 上游 `rank_recent.py` 的用法 |
| D9 | 领域配额 | 不在本次；rubric 里给示例与外部节流做法 | 用户 2026-12-17 选择「内核+快照+容错」，领域规则不塞进库（ADR 0005） |

已拍板：D1~D9（D2/D9 为用户原话）。
plan 层默认值，可推翻：code 四档分数（1.00/0.92/0.80/0.45/0.50）；块级重试 3 次、块间隔 5s。
不在本 plan 拍板：→ §10。

## 2. 现状盘点（已验证）

| 事实 | 依据 |
|---|---|
| citation 维度 = `log_normalize(velocity, max_velocity)`，velocity 按整年算 | `embodied_learning/search/influence.py:317`、`:637-645` |
| `max_velocity` 取自已取整的 `citations_per_year`（round 1 位） | `influence.py:353`、`:645` |
| `published_value` 缺日期时回落裸年份字符串 | `influence.py:549-551` |
| code 二值：提及 1.0 / 缺省 0.5；`pwc` 模式 1.0/0.0/0.5 | `influence.py:277-287` |
| `batch_enrichment` 单块异常向上抛，`run()` 整段 try/except 记一条 enrichment 错误 | `influence.py:241-270`、`:471-479` |
| `bounded_retries` 把重试钳到 `MAX_RETRIES=3`，per-request 重试由 `search/http.py` 统一 | `search/http.py:17-18`、`config.py:179` |
| 快照库只读连接与 schema 已具备 | `search/arxiv_snapshot_db.py:71-87`、`:261-273` |
| `seed_anchor._resolve_sqlite` 不复用：经 `record_to_paper` 投影，comments/journal_ref 被丢弃 | `search/seed_anchor.py:32-54` |
| `rank_papers` 调用点只有 `run()` 与 skill 测试 5 处，均位置传参 | `influence.py:510`；`tests/test_rank_influential_papers.py:162,168,175,182,272` |
| `sub_scores` 四个 key（citation/venue/author/code）是测试契约 | `test_rank_influential_papers.py:167-172` |
| S2 批量已有 `BATCH_MAX_IDS=500` | `config.py:357`、`influence.py:247` |
| search.py 的 flag 表未被 flag-table 测试锁定 | `tests/test_cli_flag_tables.py` 四个 TestCase |

## 3. 文件改动汇总

```
新增：
  specs/002-influence-calibration/spec.md / plan.md / review.md   # 三件（review 实施后回填）

修改：
  embodied_learning/search/influence.py      # 纯函数、打分、容错、快照覆盖、整池模式、输出字段
  embodied_learning/search/arxiv_snapshot_db.py  # lookup_rows：按 id 批量取原始行
  embodied_learning/config.py                # cohort 权重、年龄下限、code 分档、块级重试常量
  skills/embodied-ai-literature-hub/scripts/search.py   # 2 个新 flag + code-source help 文案
  skills/embodied-ai-literature-hub/tests/test_rank_influential_papers.py  # 3 个测试改写 + 新增 6 组
  tests/test_cli_flag_tables.py              # 新增 HubSearchFlagTableTest（直调 parse_args）
  skills/embodied-ai-literature-hub/references/scoring-rubric.md  # 公式/年龄/未知年/code 四档/外部节流
  skills/embodied-ai-literature-hub/SKILL.md # code 信号描述 + --snapshot-db 用法

不改：
  driver / selection / funnel / settle 链路；question_relevance.py、wiki/run/status.py 里的同名 year_of
```

## 4. 详细设计

### 4.1 influence.py 新增纯函数

```python
def age_years(published: object, as_of: dt.date | None = None) -> tuple[float, bool]:
    """(age, dated). 精确日期优先；裸 YYYY 补 -07-01；解析失败 (1.0, False)。"""

def velocity_of(citations: float, age: float) -> float:      # 不取整，取整留到输出
def percentile_rank(values: list[float]) -> list[float]:      # 平均秩；n==1 -> [0.5]；n==0 -> []
def code_strength(title, abstract, comments="") -> tuple[str, float]:
    """顺序即强弱：repo > page > url > verbal > missing；返回 (tier, score)。"""
```

- `CODE_TIER_PATTERNS`（regex，模块内）按名字对应 config 的分档表；分数与顺序只在 config 定义。
- `percentile_rank` 并列取平均名次。
- `citations_per_year(citation, published, as_of=None)` 保留为薄包装，改精确日期实现；默认 `as_of = dt.datetime.now(dt.timezone.utc).date()`（与 v1_date 的 UTC 转换口径一致）。

### 4.2 `score_paper` / `rank_papers`

- `score_paper(paper, weights, cohort: dict, author_map)`：`cohort` 带 `max_velocity`、`max_h`、`pct_by_id`、`citation_model`；`sub["citation"] = w_c·pct + (1-w_c)·log_normalize(vel, max_vel)`，`w_c = INFLUENCE_CITATION_COHORT_W`；`citation_model == "log"` 时 `pct` 视为 0 且 w_c=0，复现旧值（同一函数内分支）。
- `rank_papers(papers, weights, author_map, top, *, citation_model="cohort", as_of=None)`：位置参数前缀不变；先全量算 `(vel, year)`（不取整），按年份分组做 `percentile_rank`，再逐篇打分；排序 key 保持 `(-composite, -citation_count, arxiv_id)`。
- `sub_scores` 的 key 不改名；composite 仍从未取整的 sub 计算后 round 4。
- 无日期论文：`pct=None`，输出 `cohort_pct: None`。

### 4.3 `batch_enrichment` 容错

```python
def batch_enrichment(self, arxiv_ids) -> tuple[dict[str, dict], list[dict]]:
```
- 块级 try/except：失败块 append `{"phase": "enrichment-chunk", "chunk_start": n, "id_count": k, "error": ...}`，重试 `INFLUENCE_BATCH_CHUNK_RETRIES` 次（包住整块调用，不是 per-request——那个已被 `http.py` 钳在 3 次）；块间 sleep `INFLUENCE_BATCH_CHUNK_SLEEP_S`。
- `fail_fast` 在块级 except 内先判再 append。
- `run()` 外层 try/except 保留为兜底；chunk errors 并入 `errors`；stderr 汇总行报 chunk 失败块数与受影响预发现 ID 数。

### 4.4 快照覆盖与整池模式（`run()`）

- `arxiv_snapshot_db.lookup_rows(db_path, ids, columns=("id","title","abstract","comments","journal_ref","v1_date")) -> dict[str, dict]`：`connect_readonly` + 500 一块的 `IN` 查询，返回原始行 dict。
- `run()` 在 `filter_papers` 之前：若有 `--snapshot-db`，对 `by_id.keys() | extra_ids` 一次查回；`v1_date>0` 时 `published` 改写为 UTC 日期、`published_source="snapshot-v1"`；abstract 空白时用快照补（`" ".join(split())`）、`abstract_source="snapshot-fill"`；comments/journal_ref 写入候选供 code 判定。
- `extra_ids` 重建时 S2 无 title 但快照有 → 用快照 title/abstract 建记录，不再计入 `extra_missing`。
- 整池模式：`seed_ids` 为空且 `paper_id_file` 非空 → `pool_mode="whole-pool"`，跳过 `seed_meta` 抓取；markdown 的 Dir 列在整池模式省略。
- `build_output` 新增 run 级字段：`citation_model`、`as_of`、`snapshot_db`、`pool_mode`、`unknown_year_count`、`chunk_error_count`。

### 4.5 dispatcher 与 config

`skills/embodied-ai-literature-hub/scripts/search.py` 的 `_rank_influential_papers_parse_args`：

| flag | 默认 | help 要点 |
|---|---|---|
| `--citation-model {cohort,log}` | `cohort` | cohort 见 rubric；log = 旧口径 |
| `--snapshot-db PATH` | `None` | 只读快照库（运行期间不要重建它，`immutable=1`） |
| `--code-source` 的 help | 不变 | 把 "confirm-only heuristic" 改成四档描述 |

`config.py` 新增：

```python
INFLUENCE_CITATION_COHORT_W: float = 0.6
INFLUENCE_MIN_AGE_YEARS: float = 0.10
INFLUENCE_CODE_TIERS: tuple[tuple[str, float], ...] = (
    ("repo", 1.00), ("page", 0.92), ("url", 0.80), ("verbal", 0.45), ("missing", 0.50))
INFLUENCE_BATCH_CHUNK_RETRIES: int = 3
INFLUENCE_BATCH_CHUNK_SLEEP_S: float = 5.0
```

### 4.6 文档

- `references/scoring-rubric.md`：重写 citation 节（cohort 公式、精确年龄、`as_of`、未知年、n=1、池相对性）；code 节改四档 + 无快照降级说明；新增「外部领域节流」小节，给出带负向 lookahead 的规则示例（`\bhuman\b(?![- ](?:computer|robot))`、`(?<!soft-)(?<!rigid-)\bbody\b`）。
- `SKILL.md` influence 节：更新 code 信号描述与 `--snapshot-db` 用法一句。

## 5. 错误处理与降级

| 情况 | 检测位置 | 处置 |
|---|---|---|
| S2 富化某块连续失败 | `batch_enrichment` | 记 chunk error、继续；受影响预发现 ID 计入 stderr（EC-4） |
| `--snapshot-db` 打不开/表缺列 | `lookup_rows` | 报错退出并给出路径（EC-1） |
| 论文无可用日期 | `age_years` | `(1.0, False)`，`cohort_pct=None`，计入 `unknown_year_count`（EC-2） |
| 裸年份 | `age_years` | 补 `-07-01`（EC-3） |
| 同年只有一篇 | `percentile_rank` | 0.5 |
| 某年全为 0 引用 | `percentile_rank` | 并列 → 全员 0.5 |
| 无 seed 且无 paper_id_file | `run()` | 退出并提示至少给一个（EC-5） |

## 6. 复用清单

| 复用 | 用途 |
|---|---|
| `search/arxiv_snapshot_db.connect_readonly` | 只读 `mode=ro&immutable=1`，免锁跨 CIFS |
| `search/http.py` 的 `is_retryable`/`retry_wait_seconds` | per-request 重试已有；块级重试另包一层 |
| `ratelimit.gated_urlopen`（经 `_request`） | 出站唯一通道 |
| `utils/arxiv_id.normalize_arxiv_id` | 预发现 ID 归一 |
| `atomicio` | 输出走现有 `write_json`/`write_text` 路径 |
| `config.BATCH_MAX_IDS=500` | S2 批量上限已是正确值 |

不新增运行时依赖。

## 7. 测试计划

1. **纯函数单测**：`age_years`（ISO、裸 YYYY→-07-01、空串、当月钳 0.10）、`percentile_rank`（并列平均秩、n=1→0.5、n=0、全 0）、cohort（同年分位区分 / 跨年各自独立 / 未知年 null）、`code_strength` 五档、旧模型手算样例。
2. **改写既有测试**：`CitationsPerYearTest` 传固定 `as_of`；`YearNormalizedRankingTest` 改为「同一年内速度高者胜」+ 跨年由 log 项决胜的说明；`BatchEnrichmentTest` 断言 tuple 并加一块失败用例。
3. **整池模式**：mock `fetch_json`，无 `--seed-id` 跑通、`pool_mode=="whole-pool"`、无 seed-meta 伪错误。
4. **flag 表**：`tests/test_cli_flag_tables.py` 新增 `HubSearchFlagTableTest`，钉住新增 flag。
5. **回归**：`make test` + 两个 scoped discover 全绿；现有 5 处 `rank_papers` 位置调用不改。
6. **端到端（手动）**：快照库 + 一版 settled run 的 10~20 个 id 跑 `--paper-id-file ... --snapshot-db ...`，核对 `published_source`、`cohort_pct` 与手算一致；再以 `--citation-model log` 对比新旧排名差异。

## 8. 有意不移植的（判定记录）

| 候选项 | 判定 | 理由 |
|---|---|---|
| `VENUE_TIERS` 18 条正则分档 | 不移植 | 3DGS 专属且分值体系与仓库 `VENUE_RULES` 冲突 |
| `FIELD_RULES` 12 类 + `FIELD_CAP` | 不移植（D9） | 规则表是调用方内容，rubric 给示例 |
| `MIN_YEAR=2023` / 会议届次年窗口 | 不移植 | 领域假设；仓库对应能力是 `--min-year` |
| S2 断点续跑 JSON 缓存 | 不移植 | influence 池 ≤1000 id 只需 2 批 |
| `fetch_recent_s2.py` 宽异常退避 | 无需移植 | `http.py:is_retryable` 已覆盖 |
| 渲染层（HTML、推荐理由） | 不移植 | 个人交付物，留在 work/ |

## 9. 实施步骤

**阶段 0 — 落 spec/plan（0.5h）**

- [ ] 0.1 建 `specs/002-influence-calibration/`，落 `spec.md`/`plan.md`，`review.md` 待回填 → 判据：AC/EC 编号可被 §7 逐条对应。

**阶段 1 — 纯函数与常量（1d）**

- [ ] 1.1 `config.py` 加 5 个常量 → 判据：`python3 -c "import embodied_learning.config"` 通过。
- [ ] 1.2 `influence.py` 加 `age_years`/`velocity_of`/`percentile_rank`/`code_strength` + `CODE_TIER_PATTERNS`；`citations_per_year` 改精确日期 + `as_of` → 判据：新增单测全绿，`CitationsPerYearTest` 用固定 as_of 全绿。
- [ ] 1.3 `arxiv_snapshot_db.lookup_rows` + 单测 → 判据：空 ids 返回 `{}`、未命中 id 不报错。

**阶段 2 — 打分与容错（1d）**

- [ ] 2.1 `score_paper`/`rank_papers` 接 `citation_model`/`as_of`，cohort 两遍算法；`log` 分支复现旧值 → 判据：手算样例逐值一致（AC-1）。
- [ ] 2.2 `batch_enrichment` 返回 `(out, errors)` + 块级重试；`run()` 合并错误、stderr 汇总 → 判据：块失败用例其余块仍返回、fail_fast 仍中止（AC-6）。
- [ ] 2.3 `run()` 快照覆盖、整池模式、跳过 seed-meta、`build_output` 新字段、markdown Method 行与 Dir 列 → 判据：整池用例通过（AC-5）；markdown 含新公式描述。

**阶段 3 — dispatcher 与文档（0.5d）**

- [ ] 3.1 `search.py` 加 2 个 flag、code-source help 改写，构造器透传 → 判据：`--help` 含新 flag。
- [ ] 3.2 `tests/test_cli_flag_tables.py` 新增 HubSearch flag 表 → 判据：flag 增删会红。
- [ ] 3.3 改 `references/scoring-rubric.md` 与 `SKILL.md` → 判据：rubric 公式与 `config.py` 一致，无「confirm-only」残留。

**阶段 4 — 回归与收尾（0.5d）**

- [ ] 4.1 `make test` + 两个 scoped discover 全绿。
- [ ] 4.2 手动端到端（§7.6）跑通，记录新旧排名差异样本。
- [ ] 4.3 `review.md` 回填（含 as-built 偏差）。

## 10. 遗留开放问题（不在本 plan 拍板）

- cohort 对小池（如单年邻域 15 篇）是否比 log 更合适：留给实际使用数据决定；保留开关即为此。
- `seed_anchor._resolve_sqlite` 与 `curated_list.py` 第三处「按 id 查 papers 表」收敛到 `lookup_rows`：独立小改，不在本次。
- 是否给批量富化加磁盘缓存：依赖 S2 配额体验，暂不拍板。

## 11. As-built 修订

实施于 2026-12-17 一次完成（阶段 0~4 无阶段间返工）。与本文的差异只有三条，细节与证据见 [review.md](review.md) §四：

1. `score_paper` 的输出额外带 `abstract_source`——AC-4 的两个审计字段必须出现在打分投影里，只在 `apply_snapshot_override` 写入是不够的（review §七 bug 1）。
2. `extra_ids` 重建时摘要只取 S2（`meta.get("abstract")`），快照摘要统一由 `apply_snapshot_override` 空白填充，避免绕过 `abstract_source` 标记（review §七 bug 2 / §四 B3）。
3. `code_score` 在五档全不命中时保留旧 `CODE_MENTION_RE` 回落，命中记 verbal 0.45（review §四 B6）。

未完成项：seed-neighborhood 的实网端到端（本机到 `api.semanticscholar.org` TLS 握手超时），记 review §五 P2-4 / §九。
