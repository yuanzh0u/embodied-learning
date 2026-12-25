# influence 校准排序 — Feature Specification

> 状态：草案 | 创建于 2026-12-17 | 负责：Jimmy | spec 目录：`specs/002-influence-calibration`
> 读者：评审者 / 三个月后的自己。**只写"做什么、为什么、边界在哪"**——不写代码、不写文件清单、不写实施步骤（那些在 [plan.md](plan.md)）。
> 来源：仓库外 3DGS 池的校准排序改版（`rerank_calibrated.py` 等）；用户 2026-12-17 要求「把 rank 逻辑改动以及其他可吸收的地方对应修改仓库代码」。

## 背景

`search.py rank-influential-papers`（库实现 `embodied_learning/search/influence.py`）按 citation / venue / author / code 四维加权给一篇种子论文的 1-hop 引文邻域排序。citation 维度今天是「全库速度的 log 归一」：

```
velocity = citations / max(1, 当前年 - 出版年)
citation = log1p(velocity) / log1p(池内最大速度)
```

在 2023–2026 的 3DGS 主题池（约 1200 篇）上实测暴露两类偏差：

1. **年龄按整年粗算**。当年发表（不满一年）的论文被算成 1 年，速度被系统性低估一个量级；一篇刚挂 arXiv 两周、被引 30 次的论文与一篇去年发表、被引 300 次的论文算出同样的速度。
2. **跨年份绝对量压过同龄段比较**。log 项保留了绝对量差异，早发表论文天然领先；在 3DGS 池里年度速度中位数 2023→2026 差约 90 倍，前二十会被早期论文包场，近两年论文系统性垫底——这是公式伪影，不是领域停摆。

同时 code 维度是二值：title/abstract 提到代码/仓库 → 1.0，没提 → 0.5。实测 546 篇同取满、1314 篇取 0.5，该维度几乎失去区分度；「写了 project page」与「给了官方仓库」被一视同仁。

工作区改版的解法是：citation 拆为 **同年分位 + 全池 log 速度**两项、年龄用精确日期并设 0.10 年下限；code 改为**链接强度四档**（官方仓库 > 自建项目页 > 其他外链 > 仅文字承诺 > 完全没提）。配套两条工程口径：用 arXiv 离线快照的 v1 日期覆盖 S2 的 publicationDate（快照 v1 是唯一可靠的「首次公开」时间；会议名称入库日期常晚于实际公开），以及 S2 批量富化单块失败不再整轮报废。

这次把上述**打分内核 + 快照口径 + 容错**吸收进仓库库层，让仓库外脚本不再各自重写公式。领域分类与配额不进口令（见非目标）。

## 目标与非目标

### 目标（P0）

1. **同期校准**：citation 维度改为 `c = w·同年速度分位 + (1-w)·log 速度`（w 默认 0.6），年龄用精确日期、下限 0.10 年；输出的每篇论文带 `cohort_pct`。旧口径以 `--citation-model log` 保留，可做 A/B（AC-2）。
2. **code 四档**：`abstract` 模式下按链接强度分档给分（AC-3）。
3. **快照日期口径**：新增 `--snapshot-db`，用 arXiv 快照覆盖 `published`（v1 日期）、补齐缺失摘要、带回 comments/journal_ref；每篇记 `published_source` 与 `abstract_source` 供审计（AC-4）。
4. **批量富化容错**：S2 `/paper/batch` 单块失败记错误后继续，其余块照常返回；`--fail-fast` 语义保持不变（AC-6）。
5. **整池排序**：允许无 `--seed-id`、只给 `--paper-id-file` 的运行方式，输出 `pool_mode="whole-pool"`（AC-5）。

### 非目标（明确不做）

- **不移植领域分类与配额**（`FIELD_RULES` / `FIELD_CAP`）。规则表是调用方内容（3DGS 专属中文标签），不进库；rubric 里给带负向预查的示例写法，说明调用方可在拿到的排序输出上自行分类与截取。
- **不改 venue 分档表**。工作区的 `VENUE_TIERS` 是 3DGS 专属分值体系（0.95/0.90/0.85），与仓库 `VENUE_RULES`（1.0/0.66/0.33）不同；本次只动 citation 与 code 两维。
- **不改证据纪律**：输出仍为候选级 discovery，高分不等于证据。
- **不动 driver / selection / funnel / settle 链路**：`rank-influential-papers` 是独立子命令，没有下游消费者。
- **不加磁盘缓存、不移植续跑清单**：influence 池 ≤1000 个 id，两批 S2 请求即可；续跑与缓存属另一个需求。

## 验收标准（AC）

| # | 标准 | 判据 |
|---|---|---|
| AC-1 | 旧模型逐值不变 | `--citation-model log` 的 composite 与改版前同输入同输出（用手算样例钉住） |
| AC-2 | cohort 公式三项定义 | `velocity = citations / max(age_years, 0.10)`；`cit = 0.6·同年分位 + 0.4·log1p(vel)/log1p(max_vel)`；同年分位为平均秩小数位，n=1 记 0.5、无日期不参与（`cohort_pct=null`） |
| AC-3 | code 四档 | repo 1.00 / page 0.92 / url 0.80 / verbal 0.45 / missing 0.50；`pwc`、`none` 模式行为不变 |
| AC-4 | 快照覆盖可审计 | 覆盖后 `published_source="snapshot-v1"`；补摘要时 `abstract_source="snapshot-fill"`；两者分字段 |
| AC-5 | 整池模式 | 无 seed 只给 paper_id_file 可跑通，`pool_mode="whole-pool"`，无 seed-meta 伪错误 |
| AC-6 | 单块失败继续 | 一块 S2 失败时其余块仍返回并计入结果；块错误带 `chunk_start`/`id_count` |

## 错误与降级（EC）

| # | 情况 | 处置 |
|---|---|---|
| EC-1 | `--snapshot-db` 打不开或表缺列 | 显式报错退出（参数传错静默降级会掩盖日期偏差） |
| EC-2 | 论文无可用日期 | age 记 1.0（中性），`cohort_pct=null`，输出 `unknown_year_count` |
| EC-3 | 裸年份（只有 `YYYY`） | 补 `-07-01` 中点，多少量测误差最小的假设 |
| EC-4 | 单块 S2 富化反复失败 | 重试预算耗尽后记错误、继续；受影响预发现 ID 计入 stderr |
| EC-5 | 无 seed 且无 paper_id_file | 仍退出并提示至少给一个 |
