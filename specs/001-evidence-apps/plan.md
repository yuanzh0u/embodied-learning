# embodied-learning 证据系统扩展 — 实施计划

> 状态：草案 | 创建于 2026-10-30 | 负责：Jimmy
> 上游：[spec.md](spec.md)。**本文是执行清单**：只写"怎么落、按什么顺序、怎么验"——不写背景叙事、不写动机（那些在 spec）。
> 读者：执行中的自己。每一步应能直接照做，并有明确的完成判据。

## 0. spec 对账

| spec 要求 | 落点 |
|---|---|
| 目标 1 程序一（存在性 + 归因一致性） | §4.2（citation_verify）+ §4.3（dispatcher） |
| 目标 2 程序二（草稿审计 + 素材随笔） | §4.4（writing_desk）+ §4.5（dispatcher） |
| 目标 3 文献对象扩展（D1 身份泛化） | §4.1（paper_identity）+ §4.6（note/projection 链路） |
| 目标 4 判定可重放（AC-3） | §4.2.3（judgment record + replay） |
| 目标 5 两入口 pyproject（AC-9） | §3 + §9 阶段 6 |
| AC-1 存在性全覆盖 34/34 | §9 阶段 3.3 |
| AC-2 一致性两级判定 ≥10 语境 | §4.2.2 + §9 阶段 3.4 |
| AC-3 判定可重放 | §4.2.3 + §9 阶段 3.4 |
| AC-4/5/6 草稿有效性/一致性/素材 | §4.4 + §9 阶段 5 |
| AC-7 非 arXiv 全链 | §4.6 + §9 阶段 4 |
| AC-8 契约守恒 | §5（不改清单）+ §9 阶段 6.3 |
| EC-1~6 | §5 逐行挂接 |
| D1 发表版引用 + 预印本孪生 + 抓取优先级 | §1（P-D3/P-D4/P-D5） |
| D2 两级判定 | §4.2.2 |
| D3 fidelity 词表独立 | §4.2.1 |
| D4 unverifiable ≠ unreliable | §5 EC-1 + §4.2.2 |
| D5 素材回指 event_id/locator | §4.4.3 |
| D6 ADR 0005 边界 | §3（dispatcher 薄壳）+ §6 |

术语：**发表版** = 会议/期刊正式出版记录（DBLP venue 记录为权威），引用与报告的文献身份；**预印本孪生** = 同一工作的 arXiv 版本（记 `preprint_id`），只作抓取源与存在性兜底；**引用语境** = extraction 的 `citation_contexts[]` 一条（句子 + bib_keys）；**素材卡** = 证据事件的写作视图（claim + quote + locator + event_id 回指）。

## 1. 拍板的决定

> **[as-built 修订 2026-10-31]** 本节 P-D3（互认对 DBLP+S2+arXiv）与 plan 层互认阈值默认（作者重叠 ≥0.6 且年份 ±1）**已被实验证伪并修订**：互认对定稿 Crossref+OpenAlex，判据定稿 title ≥0.92 ∧ year 精确 ∧ twin 精确 ∧ venue 缩写一致 + 双源互认。见 §11 被证伪设计 1/2，原文保留如下。

| # | 决定 | 内容 | 理由 |
|---|------|------|------|
| P-D1 | 程序命名 | `audit_paper_reliability` / `paper_writing_desk`（spec D6 授权 plan 定稿） | 对外审计 / 对内工作台语义对齐 spec 的两方向 |
| P-D2 | dispatcher 形态 | 两个新薄 dispatcher 文件（reader 域 `audit.py`、writer 域 `desk.py`），不挤进已 350+ 行的 read.py/write.py | ADR 0004 按域分 dispatcher；console script = `*_main()` 薄壳，与 `quick_read_main` 同构 |
| P-D3 | 身份核验数据源 | DBLP（发表版权威）+ Semantic Scholar（externalIds 互认）+ arXiv（孪生确认）；CVF 经 ee/openAccessPdf 链接到达，不单独建库 | 用户拍板"要做身份核验，数据库查询比对"；≥2 源互认才算 resolved |
| P-D4 | 被引全文抓取优先级 | arXiv → openaccess.thecvf.com → 其他 OA（S2 openAccessPdf）→ unverifiable | 用户拍板"优先arxiv抓取论文，其次openaccess.thecvf.com" |
| P-D5 | 引用身份规则 | 报告/引用一律记发表版；预印本孪生只记 `preprint_id` 字段用于抓取；二者经比对互认后才合并统计 | 用户拍板"引用要引用会议或者期刊"；spec D1/D2 落地 |
| P-D6 | 确定性预筛指标 | 复用 claim_support 的 `normalize`/`meaningful_tokens`/`table_surface` 数字可见性门（≥1/3 token 可见） | spec D2"复用归一匹配"；零新增匹配逻辑 |
| P-D7 | LLM 调度 | 一律走 `harness/claude.py` 的 `complete()`；prompt builder 落 `harness/prompt.py` | ADR 0005 + 记忆 harness-claude-binding（禁旁路 spawn） |
| P-D8 | 出站网络 | 一律 `ratelimit.gated_urlopen`，新 group：`dblp` / `cvf` | 记忆 machine-ratelimit-gate（禁裸 urlopen/curl） |
| P-D9 | 草稿载体 | Markdown + LaTeX（`\cite`/`\citep`/`[n]`/作者年份/Markdown 链接）；Word 不做 | spec 非目标已排除排版；Word 留 P1 |
| P-D10 | 程序二形态 | 单 console script 两个子命令：`audit`（草稿审计）+ `material`（素材检索/挂接） | 素材随笔与草稿审计共享证据加载，一入口两子命令即可 |

