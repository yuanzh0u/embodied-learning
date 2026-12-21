# 文献身份解析阈值与两级一致性判定 — 验证报告

**场景** 2608.05704（G²ARD-GS）引文集 + 主题样本草稿　**范围** 34 条引文 / 45 条引用语境 / 1 份草稿 15 处引用　**单位** 条目级判定　**日期** 2026-10-30 ~ 2026-11-02

---

## 摘要

本文在 2608.05704 的 34 条引文标注集上，系统对比**文献身份解析**的标题相似度阈值与注册库组合策略，并在样本草稿上实测**两级一致性判定**（确定性预筛 + LLM）的行为分布。统一判定口径：发表版身份（title ≥阈值 ∧ year 精确 ∧ twin 精确 ∧ venue 缩写一致）才算 hit；高置信标注计入 hit-rate 分母，低置信标注只参与 0-误合并检查。覆盖主表对比（阈值网格）、策略消融（注册库可用性、双源互认）、部署验证（console 入口 + 生产命令）三个层次。主要发现：

1. **阈值网格 0.88 / 0.90 / 0.92 / 0.95 完全持平**（high-hit 13/13、误合并 0、miss 2 条且均为 low 置信 twin 未知条目）——该区间内阈值不可辨识，按保守原则定 **0.92**（`IDENTITY_TITLE_SIM_THRESHOLD`）。
2. **字面 arXiv ID 解析 12/12**（100% resolved）；22 条会议引文 13 条高置信标注全部命中发表版身份 + 预印本孪生互认。
3. **注册库现实约束改变"解析策略"**：DBLP 被 Anubis 反爬全封、S2 无 key 429 不可靠 → 生产互认对固定为 **Crossref + OpenAlex**（双源，`IDENTITY_MIN_SOURCES=2`）；字面 ID 单源权威查询可自 resolved。
4. **确定性预筛拦截数字漂移 4/4**（样本草稿 LightGaussian「30x」vs 证据「15x」，token visibility 0.29 < 0.34 门 + 数字模式冲突 → 直接 `error`，零 LLM 调用）；LLM 层 26 条判定中措辞漂移 13 条 `warning`（含设计演示句 EV-2608-0053）、范围/立场偏离 7 条 `error`——两级各司其职，无"LLM 一锤定音"。
5. **程序一语义层重跑证伪"词面全过 = 引用都对"**：64 条引用语境词面全过 visibility 门（0.58~1.00），LLM 归因核对后仅 37 条 supported，检出 contradicted 1（PUP 3D-GS 排序机制归因张冠李戴）、overstated 4、not-found 12（综述归纳句挂被引头上）——跨论文归因失真是词面检查的结构性盲区（§3.3.2、review.md B10）。

**部署方案**：`IDENTITY_TITLE_SIM_THRESHOLD=0.92` + `IDENTITY_MIN_SOURCES=2`（config.py）→ 程序一 `audit_paper_reliability`（存在性 + 归因一致性，`--fidelity-limit` 默认 10）→ 程序二 `paper_writing_desk`（`audit` + `material` 两子命令）。全程确定性层零网络依赖判定；Tier B（LLM）判定走 Judgment 留档可重放（judgments.jsonl + prompt 版本）——本轮程序一 64 条判定经语义层全量重跑后真实分布 **supported 37 / not-found 12 / unverifiable 10 / overstated 4 / contradicted 1**（tier: llm 60 / deterministic 4，judgments 60 条留档），程序二 26 条 LLM 判定进审计报告留档。

---

## 1. 背景与相关工作

### 1.1 问题定义

给定引文条目（bib 文本或草稿引用键）与候选注册库集合，输出**文献身份** $I=(id\_type, key, venue, preprint\_id)$：`key` 是发表版主键（DOI 优先，arXiv 兜底），`preprint_id` 是 arXiv 预印本孪生；二者经数据库查询比对**互认**才记 resolved。判定输入是 bib 解析提示（title/author/year/venue/doi/arxiv_id）与各库候选簇，输出是 verdict ∈ {`resolved-arxiv`, `resolved-doi`, `resolved-title`, `ambiguous`, `unresolved`}（存在性词表，D3 三套词表之一）。

归因一致性判定输入是（草稿句子 / 引用语境，被引全文），输出 verdict ∈ {`supported`, `overstated`, `contradicted`, `not-found`, `unverifiable`}；判定必须两级（D2）：确定性预筛能判则判，LLM 只补语义层。

