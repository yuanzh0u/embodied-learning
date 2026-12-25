# embodied-learning 证据系统扩展 — Feature Specification

> 状态：草案 | 创建于 2026-10-30 | 负责：Jimmy | spec 目录：`specs/001-evidence-apps`
> 读者：评审者 / 三个月后的自己。**只写"做什么、为什么、边界在哪"**——不写代码、不写文件清单、不写实施步骤（那些在 [plan.md](plan.md)）。
> 一篇合格的 spec 应能在 10 分钟内读完并做出"做 / 不做 / 改方向"的判断。

## 背景

证据系统（ADR 0002 的 evidence layer + 三技能流水线）今天是**单向的**：单篇论文提取证据事件（`claim_support` 出处审计 → `evidence_projection` 投影），多事件合成综述成稿，再用 `audit-citations` 防幻觉。这条链的审计对象是**自己写的综述**——它保护"综述没编造"，但回答不了三个越来越常被问到的问题：

1. **归因一致性是空白**。`claim_support.audit` 自述 "verifies provenance integrity, not semantic entailment"——它核验 quote 真在被读论文里，不核验"论文 A 说论文 B 表述 X"时 B 是否真这么说。值得注意的是，语义核对至今只是 paper note 里一条 verification rationale 记录，没有机械判定。
2. **文献身份被 arXiv 硬编码**。测试论文 2608.05704 的 34 条引文里只有 12 条带显式 arXiv ID，其余 22 条是 CVPR/ECCV/NeurIPS 会议论文。值得注意的是，**会议引文通常存在 arXiv 预印本孪生**，但引用必须落在发表版（会议/期刊）上——因此需要身份核验：数据库查询比对（arXiv ↔ DBLP ↔ Semantic Scholar ↔ CVF），把 bib 条目对齐到"发表版身份 + 预印本孪生"，而不是二选一。它们今天既进不了深读链（paper note 校验要求 `paper.arxiv_id`），也不在引用覆盖门内（`audit-citations` 的覆盖检查只认 `arxiv.org/abs` 链接）。pool 层已有 `arxiv-<id>` / `doi-<doi>` 双身份雏形，**身份机制在、链路没接**。
3. **没有真实论文写作面**。现有引用契约是 `[事件 ID](evidence-appendix.md#anchor)` 链接，对真实学术草稿（`\cite{key}`、`[1]`、作者年份）完全不适用；证据事件也不能像写作素材（随笔）一样检索、组合、挂接到自己的行文上。

为什么现在做：原料已经齐备——extraction 早已产出 `references[]` / `citation_contexts[]` / `reference_hints[]`（2608.05704 实测 34/34 条引文都有引用语境），却没有任何消费者做核验。**证据系统缺的不是数据，是两个消费端**：对外审别人论文的引文可靠性，对内审自己草稿的引用有效性。补上这两个消费端，证据系统就从"综述流水线的内部产物"变成"论文级可信度基础设施"。

```
现状：extraction → 证据事件 → 综述成稿 → audit-citations → ✗（止步综述 / 止步 provenance / 止步 arXiv）
目标：extraction → 证据事件 ┬→ 综述成稿 → audit-citations（契约不变）
                          ├→ 对外论文 → 可靠性审计（存在性 + 归因一致性）
                          └→ 对内草稿 → 写作台（引用审计 + 证据-行文一致 + 素材随笔）
```

## 目标与非目标

### 目标（P0）

1. **论文可靠性校验（程序一）**：对一篇给定论文（arXiv ID / 本地 PDF / DOI）核验其参考文献的**存在性**与**归因一致性**，逐条产出 verdict + 机器可读留档；对 2608.05704 全部 34 条引文完成存在性判定，对 ≥10 条引用语境完成一致性核验。
2. **真实论文写作辅助（程序二）**：对 Markdown / LaTeX 草稿核验每个学术引用的**有效性**与**证据-行文一致性**；证据事件可作为写作素材（随笔卡）检索并挂接到草稿段落。
3. **文献对象扩展**：文献身份泛化到 arXiv 之外（DOI 会议论文、本地 PDF），非 arXiv 文献能走完 pool → 深读 → 证据事件全链。
4. **判定可重放**：一切 LLM 判定附输入摘录与 prompt 版本，同输入重放结论一致；确定性预筛结果独立成档。
5. **两个入口可安装调用**：两个程序注册进 pyproject console scripts，wheel 安装后 `--help` 可用，遵守 ADR 0005 边界（库无 CLI / prompt / 策略常量）。

