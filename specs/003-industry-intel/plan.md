# 多源产业情报流水线（industry-intel）— 实施计划

> 状态：草案 | 创建于 2026-12-23 | 负责：Jimmy
> 上游：[spec.md](spec.md)。**本文是执行清单**：只写“怎么落、按什么顺序、怎么验”——不写背景叙事、不写动机（那些在 spec）。

## spec 对账与拍板决定

### 0. spec 对账

| spec 要求 | 落点 |
|---|---|
| 目标 1 / AC-1 / EC-1 / EC-2（18 源注册与状态） | §3.1 源注册表、§3.2 适配器协议、§3.3 采集与快照 |
| 目标 2 / AC-3 / AC-5 / EC-4（实体与事实模型） | §3.4 实体归并与台账、§3.5 事实抽取与校验 |
| 目标 3 / AC-4 / EC-3 / EC-5（冲突/置信/推断） | §3.6 冲突与置信、§3.8 门禁 |
| 目标 4 / AC-6（交付物） | §3.9 工作簿与离线 HTML、§3.10 CSV/JSON 导出 |
| 目标 4 / AC-7（报告引用审计） | §3.7 简报与写作、§3.8 门禁 |
| 目标 5 / AC-8 / AC-9（无人值守 + 边界） | §3.11 CLI 与 driver、§4 错误处理与复用 |
| 目标 6 / AC-2 / AC-10 / EC-6（演示对标与 settle） | §3.12 演示 run、§5 测试与性能、§6 阶段 6 |
| D1~D8 / 设计约束 1~8 | §1 决定表、§4 降级表 |

术语：**source family** = 18 个数据源家族之一；**source record** = 一次抓取/检索留下的单个来源记录（URL + 快照 + 元数据）；**fact event** = 绑定实体、字段、值与来源定位的不可变事实；**strong key** = 官网域名 / CIK / 统一社会信用代码 / ticker / Wikidata ID。

### 1. 拍板的决定

| # | 决定 | 内容 | 理由 |
|---|---|---|---|
| D1 | 技能边界 | 新技能 `embodied-ai-industry-intel` + 包 `embodied_learning/industry/`；入口 `skills/embodied-ai-industry-intel/scripts/intel.py` | spec D1；三技能契约保持只读 |
| D2 | 18 源清单 | 按 spec 方案表的 18 个 family id 固化，每家族一个适配器组（可含多个端点） | spec D2；Kimi 未公开名单 |
| D3 | 事件模型 | `FactEvent` 不可变 + `supersedes` + `conflicts.json` | spec D3 / 约束 2 |
| D4 | 实体键 | 强键自动合并；其余仅候选与 `suspects` | spec D4 / 约束 3 |
| D5 | 受限源通道 | 直连失败或受限时，经 `harness.claude.complete` 的 WebSearch/WebFetch 代理取材，结果存摘录快照并记 `via="agent-web"`；该源仍按原 Tier 定级 | spec D5 / EC-8 |
| D6 | 交付物 | 机械生成 6 表 xlsx、CSV、JSONL、单文件离线 HTML（5 个顶层章节）；报告只由写作代理写 | spec D6 / AC-6 |
| D7 | 入口 | `intel.py pipeline`（机械阶段）+ `intel.py launch`（无人值守端到端）+ `--resume` | spec D7；对齐 `run.py` 形态 |
| D8 | 落盘 | 仓库只放代码/规格/测试；run 产物在 `<kb>/work/industry-research-...`，settle 至 `<kb>/evidence/industry-research-...`，读者交付物复制到 `~/Documents/work/embodied-ai-industry-20261223/` | spec D8；本地 KB 优先 |
| D9 | 新增 prompt/常量 | prompt 全部进 `embodied_learning/harness/prompt.py`；阈值/限额/时限进 `embodied_learning/config.py`；分类 taxonomy 进 `embodied_learning/industry/taxonomy.py` | ADR 0005 |

## 现状盘点与文件改动

### 2. 现状盘点（已验证）

