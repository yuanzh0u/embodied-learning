# scripts/ — 运维层脚本指南

`scripts/` 是仓库的**运维层**：知识库（`knowledge/`、`evidence/`）的完整性检查、文献综述流水线的编排、公共论文池的维护、本地 Wiki 的构建与服务。它是给**人和 CI** 直接敲命令的地方。

与之相对的两层：

- `embodied_learning/`（Python 包）——数据处理的具体实现（检索、抓取、解析、知识库模型），无 CLI；
- `skills/*/scripts/`——四个技能（检索 hub / 阅读 reader / 写作 writer / 产业情报 industry-intel）的**薄入口**，每个文件只做 argparse 翻译然后 import `embodied_learning.*`；技能内部约定见各 `SKILL.md`。产业情报独立于论文综述链（ADR 0006）：`skills/embodied-ai-industry-intel/scripts/intel.py`（`init / plan / collect / registry / extract-facts / coverage / packet / render / audit-facts / audit-report / check-bundle / pipeline / status / finalize / launch`），实现全在 `embodied_learning/industry/`，产物落本地 KB（`work/industry-research-*` → settle 到 `evidence/`，目录 `knowledge/industry-research-catalog.md`）。

一句话分工：**skills 管单阶段能力，scripts 管跨阶段的编排、门禁与发布。**

---

## 最容易混淆的两个入口：run.py pipeline vs run.py launch

| | `run.py pipeline`（driver） | `run.py launch`（launcher） |
|---|---|---|
| 覆盖范围 | **只做机械阶段**：plan → 检索 → 引文扩张 → registry → 筛选 → coverage → 抽取 → 阅读包 → 深读（并行 one-shot agent）→ 证据投影 → coverage 终态重算 | **端到端**：`run.py init` → driver（上面全部）→ writer agent（写综述成稿）→ 审计门 → settle → 登记 catalog + 重建 wiki |
| 谁写综述 | 没人——它产出的 `writing-brief.md` / `review-packet.md` 是写作输入 | 一个脱离交互的 one-shot `claude -p` agent（复用 wiki 的 workflow prompt），失败自动带问题清单续跑 |
| 幂等性 | 每阶段产物存在即跳过，可反复续跑 | 阶段标记（`.launch/*.done`）+ driver 幂等，`--resume` 从断点继续 |
| 失败重试 | 无（退出码交给你） | driver 3 次重试带冷却；writer 门禁失败最多 2 轮 continuation |
| 使用场景 | claude 交互式综述（claude 自己做 packet→成稿→审计）或想手动分阶段控制 | **程序化/无人值守**：一条命令出已发布的综述，不依赖任何交互会话 |

简言之：**driver 是流水线的“上半场”，launcher 是把上半场和下半场（写作、门禁、发布）接起来并加固防失败的整场指挥**。交互式工作流用 driver 就够；想程序化启动、或被“后台任务莫名被杀”坑过，用 launcher。

---

## 全景关系图

```
                        run.py launch（无头端到端，程序化入口）
                                │ 调用
        ┌───────────────────────┼──────────────────────────┐
        ▼                       ▼                          ▼
  run.py init            run.py pipeline               wiki workflow prompt
  （run 出生证明）        （机械阶段 driver）           （claude -p writer agent）
                                │                           │
        ┌───────────┬───────────┼───────────┐              │
        ▼           ▼           ▼           ▼              ▼
    search.py    fetch.py     read.py     write.py     门禁三件套
    （检索）    （全文抽取） （阅读/深读）（写作简报）  run.py check-bundle
                                                      run.py audit-citations
                                                      run.py validate-reviews
                                                              │
                                                              ▼
                                        knowledge/literature-review-catalog.md 登记
                                        （run.py register / run.py finalize）
                                                              │
                                            wiki.py build-wiki → wiki/data/ 快照
                                                              │
                                wiki.py serve（浏览器阅读/对话；聊天后端在
                                embodied_learning/wiki/publish/chat.py）
```

六个 dispatcher 就是全部入口：`scripts/run.py`、`scripts/wiki.py`、hub 的
`search.py`/`fetch.py`、reader 的 `read.py`、writer 的 `write.py`。实现全在
`embodied_learning/`。

---

## 按用途分类（六域 dispatcher — 见 ADR 0004）

入口只有 6 个：`scripts/run.py`（运行域）、`scripts/wiki.py`（发布域）、hub `search.py`/`fetch.py`（检索/抓取域）、reader `read.py`（阅读域）、writer `write.py`（写作域）。下表按用途分组列出各子命令；实现全在 `embodied_learning/`。

### A. 综述流水线（生产主线）— `run.py` 子命令

