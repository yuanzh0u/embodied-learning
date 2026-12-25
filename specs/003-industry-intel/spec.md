# 多源产业情报流水线（industry-intel）— Feature Specification

> 状态：草案 | 创建于 2026-12-23 | 负责：Jimmy | spec 目录：`specs/003-industry-intel`
> 分支：`feat/industry-intel`
> 读者：评审者 / 三个月后的自己。**只写“做什么、为什么、边界在哪”**——不写代码、不写文件清单、不写实施步骤（那些在 [plan.md](plan.md)）。

## 背景与目标

现有三技能流水线（`embodied-ai-literature-hub` → `embodied-ai-paper-reader` → `embodied-ai-review-writer`）已经把“读论文写综述”做成一条可审计、可续跑、可无人值守交付的生产线：**规划 → 多轮检索 → 候选登记 → 全文恢复 → 深读 → 证据事件 → 写作简报 → 成稿 → 引用门 → settle → 发布**。这条链的证据纪律不是“写得好”，而是**每条论断都能回指到原文定位**，且机械门禁在 settle 前拦截死锚点、越界引用与覆盖不足。

产业分析与竞品调研需要复刻这套方式，但对象换了：从“论文里的学术主张”换成“**公司、产品、融资、客户、销量、专利、政策、团队**”，从单一学术语料换成十几种异构数据源。现有证据模型对论文有硬编码：`paper.arxiv_id` 是深读与投影的必填字段，引文覆盖门只认 `arxiv.org/abs` 链接，候选/全文/接纳三层的 floor 按论文计数——这些契约保护的是论文综述，**不能直接承载公司事实**。值得注意的是，如果强行复用，要么把非论文证据挡在门外，要么 Audit 降级成“有链接就行”，恰好丢掉这套系统最值钱的核验纪律。

2026-12-22 发布的 Kimi K3.2 Flash 用一个演示把产业调研的产品形态拉齐了：**调用 18 个数据源，花费 149.5 分钟，梳理出全球 2,126 家具身智能公司、整理 11,495 个可核验链接，交付 Excel 表格与一个交互式网站**（世界地图入口、按产业链环节检索公司、融资记录、股权穿透、销量、多家公司并排对比，例如 Embodied vs Figure AI）。官方未披露这 18 个数据源分别是哪些，也未公布抽取与核验方法。它给出的不是一篇文章，而是一张**每个入口都能点回原始链接的产业证据地图**——这与本仓库的证据纪律同构，正好拿来当本分支的演示任务。

```
现状：论文检索 → 全文 → 证据事件 → 综述 → 引用门 → settle/publish   ✅ 只认论文
目标：18 源采集 → 实体归一 → 事实事件 → 冲突/置信 → 覆盖门 → 简报 → 成稿 → 引用门 → settle
                                              └→ Excel + 可核验交互网站（世界地图/产业链/竞品对比）
```

本分支只记录**代码与规格**；演示 run 的知识产出落本地 KB `~/Documents/arxiv`，面向读者的交付物落 `~/Documents/work/embodied-ai-industry-20261223/`。

### 目标（P0）