| 事实 | 依据 |
|---|---|
| 现有三技能均为薄 dispatcher + `embodied_learning/*` 实现 | `scripts/README.md`「六域 dispatcher」、ADR 0004 |
| 库层禁 CLI/prompt/策略常量 | `docs/adr/0005-library-has-no-cli.md`、`CLAUDE.md`「Conventions」 |
| 统一代理绑定 `complete()` / `ChatTurn()` 已有隔离环境与归档 | `embodied_learning/harness/claude.py` |
| 共享文件跨机锁与原子写可直接复用 | `embodied_learning/locks.py`、`embodied_learning/atomicio.py`、`CLAUDE.md`「Shared-KB concurrency」 |
| 机器级限流策略组在 `DEFAULT_INTERVALS`，新增源需加组 | `embodied_learning/config.py`、`embodied_learning/ratelimit.py` |
| 论文证据/门禁硬编码 arXiv 身份与论文 floor | `knowledge/paper_note.py`、`wiki/run/citations.py`、`run.py finalize`（spec 数据事实） |
| Kimi 演示：2,126 公司 / 11,495 链接 / 149.5 分钟 / Excel + 交互站；18 源名单未公开 | 2026-12-23 检索报道（spec 数据事实） |
| 本机可达性：arXiv/GitHub/Crossref/HN/iTunes/SEC data/36Kr/IFR/官网可达；S2、HF、Wikipedia、Reddit、X、YouTube、Google Patents 直连不可达；WebSearch/WebFetch 工具可用 | 2026-12-23 curl 探测 |
| 现有测试基线全绿（实施前先跑一遍） | 阶段 0 `make test` |

### 3. 文件改动汇总

```
新增：
  docs/adr/0006-industry-intel-skill.md              # 第四技能边界与证据模型决策
  specs/003-industry-intel/spec.md, plan.md          # 本规格
  embodied_learning/industry/__init__.py             # 包入口
  embodied_learning/industry/taxonomy.py             # 产业链环节/地域/事实类型词表
  embodied_learning/industry/models.py               # dataclasses + schema 校验
  embodied_learning/industry/sources.py              # 18 源注册表 + 适配器协议 + 状态
  embodied_learning/industry/adapters/__init__.py    # 适配器注册
  embodied_learning/industry/adapters/http_source.py # 直连抓取/快照/HTML→文本
  embodied_learning/industry/adapters/web_agent.py   # WebSearch/WebFetch 代理降级
  embodied_learning/industry/adapters/academic.py    # arxiv, academic_graph, public_knowledge
  embodied_learning/industry/adapters/dev_platforms.py # github, huggingface, product_reviews
  embodied_learning/industry/adapters/corporate.py   # official_site, careers_ats, sec_edgar, crunchbase, cn_registry
  embodied_learning/industry/adapters/patents.py     # patents
  embodied_learning/industry/adapters/media.py       # industry_media, industry_reports, gov_policy, video_demos, community_social, conferences_awards
  embodied_learning/industry/collect.py              # 采集阶段、快照寻址、状态/续跑
  embodied_learning/industry/registry.py             # 实体归并、强键、suspects
  embodied_learning/industry/facts.py                # 事实抽取校验、tier 规则、冲突、推断
  embodied_learning/industry/coverage.py             # 维度覆盖与饱和
  embodied_learning/industry/packet.py               # 产业简报/写作简报
  embodied_learning/industry/deliver.py              # CSV/XLSX/单文件 HTML 机械渲染
  embodied_learning/industry/audit.py                # check-bundle / 事实 / 引用审计
  embodied_learning/industry/pipeline.py             # 机械阶段 driver（幂等）
  embodied_learning/industry/launch.py               # 无人值守端到端 + settle
  skills/embodied-ai-industry-intel/SKILL.md
  skills/embodied-ai-industry-intel/agents/openai.yaml
  skills/embodied-ai-industry-intel/references/sources.md
  skills/embodied-ai-industry-intel/references/evidence-schema.md
  skills/embodied-ai-industry-intel/references/deliverable-spec.md
  skills/embodied-ai-industry-intel/scripts/intel.py # 唯一 dispatcher
  skills/embodied-ai-industry-intel/tests/test_*.py  # 单测 + 合成端到端
修改：
  embodied_learning/config.py                        # 新增限流组、产业 floor/目标/超时/批量常量
  embodied_learning/harness/prompt.py                # 新增 4 个产业 prompt 模板与解析辅助
  pyproject.toml                                     # 可选 console script（embodied-industry-intel）
  CLAUDE.md / AGENTS.md / scripts/README.md          # 登记第四技能、命令与目录
  CHANGELOG.md                                       # 面向用户的能力条目
不改：
  skills/embodied-ai-literature-hub/**               # 既有检索链只读
  skills/embodied-ai-paper-reader/**                 # 既有深读链只读
  skills/embodied-ai-review-writer/**                # 既有写作链只读
  scripts/run.py / scripts/wiki.py                   # 既有门禁与发布只读
  work/**                                            # 演示运行产物，gitignored
```