| 子命令 | 作用 | 典型用法 |
|---|---|---|
| `run.py launch` | 无头端到端 launcher（见上表） | `setsid nohup python3 scripts/run.py launch --topic ... --review-mode systematic --time-range A..B --focus ... --arxiv-snapshot ~/Documents/arxiv/arxiv-metadata-oai-snapshot.sqlite > /tmp/launch.log 2>&1 &`；`--status` / `--resume` / `--stop` 均需 `--run-dir` |
| `run.py init` | 生成 run 出生证明（`run.json` status=in-progress），防“管线烂尾无痕迹” | `run.py init --topic ... --knowledge-id EA-DATA --time-range A..B --review-mode systematic`（launcher 内部也调它） |
| `run.py pipeline` | 机械阶段 driver（见上表）；`--skip-deep-read` 可把深读交给外部编排 | `run.py pipeline --run-dir work/<run> --topic ... --review-mode systematic --time-range A..B --focus ... --arxiv-snapshot <sqlite>` |
| `run.py next-event-id` | 扫描 evidence/**/evidence.jsonl，给出下一个无冲突事件 ID；`--claim-prefix` 预留前缀 | `run.py next-event-id --prefix EA-XXX-2026` |
| `run.py check-bundle` | **settle 前门禁**：bundle 完整性（三风格或声明的缩减范围、files 清单、事件数、coverage ready_to_stop）。缩减范围的声明可以来自 run.json `style`（finalize 盖章）或 `inputs.target_style`（init/采访写下、finalize 之前唯一在盘上的声明）；成稿阶段 run 仍是 `in-progress`，必须加 `--pre-settle`（跳过生命周期行与 scope_note 检查，其余照检）；不加时该门必定因 `run not settled` exit 1，而翻转 settled 是 finalize 的职责 | `run.py check-bundle <run-dir> --pre-settle` |
| `run.py audit-citations` | **settle 前门禁**：成稿引用审计（死锚点、超出加载证据集的引用、run.json 漂移） | `run.py audit-citations --article <成稿> --appendix evidence-appendix.md --evidence-jsonl <jsonl>` |
| `run.py finalize` | **机械 settle 一条龙**：盖章 run.json（event_count/evidence_papers/candidate_count/full_text_count、files.evidence、单风格 style+scope_note）→ 引用篇数下限门禁（rapid 6 / scoping 10 / systematic 15，不足则提示续跑 driver 补深读）→ 两道门 → 拷贝 evidence/ → 翻 settled → 登记 catalog → 重建 wiki 快照。幂等；门禁失败打印缺失项（修复重跑，不是停止理由） | `run.py finalize --run-dir work/<run> --kb-root <kb-root>` |
| `run.py status` | **run 现状一次性摘要**（替代 agent 逐文件循环）：漏斗数字、逐篇证据与 claim 摘要、从 candidate-registry join 的 References 作者/年份元数据、逐篇深读漏斗（held / deep-read-failed 及筛选命中词）、产物清单、引用篇数下限核对、建议命令——含**逐字可执行的综述包完整命令**；`--json` 出机器可读 | `run.py status --run-dir work/<run>` |
| `run.py register` | 把已 settle 的 run 幂等登记进 catalog（读-追加-重写带共享锁） | `run.py register --run-dir <run-dir> --kb-root <kb-root>` |
| `run.py validate-reviews` | 批量校验 catalog 路由的全部已发布 run | `run.py validate-reviews`（知识库改动后跑；`make validate` 同义） |
| `run.py check-sink-integrity` | 对账 `work/` vs `evidence/` vs catalog，漂移则非零退出 | `run.py check-sink-integrity` |
| `run.py token-meter` | 追加一条 token 计量记录（`EMBODIED_TOKEN_METER=1`） | `run.py token-meter --output work/<run>/token-meter.jsonl --stage ...` |

### B. 知识库与 Wiki 运维 — `wiki.py` 子命令

