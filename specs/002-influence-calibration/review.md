# Review: specs/002-influence-calibration（influence 校准排序移植）

> 状态：已完成 | 创建于 2026-12-17 | 负责：Jimmy
> 对象：[spec.md](spec.md)、[plan.md](plan.md) 对照当前实现与实测排名
> 实验数据、新旧模型 A/B 排名差异不在本文展开，见端到端记录（plan §7.6）；本文只记实现对账、偏差、坑与教训。
> 核对基线：工作树状态（2026-12-17，未提交）。
> 结论口径：**对应**（实现=规划）、**一致**（实现≈规格）、**偏差**（有意 / 实现 ≠ 文源）、**缺口**、**证伪**
>
> **类型**：裸 `NNN-slug` = feature。plan 在实施开始后只读，plan §11 的 as-built 事项一律以本文 §四 为准。

本次把仓库外 3DGS 池的校准排序改版（cohort 公式、精确年龄、code 链接强度分档、S2 批量块级容错、快照 v1 日期覆盖、无 seed 整池排序）移植进 `embodied_learning/search/influence.py` 与 `embodied_learning/search/arxiv_snapshot_db.py`，CLI 以显式开关保留旧口径。实施按 plan §9 的 0~4 阶段一次推进，无阶段间返工；返工只发生在测试断言与文档措辞层面。

## 一、评审结论

**完成面**：spec 五条 P0 目标全部落地——citation 默认 cohort（`0.6·同年速度分位 + 0.4·log 速度`，精确年龄、0.10 年下限、未知年 `cohort_pct=null` 并计数）、code 五档链接强度（repo 1.00 / page 0.92 / url 0.80 / verbal 0.45 / missing 0.50）、`--snapshot-db` 只读快照覆盖 v1 日期并补摘要带 comments、S2 `/paper/batch` 块级重试与失败继续、无 seed 的 `pool_mode="whole-pool"`。**缺陷面**：本机到 Semantic Scholar 的 TLS 握手超时（16.3s 即失败），seed-neighborhood 的实网端到端未能演练，该路径仅由 mock 测试覆盖（见 §五 P2-1、§九）。**判定**：AC-1~AC-6 全部满足，回归基线 `make test` 122 例、hub skill 391 例、top-level 1127 例全绿；端到端以本地快照库 + 21 篇已 settle 论文验证，`published_source` 21/21 为 `snapshot-v1`，`citation` 子分与手算逐值一致，`--citation-model log` 精确复现旧公式（池最大速度 1046.7）。AC-4 的审计字段由一条贯通 `apply_snapshot_override → score_paper` 的用例钉住（§七 bug 1 的回归）。

## 二、spec 验收标准逐条对照

| # | 验收标准（spec 原文） | 判定 | 证据 |
|---|---|---|---|
| AC-1 | 旧模型逐值不变 | 对应 | `--citation-model log` 下 citation 子分与 `log1p(round(vel,1))/log1p(round(max_vel,1))` 手算 21/21 精确相等（`max_vel=1046.7`）；`YearNormalizedRankingTest` 用 assertAlmostEqual 钉住 log 分支。 |
| AC-2 | cohort 公式三项定义 | 对应 | `age_years`/`velocity_of`/`percentile_rank`（平均秩、n=1→0.5、n=0→[]、并列同值）；`score_paper` 内 `w=INFLUENCE_CITATION_COHORT_W`、`w·pct+(1-w)·log_term`，未知年 pct=None 记 0 项。端到端同年分位与手算一致（如 2021 年 4 篇 → 1.0/0.6667/0.3333/0）。 |
| AC-3 | code 四档 | 对应 | `code_strength` 五档（missing 仅为中性基线，构成四档可区分信号）；`pwc`/`none` 分支未动；`CodeStrengthTest` 覆盖 repo/page/url/verbal/missing 与 comments 参与判定。 |
| AC-4 | 快照覆盖可审计 | 对应 | `published_source="snapshot-v1"` 与 `abstract_source="snapshot-fill"` 分字段输出（本次修复见 §七 bug 1/2）；v1=0 时保留原日期与来源；`SnapshotOverrideTest` 四例，末例贯通 `apply_snapshot_override → score_paper`，防审计字段在投影时再次丢失。 |
| AC-5 | 整池模式 | 对应 | 无 seed 只给 `--paper-id-file` 跑通，`pool_mode="whole-pool"`，`seeds=[]`，无 seed-meta 伪错误；markdown 省略 Dir 列；`WholePoolRunTest` + 实网 21 篇跑通。 |
| AC-6 | 单块失败继续 | 对应 | `batch_enrichment` 返回 `(out, errors)`；失败块记 `phase=enrichment-chunk` + `chunk_start` + `id_count` 后继续，其余块照常返回；`fail_fast` 在块级先判再记并重抛；`BatchEnrichmentTest` 三例。 |