已拍板：P-D1~P-D10（P-D3/P-D4/P-D5 为用户 2026-10-30 原话拍板；其余承接 spec D1~D6）。
plan 层默认值，可推翻：数据库互认阈值（标题相似 ≥0.92 且作者重叠 ≥0.6 且年份 ±1，§4.1）；素材检索默认 limit 20。
不在本 plan 拍板：→ §10。

## 2. 现状盘点（已验证）

| 事实 | 依据 |
|---|---|
| extraction 已产 `references[]`（bib 条目 + 尝试解析 arxiv_id）、`citation_contexts[]`（句子 + bib_keys + arxiv_ids） | `fetch/html.py:565-601`；2608.05704 实测 34 refs / 45 ctx |
| bib 条目 arxiv_id 只从条目字面正则抓取，会议条目（无 arXiv 字样）恒为空 | `fetch/html.py:585-601`（`resolve_bib_arxiv_ids`）；实测 22/34 为空 |
| PDF 路径 reference_hints 只认 arXiv ID | `fetch/pdf.py:266-285` |
| claim_support 提供可复用归一/匹配原语（normalize、meaningful_tokens、table_surface、数字可见性门 ≥0.34） | `knowledge/claim_support.py:50-64,167-191,291-306` |
| paper note 强制 `paper.arxiv_id`，非 arXiv 文献进不了深读/投影 | `knowledge/paper_note.py:91-92` |
| projection 要求 audit.paper_id == paper.arxiv_id，事件 paper 携 `arxiv_id` | `knowledge/evidence_projection.py:69,92` |
| pool 已支持 `arxiv-<id>` / `doi-<quoted>` 双键 | `knowledge/pool.py:54-73`（`paper_identity`） |
| audit-citations 覆盖检查只认 `arxiv.org/abs` 链接 | `wiki/run/citations.py:28`（`ARXIV_LINK_RE`） |
| fetch 链路 tier 顺序可插（html/tex/pdf），但源只有 arXiv | `fetch/chain.py:403-413` |
| S2 搜索客户端已有（graph/v1 paper/search + 本地缓存），可复用字段拉取 | `search/semantic_scholar.py:36,123-163` |
| ratelimit 闸门支持 group 分组，新增出站源要登记 group | `ratelimit.py:240`（`gated_urlopen`） |
| 每个 skill 脚本配 `tests/` 单测（importlib 加载），Makefile TEST_SUITES 已含 4 个测试目录 | `Makefile:7-11`；`skills/*/tests/` |
| harness 提供 `complete()` 一次性 LLM 调用 + 对话归档 | `harness/claude.py:468` |

**结论**：核验原语（claim_support）、检索客户端（S2/arXiv）、网络闸门（ratelimit）、LLM 通道（harness）全部现成；新增的是身份层、核验编排、两个 dispatcher 与身份链路的去 arXiv 化。

## 3. 文件改动汇总

```
新增：
  embodied_learning/knowledge/paper_identity.py   # 文献身份层：bib 条目 → 发表版 + 预印本孪生，跨库比对
  embodied_learning/knowledge/citation_verify.py  # 引文核验核：存在性 verdict + 两级归因一致性（程序一/二共用）
  embodied_learning/writer/writing_desk.py        # 程序二业务：草稿引用解析、证据-行文审计、素材卡
  skills/embodied-ai-paper-reader/scripts/audit.py    # dispatcher：audit_paper_reliability（薄壳）
  skills/embodied-ai-review-writer/scripts/desk.py    # dispatcher：paper_writing_desk（薄壳）
  tests/test_paper_identity.py                    # 覆盖：解析/互认/歧义/缓存（网络全 mock）
  tests/test_citation_verify.py                   # 覆盖：verdict 词表/预筛/降级/重放
  tests/test_writing_desk.py                      # 覆盖：草稿引用抽取/EC-4/素材回指
  skills/embodied-ai-paper-reader/tests/test_audit_reliability.py   # dispatcher 契约
  skills/embodied-ai-review-writer/tests/test_desk.py               # dispatcher 契约
修改：
  embodied_learning/config.py          # 加旋钮：互认阈值、抓取优先级表、批量配额、超时
  embodied_learning/harness/prompt.py  # 加 fidelity/一致性判定 prompt builder（唯一措辞出处）
  embodied_learning/knowledge/paper_note.py        # paper 身份去 arXiv 强制（identity 或 arxiv_id 二选一）
  embodied_learning/knowledge/evidence_projection.py  # 事件 paper 加 identity/preprint_id（可选字段）
  pyproject.toml                       # [project.scripts] 两条 + packages 映射已覆盖新脚本
不改：
  embodied_learning/wiki/run/citations.py   # audit-citations 契约只读（AC-8）
  scripts/run.py / wiki.py                  # 综述流水线入口不动
  evidence/、knowledge/ 既有产物             # 旧 run 逐位不动
```