| 子命令 | 作用 | 典型用法 |
|---|---|---|
| `wiki.py check-kb-links` | 知识库链接完整性（sources、主题卡、索引、evidence 清单、POOL 路径） | `python3 scripts/wiki.py check-kb-links`（改完 knowledge/ 必跑） |
| `wiki.py build-wiki` | 从 KB 构建 Wiki 静态快照（原子发布到 `wiki/data/`）；不带 `--kb-root` 取仓库 catalog + `wiki/site-config.json` → schema v2 公开部署 | `wiki.py build-wiki --kb-root <kb-root> --output <kb-root>/wiki/data` |
| `wiki.py build-site` | 从 schema v2 快照构建可抓取静态研究站（专题页 / sitemap / robots / llms.txt / JSON-LD） | `wiki.py build-site --snapshot-root <data> --wiki-root wiki --output <site> --base-url <url>` |
| `wiki.py serve` | 本地起 Wiki 服务（含安全的 refresh 端点与成稿修订端点） | `python3 scripts/wiki.py serve --open`（默认读 `~/Documents/arxiv`） |
| `wiki.py build-knowledge-map` | 把 `knowledge/index.md` 渲染成可浏览文档站（目录树 + Markdown 面板） | `python3 scripts/wiki.py build-knowledge-map` |
| `wiki.py build-mind-omni-reader` | 为单个 run 生成 mind-omni 主站子页 | `wiki.py build-mind-omni-reader --run-dir <run-dir>` |
| `wiki.py md2html`（console script `markdown2html`） | Markdown → 自包含 HTML：单文件直出；多文件/目录合成侧栏 + hash 路由的单 HTML 包（目录默认递归扫描、导航按子目录分组；批内 `.md` 互链改写页锚点；危险 scheme 不落 href；每页源文内嵌 JSON 数据岛） | `python3 scripts/wiki.py md2html docs/user-guide --no-recursive --output work/walkthrough.html --force` |
| `wiki.py md2extract` | 从 md2html 产物的源数据岛取回原始 Markdown 树（默认写到 HTML 同目录 `md2extract/`；校验全过才落盘） | `python3 scripts/wiki.py md2extract work/walkthrough.html --output work/src` |
| `wiki.py kb-stats` | 盘点一个 KB 根：run 数、pool 全文/精读数、wiki 话题数、检索漏斗汇总（`--runs-detail` 附逐 run 表） | `python3 scripts/wiki.py kb-stats --kb-root ~/Documents/arxiv` |
| `wiki.py kb-search` | KB 内子串检索（run / 论文 / 证据事件 / 话题），空格分词 AND | `python3 scripts/wiki.py kb-search "外参标定" --scope events --limit 5` |
| `wiki.py kb-funnel` | 检索→证据漏斗：逐 run 统计，或 `--layer {registry,screened,full_text,deep_read,evidence,abstract}` 查该层论文 | `python3 scripts/wiki.py kb-funnel --layer screened --run <run>` |
| `wiki.py kb-merge` | 把多个 KB 根的成果并入目标（runs/pool/cards/slugs），默认新者胜出；**先 `--dry-run`** | `python3 scripts/wiki.py kb-merge --kb-root ~/Documents/arxiv --source /mount/TEST/public/wiki --dry-run` |

详细口径与 Python 库用法见 [docs/kb-inventory.md](../docs/kb-inventory.md)。

Wiki 聊天/工作流的 claude 会话后端（stream-json 桥接、嵌套 claude 环境防护、workflow/continuation/revision prompt）在 `embodied_learning/wiki/publish/chat.py`，由 `wiki.py serve` 内部使用，不直接手跑。

### C. 论文池与单篇入口 — `read.py` / `write.py` 子命令

公共池默认 `~/Documents/arxiv/pool/`，一论文一目录（`arxiv-<id>/`：paper.md、extraction.json、note.json、meta.json）。

| 子命令 | 作用 | 典型用法 |
|---|---|---|
| `read.py quick-read` | 单篇速读卡（速读）：保证入池+深读（强制），写 `quick-read_sudu.md` | `read.py quick-read --arxiv-id 2302.01109` |
| `write.py paper-deck` | 单篇组会汇报（汇报展示）：保证入池+深读（强制），agent 写 slide-source，编译 `slide-deck_report.html`（reveal.js 单文件） | `write.py paper-deck --arxiv-id 2302.01109` |
| `write.py run-deck` | run 级汇报（汇报展示）：从 run 目录的 writing-brief + evidence-appendix 生成，引文键 = 附录 References 的 arXiv ID，agent 写 slide-source 后编译+审计 | `write.py run-deck --run-dir <run-dir>` |
| `read.py prepare-chat` | 为 Wiki「论文对话」备料：保证入池+深读（与速读同链路，不做卡片） | 由 wiki `/api/paper/chat` 内部调用 |
| `read.py build-paper-note` | 深读组装器：agent 只出速记骨架，它负责 locator 解析/逐字校验/组装/审计 | 由 driver 的深读阶段调用；单篇手跑 `read.py build-paper-note --help` |
| `read.py pool-add-paper` | 论文池 add / import-existing / list / get | `read.py pool-add-paper add --extraction /tmp/extraction.json` |
| `read.py build-reading-packet` | 阅读包 + note 模板；`--summary-first` 出结构图+截断窗口 | `read.py build-reading-packet --extraction ...` |
| `write.py review-packet` | review-packet + writing-brief + evidence-appendix（简报生成器，不是作者） | `write.py review-packet --topic ... --knowledge-id EA-DATA --evidence-jsonl ...` |
| `write.py compile-slide-deck` | slide-source DSL → reveal.js 单文件 HTML | `write.py compile-slide-deck --source ... --output ...` |

### D. 共享库（已全部下沉 `embodied_learning/` — 见 ADR 0004/0005）

原 `scripts/lib/` 已删除，不再有脚本旁的共享库。对应关系：