## 三、里程碑 / 任务完成对照

| 里程碑 | 完成定义（要点） | 判定 | 证据（现状） |
|---|---|---|---|
| 阶段 0 | spec/plan 落盘、AC/EC 可对应 | 对应 | `specs/002-influence-calibration/{spec,plan,review}.md` 存在，AC-1~6 可被 §二 逐条对应。 |
| 阶段 1 | 纯函数与常量 | 对应 | config 5 个常量（cohort 权重/年龄下限/code 分档/块重试/块间隔）；`age_years`/`velocity_of`/`percentile_rank`/`code_strength`/`citations_per_year` + 单测组；`lookup_rows` + `LookupRowsTest` 四例。 |
| 阶段 2 | 打分、容错、快照覆盖、整池模式 | 对应 | `rank_papers` 两遍 cohort 算法；`batch_enrichment` 块级重试；`run()` 过滤前覆盖、整池跳过 seed-meta；`build_output` 六个新运行级字段。 |
| 阶段 3 | dispatcher 与文档 | 对应 | `--citation-model`/`--snapshot-db` + code-source help 改写；`HubSearchFlagTableTest` 锁全表；rubric 与 SKILL.md 重写，全文无「confirm-only」残留。 |
| 阶段 4 | 回归、端到端、review 回填 | 对应 | 三套件全绿；整池实网端到端与新旧模型对比完成；seed 模式实网被 S2 握手超时阻断（§五 P2-1）。 |

## 四、plan 偏差台账

| # | plan 原文 | 现状 | 口径依据 |
|---|---|---|---|
| B1 | §4.2 `sub_scores` 的 key 不改名；输出带 `cohort_pct` | 一致；额外输出 `published_source`、`abstract_source` 与 `citations_per_year`（未知年 0.0） | 审计需要（AC-4）；`citations_per_year` 未知年 0.0 与旧实现“未知年速度 0”一致，log 分支才能逐值复现 |
| B2 | §4.3 log 分支 `log_normalize(round(velocity,1), max_velocity_rounded)` | 一致：`cohort` 字典内同时携带 `max_velocity`（未取整，供 cohort 项）与 `max_velocity_rounded`（供 log 项） | 两模型同一函数两分支；取整口径差异必须分别在两处保留 |
| B3 | §4.4 `extra_ids` 重建：S2 无 title 但快照有 → 用快照 title/abstract 建记录 | 收敛为 **title 可来自快照、abstract 只来自 S2**，快照摘要改由 `apply_snapshot_override` 空白填充 | 若重建时直接内联快照摘要，`abstract_source` 永远不会被记录，AC-4 审计字段静默丢失（§七 bug 2） |
| B4 | §4.4 整池方向标签 `direction="citation-expansion"` | 一致；seed 模式保持 references/citations 合并语义 | 上游 `rank_recent.py` 用法 |
| B5 | §9 阶段 4.2 种子模式端到端 | **未完成实网**：`api.semanticscholar.org` TLS 握手超时，discover/batch 均不可达 | 本机网络环境；mock 测试覆盖分页与容错路径，如实记为缺口而非“成功” |
| B6 | §4.1 `code_strength` 返回 `(tier, score)`，顺序即强弱 | 一致；`code_score` 在五档全不命中时回落到旧 `CODE_MENTION_RE`，命中记 `verbal 0.45`（"we open-source ..." 没有链接） | 保留旧召回，避免“有关键词无链接”从 1.0 直落到 missing |

## 五、评审现场发现的问题

### P0（先处理）

无。

### P1

无。

### P2

1. **语义边界**：`percentile_rank` 对并列取平均名次，故同年 2 篇等速时双方都是 0.5，而非一个 1.0、一个 0.0；这与上游实现一致，但会让“同年仅两篇且速度接近”的区分度低于直觉，rubric 已写明“并列共享平均秩”。若要改，属公式变更，须新开 spec。
2. **移除语义**：`code_note` 中 "no mention (confirm-only)" 已改为 "no code signal (neutral)"；下游若有脚本按旧 note 字符串匹配需同步（仓库内无此类消费者，已 grep 确认）。
3. **`--snapshot-db` 跨机器共享**：库以 `mode=ro&immutable=1` 打开，运行中重建库会导致读者看到旧 inode 或 BAD FILE；这是有意取舍（免锁换不可变），help 与 rubric 均已警告。
4. **seed 模式实网未演练**（B5）：本机到 S2 的 TLS 握手 16.3s 超时；code 路径（分页 + batch）只经 mock 验证。待网络恢复后应按 plan §7.6 补一次真机对比。
5. **小池 cohort 的意义**：21 篇端到端里多数年份只有 1~4 篇，`cohort_pct` 取 0/0.3333/0.5/0.6667/1.0 这类离散值，分位项噪声较全池大；这正是保留 `--citation-model log` 开关的原因（spec 非目标外的开放问题）。