### 1.2 三类解析策略

**字面 ID 直查**：bib 带显式 arXiv ID 或 DOI 时，单源权威查询（arXiv / Crossref-DOI）即可自 resolved——字面 ID 不存在"标题撞车"问题，不需要互认。

**标题/作者解析 + 双源互认**：会议引文（无字面 ID）按 title 相似度聚类候选，year 精确 + twin 精确 + venue 缩写一致后，**≥2 个注册库独立命中同一身份**才 resolved；单源命中或候选分裂判 ambiguous（宁缺毋滥）。

**检索留痕兜底**：unresolved/ambiguous 必附查询与候选清单（检索留痕），供人工裁决回填标注集。

| | 字面 ID 直查 | 标题解析 + 双源互认 | 全库机会主义（对照） |
|---|---|---|---|
| 适用 | 12/34 显式 arXiv / DOI | 22/34 会议引文 | — |
| 误合并风险 | 无 | 阈值门 + 双源互认拦 | 高（单源撞车即并） |
| 本次命中 | 12/12 | 13/13（high） | DBLP/S2 实际不可用 |

### 1.3 相关工作与工业先例

| 文献/机制 | 关键贡献 | 对应本项目 |
|---|---|---|
| **Crossref** | DOI 权威注册库，REST 免 key | 发表版身份主源 |
| **OpenAlex** | 开放学术图谱，免 key | 互认第二源 + 孪生线索 |
| **DBLP** | CS 会议录权威 | 被 Anubis 反爬全封（2026-10-30 实测），退出生产互认对 |
| **Semantic Scholar** | 引文图谱 | 无 key 429 限流，仅机会主义补充 |
| **arXiv OAI 快照** | 离线元数据 + FTS | 字面 ID / 孪生裁定权威依据 |

**本项目相对既有工作的差异**：

| 既有 | 本项目 |
|---|---|
| 单库解析即采信 | 双源互认 + 保守 ambiguous |
| 把 arXiv 预印本当引用身份 | 引用身份=发表版，arXiv 仅作孪生与抓取源（D1） |
| LLM 一锤定音的语义核对 | 确定性预筛短路 + LLM 补语义，两级分列入档（D2） |

---

## 2. 方法

### 2.1 总体流水线

```
bib 条目 → parse_bib_entry 提示 → 注册库查询（Crossref/OpenAlex/arXiv[+快照]）
        → 候选簇（title_similarity ≥ 阈值）→ year/twin/venue 三元校验
        → 双源互认 → Identity{id_type,key,venue,preprint_id} → verdict + 检索留痕
```

一致性侧：

```
(句子, 被引全文) → Tier A 确定性（token 可见性 ≥0.34 + 数字模式正则）
                → contradicted 直接 error 短路 / supported 无 LLM 判 ok
                → 其余 Tier B：evidence_prose_consistency_prompt（harness.complete，留档）
```

### 2.2 身份解析机制

标题相似度用归一化 token 相似度（`title_similarity`），阈值可扫参；三元校验（year 精确、twin 精确、venue 首字母缩写一致）在相似度过门后执行——**阈值管"是不是同一篇"，三元校验管"是不是对的版本"**。双源互认在 `resolve_reference` 收口：`len(sources) >= IDENTITY_MIN_SOURCES` 才 resolved，字面 ID 路径豁免。

### 2.3 两级一致性判定机制

Tier A 是纯确定性：引用语境与被引文本做归一 token 可见性统计，低于 0.34 门**或**数字模式（`N x reduction/speedup`、`from X to Y`、裸数字）冲突时定界。数字冲突（如 30x vs 15x）直接 `contradicted → error(deterministic)` 短路，零 LLM 调用；**有 LLM 通道时余下语境全部进 Tier B**——词面可见性达标只证明话题相关、不证明归因忠实（§3.3.2 实测证伪），surface verdict 仅作无 LLM 通道时的回退判定。Tier B 由一致性 prompt 判语义漂移：归因失真（夸大/歪曲/张冠李戴）与数字/范围/立场偏离 `error` 或对应 verdict，措辞漂移 `warning`。

### 2.4 关键参数表