## 详细设计

### 3.1 源注册表（18 family）

```python
@dataclass(frozen=True)
class SourceSpec:
    family: str            # 18 个固定 id 之一
    label: str             # 中文显示名
    tier: str              # A|B|C|D
    facts: tuple[str, ...] # 主采事实类型
    access: str            # api|page|rss|agent_web|mixed
    base_urls: tuple[str, ...]
    rate_group: str        # config.DEFAULT_INTERVALS 的组名
    auth_env: str          # 可选 API key 环境变量；无则 ""
    enabled: bool = True

SOURCE_SPECS: dict[str, SourceSpec]  # 长度断言 == 18
```

- `source_status(family) -> dict` 字段：`family, tier, status, reason, records, links, started_at, finished_at, fallback, errors[]`。
- 状态机：`not_attempted → ok | partial | blocked | needs_key | unreachable`；`partial` 必须带 `errors` 或 `reason`。
- 新增限流策略组：`github`(1.0s)、`sec`(0.2s 且带声明 UA)、`crunchbase`(2.0s)、`industry_site`(1.0s)、`app_store`(1.0s)、`patents`(1.0s)。

### 3.2 适配器协议

```python
@dataclass(frozen=True)
class CollectQuery:
    topic: str
    segment_hints: tuple[str, ...]
    geography_hints: tuple[str, ...]
    terms: tuple[str, ...]
    limit: int

@dataclass(frozen=True)
class SourceRecord:
    source_id: str          # sr-<sha256[:12]>
    family: str
    url: str
    title: str
    tier: str
    kind: str               # page|api|rss|patent|filing|video|social|report|policy
    published_at: str       # ISO 或 ""
    retrieved_at: str       # ISO UTC
    snapshot_path: str      # 相对 run 目录 snapshots/<sha256>.<ext>
    snapshot_sha256: str
    content_type: str
    via: str                # direct|api|agent-web
    payload: dict           # 适配器规范化字段（可选）

def collect(family: str, query: CollectQuery, ctx: CollectContext) -> CollectResult
```

- 每个适配器只做「查询 → 规范化 record」，不写事实事件；`CollectContext` 提供限速请求、快照写入、缓存命中与日志。
- 批量接口（GitHub 搜索、arXiv 检索、iTunes 搜索、HN Algolia、SEC full-text、RSS/官网抓取）优先直连；`web_agent` 只用于受限站点与开放式发现，输入输出为严格 JSON（`[{url,title,snippet,published_at}]`）。
- 快照：`snapshots/<sha256>.<ext>` + 同目录 `<sha256>.meta.json`（url、retrieved_at、content_type、bytes、via）；同内容不重复写。
- `CollectResult`：`records[]` + `status` + `reason` + `errors[]` + `links_count`。适配器内部异常必须转成状态，不吞。

### 3.3 采集与快照（collect.py）

- 驱动循环对 18 family 可并行（线程池 `INDUSTRY_COLLECT_WORKERS`），家族内顺序请求；每次请求过 `ratelimit`。
- 幂等：已完成家族写 `.stages/collect-<family>.done`；`--resume` 跳过；`--source` 可单跑某家族；`--force` 重抓。
- 每轮输出：`source-records.jsonl`（append-safe，按 source_id 去重）、`source-status.json`、`links.json`（去重 URL → record/source）。
- 链接计数口径：**去重后的外部可核验 URL 数**（公司官网、公告、报道、API 实体页等），不含 run 内部快照路径；写入 `run.json.counts.links` 与 coverage。
- 输出 `company-candidates.jsonl`：从 record 机械抽取公司名/域名/国家提示（API payload 字段、标题实体、页面 JSON-LD/标题），供实体层消费。