> **命名澄清**：`citation_verify.py`（引文核验核，knowledge/）≠ `wiki/run/citations.py`（综述成稿审计，只读）——两者名字近似但方向相反：前者审"引用与被引论文是否一致"，后者审"成稿与证据集是否一致"，不合并。`desk.py` 的 `material` 子命令产素材卡**视图**，不写新证据（D5）。

## 4. 详细设计

### 4.1 `knowledge/paper_identity.py` — 文献身份层

```python
@dataclass(frozen=True)
class PaperIdentity:
    id_type: str          # "arxiv" | "doi" | "dblp" | "unresolved"
    key: str              # 规范键：2608.05704 / 10.1109/CVPR... / conf/cvpr/BarronMSVH22
    title: str            # 规范标题（发表版）
    authors: tuple[str, ...]   # 发表版作者序列
    venue: str            # "CVPR 2022" / "NeurIPS 2024"（发表版出处，引用身份）
    year: str             # "2022"
    preprint_id: str      # arXiv 孪生 ID；无孪生记 ""（宽进）
    doi: str              # 解析不出记 ""
    sources: tuple[str, ...]   # 互认的数据源名单：("dblp", "s2", "arxiv")
    resolution: str       # "resolved" | "ambiguous" | "unresolved"
    candidates: tuple[dict, ...]  # ambiguous/unresolved 时的候选 + 检索留痕（AC-1）
```

- **解析入口** `resolve_reference(ref: dict, cache: dict) -> PaperIdentity`：输入一条 extraction `references[]` 条目（`{id, text, arxiv_id}`）。
- **互认规则（默认值，可推翻）**：候选生成走三源并查——条目字面 arxiv_id（直接查 arXiv API 确认孪生）、DBLP `search/publ/api`（发表版权威）、S2 `paper/search`（externalIds 互认）。候选两两比对：标题归一相似 ≥0.92 且作者集合重叠 ≥0.6 且年份差 ≤1 → 互认为同一工作；≥2 源互认 → `resolved`，发表版取 DBLP 记录（无 DBLP 取 S2 venue），`preprint_id` 取互认的 arXiv ID；仅 1 源或比对失败 → `ambiguous`（记 candidates）；零候选 → `unresolved`（记查询串）。
- **抓取偏好解析** `fetch_plan(identity) -> list[str]`：按 P-D4 输出 URL 梯队 `["arxiv:<preprint_id>", "cvf:<ee_url>", "oa:<openAccessPdf>"]`，供 citation_verify 取全文；空梯队 → unverifiable(EC-1)。
- **缓存**：`work/identity-cache.json`（key = 归一化 ref 文本 hash），只缓存 resolved/ambiguous 的完整记录；`--no-cache` 强制重查。缓存属 run 本地 scratch，不入 KB。
- 设计纪律：DBLP/S2/arXiv 三客户端全部经 `ratelimit.gated_urlopen`（P-D8，group=`dblp`/`s2`/`arxiv`），重试走 `search/http.py` 的 `is_retryable`/`retry_wait_seconds`；单条查询失败不抛，落 `resolution="unresolved"` + candidates 记失败原因（EC-6）。

### 4.2 `knowledge/citation_verify.py` — 引文核验核（两程序共用）

#### 4.2.1 verdict 词表（D3，三套语义不合并）

```python
EXISTENCE_VERDICTS = ("resolved-arxiv", "resolved-doi", "resolved-title", "ambiguous", "unresolved")
FIDELITY_VERDICTS = ("supported", "overstated", "contradicted", "not-found", "unverifiable")
```

存在性 verdict 由 identity.resolution 映射（resolved → 按 id_type 落 resolved-*，交叉源命中记 resolved-title）；fidelity verdict 只由 §4.2.2 两级核验产出。**词表进 `config.py`，禁止散落字符串**。

#### 4.2.2 两级归因一致性（D2）

```python
@dataclass
class FidelityResult:
    context_id: str       # "<ref_id>#<ctx_index>"，引用语境锚
    verdict: str          # FIDELITY_VERDICTS 之一
    tier: str             # "deterministic" | "llm"
    quote: str            # 判定依据在被引论文中的原句；查无记 ""
    locator: str          # 被引论文章节定位；查无记 ""
    rationale: str
    judgment: dict        # 重放记录（见 4.2.3）
```

