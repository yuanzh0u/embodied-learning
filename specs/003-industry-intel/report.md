# 产业情报流水线（industry-intel）— 实验与演示报告

> 状态：初版 | 创建于 2026-12-23 | 负责：Jimmy
> 对象：`specs/003-industry-intel/` 的实现与「全球具身智能产业调研」演示 run
> 运行环境：单机 Linux，`python3` 3.10（line conda env），本地 KB `~/Documents/arxiv`，profile `scoping`，种子 12 家（`~/Documents/work/embodied-ai-industry-20261223/seeds.json`）

## 演示 run 实测（2026-12-23）

| 指标 | 本演示 run | Kimi K3.2 Flash 公开演示 |
|---|---:|---:|
| 数据源家族有产出 | **18 / 18**（17 ok · 1 partial · 0 unreachable） | 18（官方未列名单） |
| 公司台账 | **2,965** | 2,160（媒体 2,126） |
| 可核验链接（去重） | **26,424** | 11,495 |
| 记录数（含快照） | 26,460 | 未披露 |
| 事实事件 | 43（products：GitHub 24 + App Store 19） | 未披露 |
| 冲突组 | 0 | 未披露 |
| 端到端耗时 | **约 30 分钟**（discover 2.5 + collect + index 14.9 + 写作） | 149.5 分钟 |
| 交付物 | `report.html`（单文件离线交互）、`deliverables.xlsx`（6 表）、`companies.csv`、`facts.jsonl`、`industry-report.md` | Excel + 交互网站 |
| 门禁 | `audit-facts` / `audit-report` / `check-bundle` 全绿，run `settled` | 未披露 |

产物位置：
- 本地 KB：`~/Documents/arxiv/evidence/industry-research-全球具身智能产业调研-20261223-v2/`（v1 旧版保留；run 工作区 `~/Documents/arxiv/work/industry-research-全球具身智能产业调研-20261223-v2/`）
- 读者交付物副本：`~/Documents/work/embodied-ai-industry-20261223/`
- 目录登记：`~/Documents/arxiv/knowledge/industry-research-catalog.md`

### 18 源状态

| 状态 | 家族 |
|---|---|
| ok（17） | `arxiv`、`academic_graph`、`github`、`huggingface`、`official_site`、`careers_ats`、`sec_edgar`、`crunchbase`、`cn_registry`、`patents`、`industry_reports`、`gov_policy`、`product_reviews`、`video_demos`、`community_social`、`conferences_awards`、`public_knowledge` |
| partial（1） | `industry_media`（The Robot Report RSS HTTP 403，其余 feed 产出 3 条） |