### 3.4 实体归并与台账（registry.py）

```python
@dataclass
class CompanyEntity:
    company_id: str            # co-<seq> 或强键哈希；稳定
    canonical_name: str
    name_zh: str
    aliases: list[str]
    country: str
    region: str                # 省/州/城市提示，可空
    website: str
    domains: list[str]
    founded_year: int | None
    status: str                # active|acquired|ipo|defunct|unknown
    chain_segments: list[str]  # taxonomy.segment 词表
    product_categories: list[str]
    funding_stage: str
    identifiers: dict          # cik/uscc/ticker/wikidata/crunchbase
    seed_sources: list[str]    # source_id[]
    confidence: str            # direct|corroborated|reported|inference
    merged_into: str           # 合并后指向，空串否则
```

- 归并顺序：① 强键相同（domain / cik / uscc / ticker / wikidata）→ 合并；② 官网域名规范化后相同 → 合并；③ 名称+国家+官网同一（域名由名称候选确认）→ 合并；④ 其余同名不同域 → `suspects.jsonl`，不合并。
- 合并保留全部别名、来源与原始名；`company_id` 取首次创建者，新记录写入 `merged_into` 链；台账重建幂等。
- 产业链归类：规则词表（关键词 + 适配器 payload）先分，模糊项由批量代理在简报前补标，标 `inference`；允许一个公司多环节。

### 3.5 事实抽取与校验（facts.py）

```python
@dataclass(frozen=True)
class FactEvent:
    event_id: str              # IR-<prefix>-<year>-<seq>，全局唯一
    entity_id: str
    entity_name: str
    fact_type: str             # taxonomy.fact_types 之一
    value: dict                # 规范结构：amount/currency/round/units/date/...
    statement: str             # 中文陈述
    source_id: str
    source_url: str
    locator: str               # 字段路径/章节/引文句（必须能在快照中找到）
    quote: str                 # 短引文或规范化取值
    published_at: str
    retrieved_at: str
    snapshot_path: str
    snapshot_sha256: str
    source_tier: str
    confidence: str            # direct|corroborated|reported|inference
    fact_status: str           # accepted|conflicting|rejected|superseded
    supersedes: str            # 可选旧 event_id
    conflict_group: str        # 可选
    derivation: dict           # inference 时必填
```

- 抽取两条路径：① 结构化适配器直出（funding/product/filing 等，值来自 JSON 字段）；② 代理读快照文本抽事实（prompt 在 `prompt.py`，输出 JSON 数组；每条必须带 `quote` 与 `locator`）。
- 机械校验：`quote` 归一后在快照文本中可定位（token 覆盖阈值复用 `knowledge/claim_support.py` 的归一与覆盖思路）；`value` 字段齐全且类型合法；不通过 → `rejected` 并记原因，不进入 accepted。
- 置信度规则：`corroborated` = ≥2 个独立 Tier A/B 源同值；`direct` = 单一 Tier A/B 源有明确 locator；`reported` = 单一 Tier C 的非数值事件；数值/财务/融资/销量事件只有 Tier C → `rejected`（原因 `tier_c_numeric_unsupported`）；Tier D 单独 → `rejected`。
- 派生指标（累计融资、轮次间隔、同比）由明确规则生成，`confidence="inference"`，`derivation` 写输入 event_id 列表与算法。

### 3.6 冲突监测与置信汇总

- 冲突键：`(entity_id, fact_type, normalized_key)`（如融资轮次 = 轮次名，估值 = 时点，销量 = 统计期）；值不同则双方/多方 `fact_status="conflicting"` 并共享 `conflict_group`；保留原币种/规模/时间。
- 口径归一：币种存原值 + USD 换算推断字段（`inference`）；轮次名称映射表在 `taxonomy.py`；日期缺失标 `date_precision=year|month|unknown`。
- 每个实体汇总：`latest_funding_round`、`total_funding_disclosed`（inference 时可展示）、`latest_valuation`、`employee_count`、`products[]`、`customers[]`、`sales[]`、`equity_chain[]`（仅公开披露）、`latest_update`。汇总只做引用，不覆写事实。