- **Tier A 确定性预筛**：以引用语境句的 claim tokens 为查询，在被引论文全文（按 P-D4 抓取）做 section 检索取 top-k 段落；复用 `claim_support.normalize`/`meaningful_tokens`/`table_surface` 做可见性门——语境句的数字/实体 token ≥1/3 在被引文可见且无数字冲突 → `supported(tier=deterministic)`；数字明确冲突（同 metric 异值）→ `contradicted(tier=deterministic)`；其余不判，交 Tier B。
- **Tier B LLM 判定**：`harness.claude.complete()` + `harness/prompt.py` 新增 `fidelity_judgment_prompt()`（输入：语境句 + top-k 段落 + 词表说明）；输出 JSON `{verdict, quote, rationale}`。**quote 必须过归一匹配命中被引全文**，命中失败降级 `unverifiable`（spec 风险"LLM 判定幻觉"的硬约束）。
- 报告分列两级结果（spec 设计约束 1）；全文抓取失败 → `unverifiable` + 原因（EC-1/D4），定位失败给 top-k 段落（EC-3）。

#### 4.2.3 judgment record 与重放（AC-3）

```python
@dataclass
class Judgment:
    prompt_version: str   # harness/prompt.py 内版本常量，改措辞必须升版
    input_digest: str     # sha256(语境句 + 段落 + 词表)
    output: dict          # verdict/quote/rationale 原样
    replayed: bool        # --replay 跑过且逐条一致记 True
```

- 每条 LLM 判定落 `judgments.jsonl`（run 本地）；`--replay` 重跑同 input_digest 的全部判定并逐条 diff verdict，写回 `replayed` 字段；不一致即整报告退出非零（AC-3"逐条一致"）。
- 对话归档由 harness 自动落 `~/.claude/projects/embodied-learning-work/`（P-D7），不另建归档。

### 4.3 dispatcher `audit.py` — `audit_paper_reliability`

`run(args) -> int` 在 `citation_verify.py`；dispatcher 只持 flag 表（ADR 0005）。

| flag | 语义 |
|---|---|
| `--paper` | arXiv ID / DOI / pool 目录名 / 本地 extraction.json 路径 |
| `--pool-root` | 默认 `~/Documents/arxiv/pool` |
| `--fidelity` / `--fidelity-limit N` | 开一致性核验；配额默认 10（config 旋钮） |
| `--output report.md` / `--json` | 人读报告 / 机器留档（含全部 Judgment） |
| `--replay` / `--no-cache` | 重放判定 / 绕过 identity 缓存 |

流程：加载 extraction（pool 命中直接用；否则按 fetch 链抓一次）→ 逐 `references[]` 走 resolve_reference → 存在性 verdict 表 →（`--fidelity`）对带 arxiv_ids/identity 的引用语境逐条两级核验 → 报告。**退出码**：存在性有 unresolved/ambiguous 或一致性有 contradicted → 1（审计器语义，仅报告，不改任何输入文件）。

### 4.4 `writer/writing_desk.py` — 程序二业务

#### 4.4.1 草稿引用抽取（P-D9）

```python
@dataclass
class DraftCitation:
    raw: str              # \cite{key} / [3] / (Zhang et al., 2026) / 链接
    form: str             # "latex-key" | "numeric" | "author-year" | "url"
    key: str              # 归一引用键；解析不出记 ""
    span: tuple[int,int]  # 草稿字符区间，供报告定位
    sentence: str         # 所在句（行文一致性核验单元）
```

正则覆盖 `\cite{}`/`\citep{}`/`\[n\]`/作者年份/`arxiv.org/abs` 与 doi.org 链接；`[n]` 与 author-year 需草稿 References 段或 `--bib` 文件做键映射，映射不上即悬空（EC-4）。

#### 4.4.2 草稿审计（AC-4/AC-5）

- **引用有效性**：每条 DraftCitation 映射到 identity（§4.1）+ 证据集（`--evidence-jsonl`）；三态 `valid`（identity resolved 且证据集有该文事件）/ `missing`（键悬空或 identity unresolved）/ `unsupported`（有文献但证据集无该文事件）。出现 missing/unsupported → 退出码非零（AC-4）。
- **证据-行文一致**：对带引用的句子 × 对应事件 claim：确定性层查数字/范围/立场 token（复用 P-D6 原语），偏离报 error；语义漂移走 Tier B LLM（`evidence_prose_consistency_prompt()` 入 prompt.py），措辞漂移报 warning（AC-5）。

#### 4.4.3 素材卡（AC-6/D5）

```python
@dataclass
class MaterialCard:
    event_id: str         # 回指（D5 硬约束，缺则拒绝出卡）
    locator: str          # 回指
    claim: str
    quote: str            # evidence.short_quote 原样
    stance: str           # 事件 stance 原样
    topic: str
    attach_to: str        # 草稿段落锚；未挂接记 ""
```

`material` 子命令：按 `--topic/--stance/--paper/--query` 检索 `--evidence-jsonl`（substring + 词面过滤，不走 LLM），产素材卡 Markdown（随笔形态）；`--attach draft.md` 时把卡挂到草稿段落（按段落标题匹配），挂接关系进审计报告（AC-6）。无命中明示"无可用素材"（EC-5）。

### 4.5 dispatcher `desk.py` — `paper_writing_desk`

两个子命令（P-D10）：

| 子命令 | flag 表 | 退出码 |
|---|---|---|
| `audit` | `--draft`（Markdown/LaTeX，可重复）`--evidence-jsonl`（可重复）`--bib` `--output` `--json` | missing/unsupported/error 级不一致 → 1 |
| `material` | `--evidence-jsonl`（可重复）`--topic/--stance/--paper/--query/--limit/--attach/--output` | 恒 0（EC-5 是明示非失败） |