1. **18 个数据源家族的可审计采集**：固定注册 18 个 source family（见「方案概览」），每个带可靠性分级（A/B/C/D）、接入方式、限速与快照缓存；每次采集对每个家族记录 `ok / partial / blocked / needs_key / unreachable` 与原因，**禁止空结果冒充成功**。
2. **公司与事实证据模型**：公司实体台账（规范名、别名、国家/地区、产业链环节、融资阶段、官网域名、强标识符）+ 不可变事实事件（融资轮次/金额/估值、销量/订单、收入、员工、产品发布与规格、客户部署、合作、产能、人事、专利、招聘、上市、政策、奖项），每条带 `source_url + locator + published_at + retrieved_at + 快照 sha256`。
3. **产业版证据门禁**：数值/财务/融资/销量事实必须有 ≥1 个 Tier A/B 源；Tier D 仅作发现校准、不得作为唯一依据；多源冲突显式落 `conflicts.json` 且并列保留、不静默覆盖；派生指标（如累计融资、同比）必须标 `inference` 并附计算依据。
4. **产业链分析交付物**：从证据机械生成 `companies.csv`、`deliverables.xlsx`、单文件离线 `report.html`（世界地图、产业链筛选、公司检索、竞品并排对比、融资/销量/股权、18 源覆盖与可点核验链接）与 `facts.jsonl`；写作代理只从简报写 `industry-report.md`，数字断言逐条挂事件 ID。
5. **可复用的无人值守流水线**：新增第四技能 `embodied-ai-industry-intel` 与独立库包；`intel.py launch` 单命令端到端（plan → collect → registry → facts → coverage → packet → write → render → audit → settle），幂等可续跑，遵守 ADR 0005（库无 CLI、prompt 只在 `harness/prompt.py`、策略常量只在 `config.py`）。
6. **演示任务对标 Kimi**：在 `全球具身智能产业调研` 上跑通全流程，目标达到同量级交付：**18/18 数据源有采集记录、≥2,126 家公司、≥11,495 条可核验链接、单机无人值守 ≤150 分钟**，产出交互网站 + 工作簿 + 报告并 settle 到本地 KB。

### 非目标（明确不做）

- **不做实时行情终端**：不接盘中股价/实时估值推送，不做分钟级监控；数据以采集时刻的快照为准，时间戳写进证据。
- **不做绕过授权或付费墙的抓取**：不登录、不破验证码、不抓内部/受限页面；需要 API key 的源在无 key 时记 `needs_key` 并走公开页降级。
- **不做无依据的“股权穿透/销量”推测**：公开披露到哪里就记到哪里；查不到就显式标 `未披露/gap`，推断值只能以 `inference` 标注并给出口径。
- **不改论文综述链**：既有三技能、`run.py`/`wiki.py` 门禁、`literature-review-*` bundle 契约、catalog 与 wiki 快照保持只读；产业 run 用独立命名空间。
- **不在仓库内沉淀知识产物**：演示数据、快照、报告、工作簿不进 git；仓库只记录代码、规格、测试与文档。

### 中期方向（P1，可选）

- 产业 run 接入 wiki 专题页/对话与历史版本链；跨 run 公司实体合并与时间序列（融资/招聘/产品节奏）；带图表的 slide-deck 与定时增量刷新；自动发现“新公司/新事件”的增量轮。

## 数据事实（已验证）

### Kimi K3.2 Flash 演示事实（2026-12-22 发布，检索于 2026-12-23）

| 量 | 数值 / 形态 | 来源 |
|---|---|---|
| 数据源 | 18 个（官方未列名单） | 虎嗅、网易科技、中国证券网报道 |
| 覆盖公司 | 全球 2,126 家具身智能初创公司 | 网易、虎嗅、DoNews/tech 报道 |
| 整理链接 | 11,495 个，供用户核验 | 网易、AI橙报道 |
| 耗时 | 149.5 分钟（“近两个半小时”） | 网易报道 |
| 交付形态 | 一份 Excel + 一个交互式网站 | 虎嗅、网易报道 |
| 分析维度 | 世界地图入口、按产业链环节检索、融资记录/轮次/公告链接、股权穿透、销量、公司并排对比（Embodied vs Figure AI） | 虎嗅、网易报道 |

**解读**：演示的难度不在“写出一篇报告”，而在**公司台账规模 + 每条信息的可核验链接 + 交互式对比**。这三个恰好对应本仓库的候选池、证据事件与引用审计；缺口是数据源适配、实体归一与产业事实 schema。

### 本机数据源可达性探测（curl，2026-12-23）