| 旧模块 | 现在 |
|---|---|
| `lib/agent_invoke.py` | `embodied_learning/harness/claude.py`（spawn/env/鉴权/归档）+ `embodied_learning/harness/prompt.py`（prompt 措辞） |
| `lib/review_runs.py` | `embodied_learning/wiki/run/`（catalog 路由、`STYLE_TO_FILE` 等合同常量） |
| `lib/jsonio.py` | `embodied_learning/atomicio.py`（tmp + `os.replace` 原子写） |
| `lib/layout.py` | `embodied_learning/utils/layout.py`（仓库检出 vs wheel 安装的根解析） |
| `lib/markdown_semantics.py` | `embodied_learning/wiki/publish/markdown.py` |

库内只有 `run(args: argparse.Namespace) -> int`——没有 `parse_args`、没有 `main`、没有 prompt
文案、没有策略常量（ADR 0005）。flag 表、退出码、argv 全在六个 dispatcher。

---

## 能力状态：三段工作流各能力在脚本层的落地情况

对照 [docs/review-workflow-three-stages.md](../docs/review-workflow-three-stages.md) 的能力清单，
逐项给出典型用法与状态。**状态标准是"无人值守可交付"**：一条命令（或一次 `run.py launch`）
不依赖交互会话现场调整就能跑通的算"已实现"；要人/交互会话手动串步骤或现场发挥的只能算
"部分（组合式 SOP）"——这类是固定流程而非可交付功能。知识产出阶段（成稿、门禁、settle、
catalog、wiki）由 launcher spawn 的 writer agent 完成，交互会话只做调度与代码维护。

### 检索段

| 能力 | 状态 | 典型用法 |
|---|---|---|
| 外部数据源目录与连通性探测 | 已实现（2026-12-23） | `search.py list-sources [--format json] [--source <id>] [--probe]`；登记表在 `embodied_learning/sources.py`，`ratelimit.group_for_url` 按它解析限流组，详见 [docs/data-sources.md](../docs/data-sources.md) |
| 会议清单抓取（OpenReview 投稿 / papercopilot 录用表） | 已实现（2026-12-23；多会议 2026-12-24） | `search.py list-conferences` 看会议目录（iclr / cvpr / iccv / eccv / 3dv / iros / icra）；OpenReview（iclr/cvpr/iccv/eccv/3dv；CVPR/ICCV/ECCV 在 thecvf.com 域）`search.py harvest-openreview --conference 3dv --year 2025 --use-vocabulary --output notes.jsonl`（term 扇出 + 双页头 + 断点续跑）；papercopilot（全部七会）`search.py harvest-papercopilot --conference cvpr --year 2026 --raw-dir <dir> --output <csv>`（admin-ajax 批轮询 + 批缓存续跑，按 forum/idx 合并）；产出是会议原始清单（候选），不入 `evidence/` |
| 期刊与 SIGGRAPH 摘要抓取 | 已实现（2026-12-24） | `search.py list-journals` 看期刊目录（tpami/ijcv/tog/ral/tro/ijrr/tip/tits/pattern-recognition/autonomous-robots/isprs-jprs/t-ase）；`search.py harvest-openalex --journal tpami --from-date 2024-01-01 --to-date 2026-12-31 --output work/journals/tpami/works.jsonl`（OpenAlex page 分页 + 摘要倒排重建）；SIGGRAPH/SIGGRAPH Asia `papercopilot` 有录用列表（conf=siggraph/siggraphasia）但无摘要，回填由 `build_siggraph.py` 对 TOG works 补齐 |
| 种子引文扩张 | 已实现 | launcher 传 `--seed-arxiv-ids`；或 `search.py expand-via-citations --seed-id <id> --direction both --output ...` |
| 策展列表通道（awesome-list 整库收割） | 已实现（2026-09-18） | `search.py harvest-curated-list --repo <owner/repo> --resolve-db <snapshot.sqlite> --output harvest.json`（全库文本文件扫描；非 arXiv 条目先快照标题匹配、后 S2 退避解析）；launcher 传 `--external-candidates harvest.json` 跳过关键词检索；run.json 声明 `workflow_version: 1` + `selection_method: curated-list`（不走 coverage/饱和门） |
| 引文图派生综述 | 已实现 | `search.py rank-influential-papers / rank-problem-relevance --extra-ids-file <ids.txt>` 选篇 + launcher 成稿；run.json 声明 `workflow_version: 1` + `selection_method` |
| 选题调研（只要文献地图） | 部分（组合式 SOP） | `search.py build-query-plan → search-* → build-candidate-registry → screen-candidates → assess-review-coverage` 需手动串；driver 无"停在 coverage"的截断旗标 |
| 文献地图维护（跨 run 候选池增量复用） | **未实现** | registry 每 run 从零建；`build-candidate-registry` 无 `--registry-input` 合并旧 run 候选池（证据层复用已有：`--select-events-file`） |

### 阅读段