### 4.6 身份链路去 arXiv 化（AC-7）

- `paper_note.py:91-92` 改为：`paper.arxiv_id` 或 `paper.identity`（`{id_type, key, venue, preprint_id}`）至少一个非空；两者皆有则要求 key 与 arxiv_id 互认（不一致报 error）。旧 note（仅 arxiv_id）逐位兼容。
- `evidence_projection.py` 事件 `paper` 对象加可选 `identity`/`preprint_id`/`doi` 字段；`paper_id` 比对改为 identity.key 优先、arxiv_id 兜底。旧事件 JSONL 字节不动。
- pool 无需改（`paper_identity` 已支持 doi 键）。
- 验收路径（AC-7）：从 2608.05704 的 22 条会议引文选一篇 CVF 有全文者（候选：Mip-NeRF 360，CVPR 2022），走 pool-add → deep read → projection，产出含 identity 的事件。

## 5. 错误处理与降级

| 情况 | 检测位置 | 处置 |
|---|---|---|
| 被引论文全文不可得（paywall/撤稿） | citation_verify 取全文失败 | 一致性判 `unverifiable` + 原因，存在性照常（EC-1，D4） |
| 身份歧义（同名/多版本/近似标题） | paper_identity 互认失败 | `ambiguous` + candidates 留痕，不静默择一（EC-2） |
| 被引内容无法定位 | Tier A 检索空/弱 | 不判 `not-found`，记 `unverifiable` + top-k 段落（EC-3） |
| 草稿引用键悬空 | writing_desk 映射失败 | 判 `missing` + 最近候选，退出码非零（EC-4） |
| 素材检索无命中 | material 子命令 | 明示"无可用素材"，退出 0（EC-5） |
| 出站限流/网络失败 | gated_urlopen / http.retry | 走机器级闸门退避；单条落 `unresolved`+留痕，`--replay`/重跑收敛（EC-6） |
| LLM quote 不命中被引全文 | Tier B 后处理 | 降级 `unverifiable`（spec 风险缓解，非 EC） |
| OCR/缺失全文的 extraction | claim_support 既有拒绝 | 沿用现有 reject 语义，不当新分支处理 |

## 6. 复用清单（尽量零新增运行时依赖）

| 复用 | 用途 |
|---|---|
| `knowledge/claim_support.py`（normalize/meaningful_tokens/table_surface/section_surfaces） | Tier A 预筛 + quote 命中校验 + 行文数字门（P-D6） |
| `search/semantic_scholar.py`（S2 客户端 + 缓存骨架） | 身份互认查 externalIds；改造成字段拉取复用其 fetch_cached |
| `search/arxiv.py` + `fetch/chain.py` | 预印本孪生确认；arXiv 全文抓取（P-D4 第一梯队） |
| `fetch/pdf.py`（PDF 文本抽取） | CVF PDF → 全文（P-D4 第二梯队） |
| `ratelimit.gated_urlopen` + `search/http.py`（重试语义） | 全部出站（P-D8） |
| `harness/claude.py`（complete）+ `harness/prompt.py` | Tier B LLM 判定（P-D7） |
| `knowledge/evidence.py`（event_anchor/consolidate） | 素材卡/审计报告的事件回指锚 |
| `knowledge/pool.py`（paper_identity/pool_dir） | DOI 键目录（AC-7） |
| `unittest.mock` + `tests/_entry.py` 惯例 | 测试网络全 mock |

**不新增运行时依赖**：stdlib-only 约束保持；DBLP/CVF 是 HTTP 端点不是包依赖。

## 7. 测试计划

1. **单元（纯合成，可移植，网络全 mock）**：
   - paper_identity：bib 文本解析（会议条目/arXiv 条目/DOI 条目）、三源互认矩阵（2 源同意/1 源孤立/冲突→ambiguous）、缓存命中与 `--no-cache`、查询失败→unresolved 留痕（EC-2/EC-6）。
   - citation_verify：verdict 词表穷举合法；Tier A 数字门（可见 ≥1/3 → supported；冲突 → contradicted；欠账 → 下放）；quote 不命中→unverifiable 降级；Judgment replay 逐条 diff（AC-3）。
   - writing_desk：四种引用形态抽取（P-D9）；EC-4 悬空键三态；素材卡缺 event_id 拒绝出卡（D5）。
2. **数据验证（2608.05704 先行）**：34/34 存在性判定产出（AC-1）；显式 arXiv 12/12 resolved；会议条目互认成功率 ≥80%（P-D3 阈值下）；`--fidelity` 跑 ≥10 条语境，人工抽 3 条核对 quote 真在被引文（AC-2）。
3. **AC-7 全链**：Mip-NeRF 360（CVPR 2022，CVF 有全文）→ pool-add → 深读 → projection，事件携 identity；旧事件文件字节不变。
4. **回归**：`make test` 全绿；对一个既有 settled run 重跑 `audit-citations` 输出逐字节一致（AC-8）；`pip install -e .` 后两 console script `--help` 可用（AC-9）。
5. **A/B 基准（不进 CI）**：work/ 下 `bench_identity_ab.py`——互认阈值网格（0.88~0.95）× 2608.05704 会议条目，对照人工标注，报告落 report.md（实验型，实施中产出）。