### 3.7 覆盖、简报与写作

- `coverage.py`：维度 = 18 family × 状态/record/link 数、国家/地区、产业链环节、融资阶段、事实类型；输出 `coverage-report.json`（每维 covered/required/gaps/floors_passed）。饱和：连续 `INDUSTRY_LOW_YIELD_ROUNDS` 轮新增公司/链接低于阈值即停；floor 未达不自动停（报缺口）。
- `packet.py`：`industry-brief.md`（机械聚合：规模/来源覆盖/地域分布/产业链分布/融资汇总/重点公司/冲突与缺口）+ `writing-brief.md`（章节骨架、每节可引用事件 ID 列表、数值口径、必须声明的缺口；按事件数设上限，防止灌爆）。
- 写作代理 prompt `INDUSTRY_WRITER_PROMPT`：只读 brief 与 `facts.jsonl` 摘要；输出 `industry-report.md`，每个数字/关键断言后用 `[IR-...](facts.jsonl#IR-...)` 形式挂事件 ID；不得出现简报外的公司/数字；未披露内容只能写“未披露”。

### 3.8 门禁（audit.py）

| 门 | 检查 |
|---|---|
| `check-bundle --pre-settle` | run.json 字段齐全；files 清单存在；18 源状态 18/18；快照 sha 全匹配；report.html/xlsx/csv/report 存在；公司/链接计数与 run.json 一致 |
| `audit-facts` | accepted 事实必填字段齐全；quote/locator 在快照中可定位；Tier 规则；inference 有 derivation；冲突组一致 |
| `audit-report` | 报告中的 `IR-...` 链接全部存在；报告数字与事件值比对一致；未挂 ID 的数字断言 0 条；报告提到但台账不存在的公司 0 条 |
| `assess-coverage` | 维度计数自洽；floor 与目标对比；非 ok 源全部有 reason |

### 3.9 工作簿与离线 HTML（deliver.py）

- **`deliverables.xlsx`**（stdlib `zipfile` + XML，无第三方依赖）：6 表 `公司总表 / 融资记录 / 产品与部署 / 关键事实 / 数据源 / 口径说明`；首行冻结、列宽合理、每条事实含可点 URL 与 event_id。
- **`companies.csv`** / **`facts.jsonl`**：UTF-8（csv 带 BOM 便于 Excel），事实 schema 与上文一致。
- **`report.html`**：单文件、数据内嵌 JSON、无外链资源；顶层章节 ≤7，导航/spine/H2 同词；建议 5 章：**总览 / 产业链与全球格局 / 公司名录与竞品对比 / 融资、销量与股权 / 数据源与核验方法**。必备交互：国家分布世界地图（内嵌简化世界轮廓 SVG + 国家点/热区，可点击筛选）、产业链环节筛选、公司搜索与排序、2~4 家公司并排对比（融资/产品/销量/员工/来源，默认示例 Embodied vs Figure AI）、事实来源弹层（URL + 快照 + 置信度 + 冲突标记）、18 源状态卡与链接下载入口。每章为 `section`，长内容用子节层级承载；scroll-spy 触底钳制（沿用现有 HTML 规范）。
- 若某维度无公开数据（股权穿透/销量），页面显式渲染「未披露」与缺口说明，不隐藏区块。

### 3.10 CLI 与无人值守 driver（intel.py / pipeline.py / launch.py）

`intel.py` 子命令（argparse 只在 dispatcher，库只暴露 `run(args)`）：

```text
sources [--list|--probe]
init --topic ... --kb-root ... --profile demo|rapid|scoping|systematic [--run-dir ...]
plan --run-dir ...
collect --run-dir ... [--source FAMILY] [--round N] [--force]
registry --run-dir ...
extract-facts --run-dir ... [--batch-size N]
coverage --run-dir ...
packet --run-dir ...
render --run-dir ...
audit-facts --run-dir ...
audit-report --run-dir ...
check-bundle --run-dir ... [--pre-settle]
pipeline --run-dir ... [--resume]        # 机械阶段顺序执行，阶段标记幂等
launch --topic ... --kb-root ... [--profile ...] [--run-dir ...] [--resume]
finalize --run-dir ... --kb-root ...
status --run-dir ... [--json]
```