## 六、被证伪的设计

无。plan 的落点判断（不新开模块、单函数双分支、覆盖在 filter 之前）在实施中全部成立；唯一被修正的是 `extra_ids` 重建时的摘要来源（B3），属于实现细节而非设计层证伪。

## 七、实战 bug 清单（每条都付出过代价）

1. **`abstract_source` 从未出现在输出**：spec AC-4 要求两个审计字段分字段输出，但 `score_paper` 的返回 dict 只带 `published_source`；快照补摘要后跑端到端才发现 21 篇里 `abstract_source` 全部缺失。→ 根因：实现只写了“覆盖动作”，没有写“覆盖痕迹”。→ 铁律：**审计字段必须在打分输出的末端显式列出，动作与痕迹分开核对**。
2. **`extra_ids` 内联快照摘要掩盖来源**：重建预发现记录时写了 `meta.get("abstract") or snap.get("abstract")`，摘要被直接填入，后续 `apply_snapshot_override` 因“非空”跳过填充，`abstract_source` 永远不出现。→ 根因：同一条数据有两个写入点，前者绕过了审计标记。→ 铁律：**同一字段只允许一个带来源标记的写入口**。
3. **`test_iso_date_exact` 期望 1.0 实得 0.9993**：`(as_of - day).days / 365.25` 在跨整年时略小于 1，365.25 除数无法在闰日上恰好闭合。→ 根因：用平均年长换算必然有天数误差。→ 铁律：**年龄类断言用 `assertAlmostEqual(places=2)`，不要对浮点换算做逐位相等**。
4. **`test_one_chunk_failure_keeps_other_chunks` 未记录错误**：初版按“第几次调用”判失败块，但块级重试消耗了调用次数，第一个成功块之后的判断全部错位。→ 根因：用调用序号代理“哪一块”。→ 铁律：**在 mock 里按 payload 内容（`ids[0]` 的尾巴）判失败块，别用调用计数**。
5. **`search.py` 中文 Edit 定位碰撞**：`fail_fast=..., user_agent=...` 的行在文件里出现三处，Edit 报 not unique。→ 根因：构造器调用块重复。→ 铁律：**改 dispatcher 构造器时带上一行唯一定位锚（如 `retry_max_seconds=`），别只给两行公共结尾**。
6. **`score_paper` 首次大范围替换产生重叠片段**：一次性 Edit 跨了函数边界，文件里出现重复/残缺代码。→ 根因：替换范围大于一个语义块。→ 铁律：**Edit 的 old_string 以完整语义块为界；跨块改动先读全上下文再分次改**。

## 八、流程反思

- **计划的分层是有效的**：纯函数（阶段 1）先测、打分接线（阶段 2）后测、文档与 flag 锁（阶段 3）独立，返工没有跨界传播；`spec` 定 AC、`plan` 定落点、本文记偏差，三件分工没有重叠。
- **端到端要在“写文档之前”跑**：AC-4 的缺口是端到端而非单测暴露的——单测直接调 `apply_snapshot_override`，从不经过 `score_paper` 的返回 dict。凡“动作在 A、痕迹在 B”的审计类需求，必须有一条贯通 A→B 的用例。
- **外部网络不可用时要明说**：S2 TLS 超时使 seed 路径无法实网验证，如实记为缺口，比用 mock 结果冒充“端到端通过”更可复核。
- **flag 表测试的形态**：`search.py` 是内联 argparse，没有 `_parser_for`；用 `mock.patch.object(argparse.ArgumentParser, "parse_args")` 捕获 parser 实例，能在不跑实现的前提下锁住整表，新增 flag 漏登记即红。

## 九、遗留事项

1. seed-neighborhood 实网端到端（plan §7.6）待 S2 可达后补跑，重点核对分页走满、块级容错在真实 429/5xx 下的表现，以及 `published_source` 在 S2 有 publicationDate 时的 `s2-publicationDate` 分布。
2. `seed_anchor._resolve_sqlite` 与 `curated_list.py` 的“按 id 查 papers 表”可收敛到本次新增的 `arxiv_snapshot_db.lookup_rows`（plan §10），独立小改。
3. `code_note` 字符串变更（§五 P2-2）若外部脚本依赖，需同步；仓库内无消费者。
4. cohort 在小池上的表现（§五 P2-5）留待真实使用数据决定默认值是否维持 0.6。

## 十、建议动作（按序）

1. S2 恢复后补跑一次 seed 模式端到端，记录在 `~/Documents/work/` 的实验脚本下（不进 KB、不进仓库）。
2. 将 `lookup_rows` 推广到 `seed_anchor` / `curated_list` 的两处重复查询，减少第三份“按 id 取原行”的实现。
3. 若后续确实需要领域配额，按 rubric「外部领域节流」示例在调用方实现，不回到库内加 flag（ADR 0005 边界）。