### 非目标（明确不做）

- **不做自动代写正文**：程序二是审计 + 素材台，不是论文生成器；段落代写留 P1。
- **不改综述流水线与 audit-citations 契约**：event-ID 链接契约、finalize/check-bundle 门、settled 产物全部保持只读。
- **不做排版**：不编译 LaTeX、不产出 PDF/Word 成品。
- **不做非文献对象**：代码库、视频不在文献对象内（数据集引文按"存在性"单列判定，不做归因）。
- **不迁移旧 run**：既有 evidence/ 产物不回写；schema 新字段一律可选、旧字段逐位不变。

### 中期方向（P1，可选）

- 素材拼接式段落草稿；Word 草稿载体；引文网络视图（自引/共被引）；一致性判定阈值的 A/B 校准。

## 数据事实（已验证）

### 2608.05704 实测（2026-10-30，`~/Documents/arxiv/pool/arxiv-2608.05704/`）

| 量 | 数值 |
|---|---|
| 参考文献 `references[]` | 34 |
| 带显式 arXiv ID | 12 |
| 会议论文（无 arXiv ID） | 22 |
| 引用语境 `citation_contexts[]` | 45 |
| 语境带已解析 arXiv ID | 25 |
| 被引条目有语境覆盖 | 34 / 34 |

**解读**：引文存在性核验的主战场是非 arXiv 引文——12 条显式 arXiv 引文可直查，22 条会议引文必须走标题/作者解析（Semantic Scholar 已有检索通道）。归因一致性核验的候选语境充足（25 条带已解析 ID 的语境）。

### 现有机制边界（源码调查，2026-10-30）

| 机制 | 边界 |
|---|---|
| `knowledge/claim_support.py` | provenance 审计（locator 解析 + quote 归一匹配 + 量化 token 门槛），自述 "not semantic entailment" |
| `wiki/run/citations.py` | 覆盖检查只认 `arxiv.org/abs` 链接；非 arXiv 引用从不进覆盖门 |
| `knowledge/paper_note.py` | `paper.arxiv_id is required` —— 非 arXiv 文献进不了深读/投影 |
| `knowledge/pool.py` | 已有 `arxiv-<id>` / `doi-<quoted>` 双身份（`paper_identity`），身份雏形在、链路未接 |
| `fetch/html.py`、`fetch/pdf.py` | 已产出 `references[]`/`citation_contexts[]`/`reference_hints[]`，无核验消费者；PDF 路径的 reference hints 只认 arXiv ID |

**结论**：核验机制可复用（claim_support 的定位/匹配原语），空白在消费端与身份层——**不是重写证据系统，是给它加两个出口**。

## 方案概览

> **核心约束一句话：两个程序只消费既有证据机制、不改综述契约；一致性判定必须"确定性预筛 + LLM"两级，单靠 LLM 禁止。**

```
┌─ 文献身份层 ──── (id_type, key)：arxiv / doi / local-pdf；发表版引用 + 预印本孪生（数据库比对对齐）
├─ 引文核验核 ──── 存在性解析 + 归因一致性（两级判定），两个程序共用
├─ 程序一 audit_paper_reliability ── 对外：审别人的论文（参考文献表 + 引用语境）
└─ 程序二 paper_writing_desk ────── 对内：审自己的草稿（学术引用 + 证据素材随笔）
```

**核心判断**：两个应用是同一枚硬币的两面——都在核验"一段行文对一篇文献的归因是否成立"；差别只在**方向**（审别人 vs 审自己）与**载体**（论文参考文献表 vs 草稿引用）。因此共享一个引文核验核，分成两个 console 入口——**不合并成一个"万能审计器"**，方向不同的报告语义和退出码契约会互相污染。

| | 现有 audit-citations | 程序一 可靠性校验 | 程序二 写作台 |
|---|---|---|---|
| 审计对象 | 综述成稿 | 外部论文 | 自己的草稿 |
| 引用形态 | 事件 ID 链接 | 参考文献表 + 引用语境 | `\cite{key}` / `[1]` / 作者年份 |
| 核验内容 | 锚点/集合/覆盖/漂移 | 存在性 + 归因一致性 | 有效性 + 证据-行文一致 |
| 文献范围 | arXiv 链接 | arXiv + DOI + 会议论文 | 证据库 + 可解析文献 |
| 产物 | 退出码 | 逐条 verdict 报告 | 逐条判定 + 素材挂接报告 |

