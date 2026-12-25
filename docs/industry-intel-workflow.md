# 产业调研工作流（industry-intel）操作手册

> 面向新行业复用：从 0 跑完一次「多源采集 → 公司台账 → 事实/交易 → 媒体语料 → 可视化 → settle」的完整调研。
> 适用仓库：`/home/ming/code/embodied-learning`（分支 `feat/industry-intel`）；本地 KB：`~/Documents/arxiv`；交付物目录：`~/Documents/work/<topic>-<date>/`。

## 0. 环境与前提

- Python：`python3`（stdlib；无第三方依赖）。
- 代理：`~/.claude/settings.json` 的 `env` 已配置 `HTTP_PROXY/HTTPS_PROXY/ALL_PROXY=http://127.0.0.1:7890`（mihomo）；本机直连受限站点经代理可达。
- 搜索/抓取通道：dmxapi 工具 `/v1/tools/search`、`/v1/tools/fetch`，key 取 `ANTHROPIC_AUTH_TOKEN` 或 `DMXAPI_API_KEY`；价格 **¥0.005/次成功调用**（count 不影响单价，失败/空结果不计费）。
- 统一入口：`skills/embodied-ai-industry-intel/scripts/intel.py`（`--help` 查看全部子命令）。
- 配置集中在 `embodied_learning/config.py`：18 源、profile 目标、限流组、微信/外国/日韩媒体名单与主题、价格常量等。

## 1. 初始化与种子

```bash
RUN=~/Documents/arxiv/work/industry-research-<topic>-<YYYYMMDD>
python3 skills/embodied-ai-industry-intel/scripts/intel.py init \
  --topic "<行业话题>" --kb-root ~/Documents/arxiv --profile scoping --run-dir "$RUN"

# 种子公司（JSON 数组：name / website / country；可选 cik / ats / ats_token / aliases）
python3 skills/embodied-ai-industry-intel/scripts/intel.py plan \
  --run-dir "$RUN" --seed-file seeds.json
```

- `profile`：`rapid` / `scoping` / `systematic` / `demo`（决定覆盖目标与限额，目标是 floor 不是 cap）。
- `plan` 会写 `source-plan.json` 与 `.stages/plan.done`；`launch` 不会覆盖已有计划。

## 2. 机械流水线（driver）

```bash
python3 skills/embodied-ai-industry-intel/scripts/intel.py pipeline --run-dir "$RUN"
```

阶段顺序（幂等、可续跑，每阶段写 `.stages/<stage>.done`）：
`plan → discover → collect → wechat_media → registry → index → facts → coverage → packet → render`

各阶段要点：
- **discover**：搜索列表页（LLM 抽公司）+ Wikipedia 分类（含子类）+ Wikidata SPARQL（行业标签）；写 `discovered-companies.jsonl`。
- **collect**：18 个固定数据源家族适配器；每源状态 `ok/partial/blocked/needs_key/unreachable`；快照 `snapshots/<sha>.txt`；`via=direct|api|dmx-tool-search|dmx-tool-fetch`。
- **wechat_media**：默认用 `config.py` 里的行业公众号与主题；换行业时单独用第 3 节命令指定 `--topic/--account`（可用 `--force` 重跑）。
- **registry**：强键（CIK/USCC/ticker/Wikidata/官网域名）自动合并；同名不同域进 `suspects.jsonl`。
- **index**：对每家公司 1 次搜索 × 10 条结果，结果 URL 落索引记录（`payload.index_only=true`，不进入事实抽取）。
- **facts**：quote 必须在快照可定位；Tier 规则：数值/融资/销量事实需 A/B 源，C 仅非数值，D 永不单独支撑；冲突并列保留；派生值 `inference` + `derivation`。
- **coverage**：源×公司×链接×地域×环节×事实类型对照 profile 目标；缺口写 `coverage-report.json`。
- **packet / render**：生成 `industry-brief.md`、`writing-brief.md`、`companies.csv`、`deliverables.xlsx`、`report.html`。

## 3. 媒体语料通道（三年滚动，沉淀复用）

三类渠道共用契约：搜索 `site:<domain/站点> <topic>`（`need_content=true`），正文清洗成 Markdown + frontmatter，写 run `snapshots/<sha>.md`，同时写共享 KB 媒体库 `<kb>/media/<channel>/<sha>.md` + `index.jsonl`（按 URL 去重，跨 run 复用）；记录 `family=industry_media, tier=C`。