- `pipeline` 阶段：`plan → collect → registry → extract-facts → coverage → packet → render`；每阶段写 `.stages/<stage>.done`，幂等跳过；失败退出码非 0 且状态落 `run.json`。
- `launch`：`init → pipeline → writer agent（prompt 组装 + 重试）→ audit-report → check-bundle --pre-settle → finalize`；`--resume` 读 `.launch/` 标记；失败自动重试上限 `INDUSTRY_WRITER_RETRIES`；运行摘要写 `<run>/launch.log`。
- run 目录：`work/industry-research-<slug>-<date>/`；证据文件结构见 §3.3~§3.10；settle 后复制到 `<kb>/evidence/industry-research-<slug>-<date>/`，并在 `<kb>/knowledge/industry-research-catalog.md` 追加行（锁 + 原子写，幂等）。

### 3.11 演示 run 设计

- 话题：`全球具身智能产业调研`（profile `demo`）；目标：18/18 家族有状态、≥2,126 公司、≥11,495 链接、≤150 分钟；KB → `~/Documents/arxiv`；交付物另复制到 `~/Documents/work/embodied-ai-industry-20261223/`。
- 采集顺序：先结构化大批量源（arxiv / academic_graph / github / sec / crunchbase / cn_registry / industry_reports / public_knowledge / conferences）铺公司底盘；再官网/招聘/专利/媒体补事实；受限源走 agent-web 降级；最后多轮覆盖补齐地理与环节缺口。
- 演示验收命令：`intel.py status --run-dir ... --json`、`intel.py audit-facts`、`intel.py audit-report`、`intel.py check-bundle --run-dir ... --pre-settle`、`intel.py finalize ...`；截图/指标写入 `report.md`。

### 3.12 prompt 与 config 增补

- `harness/prompt.py` 新增：`INDUSTRY_WEB_RESEARCH_PROMPT`、`INDUSTRY_ENTITY_EXTRACT_PROMPT`、`INDUSTRY_FACT_EXTRACT_PROMPT`、`INDUSTRY_WRITER_PROMPT` 及各自 `read_*_output(raw)` 解析（严格 JSON，带 quote/locator）。
- `config.py` 新增（可调旋钮）：`INDUSTRY_PROFILES = {"rapid": {...}, "scoping": {...}, "systematic": {...}, "demo": {"companies": 2126, "links": 11495}}`、`INDUSTRY_COLLECT_WORKERS=4`、`INDUSTRY_FACT_BATCH_SIZE=20`、`INDUSTRY_WRITER_RETRIES=2`、`INDUSTRY_SNAPSHOT_MAX_BYTES`、`INDUSTRY_COLLECT_TIMEOUT_S`、`INDUSTRY_LOW_YIELD_ROUNDS=2`、各源限流组写入 `DEFAULT_INTERVALS`。

## 错误处理、降级与复用

### 4. 错误处理与降级

| 情况 | 检测位置 | 处置 |
|---|---|---|
| 源直连 403/429/000/超时 | 适配器 HTTP 层 | 重试有限次→状态 `blocked/unreachable`+原因；触发 agent-web 降级（EC-1） |
| 源缺 API key | 适配器初始化 | 公开页/检索降级并记 `needs_key`，不伪造结构化数据（EC-2） |
| 仅 Tier D 线索 | facts 校验 | 记候选/calibrated，拒绝成为 accepted 数值事实（EC-3） |
| 实体同名/多语言 | registry 归并 | 强键合并；否则 suspects 待审（EC-4） |
| 多源口径/币种冲突 | facts 冲突键 | 并列保留 + conflict_group，不覆盖不平均（EC-5） |
| 股权/销量无来源 | 展示汇总层 | 标“未披露”并记 gap（EC-6） |
| 快照损坏/sha 不符 | 采集与审计 | 拒绝入库并重抓；审计 fail（EC-7） |
| 代理摘录无整页 | snapshots 记录 | 存摘录 + 工具名/时间，不升级置信度（EC-8） |
| 写作代理输出缺引用/含幻觉数字 | audit-report | 拒绝 settle，带问题清单续跑（最多 `INDUSTRY_WRITER_RETRIES` 轮） |
| 阶段中断 | `.stages/` | `--resume` 从断点续跑；已完成项不重复抓取 |