## 8. 性能预算

> **[as-built 修订 2026-10-31]** 实测数字见 §11 表二；"34 条 <3 min" 目标受机会主义源超时与共享闸门排队干扰未达，DBLP/S2 退出生产后应重测。原文保留如下。

| 路径 | 现状 | 目标 |
|---|---|---|
| 存在性核验 34 条（冷缓存） | 无 | <3 min（三源并查 + 闸门限速） |
| 存在性核验 34 条（热缓存） | 无 | <5 s |
| 一致性核验每语境（含抓被引全文） | 无 | <60 s（抓取命中缓存后 <15 s） |
| 草稿审计（30 引用，确定性层） | 无 | <10 s |
| material 检索（2000 事件） | 无 | <2 s |

标定基准：2608.05704（34 refs / 45 ctx）+ 其会议引文子集，2026-10-30 本地 KB。数值入 §11 As-built 修订。

## 9. 实施步骤

**阶段 0 — 基线（0.5d）**

- [ ] 0.1 `make test`：跑通现状基线，全绿计数记入 §11 → 判据：0 failures。
- [ ] 0.2 `python3 -c` 脚本导出 2608.05704 的 34 条 refs + 45 ctx 到 `work/bench-identity/`，人工标注 22 条会议条目的发表版+孪生（对照物）→ 判据：标注文件落盘。

**阶段 1 — 文献身份层（P-D3/P-D5，2d）**

- [ ] 1.1 新增 `knowledge/paper_identity.py` 的 `PaperIdentity`/`resolve_reference`/`fetch_plan` + DBLP/S2/arXiv 三客户端（全走 gated_urlopen），单测 1 全套 → 判据：`python3 -m unittest tests.test_paper_identity -v` 全绿。
- [ ] 1.2 identity 缓存（work/identity-cache.json）+ `--no-cache` → 判据：二次解析零网络调用（mock 断言）。
- [ ] 1.3 对 0.2 标注集跑批量解析，阈值网格 A/B（bench 脚本，§7.5）→ 判据：≥80% 互认命中且 0 误合并（对照人工标注），阈值定稿写入 config.py。

**阶段 2 — 引文核验核（D2/D3/D4，2d）**

- [ ] 2.1 新增 `knowledge/citation_verify.py`：verdict 词表（config.py）+ Tier A 确定性预筛（复用 claim_support 原语），单测 2 前半 → 判据：数字门三分支（supported/contradicted/下放）全绿。
- [ ] 2.2 Tier B：`harness/prompt.py` 加 `fidelity_judgment_prompt`（带 prompt_version）+ `complete()` 接线 + quote 归一命中校验与 unverifiable 降级（EC-1/EC-3 用例）→ 判据：单测 2 后半全绿（LLM mock）。
- [ ] 2.3 Judgment record + `--replay` diff → 判据：重放不一致路径退出非零（AC-3 用例）。

**阶段 3 — 程序一（1d）**

- [ ] 3.1 新增 dispatcher `audit.py`（flag 表 §4.3）+ pyproject 两条目中第一条 → 判据：`pip install -e . && audit_paper_reliability --help` 可用（AC-9 半）。
- [ ] 3.2 报告渲染（存在性表 + 两级分列 + Judgment 留档，`--json`）→ 判据：单测 `test_audit_reliability.py` 全绿。
- [ ] 3.3 对 2608.05704 跑 `--fidelity --fidelity-limit 10` → 判据：AC-1 34/34、AC-2 ≥10 条两级留档，数字记 §11。
- [ ] 3.4 `--replay` 全量重放 → 判据：逐条一致（AC-3）。

**阶段 4 — 身份链路去 arXiv 化（AC-7，1d）**

- [ ] 4.1 `paper_note.py` 身份校验放宽 + `evidence_projection.py` 可选 identity 字段（§4.6），旧 note/事件回归用例 → 判据：旧数据逐位兼容单测全绿。
- [ ] 4.2 Mip-NeRF 360（CVF 全文）走 pool-add → 深读 → projection → 判据：事件携 `identity`+`preprint_id`，AC-7 达成。

**阶段 5 — 程序二（1.5d）**

- [ ] 5.1 `writer/writing_desk.py` 草稿引用抽取（四种形态）+ 有效性三态，单测 3 前半（EC-4 用例）→ 判据：`python3 -m unittest tests.test_writing_desk -v` 全绿。
- [ ] 5.2 证据-行文一致（确定性数字门 + Tier B warning/error 分级）→ 判据：AC-5 用例全绿。
- [ ] 5.3 material 子命令（检索 + 素材卡 + `--attach` 挂接，D5 回指硬校验）→ 判据：素材卡缺 event_id 拒绝出卡（EC-5 用例）。
- [ ] 5.4 dispatcher `desk.py` + pyproject 第二条 → 判据：`paper_writing_desk audit/material --help` 可用。
- [ ] 5.5 2608.05704 主题写一份 ≥10 引用的样本草稿跑 `audit`，人工核对 error/warning → 判据：AC-4/AC-5 人工复核通过，数字记 §11。