| 能力 | 状态 | 典型用法 |
|---|---|---|
| 单篇速读卡 | 已实现 | `skills/embodied-ai-paper-reader/scripts/read.py quick-read --arxiv-id <id>`（强制入池+深读，产出 `quick-read_sudu.md`） |
| 单篇组会汇报（reveal.js） | 已实现 | `skills/embodied-ai-review-writer/scripts/write.py paper-deck --arxiv-id <id>`（强制入池+深读，产出 `slide-deck_report.html`；编译器 `skills/embodied-ai-review-writer/scripts/write.py compile-slide-deck`，审计 `write.py audit-slide-deck`） |
| run 级汇报（wiki 话题页） | 已实现 | wiki「汇报放映」按钮（无 deck 时确认后生成，走 `wiki.py serve` 的 `/api/deck/generate` → `skills/embodied-ai-review-writer/scripts/write.py run-deck`）；也可手跑 `write.py run-deck --run-dir <dir>`，生成后重建快照点亮入口 |
| 单篇问答 | 已实现 | wiki「论文对话」（`skills/embodied-ai-paper-reader/scripts/read.py prepare-chat` 备料，`wiki.py serve` 服务） |
| 批量深读（run 内） | 已实现 | driver 深读阶段并行 one-shot agents（launcher `--agents-parallel`，默认 10）；幂等：只有 audit status ∈ {pass, needs-review} 的笔记才算完成，reject/失败自动重试。两层重试：骨架 agent 单篇 `SKELETON_AGENT_ATTEMPTS=2` 次（非零退出/不可解析/超时都重试，仅 CLI 启动失败不重试）；首轮失败且全文已恢复的论文再由 `DEEP_READ_RETRY_PASSES=1` 轮整队列补读（无 extraction 的不重试——瓶颈在抓取） |
| 补充深读（单篇缺口） | 已实现 | `skills/embodied-ai-paper-reader/scripts/read.py build-paper-note` 单篇手跑；driver 重跑自动补 |
| 批量入池（给裸 ID 列表建库，不入 run） | 部分（SOP） | 无专门入口：循环 `read.py quick-read` 或走一次最小 run |

### 写作段

| 能力 | 状态 | 典型用法 |
|---|---|---|
| 完整综述（无人值守，标准入口） | 已实现 | `scripts/run.py launch --topic ... --review-mode ... --time-range A..B [--target-style scientific-memo --scope-note ...]`：init → driver（重试+幂等续跑）→ writer agent 成稿 → 门禁（`run.py audit-citations` + `run.py check-bundle`，失败自动 continuation）→ settle → catalog/wiki 发布校验；`--run-dir` 对已有 run 续跑，`--status`/`--stop` 管生命周期 |
| 跨 run 综合（换问题重组既有证据） | 部分（组合式 SOP） | `write.py review-packet --select-events-file <ids> --consolidate-evidence` 后仍需 writer agent 成稿；无专用 launcher 模式 |
| 换风格重写 / 修订成稿 | 已实现 | launcher `--target-style <style> --run-dir <已有 run>` 续跑 writer 阶段（run.json 声明单 `style`+`scope_note`） |

---

## 三条典型工作流

**1. 程序化出综述（无人值守，推荐入口）**

```bash
setsid nohup python3 scripts/run.py launch \
  --topic "..." --review-mode systematic \
  --time-range 2023-01-01..2026-09-17 --focus "..." \
  --seed-arxiv-ids 2311.18259 \
  --arxiv-snapshot ~/Documents/arxiv/arxiv-metadata-oai-snapshot.sqlite \
  > /tmp/launch.log 2>&1 &
# 观察：scripts/run.py launch --status --run-dir work/literature-review-<主题>-<日期>
```

产出：`work/<run>/` 内的成稿 + settle + `evidence/` 落库 + catalog 登记 + wiki 快照，一条龙。中断后 `--resume` 续跑。

**2. 交互式综述（claude 会话内）**

```bash
python3 scripts/run.py init --topic ... --knowledge-id EA-DATA --time-range A..B --review-mode systematic
python3 scripts/run.py pipeline --run-dir work/<run> --topic ... --review-mode systematic \
  --time-range A..B --focus ... --arxiv-snapshot ~/Documents/arxiv/arxiv-metadata-oai-snapshot.sqlite
# 之后 claude 接手判断阶段：packet（write.py review-packet --run-dir work/<run>）→ 成稿 → 审计
# → python3 scripts/run.py finalize --run-dir work/<run> --kb-root <kb-root>
#   （盖章 run.json + 引用篇数门禁 + 两道门 + evidence/ 落库 + 翻 settled + 登记 catalog + wiki 快照，一条龙幂等）
```

**3. 单篇速读 / 论文对话**

```bash
python3 skills/embodied-ai-paper-reader/scripts/read.py quick-read --arxiv-id 2311.18259   # 入池+深读+速读卡
```

---

## 约定与不变量