| 类别 | 端点结果 |
|---|---|
| 可达（200） | arXiv API / RSS、GitHub API、Crossref、Hacker News Algolia、iTunes Search、SEC `data.sec.gov`（带 User-Agent）、Crunchbase 页面、IFR、36Kr、Figure / Unitree 官网、Bilibili 主站 |
| 限流/拒绝（403/412/429） | OpenAlex 429、TechCrunch / The Robot Report RSS 403、Product Hunt 403、IT桔子 412、Bilibili API 412、SEC `www.sec.gov` 403 |
| 直连不可达（000） | Semantic Scholar API、Hugging Face API、Wikipedia / Wikidata API、Reddit、X、YouTube、Google Patents、Google / DuckDuckGo |
| 宿主工具通道 | `WebSearch` / `WebFetch` 可用（已成功抓取多篇 Kimi 发布报道），可作受限站点的降级通道；结果保存为带工具名与时间的摘录快照 |

**结论**：多数结构化源可通过直连或官方 API 拿到；受限站点需要“宿主工具降级 + 状态显式化”，不能假设 18 个源都能裸 curl。另需补充探测 USPTO/EPO/WIPO、Greenhouse/Lever/Ashby、应用商店与其他公开端点（在 plan 阶段完成）。

### 现有流水线边界（源码调查，2026-12-23）

| 机制 | 产业调研下的边界 |
|---|---|
| `knowledge/paper_note.py` | `paper.arxiv_id` 必填——非论文证据进不了深读/投影 |
| `wiki/run/citations.py` | 引用覆盖只认 `arxiv.org/abs` 链接 |
| `writer/packet.py` + `run.py finalize` | 引用篇数下限按论文计数（rapid 6 / scoping 10 / systematic 15） |
| `knowledge/pool.py` | 身份模型是 `arxiv-*` / `doi-*`，没有公司/域名/CIK/统一社会信用代码 |
| `harness/claude.py`、`locks.py`、`atomicio.py`、`ratelimit.py` | 可直接复用：单次代理调用、跨机锁、原子写、机器级限流 |

**结论**：可复用的是“方法 + 工程底座”（查询规划、候选→证据推进、快照定位、门禁、无头代理、锁与限流、发布），必须新建的是“数据源适配、实体注册表、产业事实 schema、产业交付物与门”。

## 方案概览

> **核心约束一句话：买不到“每一条事实都能点回快照”的证据，就不准写入公司台账；拿不到公开来源的数字，就只能标“未披露”或 `inference`。**

```
┌─ 源计划与采集（18 source family）── 限速/缓存/快照/状态（ok|partial|blocked|needs_key|unreachable）
├─ 实体层 ──────────────────────────── 候选公司 → 保守归并（域名/CIK/USCC/ticker/Wikidata）→ companies.jsonl
├─ 事实层 ──────────────────────────── 结构源直取 + 代理抽取 → locator 校验 → 冲突/置信 → facts.jsonl
├─ 覆盖与简报 ──────────────────────── 源×环节×地域×事实类型 coverage → industry-brief / writing-brief
├─ 写作（代理）─────────────────────── 仅从简报写 industry-report.md，数字挂事件 ID
├─ 交付物（机械）───────────────────── report.html（离线交互）+ deliverables.xlsx + companies.csv + facts.jsonl
└─ 门禁与 settle ───────────────────── check-bundle → audit → 本地 KB evidence/ + 产业目录登记
```

**核心判断**：产业调研不是“另一个搜索框”，而是**把不同可信度的源压进同一套带快照定位的事实事件模型**；交付物的信息密度由实体台账与事实覆盖决定，写作只是最后一层表达。

### 18 个数据源家族（D2）