| 渠道 | 命令 | 配置 | 媒体库 |
|---|---|---|---|
| 中文公众号 | `intel.py wechat-media --run-dir "$RUN" --days 1095 --per-query 50 [--account 机器之心 --topic 具身智能]` | `INDUSTRY_WECHAT_ACCOUNTS` / `INDUSTRY_WECHAT_TOPICS` | `media/wechat/` |
| 外国媒体 | `intel.py foreign-media --run-dir "$RUN" --days 1095 --per-query 50 [--topic "autonomous driving" ...]` | `INDUSTRY_FOREIGN_MEDIA` / `INDUSTRY_FOREIGN_TOPICS` | `media/foreign/` |
| 日韩媒体 | `intel.py jpkr-media --run-dir "$RUN" --days 1095 --per-query 50` | `INDUSTRY_JP_MEDIA` / `INDUSTRY_KR_MEDIA` / `JP/KR_TOPICS` | `media/jpkr/` |

- `--dry-run` 只算查询数与费用；`--per-query` 最大 50（不影响单价，尽量拉满）。
- 换行业时：`wechat-media` 用 `--topic` 覆盖主题；`foreign-media` 用 `--topic` 覆盖英文主题；`jpkr-media` 主题在 `config.py`，需要时改配置或直接用 Python API。
- 费用参考：19 账号 × 4 主题 = 76 次 ≈ ¥0.38/轮；三渠道 178 次 ≈ ¥0.89/轮。

## 4. 媒体内容再利用（报道 → 融资事件 / 公司提及 / 洞察）

1. **融资/IPO 抽取**：从媒体库 `index.jsonl` 选标题命中融资关键词的文章（如 `融资|轮融资|完成.*轮|亿元|千万|估值|IPO|上市|领投|收购`，外文 `fund|raise|series|valuation|ipo|acquir|million|billion`，日韩 `資金調達|調達|融資|出場|上場|買収|억원|투자 유치|상장|인수`），按 8~10 篇一批调用 `claude.complete`（经 `embodied_learning.harness.claude`），要求输出 JSON：`company, country, round, amount_original, amount_usd_m, valuation_usd_m, investors[], date, quote, article_url`；**必须校验 quote 出现在文章正文**，不通过丢弃。
2. **公司提及**：用公司名/中文名/别名在媒体文章标题+正文中匹配计数（英文按词边界，避免短名误匹配；去掉 Also/Humanoid/Robot 等泛化词；合并「宇树/宇树科技/宇树科技股份有限公司」等名称变体）。
3. **合并进调研**：把抽取事件写入交付数据的 `deals`（`source=wechat|foreign|jpkr`，`source_url=原文`）；未匹配到现有公司时新建公司（国家取事件 `country`，环节按关键词规则归类），并汇总 `media_deal_count / media_raised_m / media_mentions`。
4. **趋势统计**：按年/月统计文章量、主题关键词（具身智能/人形机器人/VLA/数据/融资/量产/IPO），生成 `media_insights`（渠道分布、Top 提及公司、重点文章）。

## 5. 质量门与口径整理（必做）

- **相关性过滤**（防「滴滴打车被算成具身智能」）：候选池用 LLM 逐公司分 `core / adjacent / excluded`（core=机器人本体/零部件/具身模型/数据/集成；adjacent=视觉/传感器/自动驾驶/AI 基础模型等使能技术；excluded=网约车/OTA/电商/金融/通用 IT/整车等），只保留 core+adjacent；提示词给出公司名、中文名、行业/描述，输出 `{company_id, relevance, reason}`。
- **同名去重**：按规范化中文名/英文名归并（去掉有限公司/股份有限公司/集团/城市前缀/「机器人/智能/科技」后缀），合并 aliases、investors、evidence、deals。
- **国家归一**：`中国/CN/中华人民共和国 → China`、`美国/US/USA → United States`、`Deutschland/DE → Germany` 等；缺失国家用 Wikidata `P17` 或 LLM 推断，并记录推断来源。
- **中文名**：中国公司必须补 `name_zh`（已有 590 家来自抽取；缺失用 LLM 批量补，无通用中文名的保留英文/音译）；界面优先显示中文名，英文作副标题。
- **数据诚实**：媒体抽取事件为 Tier C 报道级证据，金额 USD 为近似换算；没有报道/链接不等于不存在，展示被容量裁剪时要注明。

## 6. 成稿、门禁与 settle