- **全部 stdlib-only Python 3**（解释器 `python3`，`python` 不在 PATH）；每个脚本的合同用 `--help` 查看。
- **成稿修订（版本管理）**：已发布 run 的成稿修订走 wiki 主题对话框的「修订成稿」开关 →
  `POST /api/topic/revise` → agent 只新建 `evidence/<run>/revisions/<style>-v<N>.md`（style ∈ keyan/zhihu/xiaohongshu，
  基底交付物即 v0，首个修订为 v1；run.json / 三件套 / trace-map.json / evidence-appendix 一律不动）→
  agent 逐字跑三道门（build-trace-map → `revisions/trace-map-<key>.json`、audit-article-quality 单风格、`run.py audit-citations`）→
  服务端追加 `revisions/index.json`（version_key/style/request/created_at，agent 不写）→ 刷新快照 →
  前端发 `revision_ready` 事件自动切到新版本键（如 `keyan-v1`）。快照构建会把 revisions 目录发现为
  `available_versions` 里的新版本（label「v1」等，版本名机械化递增）。修订只基于现有证据集，不加文献。
- **布局解析只走 `embodied_learning/utils/layout.py`**：仓库检出与 wheel 安装（`wiki_scripts` 包目录自带打包的 `skills/` 树）两种布局都成立；禁止新增 `Path(__file__).parent.parent` 式的 REPO_ROOT 猜测——装到 site-packages 后全部失准。wheel 是自包含的：`pyproject.toml` 把 `skills/` 打成 `wiki_scripts.skills` 包数据（SKILL.md/references/agents/scripts，tests 不进包）。
- **spawn 的 claude 代理必须隔离**：cwd=kb_root、env 走 harness 的 `isolated_claude_env()`（剥 `CLAUDECODE` / `CLAUDE_CODE_ENTRYPOINT` / `CLAUDE_CODE_SSE_PORT` + 重定向 `CLAUDE_CONFIG_DIR` 到 `~/.cache/embodied-learning/claude-config`，凭据自动播种）——代理只能看到 KB 与打包内容，看不到 launcher 会话的记忆/代码库；认证缺失用 `claude_auth_ready()` 提前报错。

## AI 调用 harness（pybind 式绑定层）

**任何需要模型能力的代码一律经 `embodied_learning/harness/claude.py` 调用，其余模块只维护机械确定性代码**（prompt 内容与输出解析归各功能模块，spawn/env/鉴权/转录/归档归 harness）。新增模型后端 = 在 `harness/` 加兄弟模块，调用方不动。接口面：

| 入口 | 用途 |
|---|---|
| `complete(prompt, *, timeout_s, model, cwd, label, stream=False, stream_to=None, ledger=None)` | one-shot 文本完成（writer/速读/汇报/骨架/引文扩张）；非流式用 `--output-format json` 取用量信封后在 harness 内解包，调用方 stdout 仍是纯文本；`ledger` 传入则追加到调用方的会话账本 |
| `ChatTurn` | 交互式流式回合（wiki 主题/工作流聊天） |
| `judge_questions(state, questions, ...)` / `system_one_ready` | System One 决策模型（jev，`POST <base>/v1/systemone`，原语 Choice/Score/Noul）——不出文本，只给概率；走 `ratelimit` 的 `systemone` 组，`smart-jev` 选文调用。端点/密钥只走环境变量（`EMBODIED_SYSTEM_ONE_URL` / `EMBODIED_SYSTEM_ONE_API_KEY`，回退 `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN`），不落配置文件 |
| `resolve_cli` / `claude_auth_ready` / `isolated_claude_env` | CLI 发现、鉴权预检、隔离 spawn 环境 |
| `build_claude_command` / `parse_stream_line` / `is_resume_failure` | 命令组装与 stream-json 协议解码 |
| `conversation_store` / `record_agent_invocation` | 机器本地调用归档（`~/.claude/projects/embodied-learning-work/`） |
| `session_log_path` / `open_session_log` / `session_ledger_enabled` | 用量/轨迹账本（monica usage-records-format），见「对话记录归档」 |