| # | family id | 数据源家族 | 主采事实 | Tier | 接入优先级 |
|---:|---|---|---|---|---|
| 1 | `arxiv` | arXiv API / RSS | 技术路线、团队产出、研究进展 | A | 复用现有检索；直连 |
| 2 | `academic_graph` | Semantic Scholar + OpenAlex + Crossref | 论文/引用/机构/学者 | A | 官方 API + 退避缓存 |
| 3 | `github` | GitHub REST API | 开源项目、stars、release、组织活跃 | A | API（匿名限流；token 可提额） |
| 4 | `huggingface` | Hugging Face Hub API | 模型/数据集/Space/下载量 | A | API；本机不通时走 WebFetch |
| 5 | `official_site` | 企业官网、Newsroom、RSS | 产品、客户案例、发布、团队、办公地 | B | 按域名直连 + 限速 |
| 6 | `careers_ats` | 招聘页与 ATS（Greenhouse/Lever/Ashby） | 岗位、地域、扩张方向 | B | 公开 API + 页面解析 |
| 7 | `sec_edgar` | SEC EDGAR（data.sec.gov + full-text search） | 注册文件、融资、收入、风险、高管、股东 | A | 官方 API（声明 User-Agent） |
| 8 | `crunchbase` | Crunchbase 公司与融资页 | 轮次、金额、投资方、估值 | A/B | 公开页 + 可选 API key |
| 9 | `cn_registry` | 中国工商与创投（IT桔子/企查查/天眼查/信用公示系统公开页） | 注册信息、股东/股权、融资 | A/B | 公开页；受限记 `blocked` |
| 10 | `patents` | USPTO / EPO / WIPO / Google Patents | 专利、发明人、技术方向 | A | 官方开放端点；WebFetch 兜底 |
| 11 | `industry_media` | TechCrunch / The Robot Report / IEEE Spectrum / 36Kr 等 | 发布、部署、客户、订单、访谈 | C | RSS/页面 + WebFetch |
| 12 | `industry_reports` | IFR、McKinsey/BCG、CAICT 等协会与研究报告 | 市场规模、出货量、产业链口径 | A/B | 报告页面/PDF 摘录 |
| 13 | `gov_policy` | 工信部/发改委、NIST/白宫、EU 等 | 政策、补贴、标准、规划 | A | 政府公开公告 |
| 14 | `product_reviews` | Product Hunt、G2、App Store / Google Play | 产品形态、评分、上架与评价 | B/C | 公开页 / iTunes API |
| 15 | `video_demos` | YouTube、Bilibili | 实机演示、发布节奏、成熟度线索 | C | 页面/检索摘录 |
| 16 | `community_social` | Reddit、Hacker News、X | 口碑、线索、争议 | D | 仅校准与发现，不作数字唯一依据 |
| 17 | `conferences_awards` | ICRA/CoRL/IROS、CES、WAIC、榜单与奖项 | 技术节点、获奖、发布 | B/C | 官网/公开榜单 |
| 18 | `public_knowledge` | Wikipedia / Wikidata | 实体基线、别名、国家、成立时间 | D | 仅实体发现，不支撑财务事实 |

**Tier 语义**：**A** 结构化/权威一手（官方文件、API、学术库）；**B** 企业或机构一手公开（官网、招聘、产品页、会议）；**C** 二手报道与演示（媒体、视频）；**D** 社区与公共知识（仅发现/校准）。数值、财务、融资、销量事实至少需要一条 A/B 证据；C 单源只能以 `reported` 置信度收录非数值事件；D 永不单独支撑 any accepted fact。

### 关键取舍（D1~D8）

| # | 决定 | 内容 | 理由 |
|---|---|---|---|
| D1 | **新技能而非扩三技能** | 新增 `embodied-ai-industry-intel` 技能 + `embodied_learning/industry/` 库包；复用 harness、locks、atomicio、ratelimit 与写作/发布骨架 | 论文固定契约（`arxiv_id`、论文 floor、arXiv 引用门）会与公司事实冲突；隔离才能保住两边门禁的语义 |
| D2 | **18 源按家族计数并分级** | 固定 18 个 family id；每个家族可有多个具体端点；状态与原因显式 | Kimi 未公布其 18 源；用可验证、可降级的家族清单复刻“多源覆盖”而不是猜名单 |
| D3 | **不可变事实事件 + 显式冲突** | 每个事实 = 实体 + 字段 + 值 + 源/定位/时间/快照；冲突并列保留，派生值标 `inference` | 产业数据天生口径冲突（币种/轮次/时间），静默覆盖等于造假 |
| D4 | **保守实体归并** | 仅凭强键合并：官网域名、CIK、统一社会信用代码、ticker、Wikidata ID；弱信号进 suspects | 同名机器人公司多，误合并比漏合并更难恢复 |
| D5 | **采集状态显式化与降级** | `ok/partial/blocked/needs_key/unreachable`；受限站点走宿主 WebSearch/WebFetch 通道并记 `via` | 本机探测已证明部分源不可直连；静默空结果会被误读成“行业没数据” |
| D6 | **交付物机械生成 + 引用门** | HTML/工作簿/CSV 从证据机械生成；报告每个数字挂事件 ID，audit 校验存在性与值一致 | 对标 Kimi 的可核验链接；把“图表好看”与“事实可核”分开 |
| D7 | **无人值守优先** | 单命令 `launch` 端到端，机械 driver 幂等可续跑，代理只做规划/抽取/写作判断 | 与仓库“已实现 = 无人值守可交付”标准一致 |
| D8 | **知识产物不進仓库** | 规格/代码/测试入分支；演示 run 落本地 KB `evidence/` 与 `~/Documents/work/` | 遵守仓库只记代码、本地 KB 优先的约束 |