### 5. 复用清单

| 复用 | 用途 |
|---|---|
| `embodied_learning/harness/claude.py` | 所有代理调用（web 降级、事实抽取、写作），复用隔离环境与归档 |
| `embodied_learning/harness/prompt.py` | 集中放置产业 prompt 与解析 |
| `embodied_learning/ratelimit.py` | 按源限流与全局退避 |
| `embodied_learning/locks.py` + `atomicio.py` | 本地 KB 登记、run.json、快照与最终产物写入 |
| `embodied_learning/search/http.py` | 带重试/限速的 HTTP 与响应缓存思路（按需复用函数） |
| `embodied_learning/fetch/html.py` | HTML→文本抽取思路（快照正文提取） |
| `embodied_learning/knowledge/claim_support.py` | quote 归一与 token 覆盖算法（事实定位校验） |
| `embodied_learning/wiki/publish/markdown.py` / md2html 规范 | Markdown 渲染与单文件离线 HTML 风格 |
| `embodied_learning/utils/jsonio.py` | JSON 原子读写 |
| 现有 `DEFAULT_INTERVALS`、`DEFAULT_AGENTS_PARALLEL` 等 | 统一限速与并发基线 |

不新增第三方运行时依赖；xlsx 生成与 HTML 渲染均使用 Python 标准库。

## 测试计划与性能预算

### 6. 测试计划

1. **单元（合成 fixture，无网络）**：18 源注册表唯一性与字段；适配器解析（mock 响应）与状态机（EC-1/2）；实体强键合并/同名不合并/suspects（EC-4）；事实 quote 校验与 Tier 规则（EC-3）；冲突组（EC-5）；快照 sha 校验（EC-7）；coverage 计数自洽；xlsx 可被 zipfile 解析且 6 表齐全；HTML 顶层章节 ≤7、含关键区块、无外链资源。
2. **合成端到端**：18 个 stub adapter → collect → registry → facts → coverage → packet → 假写作输出 → render → audit → check-bundle → finalize（临时 KB）；断言全部绿色、幂等重跑无重复文件/记录、`--resume` 从中间阶段续跑。
3. **数据验证**：用 3~5 家真实公司的小样本（Figure、Unitree、Agility、Embodied 等）跑真实源，人工核对 20 条事实的快照与 locator。
4. **演示全量**：本地 KB 跑 demo topic；核对 AC-1~AC-10 与运行时长；产出报告写入 `report.md`。
5. **回归**：`make test` 全绿；`python3 scripts/wiki.py check-kb-links` 不受影响；ADR 0005 边界检查（库内无 argparse/main/prompt 文本）。

### 7. 性能预算

| 路径 | 现状 | 目标 |
|---|---|---|
| 18 源单轮采集（结构化直连为主） | 未实现 | ≤25 分钟（并发 4，限速内） |
| 事实抽取（2,126 公司 × 多源） | 未实现 | 批处理 + 结构化直出，≤90 分钟 |
| 报告写作 + 渲染 + 门禁 | 未实现 | ≤20 分钟 |
| **演示端到端** | Kimi 149.5 分钟 | **≤150 分钟**（单机无人值守） |
| 小样本回归（fixture） | — | 单测 <30 秒，合成端到端 <20 秒 |

## 实施步骤

**阶段 0 — 基线与探测（0.5d）**

- [ ] 0.1 跑 `make test` 记录当前基线；确认全绿。
- [ ] 0.2 补测计划涉及的端点（USPTO/EPO/WIPO、Greenhouse/Lever/Ashby、App Store、Wikidata via WebFetch）→ 判据：结果记入 spec 数据事实或 references。

**阶段 1 — 骨架与 18 源注册（2d）**

- [ ] 1.1 新增 `embodied_learning/industry/{models,taxonomy,sources}.py` + `adapters` 骨架（D1/D2）→ 判据：单测 18 源唯一、字段校验通过。
- [ ] 1.2 新增 `intel.py` dispatcher 与 `sources --list/--probe`（D7，遵守 ADR 0005）→ 判据：`--help` 可用、`--probe` 输出 18 行状态。
- [ ] 1.3 `config.py` 新增限流组与产业常量；`prompt.py` 新增 4 个模板与解析单测。