铁律：**任何模块禁止直接 `subprocess` spawn `claude`**（历史上 launch 的 writer 旁路已被收编）；prompt 模板集中在 `embodied_learning/harness/prompt.py`，新代码直接 `from embodied_learning.harness import claude, prompt`。
- 中间产物只进 gitignored 的 `work/`；settle 时按 run.json 的 `files` 清单拷核心文件进 `evidence/`（大 registry 需瘦身，见 run 内的 slim 说明）。
- driver 的 stdout 协议行 `[DRIVER-STAGE:<name>] ok <detail>` 与 `[PAPER] <id> ...` 是 wiki 工作流和外部监控的解析面，改格式需同步 `embodied_learning/wiki/publish/chat.py` 的映射。
- 离线检索：`--arxiv-snapshot` 接受 OAI JSONL 或 `search.py build-snapshot-db` 产出的 SQLite/FTS5 库；arXiv API 有 406 间歇封禁（curl 可过而 urllib 被拒），联网检索前先读 `embodied_learning/ratelimit.py` 注释与记忆条目。
- 出站闸门语义（2026-10-21 起）：`gate()` 在锁内**只预留 slot**（推进 `next_ok_ts`），睡眠发生在**释放锁之后**——并发 worker 各持自己的 slot 并行 dispatch，而不是排队等一个正在睡的持有者。fetch 调用点传 `max_wait=FETCH_GATE_MAX_WAIT_S`（60s），冷却中直接 `GateTimeout` 快速失败交给抽取队列的 retry pass；`DEFAULT_RETRY_CAP_SECONDS`（120s）**必须**远小于 `EXTRACTION_PAPER_TIMEOUT_S`（600s），否则一次 429 就是一篇硬超时。
- 全文缓存：driver 把 `--html-cache-dir/--pdf-cache-dir` 指到 `<kb-root>/.cache/{html,pdfs}`，跨 run、跨机器复用；`/tmp` 只是库函数被单独调用时的兜底。
- 嵌套 claude 防护：凡从脚本里 spawn `claude -p`，必须剥掉 `CLAUDECODE` / `CLAUDE_CODE_ENTRYPOINT` / `CLAUDE_CODE_SSE_PORT`（`embodied_learning/harness/claude.py` 的 `isolated_claude_env` 是唯一参考实现）。
- settle ≠ 完事：`run.py check-bundle` 过 + status 翻 settled 之后，必须登记 `knowledge/literature-review-catalog.md` 并重建 wiki 快照，否则该 run 对读者不可见。

## 共享知识库的并发与锁（CIFS 安全）

KB 可能整体部署在局域网 CIFS 挂载上（如 `/mount/TEST/public/wiki/`），多人跨机器、同机多终端/多端口并发使用。所有跨进程协调只走两类原子原语（`embodied_learning/locks.py` + `embodied_learning/atomicio.py`），**禁止 `fcntl.flock` 做 KB 锁**（CIFS 上跨机不可靠；`ratelimit.py` 的 flock 闸门只管本机出站请求，职责不同）：

| 锁名 | 保护范围 | 默认等待 |
|---|---|---|
| `pool-index` | `pool/index.jsonl` 的读-合并-重写（`PaperPool.add`/`import_existing`） | 120s，超时报错 |
| `pool-paper__<dir>` | 单篇论文的 pool 目录写（深读 note 三连写、速读卡、抽取） | 120s |
| `catalog` | `literature-review-catalog.md` 追加（`run.py register`，幂等） | 120s |
| `run__<run>` | run.json 读改写；**驱动全程持有且 fail-fast**（重复 launch 直接报持有者退出，不等待） | 0 / 6h 陈旧回收 |
| `wiki-publish` | wiki 快照发布全程（快照 ID 带 uuid 后缀，prune 有 10 分钟最小年龄下限） | 600s |
| `wiki-chat-sessions` | `chat-sessions.json` 读改写——**已迁至机器本地** `~/.claude/projects/embodied-learning-work/`（对话历史属本机缓存，跨机共享无收益却把最高频写压上共享盘；旧共享文件在服务首次启动时自动迁移过来） | 30s |
| `kb-bootstrap` | 冷启动建骨架 + 前端同步 | 60s |

机制与约定：

- 锁文件在 `<kb-root>/.locks/<name>.lock`，`O_CREAT|O_EXCL` 原子创建（CIFS 服务端保证原子性），内容为持有者 JSON（host/pid/ts/cmd/claim_id）；等待方约 10s 打一行进度到 stderr，超时 `LockTimeout` 带持有者与解锁指引。
- 遗留锁四条抢占路径：**客户端缓存幽灵/缓存谎言即时清除**（NAS 缓存已删文件的死 dentry：`stat` 说在但 `st_nlink==0`——POSIX 保证真实文件 nlink≥1；该 NAS 的谎言还有别的形态——stat ENOENT 或 nlink=1 但打不开——所以 **EEXIST 后连续 3 个轮询都读不到持有者记录就无条件 unlink 清缓存重试**，活跃持有者毫秒级写入记录、绝不积累此 streak）；**同机持有进程已死立即抢占**（owner 记录 host=本机且 pid 经 `kill 0` 验证不存在——崩溃的 driver/发布进程不用等 TTL 就能重跑）；**持有者记录不可读（空/损坏）超过宽限即抢占**（宽限随调用方 `wait` 自适应：`max(2×poll, min(wait, stale, 60s))`，保证抢占先于超时触发）；跨机持有者无法探测，按 `EMBODIED_KB_LOCK_STALE`（默认 900s）TTL 抢占。固定 `.steal` 标记 O_EXCL 决出唯一抢占者；释放时校验 claim_id，误抢活跃持有者可恢复（pid 复用会暂时掩盖遗留锁，由 TTL 兜底）。这台 NAS（192.168.3.2）已实测会出幽灵 dentry 与多形态缓存谎言，重挂务必加 `noleases`/`actimeo=0`。
- 事件 ID 前缀预留走 `<kb-root>/.claims/event-prefix/<PREFIX>.json`（永久保留，不 GC）：`run.py next-event-id --claim-prefix <P> --run <run>`；驱动在投影前自动 claim，冲突自动加后缀，`run.json` 记 `event_prefix`。
- 嵌套规则：`pool-paper__*` 可嵌套于 `pool-index` 内，反向禁止；其余锁互不嵌套。
- 环境旋钮：`EMBODIED_KB_LOCK_DIR` / `EMBODIED_KB_LOCK_WAIT` / `EMBODIED_KB_LOCK_STALE` / `EMBODIED_KB_LOCK_POLL` / `EMBODIED_KB_LOCKS_DISABLED=1`（紧急逃生口，全部 no-op）。
- **锁是协作式的**：某台机器跑旧代码会无视 `.locks/`，行为退化为无锁现状（不会更糟）；两台机器指向不同 KB root 时锁自然不共享。
- 不加锁的写：`work/<run>/` 全部产物、`evidence/<run>/` 内容、只读检查器、sqlite 快照读。口诀：**只锁共享文件的读-合并-重写，per-run 产物不加锁**；所有共享文件的重写一律走 `atomicio`（tmp + `os.replace`），读者永不看到半写状态。