**阶段 6 — 收尾（0.5d）**

- [ ] 6.1 `make test` 全绿（含全部新单测纳入 TEST_SUITES 现有 4 目录）→ 判据：0 failures（AC-8 前半）。
- [ ] 6.2 既有 settled run 重跑 `audit-citations`，输出 diff 空 → 判据：逐字节一致（AC-8 后半）。
- [ ] 6.3 回填 §11 As-built 修订 + spec 验收 checkbox 对照（review.md 逐条打勾的输入）→ 判据：§11 非空、D1~D10 定稿值齐。
- [ ] 6.4 report.md 落 A/B 阈值网格与一致性判定抽检结论（§7.5）→ 判据：阈值定稿有证据链。

## 10. 风险登记与遗留开放问题

风险（R-n，review 逐条验证）：

- **R-1 被引内容定位难**：引文指向方法/结论而非字面段落。缓解：claim-token 检索 top-k 作核验面，定位失败按 EC-3 不硬判。验证点：AC-2 抽检中 unverifiable 占比与理由分布。
- **R-2 跨库误合并**：系列工作标题近似被并成一条。缓解：三元组阈值 + ≥2 源互认（P-D3），宁 ambiguous 勿错并。验证点：0.2 人工标注集上 0 误合并。
- **R-3 LLM 判定幻觉**：quote 配空。缓解：quote 归一命中硬校验，失败降级 unverifiable。验证点：AC-2 抽检 quote 100% 命中被引文。
- **R-4 配额失控**：34 引文 × 抓全文 × LLM。缓解：`--fidelity-limit`（默认 10）+ identity 缓存 + 抓取缓存复用 fetch 现有 cache。验证点：§8 性能预算实测。

开放问题（不在本 plan 拍板）：

- unverifiable 是否计入"可靠度"分母的对外口径：留给报告模板使用者；本 plan 只保证单列（D4）。
- Word/docx 草稿载体：P1，等有真实需求再拆 spec。
- `paper_writing_desk` 是否需要 LaTeX bib 自动解析（.bib 文件）：本期 `--bib` 只吃简化条目表；完整 .bib 解析看 5.5 实测复杂度再定。

## 11. As-built 修订

（实施完成后回填：与本方案的差异、P-D1~P-D10 定稿值、§8 实测数字、阶段 1.3/3.3/5.5 的验收数据。证据链见 [review.md](review.md) / [report.md](report.md)。）

> **[as-built 修订]** 回填格式：编号列出"被实验证伪并修订"的设计，每条含证据链。被证伪的原小节顶部加引用块，**不删原文**。

> **[as-built 修订 2026-10-31]** 已回填完毕。被证伪设计 4 条（下 1~4）；P-D 定稿值表（下表一）；§8 实测数字（下表二）；阶段 1.3/3.3/5.5 验收数据（下表三）。原被证伪小节（§1 P-D3 行、§1 互认阈值默认、§8）顶部已加引用块，原文未删。

> **[as-built 修订 2026-11-02]** 追加被证伪设计第 5 条（tier_a 词面终判，review.md B10）；表三 3.3/3.4 行按语义层全量重跑口径更新（judgments 60 条生产留档）。

### 被实验证伪并修订的设计

1. **P-D3 互认对 DBLP + S2 + arXiv**：实测 DBLP 被 Anubis 反爬全封（0/34 请求成功）、S2 无 key 429 全机退避——两库在本环境不可用。改为**Crossref + OpenAlex 双源互认 + arXiv 字面 ID/OAI 快照裁定**；DBLP/S2 名义保留（query_dblp/query_s2 在档）、生产不计。证据链：report §3.3.1、review.md B1、`work/bench-identity/candidates-cache.json`（errors 字段留痕）。
2. **plan 层互认阈值默认"标题相似 ≥0.92 且作者重叠 ≥0.6 且年份 ±1"**：实现判据为 **title_similarity ≥ `IDENTITY_TITLE_SIM_THRESHOLD`(0.92) ∧ year 精确 ∧ twin 精确 ∧ venue 首字母缩写一致**，互认门 `IDENTITY_MIN_SOURCES=2`（作者重叠不作硬门——会议条目作者格式噪音大，twin/venue 是更强信号）。证据链：report §3.2/§3.3.3、bench 13/13 + 误合并 0。
3. **阈值网格（0.88/0.90/0.92/0.95）预期"选出甜点"**：四档完全持平（high-hit 13/13、误合并 0、2 low miss 均为 twin 未知条目）——0.88~0.95 区间内阈值不可辨识。改为**保守定档 0.92（误合并优先最小化）**，标注集 ≥50 条后重议。证据链：report §3.2 表 1 / §3.5 保守结论。
4. **P-D8 出站 group "dblp / cvf"**：dblp group 因源退出未投产；实际出站 group 为 crossref/openalex（互认）+ arxiv（字面/孪生/被引全文）+ cvf（OA 兜底）。`gated_urlopen` 一律走闸门的纪律不变。证据链：review.md B1、fetch 链 TIER 日志。
5. **§4.2.2 Tier A "可见性达标 → supported(tier=deterministic) 即终判"**：词面重合只证明话题相关、不证明归因忠实——64 条 surface pass（visibility 0.58~1.00 全过门）经语义层全量重跑后仅 37 条属实（contradicted 1 / overstated 4 / not-found 12）。改为**有 LLM 通道时全部语境进 Tier B**，Tier A 只留数字冲突短路与无 LLM 回退两个角色（与 `writing_desk.check_consistency` 路由对齐）。证据链：report §3.3.2 程序一对照段、review.md B10 + 坑 10、judgments-fidelity-60.jsonl。

