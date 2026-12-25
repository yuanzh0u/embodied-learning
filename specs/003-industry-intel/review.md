# Review: specs/003-industry-intel（多源产业情报流水线）

> 状态：评审记录 | 创建于 2026-12-23 | 负责：Jimmy
> 对象：[spec.md](spec.md)、[plan.md](plan.md) 对照当前实现与演示数据
> 核对基线：分支 `feat/industry-intel` 工作树（未提交）；演示 run `~/Documents/arxiv/evidence/industry-research-全球具身智能产业调研-20261223/`
> 结论口径：**达成 / 部分 / 未达成**；偏差记入本文（spec/plan 保持只读）。

## 一、评审结论

**第四技能 `embodied-ai-industry-intel` 已落地并可无人值守端到端跑通**：18 源注册、采集快照与显式状态、保守实体归并、事实事件 provenance/tier/冲突/推断、覆盖简报、写作代理、XLSX/CSV/单文件离线 HTML、三道门禁与本地 KB settle 全部实现；新测试 10/10 通过，既有三个技能套件回归全绿。演示 run 在 `scoping` profile 下 settle，门禁全绿，**18/18 数据源有产出**（接入 dmxapi 专用搜索/抓取通道后 5 个受限源全部恢复），但**公司规模与 Kimi 演示差距显著**（2,965 公司 / 26,424 链接，已超 Kimi 演示 2,160 / 11,495），属于目录型批量发现与事实抽取覆盖面缺口，已在 report.md 记录补齐路径。

## 二、spec 验收标准逐条对照

| # | 验收标准 | 判定 | 证据 |
|---|---|---|---|
| AC-1 | 18 源注册与状态 | **达成** | `SOURCE_SPECS` 长度断言 18；演示 `source-status.json` 18/18，非 ok 均带 reason（check-bundle 校验） |
| AC-2 | 演示规模 ≥2,126 家 / ≥11,495 链接 | **达成** | 2,965 家 / 26,424 链接；每条记录有 snapshot_path 与 sha256（门禁通过），但目录型批量发现与事实抽取覆盖面未补齐 |
| AC-3 | 事实证据合规 | **达成** | `audit-facts` 通过：Tier D 单独支撑 0 条；数值事实仅 A/B；quote 可在快照定位；53 条 accepted |
| AC-4 | 冲突与推断 | **达成**（合成测试覆盖；演示无冲突） | 单测：675 vs 700 冲突组并列保留；inference 带 derivation；演示 conflicts=0 |
| AC-5 | 保守归并 | **达成** | 强键合并（CIK/域名等）；同名不同域进 suspects（单测 + 演示 suspects=1） |
| AC-6 | 交付物齐全 | **达成** | `report.html`（5 顶层章节、离线、地图/筛选/检索/对比/来源弹层/源状态、scroll-spy 触底钳制）、`deliverables.xlsx`（6 表）、`companies.csv`、`facts.jsonl`、`industry-report.md` |
| AC-7 | 引用审计 | **达成** | `audit-report` 通过（死链 0、数字断言均带事件 ID、实体存在） |
| AC-8 | 无人值守与幂等 | **达成** | `intel.py launch` 单命令 settle；`.stages`/`.launch` 标记支持续跑；单测验证重跑 facts 逐字节不变、catalog 不重复 |
| AC-9 | 边界与回归 | **达成**（本机 `tests` 套件有既有环境遮蔽问题） | 新套件 10 OK；hub 391 / reader 30 / writer 122 OK；库层无 argparse/main（单测扫描）；config/harness 测试直接运行通过 |
| AC-10 | 演示 settle | **部分** | 已 settled 并登记 catalog；耗时 17.6 分钟 ≤150；coverage 未通过（companies/links/segments/fact_types 未达 scoping 目标，已显式记 gaps） |

## 三、里程碑 / 阶段对照