## 验收标准（AC）

- [ ] **AC-1 18 源注册与状态**：`intel.py sources --list` 输出恰好 18 个唯一 family；一次采集后 `source-status.json` 18/18 有条目，非 `ok` 必带 `reason` 与 `fallback`，不得空结果无理由。
- [ ] **AC-2 演示规模**：演示 run 公司台账 **≥2,126 家**、可核验链接 **≥11,495 条**；每条链接对应 `sources.jsonl` 记录且带 `snapshot_path` 与 `sha256`（校验一致）。
- [ ] **AC-3 事实证据合规**：每条 `accepted` 事实具备 `entity_id / fact_type / value / source / locator / snapshot / confidence`；Tier D 单独支撑的事实 0 条；Tier C 单独支撑数值事实 0 条。
- [ ] **AC-4 冲突与推断**：多源矛盾的同一字段进入 `conflicts.json`，双方原值均保留；派生值 `confidence="inference"` 且带 `derivation`；无来源的推断值 0 条。
- [ ] **AC-5 保守归并**：同名不同域公司不自动合并（进入 `suspects`）；每次合并记录强键与证据；`merged_into` 链可回溯。
- [ ] **AC-6 交付物齐全**：单次 run 产出 `report.html`（单文件离线、顶层章节 ≤7、含世界地图/产业链筛选/公司检索/竞品并排对比/融资销量股权区/18 源覆盖/可点核验链接）、`deliverables.xlsx`（公司总表/融资记录/产品与部署/关键事实/数据源/口径说明 6 表）、`companies.csv`、`facts.jsonl`、`industry-report.md`。
- [ ] **AC-7 引用审计**：`industry-report.md` 中每个数字与关键断言带事件 ID 链接；审计通过（死链 0、事件值漂移 0、未被证据支撑的数字 0）。
- [ ] **AC-8 无人值守与幂等**：`intel.py launch` 单命令从 plan 跑到 settle；中断后 `--resume` 从断点继续；重复执行不重复抓取/不重复写入（快照按 sha256 去重）；不依赖交互会话。
- [ ] **AC-9 边界与回归**：`make test` 全绿；既有三技能、`literature-review-*` 契约与门禁 0 改动；库层无 CLI/`main`/prompt 常量（ADR 0005 检查通过）。
- [ ] **AC-10 演示 settle**：演示 run 状态为 `settled`，落入本地 KB 证据目录并登记到产业调研目录；`coverage-report.json` 各维度达标/缺口语义清晰，记录实际运行时长（目标 ≤150 分钟）。

## 边界情况