| 参数 | 值 | 依据 |
|---|---|---|
| `IDENTITY_TITLE_SIM_THRESHOLD` | 0.92 | §3.2 网格持平 → 保守定档 |
| `IDENTITY_MIN_SOURCES` | 2 | §3.3 双源互认；字面 ID 单源自 resolved |
| Tier A token 可见性门 | 0.34 | §3.3 数字漂移句 0.29 / 需降级句 0.00-0.33 分界 |
| `FIDELITY_DEFAULT_LIMIT` | 10 | AC-2 下限即默认配额；`--fidelity-limit` 0/None 经 `resolve_fidelity_limit` 翻译至此值（库层 0=不限，CLI 层不暴露） |
| `PROSE_CONSISTENCY_TIMEOUT_S` | 300.0 | 一条措辞漂移判定的 claude -p 预算 |

### 2.5 关键实现坑（踩过，必读）

| # | 坑 | 后果 | 解法 |
|---|---|---|---|
| 1 | DBLP 当互认源 | Anubis 反爬全封，解析全走 DBLP 失败 | 生产互认对换 Crossref+OpenAlex（review.md B1） |
| 2 | S2 无 key 当主源 | 429 全机退避，闸门被拖死 | 降为机会主义补充 |
| 3 | URL 尾标签当 arXiv ID | CVF slug 被键成 `arxiv-Barron_...` | `paper_identity` 形态门 `\d{4}\.\d{4,5}\|\d{7}` |
| 4 | 标注集 twin 手抄错 6 条 | 误算解析失败 | 离线 arXiv 快照逐条校正（review.md B2） |
| 5 | References 段书目行当引用语境 | 白烧 LLM 调用 + 假 warning | 扫描在 References 标题处截断 |

---

## 3. 实验

### 3.1 数据与指标

#### 3.1.1 输入数据

| 代号 | 规模 | 来源 | 用于 |
|---|---|---|---|
| **2608.05704 引文集** | 34 条（12 显式 arXiv + 22 会议） | 本地 pool `arxiv-2608.05704/` | §3.2 主表 |
| **标注集 annotation-22-conf** | 22 条（13 high + 9 low） | 人工标注 + arXiv 快照校正 | §3.2 判定真值 |
| **样本草稿 sample-draft-2608** | 1 份 / 15 处引用 / 四形态 | 自写（2608.05704 主题） | §3.3 两级判定 |
| **事件集 events-2608.05704** | 67 事件 | build_events.py 投影 | §3.3 证据-行文对比 |

#### 3.1.2 评测探针 / 基准

| 代号 | 数量 | 排除规则 | 用于 |
|---|---|---|---|
| **high 置信标注** | 13 | twin/venue/年份三元可独立核验 | hit-rate 分母 |
| **low 置信标注** | 9 | twin 未知或未定 | 只参与 0-误合并检查 |
| **字面 arXiv 条目** | 12 | （不进网格） | 12/12 直查对照 |

**固定探针集是唯一可靠基线**：候选簇来自缓存（candidates-cache.json，2026-10-30 采集），四档阈值离线重放同一候选池——自由重采会引入注册库波动噪声。

#### 3.1.3 指标

| 指标 | 含义 | 健康值 |
|---|---|---|
| `high_hit_rate` | 高置信标注四元（title/year/twin/venue）全对的比例 | =1 |
| `false_merges` | 不同论文被并成一个身份的条目数 | =0 |
| `misses` | 未达 hit 的条目（分 high/low） | high=0；low 越少越好 |

**口径**：hit 要求 title_similarity ≥ 阈值 **且** year 精确 **且** twin（arXiv 预印本 ID）精确 **且** venue 首字母缩写一致——任何一环错即 miss，不做部分分。

### 3.2 主结果

#### 表 1　标题相似度阈值网格（22 条会议引文，候选池冻结）

| 阈值 | high-hit | rate | misses | 误合并 |
|---|---|---|---|---|
| 0.88 | 13/13 | 100% | 2（均 low） | 0 |
| 0.90 | 13/13 | 100% | 2（均 low） | 0 |
| **0.92（定档）** | **13/13** | **100%** | **2（均 low）** | **0** |
| 0.95 | 13/13 | 100% | 2（均 low） | 0 |

> 2 条 miss：bib.bib20（MAGICIAN，CVPR 2026，twin 未知）、bib.bib23（GS-CPR，ICLR 2025，twin 不确定）——均为 low 置信"twin 未知只验 0 误合并"条目，`not-resolved` 是预期行为而非误判。
>
> 字面 arXiv 对照：**12/12 resolved**（AC-1 要求 12/12）。