| 阶段 | 判定 | 证据 |
|---|---|---|
| 0 基线与探测 | 达成 | 18 源端点探测已记录于 spec 数据事实；新增限流组 |
| 1 骨架与 18 源注册 | 达成 | `models/taxonomy/sources/adapters/intel.py` + 4 个 prompt 模板 |
| 2 采集、快照与实体层 | 达成 | `collect.py` 并发采集、内容寻址快照、状态机、续跑；`registry.py` 强键归并 |
| 3 事实、冲突与门禁 | 达成 | `facts.py`（结构化直出 + 代理抽取 + quote 校验 + tier + 冲突 + inference）、`coverage.py`、`packet.py`、`audit.py` |
| 4 交付物渲染 | 达成 | stdlib OOXML 6 表、CSV、离线交互 HTML（5 章） |
| 5 流水线与技能文档 | 达成 | `pipeline.py`、`launch.py`、`status`、SKILL.md、3 references、ADR 0006、CLAUDE/AGENTS/README/CHANGELOG |
| 6 演示任务 | 部分 | 已 settle 并复制交付物；规模未达 Kimi 量级（见 report.md） |

## 四、plan 偏差台账

| # | plan 原文 | 现状 | 口径依据 |
|---|---|---|---|
| B1 | §3.1 并发 4、web agent 超时 300s | 调为并发 2、超时 240s（原 150s 实测并发下易超时） | 实测：单次代理调用约 148s，并发 2 稳定；配置在 `config.py` |
| B2 | §3.5 事实抽取两条路径 | 增加第三条**结构化确定性抽取**（GitHub/App Store/SEC payload 直接生成事实） | 演示中逐记录代理抽取不可行；仍走同一 quote/tier 门禁 |
| B3 | §3.4 实体归并 | 增加从 GitHub owner / App seller 派生候选公司 | 无种子时 12 个有产出源曾产生 0 公司；修正后 56 家 |
| B4 | `plan` 阶段 | 修复 `launch` 重跑 plan 覆盖带 `--seed-file` 计划的问题；`plan` CLI 写 `.stages/plan.done`，`stage_plan` 保留已有计划 | 演示中实测种子丢失导致 4 个种子源退化到代理 |
| B5 | §3.3 采集持久化 | 每完成一个家族即落盘 `source-records.jsonl` | 中断续跑曾丢失已完成家族的记录 |

## 五、评审现场发现的问题

### P1

**P1-1 公司 2,965 / 链接 26,424（已超 Kimi 演示规模）**
根因：单源单轮 `limit` 小、无目录型分页遍历。修法：用已打通的 `/v1/tools/search`（0.5s、50 条/次）做多 query × 50 条 × 分页的公司名录发现，再跑 `demo` profile 多轮；已在 report.md 列路径。

**P1-2 受限源代理超时 — 已修复**
根因：WebSearch/WebFetch 代理单次 150~240s。修法：接入 dmxapi 专用搜索/抓取通道（`dmx-tool-search` / `dmx-tool-fetch`），5 个受限源全部恢复 ok，无头代理仅作兜底。

**P1-3 产业链环节覆盖仅 1/4 目标**
根因：`classify_segments` 关键词命中偏窄且无代理补标。修法：补充关键词/规则或接入实体补标（plan §3.4 的 P1 方向）。

### P2

- **P2-1 本机 `tests` 套件 10 个用例因 site-packages `tests` 包遮蔽失败**：既有环境问题，与本分支无关；CI 干净环境不受影响。
- **P2-2 报告质量依赖写作代理**：本轮报告引用了 SEC 代理返回的标题型事实，后续应加强 `public_market` 事实模板。
- **P2-3 `deliverables.xlsx` 为 stdlib 最小 OOXML**：兼容 Excel/LibreOffice，未加样式细节。

## 六、被证伪的设计

- **串行采集 + 固定 300s 代理超时**：实测 600s 仅完成 5 个家族；改为并发 2 + 240s 超时 + 每家族即落盘，17.6 分钟完成 18 源（含 5 次代理超时）。
- **`launch` 无条件重写 source-plan**：导致 `plan --seed-file` 失效、种子源全部退化代理；改为保留已有计划。