```bash
# 写作代理 + 门禁 + settle（无人值守）
python3 skills/embodied-ai-industry-intel/scripts/intel.py launch \
  --topic "<行业话题>" --kb-root ~/Documents/arxiv --profile scoping --run-dir "$RUN" --resume

# 或分步
python3 skills/embodied-ai-industry-intel/scripts/intel.py audit-facts --run-dir "$RUN"
python3 skills/embodied-ai-industry-intel/scripts/intel.py audit-report --run-dir "$RUN"
python3 skills/embodied-ai-industry-intel/scripts/intel.py check-bundle --run-dir "$RUN" --pre-settle
python3 skills/embodied-ai-industry-intel/scripts/intel.py finalize --run-dir "$RUN" --kb-root ~/Documents/arxiv
```

- 写作代理只读 `writing-brief.md`，正文数字/断言必须挂 `[IR-...](facts.jsonl#IR-...)`；正文不得写简报统计数字（避免无链接数字断言）。
- 三道门全绿后 `finalize` 复制到 `~/Documents/arxiv/evidence/<run-id>/` 并登记 `~/Documents/arxiv/knowledge/industry-research-catalog.md`。
- 如后续新增媒体记录/融资事件，需重跑 `coverage → packet → render → finalize` 保持计数一致。

## 7. 可视化与交付

- 生成/更新 demo 风格单文件 HTML（10 页签：市场总览、中美对比、媒体观察、市场地图、交易检索、人才与网络、机会雷达、公司深访、行业环节、并排对比）与多表 XLSX（公司总览/交易数据/市场地图/观察名单/中美对比/媒体观察/媒体重点文章/数据源/口径说明）。
- 页面要求：单文件离线、无外链资源；地图气泡高亮中美；中国公司显示中文名；交易检索可按来源（索引/公众号/外国/日韩）筛选；媒体观察页展示三渠道分布、月度/主题趋势、提及排行、重点文章与融资事件。
- 浏览器实测：`google-chrome-stable --headless=new --dump-dom` 注入探针检查 10 个页签、无 JS 报错、关键表格行数。

## 8. 发布到 docs（可选）

- docs 单文件上限 **2 MiB**；超过时生成精简版：保留每家公司最多 2 条媒体链接、20 篇重点文章链接、交易来源链接；省略 URL 索引证据、事实事件、公司描述、部分画像字段。
- 容量妥协必须**只在相关位置**注明（如「媒体观察」页签内、「公司深访 → 媒体报道」标题旁），不要每页放横幅；不要出现本地路径。
- 上传用 `~/.claude/skills/docs-mcp/bin/docsctl.py upload/replace`，随后 MCP `docs_visibility_set` 设 `internal`；完成后回报链接、可见范围、标签、到期时间。

## 9. 关键成本与耗时参考（2026-12 实测）

| 步骤 | 规模 | 耗时 | 费用 |
|---|---|---:|---:|
| 18 源采集（代理 + 工具通道） | 18 源 | 2~5 分钟 | 工具调用按 ¥0.005/次 |
| discover（列表页 + Wiki + Wikidata） | 2,965 家 | 2~3 分钟 | 含少量 LLM token |
| index（每公司 1 次搜索 × 10 条） | 2,965 家 → 26,424 URL | 14.9 分钟 | ≈ ¥14.8 |
| 微信公众号三年 | 19 账号 × 4 主题 → 2,390 篇 | 4 分钟 | ¥0.38 |
| 外国媒体三年 | 15 家 × 4 主题 → 2,093 篇 | 2.5 分钟 | ¥0.30 |
| 日韩媒体三年 | 14 家 × 3 主题 → 1,662 篇 | 1.6 分钟 | ¥0.21 |
| 媒体融资抽取（LLM 批量） | 466 篇 → 749 事件 | ~25 分钟 | 按 token 计 |

## 10. 常见坑

- `intel.py launch` 若已存在 `.launch/writer.done` 会跳过写作；重写报告需删标记或直接调用 `launch.write_report(run_dir)`。
- `pipeline` 的 `wechat_media` 阶段用默认 config 主题；换行业请单独执行媒体命令并传 `--topic`。
- `audit-report` 会把带单位的数字断言（家/亿/万元/%/美元等）判为必须挂事件链接；简报统计数字改文字描述。
- `finalize` 不再删除已有 evidence 目录；重名 run 请用 `--run-dir ...-v2` 独立 run id。
- 公司名去重后仍可能残留别名变体（如「宇树/宇树科技/宇树科技股份有限公司」），展示前需再按规范化名合并。