| # | 场景 | 期望行为 |
|---|---|---|
| EC-1 | 某数据源直连 403/429/000 或持续超时 | 记 `blocked/unreachable` + 原因与重试次数；走宿主检索降级并写 `via`；该源覆盖在报告中显式为缺口，run 继续 |
| EC-2 | 源需要 API key（如 Crunchbase 结构化接口） | 先用公开页/检索降级；记 `needs_key`；不得伪造结构化返回 |
| EC-3 | 仅有社区/社交爆料（Tier D） | 只进入候选/线索列表并标 `calibrated`；不作为数值事实唯一来源，不升级为 accepted |
| EC-4 | 同名公司、多语言别名 | 仅强键合并；无强键进 `suspects` 待审；展示时并列区分，不自动吸收 |
| EC-5 | 融资额/估值/销量多源冲突（汇率/口径/时间不同） | 各自保留事实事件并写 `conflict_group`；展示并列值 + 日期 + 币种 + 口径；不取平均、不静默覆盖 |
| EC-6 | 股权穿透或销量无公开来源 | 页面与工作簿显示「未披露」并记 gap；推测只能作为 `inference` 且注明推导链 |
| EC-7 | 采集/抽取中断，快照损坏或 sha 不符 | 续跑跳过已完成项；损坏快照拒绝入库并重抓；审计门直接 fail |
| EC-8 | 仅拿到 WebSearch/WebFetch 摘录，无法保存整页 | 保存工具摘录 + URL + 时间 + 工具名；仍按该源 Tier 计，需 A/B 二级源佐证才能升级置信度 |

## 设计约束与取舍

1. **固定词表**：`source_tier ∈ {A,B,C,D}`；`confidence ∈ {direct, corroborated, reported, inference}`；`fact_status ∈ {accepted, conflicting, rejected, superseded}`；来源状态 `∈ {ok, partial, blocked, needs_key, unreachable}`。三套语义不得混用，也不得改写论文综述的 `stance/confidence` 词表。
2. **不可变证据**：事实事件一经写入不改写；更正走新事件 + `supersedes` 指向旧事件。快照按内容哈希寻址，定位校验失败即拒绝。
3. **实体归并必须保守**：强键命中才自动合并；展示层始终保留原始名称与来源写法；suspects 不进入统计主表。
4. **数值口径写死**：金额统一记录原币种与缩放单位，不自动换算覆盖原值；换算值只能作为 `inference` 附加字段。
5. **交付物离线自包含**：HTML 不依赖外网字体/JS/地图瓦片，数据内嵌；页面顶层章节 <8；导航与章节同名；所有外部核验链接可点且带来源标签。
6. **状态诚实**：任何采集/抽取失败都必须落盘可见；不得用“已完成 0 条”掩掉 blocked；缺失的事实类型在 coverage 中显式列 gap。
7. **合规与限速**：遵守站点 robots/公开条款与机器级限速闸门；不登录、不绕验证码、不抓取非公开页面；每个域名独立限速。
8. **边界清晰**：库层不出现 argparse/`main`/prompt 文本/策略常量；写作代理只消费简报，不直接读原始抓取物；图文/表格由机械渲染生成。

## 风险、开放问题与后续文档

- **源可达性与封禁波动**：本机直连部分受限，WebSearch/WebFetch 配额有限。缓解：状态显式、缓存优先、批量适配器优先于逐页代理、失败带退避重试。
- **2,126 家规模的目标风险**：全量公司名录依赖目录类源（列表、维基、行业报告、创投库）与多轮发现；若源上限导致不达标，交付差值报告与补齐路径，不靠编造公司凑数（AC-2 仍按目标验收，特例在 review 记录）。
- **实体误合并 / 抽取幻觉**：靠强键归并 + quote/locator 机械校验 + 引用审计三道门控制；suspects 与 rejected 计数进入验收报告。
- **口径差异**：融资轮次命名（种子/Pre-A/A+/战略）、销量（台/订单/意向订单）、员工数（全职/总人数）需在 taxonomy 与展示中定义，开放问题：是否引入人工校准表（P1）。
- **开放问题**：Kimi 未公开 18 源名单，我们采用可验证的家族清单；是否需要在评审后按用户指定的源替换其中若干项，不在本 spec 拍板。
- **后续文档**：实现级设计见 [plan.md](plan.md)；实施完成后补 [review.md](review.md)，实验与演示数据见 [report.md](report.md)。