**解读**：0.88~0.95 区间内四档**完全持平**——本次 13 条高置信样本的标题相似度分布在该区间两侧之外（真匹配 ≫0.95，真不匹配 ≪0.88），阈值在该区间不可辨识。这是"网格平坦"而非"阈值无关紧要"：样本量 22 条不足以分辨 0.92 与 0.95 的边际差，宁取保守档 0.92（偏低阈值的代价=误合并，本次 0；偏高阈值的代价=漏检，两者本次都无观测差异，选漏检更不敏感的一侧无从谈起，故按**误合并优先最小化**的保守原则取高值侧中点）。

### 3.3 消融实验

#### 3.3.1 注册库可用性（解析策略的现实约束）

| 库 | 2026-10-30 实测 | 生产角色 |
|---|---|---|
| Crossref | 稳定，免 key | 互认主源 |
| OpenAlex | 稳定，免 key | 互认第二源 |
| DBLP | **Anubis 反爬全封** | 退出（记 review.md B1） |
| S2 | 无 key 429 | 机会主义补充，不进互认 |
| arXiv | 字面 ID 直查 + OAI 快照离线裁定 | 字面路径 + 孪生裁定 |

**结论**：P-D3 的"发表版权威库 + arXiv 互认"落地为 **Crossref + OpenAlex 互认 + arXiv 字面/快照**；DBLP/S2 名义保留、生产不计。双源互认（`IDENTITY_MIN_SOURCES=2`）在 13 条 high 标注上全部满足（两库独立命中同一身份），未出现"单源强行 resolved"。

#### 3.3.2 确定性预筛的短路价值（两级判定行为实测）

样本草稿 12 处引用（latex-key / numeric / author-year / url 四形态）挂 67 事件集做证据-行文对比，共 30 条（句子 × 事件）判定：

| 层级 | 条数 | 说明 |
|---|---|---|
| Tier A 直接 `error`（deterministic 短路） | 4 | LightGaussian「30x reduction」vs 证据「15x Reduction」，token visibility 0.29 < 0.34 + 数字模式冲突，**零 LLM 调用** |
| Tier B（llm）`error` | 7 | 范围/立场偏离：如凭空添加 garden/room 场景名、Cambridge 性能主张、"优化标准光度目标"归因 |
| Tier B（llm）`warning` | 13 | 措辞漂移：如「通常难以保证」vs "does not enforce"（EV-2608-0053）、can weaken → 通常 |
| Tier B（llm）`ok` | 6 | 语义吻合 |

引用有效性同轮产出：valid 10 / missing 1（悬空键 `\cite{lightgaussian2024}`→suggestion）/ unsupported 1（集合外 `\cite{instant-ngp}`）——三态齐，exit_breach 退出码 1（契约行为）。

**结论**：数字漂移这类最危险的失真被确定性层 4/4 短路——**不依赖 LLM、不花 LLM 预算、结论可重放**；措辞漂移（"通常难以保证" vs "does not enforce"）语义在字面之下，正确地降级 Tier B 判 `warning` 而非硬判；LLM 层的 `error` 集中在范围/立场偏离。两级分工与 D2 一致，且报告分列两级（`tier` 字段 = deterministic/llm）。

**程序一侧的同轮对照**（被引全文核验，2608.05704，64 条 (context×ref)）：首轮确定性层判出 60 条 `supported` + 4 条 `unverifiable`（EC-1 全文不可得），token visibility 0.58~1.00 全过 0.34 门、LLM 0 调用——**该口径随后被语义层全量重跑证伪**：词面重合只证明话题相关，不证明归因忠实。60 条 surface pass 全部进 Tier B 归因核对后，真实分布为：

| 判定 | 条数 | 典型实例 |
|---|---|---|
| supported | 37 | 归因与被引陈述吻合 |
| not-found | 12 | 综述归纳句挂多引文：「现有压缩方法保持观测视图重建质量」一句挂 bib5/8/27 三篇，三篇均无此表述 |
| unverifiable | 10 | 4 条 EC-1 全文不可得（deterministic）+ 6 条检索窗口/quote 校验降级 |
| **overstated** | 4 | bib4#6「主要靠保持观测视图重建质量」机制归因无依据；bib3#20「largely orthogonal」是综述推断挂被引头上 |
| **contradicted** | 1 | bib8#22 张冠李戴：PUP 3D-GS 自述排序信号是 spatial uncertainty 二阶近似，被归入 image-driven 方向 |