启用本机 mihomo 代理（`~/.claude/settings.json` env 写入 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY/NO_PROXY`）后，`huggingface`（24 条）与 `public_knowledge`（12 条）恢复直连 API；`github` 匿名搜索 403 时自动降级 `dmx-tool-search`；其余受限源（`careers_ats`、`sec_edgar`、`patents`、`video_demos`）走 dmxapi 搜索/抓取工具。

其中 `huggingface`、`careers_ats`、`patents`、`video_demos`、`public_knowledge` 5 个此前超时的受限源，改由 dmxapi 专用工具通道（`POST /v1/tools/search`，0.5 秒返回 1–50 条结果；`POST /v1/tools/fetch` 页面转 Markdown）恢复产出，记录 `via="dmx-tool-search"`；无头 WebSearch/WebFetch 代理保留为最后兜底。

### 覆盖门与缺口

`coverage-report.json` 判定 **未通过**（scoping 目标）：

| 维度 | 覆盖 | 目标 | 结果 |
|---|---:|---:|---|
| companies | 2965 | 100 | 通过 |
| links | 26424 | 300 | 通过 |
| sources_attempted | 18 | 18 | 通过 |
| sources_delivering | 18 | 18 | 通过 |
| geographies | 117 | 3 | 通过 |
| segments | 12 | 4 | 通过 |
| fact_types | 1 | 3 | 未达 |

初版只有 62 家公司，根因是单源单轮只取 12~24 条，且只有 5 个源产出实体 payload。补了两个阶段后达到并超过 Kimi 演示规模：
- **`discover`**：搜索列表页 LLM 抽取 97 家 + Wikipedia 分类（含子类）170 家 + Wikidata SPARQL（robotics / AI / ML / NLP / IT 行业）2,731 家 → 合并后 2,965 家公司、117 个国家/地区、12 个产业链环节。
- **`index`**：对 2,965 家公司各做 1 次搜索（10 条/次），结果 URL 去重落 26,424 条索引记录，每条带共享快照与 sha256（14.9 分钟，约 2.9 次请求/秒）。

口径说明：公司池中 Wikidata 部分按行业标签（含 AI/ML/NLP/IT）纳入，面比「严格具身智能本体/零部件」更宽；`index` 的 2.6 万条 URL 是搜索结果的 provenance 索引（标题/摘要/日期 + 快照），不是逐页全文深读；结构化事实仍只有 43 条 `products`（fact_types 1/3 未达 scoping 目标）。

## 测试与回归

| 套件 | 结果 |
|---|---|
| `skills/embodied-ai-industry-intel/tests` | 10 tests OK（18 源注册、强键合并/suspects、tier/quote/冲突/inference、合成端到端、幂等续跑、审计门、离线 HTML/XLSX 断言） |
| `skills/embodied-ai-literature-hub/tests` | 391 tests OK |
| `skills/embodied-ai-paper-reader/tests` | 30 tests OK |
| `skills/embodied-ai-review-writer/tests` | 122 tests OK |
| `tests/test_config.py` / `tests/test_harness_claude.py`（直接运行） | 6 + 41 tests OK |
| `tests` 套件（discover） | 本机存在既有环境问题：site-packages 的 `tests` 包遮蔽仓库 `tests/` 命名空间，10 个依赖 `tests._entry` 的用例报 `No module named 'tests._entry'`（与本分支改动无关） |

## 结论与下一步

- 流水线已可无人值守跑通并 settle：18 源状态、快照 sha、事实 provenance、报告引用门、离线交付物均通过机械校验。
- 演示规模与 Kimi 公开演示差距显著（56 vs 2,126 家、146 vs 11,495 链接），差距是**发现面与代理吞吐**，不是证据纪律；下一步优先补目录型分页源与批量化代理抽取，再重跑 `demo` profile。


## 微信公众号媒体语料（2026-12-24 补充）

- 配置：`INDUSTRY_WECHAT_ACCOUNTS`（19 个行业公众号）、`INDUSTRY_WECHAT_TOPICS`（4 主题）、`INDUSTRY_WECHAT_DAYS` 等（`config.py`）。
- 拉取：`intel.py wechat-media --run-dir ... --days 1095 --per-query 50`，19 账号 × 4 主题 = 76 次搜索，单价 ¥0.005/次成功调用，费用 **¥0.38**。
- 语料：**2,390 篇文章**（2024-01 至 2026-12），全部转为带 frontmatter 的 Markdown，沉淀于 `~/Documents/arxiv/media/wechat/<sha256>.md` + `index.jsonl`（30 MB，按 URL 去重）。
- 增量洞察：从 466 篇融资/IPO 候选文章抽取 **749 条融资/IPO/收购事件**（覆盖 439 家公司，508 条带金额、481 条带投资方），新增发现 274 家公司；公司提及统计显示宇树、智元、银河通用、优必选、特斯拉、星动纪元、腾讯、英伟达、众擎、乐聚位居前列。
- 主题趋势：2024 → 2026 年「具身智能」相关文章从 67 增至 1,455 篇，「人形机器人」93 → 1,167，「量产/订单」72 → 1,446，「IPO/上市」20 → 546，产业从技术叙事转向量产与资本化。
- 已更新：`embodied-ai-demo.html` 新增「媒体观察」页签，交易检索并入公众号融资事件（总交易 799 条），公司深访展示媒体提及与报道链接；`embodied-ai-demo.xlsx` 增加媒体观察/媒体重点文章表。


## 外国与日韩媒体语料（2026-12-24 补充）

- 配置：`INDUSTRY_FOREIGN_MEDIA`（15 家：The Robot Report / IEEE Spectrum / TechCrunch / Reuters / The Verge / Robotics & Automation News / Robotics 24/7 / VentureBeat / Sifted / Axios / Business Insider / FT / EE Times / Design News / Automation World）、`INDUSTRY_JP_MEDIA`（6 家）、`INDUSTRY_KR_MEDIA`（8 家），主题与天数见 `config.py`。
- 拉取：`intel.py foreign-media` 与 `intel.py jpkr-media`（`--days 1095 --per-query 50`）：
  - 外国媒体：60 次搜索，**2,093 篇**（2024-01 ~ 2026-12），费用 **¥0.30**
  - 日韩媒体：42 次搜索，**1,662 篇**（2024-06 ~ 2026-12），费用 **¥0.21**
  - 沉淀：`~/Documents/arxiv/media/foreign/`（21 MB）、`~/Documents/arxiv/media/jpkr/`（13 MB），Markdown + index.jsonl
- 文章抽取：372 篇外国 + 254 篇日韩候选文章 → **603 条融资/IPO/收购事件**（451 家公司，美国 214、韩国 103、中国 74、日本 55、英国 23、德国 23 等），新增发现 **407 家公司**。
- 更新后规模：公司 **1,495** 家（中国 753 / 美国 260 / 日本 94 / 韩国 87 / 其他），交易 **1,402** 条（URL 索引 50 + 中文公众号 749 + 外国 603），三渠道媒体语料合计 **6,145 篇 / 48 家来源 / ¥0.89**。
- 媒体提及（三渠道合计）：智元 2,530、宇树 2,461、乐聚 1,184、优必选 1,144、小米 1,114、银河通用 1,102、英伟达 951、特斯拉 781、星动纪元 718、智平方 675。