**阶段 2 — 采集、快照与实体层（2~3d）**

- [ ] 2.1 实现 `adapters/http_source.py` + 结构化适配器（arxiv/academic_graph/github/sec/itunes/HN/official_site/36Kr/IFR 等可达优先）→ 判据：mock 单测 + 真实小样本各产 record。
- [ ] 2.2 实现 `web_agent.py` 降级与 `collect.py`（状态、缓存、快照 sha、续跑）→ 判据：EC-1/2/7 用例通过；`source-status.json` 18/18。
- [ ] 2.3 实现 `registry.py`（强键归并、suspects、台账）→ 判据：EC-4 用例通过；小样本台账可生成。

**阶段 3 — 事实、冲突与门禁（2~3d）**

- [ ] 3.1 实现 `facts.py`（结构化直出 + 代理抽取 + quote 校验 + Tier 规则 + 推断）→ 判据：EC-3/5/6 用例通过。
- [ ] 3.2 实现 `coverage.py` + `packet.py`（简报/写作简报）→ 判据：合成数据计数自洽、简报含事件 ID 列表。
- [ ] 3.3 实现 `audit.py`（check-bundle / audit-facts / audit-report）→ 判据：合成坏包全部被挡住（死链、Tier D 数字、sha 不符）。

**阶段 4 — 交付物渲染（2d）**

- [ ] 4.1 实现 `deliver.py` 的 CSV/JSONL/XLSX（6 表，stdlib）→ 判据：zipfile 解析与表头断言。
- [ ] 4.2 实现单文件离线 `report.html`（5 章规范、地图/筛选/对比/来源弹层/源覆盖）→ 判据：合成数据渲染后可交互、无外链资源、章节 ≤7。
- [ ] 4.3 浏览器/无头检查交互（至少一个视口）→ 判据：筛选/对比/链接可点、scroll-spy 正常。

**阶段 5 — 流水线与技能文档（2d）**

- [ ] 5.1 实现 `pipeline.py`（阶段标记/幂等）、`launch.py`（写作 + 门禁 + settle）、`status` → 判据：合成端到端全绿、多次运行幂等、`--resume` 生效。
- [ ] 5.2 写 `SKILL.md`、references（sources/evidence-schema/deliverable-spec）、ADR 0006；更新 `CLAUDE.md`/`AGENTS.md`/`scripts/README.md`/`CHANGELOG.md`。
- [ ] 5.3 小样本真实公司端到端验真（3~5 家，20 条事实人工核对）→ 判据：快照与 locator 逐条对上。

**阶段 6 — 演示任务与收尾（1~2d + 运行时间）**

- [ ] 6.1 在本地 KB 启动 `intel.py launch --topic "全球具身智能产业调研" --profile demo`（无人值守），监控至 settle → 判据：AC-1~AC-10 逐项核对，记录公司数/链接数/时长。
- [ ] 6.2 复制交付物至 `~/Documents/work/embodied-ai-industry-20261223/`；写 `report.md`（实测指标、缺口与补齐路径）。
- [ ] 6.3 回填 §7 As-built 修订与 `review.md`；跑 `make test` 与 KB 检查。

## 遗留开放问题与 As-built

### 8. 遗留开放问题（不在本 plan 拍板）

- **18 源名单替换**：若评审认为应换成用户指定的源（如特定创投数据库/专利库），在阶段 1 前调整 `SOURCE_SPECS`，家族数保持 18。
- **API key 供给**：Crunchbase / 专利 / 部分商业数据库如需 key，由用户决定是否提供；无 key 时按 EC-2 降级并在覆盖报告记缺口。
- **2,126 家目标可达性**：若目录类源上限导致未达，接受以差值报告收尾还是引入手工种子名录，待阶段 6 前决定。
- **wiki 纳入**：产业 run 是否进入现有 wiki 专题/对话，留作 P1 spec，不改本 plan。

### 9. As-built 修订

（实施完成后回填：与方案的差异、D1~D9 定稿值、演示实测公司数/链接数/时长、被证伪并修订的设计；证据链见 review.md / report.md。）