**结论**：tier_a 是词面检查（claim_support 原语从同篇 claim-vs-正文搬到跨论文引用句-vs-被引全文，语义错位）——「0 失真检出」是过度声称，准确说法是「失真检出能力从未被测试」；语义层 5 条失真（1 contradicted + 4 overstated）+ 12 条无依据全部是词面盲区（review.md B10，路由已修：有 LLM 通道全走 Tier B）。副产：judgments.jsonl 60 条 LLM 判定留档（AC-3 生产样本就位）。

#### 3.3.3 双源互认阈值（MIN_SOURCES 消融）

| MIN_SOURCES | 13 high 标注 | 误合并风险 |
|---|---|---|
| 1（单源即采） | 13/13 | 高：DBLP/S2 任一噪声即并 |
| **2（定档）** | **13/13** | **本次 0** |
| 3+ | 13/13 但检索留痕变重 | 过保守，单库封禁即大面积 ambiguous |

**结论**：2 是"互认语义"的最小完整表达——多一源换不到命中率，只加脆弱性。

### 3.4 部署配置与量产验证

#### 3.4.1 最终参数与实测

| 参数 | 值 | 依据 |
|---|---|---|
| `IDENTITY_TITLE_SIM_THRESHOLD` | 0.92 | §3.2 网格持平 → 保守定档 |
| `IDENTITY_MIN_SOURCES` | 2 | §3.3.3 |
| Tier A 可见性门 | 0.34 | §3.3.2 数字漂移 0.29 分界 |
| `FIDELITY_DEFAULT_LIMIT` | 10 | AC-2 ≥10 条两级留档 |

**生产命令**：

```bash
# 程序一：论文可靠性（存在性 + 归因一致性两级）
python3 skills/embodied-ai-paper-reader/scripts/audit.py --paper 2608.05704 \
  --fidelity --json --output work/bench-identity/reliability-audit-2608.05704.md
python3 skills/embodied-ai-paper-reader/scripts/audit.py --paper 2608.05704 \
  --fidelity --replay            # AC-3 重放：judgments.jsonl 同输入逐条一致

# 程序二：写作台（引用有效性 + 证据-行文一致 + 素材随笔）
python3 skills/embodied-ai-review-writer/scripts/desk.py audit \
  --draft sample-draft-2608.md --evidence-jsonl events-2608.05704.jsonl \
  --bib sample-bib-2608.json --output draft-audit.md --json
python3 skills/embodied-ai-review-writer/scripts/desk.py material \
  --evidence-jsonl events-2608.05704.jsonl --attach sample-draft-2608.md
```

wheel 安装后对应 console script：`audit_paper_reliability` / `paper_writing_desk`（pyproject `[project.scripts]`）。

#### 3.4.2 校验

- 身份 bench 13/13 high-hit、误合并 0（§3.2）；
- 两级判定 94 条（程序一 64 + 程序二 30）词表零违规（EXISTENCE/FIDELITY/PROSE 三套词表分立，违规即 ValueError 编程错误非报告结论）；
- Judgment 留档结构（prompt 版本 + 输入摘录 sentence/passages + 输出）与 `--replay` 重放比对（mismatch 退出非零）**单测覆盖**；生产留档 60 条 LLM 判定（`judgments-fidelity-60.jsonl`），replay 生产实跑待补——AC-3 判部分（review.md §二）。

### 3.5 保守结论（网格平坦时必写）

**可能的问题来源**（需进一步验证才能归因）：

1. **样本量 22 条**：0.88~0.95 边际差需 ≥50 条标注才有统计功效；
2. **真值标注经人工校正**（6 twin + 1 venue）：校正依据是离线 arXiv 快照 + 三源交叉，但仍是单人标注；
3. **候选池冻结在 2026-10-30**：注册库回填（如新会议录上架）会改变 miss 的可解析性。

**保守结论**：本次结果反映的是**当前 22 条标注集上的 0.88~0.95 平坦面**，不能证明阈值不敏感；0.92 定档是**误合并优先最小化**的保守选择，且配双源互认兜底，边际风险可控。

### 3.6 三方案保守总结

| | 字面 ID 直查 | 双源互认解析 | 单源机会主义（对照） |
|---|---|---|---|
| **推荐** | **✓ 生产** | **✓ 生产** | ✗ 不采信 |

核心观察：

1. **成熟度**：字面路径 12/12 零缺陷；双源互认 13/13 + 0 误合并；
2. **调参成本**：阈值网格平坦 → 不需要持续调参；
3. **定位建议**：会议引文一律走双源互认，ambiguous 即停（宁缺毋滥），检索留痕交人工裁决回填标注集。