关键取舍用 **D1~Dn** 标签点名，全文与 plan.md 共用该编号：

- **D1：文献身份泛化为 `(id_type, key)`，且"引用身份"与"抓取身份"分离**——arXiv 只是 id_type 之一；引文引用以**发表版**为准（会议/期刊），arXiv 是同一工作的预印本孪生，经数据库查询比对（arXiv ↔ DBLP ↔ Semantic Scholar ↔ CVF）对齐，二者互相指认而非二选一。抓取全文优先 arXiv，其次 openaccess.thecvf.com，再次出版商页/本地 PDF。旧 run 不迁移，新字段可选。
- **D2：引文核验核两级判定**——确定性预筛（复用 claim_support 的 locator/quote/量化 token 原语）+ LLM 语义判定；任何 verdict 不得只由 LLM 产生。
- **D3：fidelity 词表独立固定**——`supported / overstated / contradicted / not-found / unverifiable`，与 stance（support/limit/conditional/gap）、confidence（direct/citation-supported/inference）是三套语义，**不合并、不复用**。
- **D4：unverifiable ≠ unreliable**——被引论文取不到全文（paywall/撤稿）判 unverifiable 单列，不进"不可靠"统计的分子。
- **D5：素材（随笔）只派生自已核验证据**——素材卡必须回指 event_id/locator；素材是证据的视图，不是新证据来源。
- **D6：入口守 ADR 0005**——两个新 console script 是薄 dispatcher；prompt 措辞只进 harness/prompt.py，阈值/配额只进 config.py；程序命名（本 spec 暂用 `audit_paper_reliability` / `paper_writing_desk`）可在 plan 定稿。

## 验收标准

- [ ] **AC-1 引文存在性全覆盖**：对 2608.05704 的 34/34 条参考文献各产出一条判定（`resolved-arxiv` / `resolved-doi` / `resolved-title` / `ambiguous` / `unresolved`），显式 arXiv ID 的 12 条 100% resolved；会议条目经数据库比对给出**发表版身份 + 预印本孪生**（互认才记 resolved，否则 ambiguous）；unresolved/ambiguous 必附检索留痕（查询与候选）。
- [ ] **AC-2 归因一致性两级判定**：对 ≥10 条引用语境产出 verdict ∈ D3 词表，每条附被引论文内定位（section + quote）或 unverifiable 理由；确定性预筛与 LLM 判定分列入档。
- [ ] **AC-3 判定可重放**：每条 LLM 判定留档含 prompt 版本、输入摘录、输出；同输入重跑 verdict 逐条一致。
- [ ] **AC-4 草稿引用有效性**：含 ≥10 个学术引用的草稿逐条判定 `valid` / `missing` / `unsupported`；出现 missing/unsupported 时退出码非零。
- [ ] **AC-5 证据-行文一致**：草稿中挂证据的句子与事件 claim 对比，数字/范围/立场偏离报 error，措辞漂移报 warning；2608.05704 主题样本草稿人工复核通过。
- [ ] **AC-6 素材随笔**：证据事件可按主题/论文/立场检索成素材卡并挂接到草稿段落，挂接关系进报告；每张素材卡回指 event_id + locator。
- [ ] **AC-7 非 arXiv 文献全链**：一篇无 arXiv ID 的 DOI 会议论文走完 pool → 深读 → 证据事件；事件主键不再依赖 arxiv_id；旧事件字段逐位兼容。
- [ ] **AC-8 契约守恒**：`make test` 全绿；新库模块零 argparse/`main`/prompt 文本/策略常量（grep 可查）；`audit-citations` 对旧 run 的判定逐位不变。
- [ ] **AC-9 安装可调用**：pyproject `[project.scripts]` 注册两个新入口，wheel 安装后 `--help` 可用；两程序各有 stdlib unittest 套件（网络 mock）并纳入 `make test`。

## 边界情况

### EC-1：被引论文不可获取

- 场景：paywall、撤稿、无公开全文。
- 期望行为：该引文一致性判 `unverifiable`（附原因），存在性判定照常产出；报告单列 unverifiable，不计入"不可靠"（触发 D4）。

### EC-2：引文身份歧义

- 场景：同名论文、多版本（v1/v2）、标题近似多个候选。
- 期望行为：判 `ambiguous` 并列出候选（含来源），不静默择一；不进 resolved 统计。

### EC-3：被引内容无法定位

- 场景：综述式引用、一处引文对应被引论文多段内容。
- 期望行为：不判 `not-found`，记 `unverifiable`（定位失败）并给出检索过的 top-k 段落。