## 对话记录归档（机器本地）

所有 claude 交互——主题聊天、子代理综述 writer、速读、汇报制作、深读骨架——统一归档在 **`~/.claude/projects/embodied-learning-work/`**（env `EMBODIED_CONVERSATION_STORE` 可重定向，仅测试用）：

- `invocations.jsonl`：逐次调用索引（kind/label/model/cwd/returncode/时长，含 `session_id`/`num_turns`/`cost_usd`/`usage` 四字段汇总）。
- `<kind>/<时间戳>-<pid>-<label>/`：每次调用的 `prompt.md`、`output.txt`（one-shot 含 stderr）、`meta.json`；`kind` 分 `one-shot`（`embodied_learning/harness/claude.py` 的 `complete()` 所有调用方：writer、速读、深读骨架、汇报 slide-source、引文扩张 agent 等，可用 `label` 标注论文 ID/run 名）与 `chat`（wiki 主题/工作流聊天的原始 stream-json 转录，`embodied_learning/wiki/publish/chat.py` 的 `ChatTurn`）。
- `chat-sessions/<kb-hash>/chat-sessions.json`：wiki 对话历史的机器本地缓存（按 kb-root 哈希分库；同机多端口同 KB 共享一份）。共享 KB 上只保留**成果输出**：evidence/、pool/、knowledge/、work/<run>/、wiki 快照。

### 用量/轨迹账本（monica `usage-records-format`）

归档目录根下另有 `usage-<kind>-<YYYYMMDD>-<HHMMSS>-<pid>-<label>.jsonl`，供 monica 004 成本分析与 005 loglens 直接消费（格式见 `/home/ming/code/monica/spec/usage-records-format.md`）：

- **位置**：直接放在 store 根目录，**不建日期子目录**——monica 用 `path.parent.name` 作 `project`，子目录会让归属退化为日期/杂项；store 目录名 `embodied-learning-work` 命中 repo 规则（W-ai-dev）。
- **基础层**（账单）：`type=assistant` + 带时区 `timestamp` + `message.{id,model,usage.{input_tokens,output_tokens,cache_read_input_tokens,cache_creation_input_tokens}}`。`message.id` 用 CLI 信封的 `session_id`，重试不共享去重键；同一调用的多模型走 `modelUsage` 各记一行。
- **扩展层**（loglens）：`type=system` + `level`(error/warn/info/debug) + `kind`(step/error/warn/metric/note) + `text` + `attrs`。driver 每个机械阶段写 step + 耗时 metric，失败写 error；ChatTurn 每回合写去重后的 usage + 一条 `chat` metric（含 `tool_calls`/`cost_usd`/`num_turns`）。
- **粒度**：driver 全程只开**一个** `usage-pipeline-*` 文件（`open_session_log("pipeline", run_dir.name)`，所有 `run_stage` 与 one-shot agent 共用）；driver 同时导出 `EMBODIED_AGENT_LEDGER=<该文件>`，让子进程阶段脚本（smart 选文、S2 扩张等）里的 agent 调用也追加进同一文件。其余 one-shot 调用各开一个 `usage-one-shot-*`；ChatTurn 每回合一个 `usage-chat-*`。
- **隐私（D9）**：不写 prompt/回复全文；事件 `text` 截断到 `SESSION_EVENT_TEXT_MAX_CHARS`（300），命令类 `attrs` 由 `TOOL_COMMAND_DETAIL_MAX_CHARS` 约束。
- **开关**：`EMBODIED_AGENT_SESSION_LOG=0|false|no|off` 关闭；任何写盘失败都静默降级（`SessionLog` 吞 OSError），绝不影响模型调用。
- **去重语义**：读取端按 `message.id` 只保留 `output_tokens` 最大的一条；无 id 的行独立计数。账本每行写完即 flush，进程被杀也能保留已发生的轨迹。