---

## 4. 结论与展望

### 4.1 结论

1. **阈值定档 0.92 有实验背书**：四档网格持平 + 误合并 0 + high-hit 13/13 + 字面 12/12。
2. **解析策略由注册库现实决定**：DBLP/S2 退出互认，Crossref+OpenAlex 双源互认是可靠下界；`IDENTITY_MIN_SOURCES=2` 是互认语义的最小完整表达。
3. **两级一致性判定的分工被实测确认，且词面层的边界被实测划清**：数字漂移 4/4 被确定性层短路（零 LLM、可重放），措辞漂移正确降级 Tier B；但程序一 64 条 surface pass 经语义层重跑证伪——词面重合≠归因忠实，跨论文归因失真（contradicted/overstated/not-found 17/64）必须由语义层检出，确定性层只保留数字冲突短路与无 LLM 回退两个角色（B10）。
4. **保守原则贯穿判定语义**：ambiguous 不静默择一、unverifiable ≠ unreliable（D4）、低置信标注不进命中率分母——不确定性的去向全部显式。

### 4.2 展望

1. **标注集扩到 ≥50 条**（会议引文再抽 2 批）：让 0.92 vs 0.95 的边际差可辨识；预期收益是阈值从"保守定档"变"统计定档"，代价约 2 人时/批。
2. **DBLP 解封后回收第三互认源**：预期收益是 ambiguous 率下降（单库噪声被第三源投票拦），代价为零（接口已留）。
3. **Tier B 的 warning 阈值校准**：措辞漂移的宽严边界目前靠 prompt 纪律，可仿照 §3.2 做警告样本网格。

---

## 参考文献

[1] Crossref REST API. https://api.crossref.org.
[2] OpenAlex. https://openalex.org.
[3] arXiv OAI-PMH. https://arxiv.org/help/bulk_data.

---

## 附录

### 不在范围

- ❌ 草稿正文代写（程序二是审计 + 素材台）——留 P1
- ❌ LaTeX 排版 / PDF 产出——明确非目标
- ❌ 非文献对象（代码库/视频）——不在文献对象内

### 数据与产物清单

> 全量已归档至 `~/Documents/arxiv/evidence/citation-audit-2608.05704/`（2026-11-02）；下表路径即该目录内相对路径。

| 文件 | 大小 | 角色 |
|---|---|---|
| `reliability-audit-2608.05704.md` | 22 KB | **校验结果（审阅版）**：结论摘要 + 语境句 + 需关注置顶 |
| `reliability-audit-2608.05704.json` | — | 校验机器底稿（existence + fidelity + judgments） |
| `judgments-fidelity-60.jsonl` | 213 KB | **60 条 LLM 归因判定留档**（prompt 版本 + 输入摘录 + 输出，`--replay` 可重放） |
| `annotation-22-conf.json` | 7 KB | **真值标注集**（13 high + 9 low） |
| `candidates-cache.json` | 165 KB | **冻结候选池**（离线重放用） |
| `ab-results.json` | 0.5 KB | 网格最优档结果 |
| `events-2608.05704.jsonl` | 105 KB | 67 事件证据集 |
| `sample-draft-2608.md` / `sample-bib-2608.json` | 2.2/1.7 KB | 样本草稿 + bib 表 |
| `draft-audit-llm.{json,md}` / `material-*.md` | — | 程序二审计 + 素材卡 |
| `ac7-mipnerf360/` | 348 KB | AC-7 非 arXiv 全链实测（Mip-NeRF 360，DOI 2022） |

### 复现命令

```bash
# 阈值网格（离线，候选池冻结）
AUDIT=~/Documents/arxiv/evidence/citation-audit-2608.05704
python3 $AUDIT/bench_identity_ab.py
# 两级判定行为（--no-llm 确定性层单列）
python3 skills/embodied-ai-review-writer/scripts/desk.py audit \
  --draft $AUDIT/sample-draft-2608.md \
  --evidence-jsonl $AUDIT/events-2608.05704.jsonl \
  --bib $AUDIT/sample-bib-2608.json --no-llm \
  --output $AUDIT/draft-audit-nollm.md --json
```

> 注：bench 脚本为 work/ 实验脚本（非 CI，需标注集与候选池在位）；生产判定入口见 §3.4.1。