### EC-4：草稿引用键悬空

- 场景：`\cite{key}` 无对应 bib 条目，且不在证据库。
- 期望行为：判 `missing`，退出码非零（触发 AC-4），报告给出最近候选。

### EC-5：素材检索无命中

- 场景：证据库为空，或按主题/立场检索无素材。
- 期望行为：写作台降级为纯审计；素材区明示"无可用素材"，不生成、不凑数（触发 D5）。

### EC-6：出站限流

- 场景：批量解析被引论文时触发 arXiv/S2 限流。
- 期望行为：走既有机器级限流闸门与断点续跑；失败引文标 `unverifiable(网络)` 而非跳过留空，重跑后收敛。

## 设计约束与取舍

1. **两级判定是硬约束（D2）**：确定性预筛能判则判（quote 归一匹配、量化 token 门槛），LLM 只补语义层；报告必须分列两级结果，禁止"LLM 一锤定音"。
2. **发表版优先，预印本只作抓取源（D1）**：引用与报告中的文献身份是会议/期刊发表版；arXiv 孪生仅用于抓全文和存在性兜底，二者必须经数据库比对互认后才可合并统计，禁止把 arXiv 预印本直接当引用身份。
3. **词表纪律（D3）**：fidelity 与 stance、confidence 是三套语义，**不合并、不复用**；跨表组合（如事件 stance × 引文 verdict）只在报告层呈现。
4. **素材即证据视图（D5）**："随笔"是已核验证据的检索与组合形态，不是旁路素材池——任何进草稿的素材必须能回溯到 event_id + locator。
5. **引用有效性 ≠ 归因一致性**：前者查"引文是否存在"（程序一的存在性 + 程序二的 missing），后者查"表述是否一致"（程序一的一致性 + 程序二的证据-行文对比）；两者都过才叫可靠引用，**不互相替代**。
6. **旧产物只读**：settled run、event schema 既有字段、audit-citations 契约逐位不变；扩展只能加可选字段（D1）。
7. **命名澄清**：程序一是"审计"（只读出报告），程序二是"工作台"（审计 + 素材服务）；程序二不代写正文（非目标），避免与 review-writer 的综述成稿职责混淆。

## 测试数据和指标

| 数据 | 用途 | 规模 |
|---|---|---|
| 2608.05704（G²ARD-GS，已在本地 pool） | 程序一验收 | 34 引文 / 45 语境（12 arXiv + 22 会议） |
| 其 ≥10 条带已解析 ID 的引用语境 | AC-2 一致性子集 | ≥10 |
| 2608.05704 主题自写草稿（含 ≥10 引用） | 程序二验收 | 1 份，句子级人工复核 |
| 一篇 DOI-only 会议论文 | AC-7 非 arXiv 全链 | 1 篇 |

量化判据：存在性判定覆盖 34/34；显式 arXiv ID 解析 12/12；会议论文标题解析成功率 ≥ 80%（ambiguous/unresolved 计入分母）；LLM 判定重放一致率 100%（AC-3）；草稿 missing/unsupported 在人工标注样本上零漏报。

## 风险与开放问题

- **被引内容定位难**：引文常指向被引论文的某个方法/结论而非字面段落。缓解：以引用语境的 claim 为查询在被引全文检索 top-k 段落作核验面；定位失败按 EC-3 处理，不硬判。
- **标题解析误匹配**：系列工作标题近似易错配。缓解：作者 + 年份 + 标题相似度三元组阈值，跨库（DBLP/S2/arXiv/CVF）互认才算 resolved，低于阈值判 ambiguous（宁缺毋滥）。
- **LLM 判定幻觉**：verdict 可能配不存在的 quote。缓解：D2 两级 + quote 必须能在被引全文命中（复用归一匹配）；命中失败降级 unverifiable。
- **批量获取成本**：34 条引文 × 被引全文。缓解：存在性默认走轻量元数据解析；一致性核验按需批量，配额入 config.py（D6）。
- **开放问题（不在本 spec 拍板）**：两个程序的最终命名；Word/docx 草稿载体（P1）；一致性批量配额默认值；unverifiable 是否计入"可靠度"分母的对外口径。

## 后续文档

- 实现级设计（目录、接口、任务分解）→ [plan.md](plan.md)
- 一致性判定阈值与解析策略对比 → [report.md](report.md)（实验型）
- 实施与复盘 → [review.md](review.md)