### 表一　P-D1~P-D10 定稿值

| # | 定稿 | 偏差 |
|---|---|---|
| P-D1 | `audit_paper_reliability` / `paper_writing_desk`（pyproject 已注册） | 无 |
| P-D2 | `skills/*/scripts/{audit,desk}.py` 薄 dispatcher + `*_main()` 壳 | 无 |
| P-D3 | Crossref + OpenAlex 互认（≥2 源）+ arXiv 字面/快照；字面 ID 单源权威自 resolved | **已修订**（上 1） |
| P-D4 | arXiv → openaccess.thecvf.com → 其他 OA → unverifiable；CVF PDF tier 实测走通（pypdf 可选依赖） | 无 |
| P-D5 | 引用身份=发表版（identity.key=DOI 优先），孪生记 `preprint_id`；AC-7 实测事件 `arxiv_id:""` | 无 |
| P-D6 | token 可见性门 0.34 + 数字模式正则（`N x …`/`from X to Y`/裸数字）；contradicted 直接短路；surface pass **不**终判归因（有 LLM 全走 Tier B） | **已修订**（上 5） |
| P-D7 | 一律 `harness.complete()`；prompt 只进 `harness/prompt.py`（fidelity + evidence_prose_consistency） | 补 CLI 自举（review B8） |
| P-D8 | 一律 `ratelimit.gated_urlopen`；group=crossref/openalex/arxiv/cvf | **已修订**（上 4） |
| P-D9 | Markdown + LaTeX 四引用形态（latex-key/numeric/author-year/url）；References 段截断 | 补截断（review B7） |
| P-D10 | `desk.py audit` + `desk.py material` 两子命令 | 无 |

### 表二　§8 性能预算实测

| 路径 | 目标 | 实测 |
|---|---|---|
| 存在性核验 34 条（冷缓存） | <3 min | ~65 min（含 DBLP/S2 超时等待 + 共享闸门排队；纯 Crossref+OpenAlex 有效出站远小于预算，瓶颈是机会主义源超时与机器级闸门被并发任务占用） |
| 存在性核验 34 条（热缓存） | <5 s | 数秒（identity-cache.json 81KB 命中零网络） |
| 一致性核验每语境（含抓被引全文） | <60 s | 判定本身 <1 s；被引全文抓取为 TIER 梯度（html→pdf→tex），命中缓存后 <15 s，网络故障条目走 EC-6 unverifiable(网络) |
| 草稿审计（12 引用，确定性层） | <10 s | 确定性层 <1 s；含 citation identity 解析（首次走 Crossref）整体 <2 min，二次走缓存 <10 s |
| material 检索（67 事件） | <2 s（2000 事件标） | <1 s（67 事件实测；2000 未标定） |

预算口径修订：**跨库解析的墙钟由注册库超时与共享闸门主导**，确定性计算部分全部达标；"34 条 <3 min" 的目标在机会主义源（DBLP/S2）退出后重测应达标。

### 表三　阶段验收数据

| 阶段 | 判据 | 实测 |
|---|---|---|
| 1.3 阈值 A/B | ≥80% 互认命中、0 误合并、阈值定稿入 config | high 13/13 = 100%、误合并 0、`IDENTITY_TITLE_SIM_THRESHOLD=0.92` 已入 config.py（report §3.2） |
| 3.3 程序一实跑 | AC-1 34/34、AC-2 ≥10 条两级留档 | 34/34 verdict；fidelity 64 条两级判定（语义层重跑：supported 37 / not-found 12 / unverifiable 10 / overstated 4 / contradicted 1；tier llm 60 / deterministic 4）、judgments 60 条留档（judgments-fidelity-60.jsonl）——tier 分列入档，≥10 满足（review.md §二） |
| 3.4 重放 | AC-3 逐条一致 | replay 机制在档（Judgment 三要素 + mismatch 退出非零单测覆盖）；60 条 LLM 生产判定已留档可 `--replay`，replay 生产实跑待补——AC-3 判部分（review.md §二） |
| 5.5 样本草稿 | AC-4/5 人工复核 | 12 引用三态齐（10/1/1，exit 1=契约）；30 条判定（4 确定性 error + 7 LLM error + 13 warning + 6 ok），EV-2608-0053 措辞漂移演示到位（report §3.3.2） |

