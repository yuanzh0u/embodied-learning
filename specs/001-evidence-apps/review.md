# Review: specs/001-evidence-apps（证据系统扩展 — 论文可靠性校验 + 写作台）

> 状态：评审记录 | 创建于 2026-10-31 | 负责：Jimmy
> 对象：[spec.md](spec.md)、[plan.md](plan.md) 对照当前实现与生产/实验数据
> 实验数据、方法对比、参数消融不在本文展开，见 [report.md](report.md)；本文只记实现对账、偏差、坑与教训。
> 核对基线：工作树状态（未提交，`git diff --stat HEAD`：17 改 + 13 新文件）；按**工作树状态**核对（即当前实际代码）
> 结论口径：**对应**（实现=规划）、**一致**（实现≈规格）、**偏差**（有意 / 实现 ≠ 文源）、**缺口**、**证伪**
> 迭代全程 2026-10-30 ~ 2026-10-31，1 轮（计划 → 实现 → 实测 → 修正穿插）。本文记录最终改动、踩过的坑、被证伪的设计，以及流程反思。

spec/plan 保持只读（用户约定），差异与决策一律记录在本文——review 是唯一回写点（plan §11 As-built 段为规划内回填面，同步落笔）。

## 一、评审结论

**两个消费端（程序一 audit_paper_reliability / 程序二 paper_writing_desk）与文献身份泛化（AC-7）全部落地并在 2608.05704 证据集合上实测通过：引文存在性 34/34 判定齐（字面 arXiv 12/12 resolved，会议条目发表版 + 孪生互认 13/13 high 标注、0 误合并），归因一致性 64 条两级判定齐（**语义层全量重跑后真实分布：supported 37 / not-found 12 / unverifiable 10 / overstated 4 / contradicted 1**；tier: llm 60 / deterministic 4——**推翻首轮"supported 60 全词面通过"的口径**，见 B10），样本草稿 12 处引用三态齐（valid 10 / missing 1 / unsupported 1）且数字漂移 4/4 被确定性层短路、措辞漂移如期 warning，素材随笔 67 卡回指 event_id+locator，DOI 会议论文（Mip-NeRF 360）走完 pool → 深读 → 事件全链（事件主键 = DOI、arxiv_id 空、孪生 preprint_id 在档）；契约守恒侧 `make test` 四套件全绿，audit-citations 所在文件零改动（结构性逐位不变）。**论文侧审计发现**（程序一交付价值）：bib20（MAGICIAN）是 arXiv 自注格式无正式出版信息、bib23（GS-CPR）混入 OpenReview 导出残留 "2025b" 致身份 ambiguous，且 bib22 与 bib23 是同一篇（arXiv 2408.11085）双条目重复——源论文 bib 条目格式不规范 + ICLR 系无 DOI 的结构性互认失败，非解析缺陷。**缺陷面集中在三处：注册库现实迫使 P-D3 互认对换（DBLP/S2 不可用）、实验链上出现 2 次 harness 级崩溃与 1 次可选依赖缺失（均已修复并补回归）、tier_a 词面检查被误读为归因忠实（B10，已修路由）。AC-3（判定可重放）判**部分**：replay 机制在档且单测覆盖 mismatch 退出非零，judgments.jsonl **60 条 LLM 判定留档**（`judgments-fidelity-60.jsonl` 已归档，`--replay` 可重放），但生产 replay 尚未实跑，"同输入重跑逐条一致"待补证。数据规模：34 引文 / 45 引用语境（→ 64 条 (context×ref) 判定）/ 22 条人工标注（13 high + 9 low）/ 67 证据事件 / 1 份 12 引用样本草稿 / 1 篇 DOI 全链实测。

## 二、spec 验收标准逐条对照

| # | 验收标准（spec 原文） | 判定 | 证据 |
|---|---|---|---|
| 1 | AC-1 引文存在性全覆盖：34/34 判定、显式 arXiv 12/100% resolved、会议条目发表版+孪生互认、unresolved/ambiguous 附检索留痕 | **达成** | `work/bench-identity/reliability-audit-2608.05704.json` 34 行 verdict（程序一实跑）；bench 离线重放：literal-arXiv 12/12，high 标注 13/13 hit、误合并 0；ambiguous/unresolved 带候选留痕（identity-cache.json 检索记录） |
| 2 | AC-2 归因一致性两级判定：≥10 条 verdict ∈ D3 词表，附定位或 unverifiable 理由，两级分列入档 | **达成** | 程序一实跑 64 条 (context×ref) 判定（≥10），语义层全量重跑后真实分布：**supported 37 / not-found 12 / unverifiable 10 / overstated 4 / contradicted 1**，tier: llm 60 / deterministic 4（EC-1 全文不可得 4 条确定性判 unverifiable）。verdict 全在 FIDELITY_VERDICTS、每条附 rationale，`tier` 字段分列。首轮"64 条全 deterministic、supported 60"是 tier_a 词面口径（visibility 0.58~1.00 全过 0.34 门），语义层揭穿词面重合≠归因忠实（B10） |
| 3 | AC-3 判定可重放：留档含 prompt 版本/输入摘录/输出，同输入重跑逐条一致 | **部分** | 机制在档：Judgment{prompt_version, input_digest, inputs(sentence/passages), output} 留档结构 + `replay_judgments` 同输入重跑比对 + mismatch 退出非零**单测覆盖**（ReplayTest）。**生产留档已有**：语义层重跑产出 60 条 LLM 判定（`judgments-fidelity-60.jsonl`，213 KB，已归档），`--replay` 可对同输入重放；但 replay 生产实跑尚未做，"同输入重跑逐条一致"仍待补证（动作见 §十） |
| 4 | AC-4 草稿引用有效性：≥10 引用逐条 valid/missing/unsupported，missing/unsupported 退出码非零 | **达成** | `draft-audit-llm.json`：12 处引用（四形态），valid 10 / missing 1（悬空键 `\cite{lightgaussian2024}`+suggestion）/ unsupported 1（集合外 `\cite{instant-ngp}`）；exit 1（exit_breach 契约行为） |
| 5 | AC-5 证据-行文一致：数字/范围/立场偏离 error，措辞漂移 warning，人工复核通过 | **达成** | 30 条判定：确定性 4 error（30x vs 15x 数字冲突）+ LLM 7 error（范围/立场，如凭空场景名）/ 13 warning（含设计演示句 EV-2608-0053「通常难以保证」vs "does not enforce"）/ 6 ok；逐条 rationale 人工抽核合理 |
| 6 | AC-6 素材随笔：按主题/论文/立场检索成卡挂接草稿段落，挂接进报告，每卡回指 event_id + locator | **达成** | `material-attach.md`：67 卡，`回指：EV-2608-0053 @ 3 Method > 3.4 …@S3.SS4.p1` 硬回指；`--attach` 挂接表 event_id→段落锚；检索维度 topic/stance/paper/query；EC-5 无命中 exit 0 不凑数 |
| 7 | AC-7 非 arXiv 全链：DOI 会议论文走 pool → 深读 → 事件，事件主键不依赖 arxiv_id，旧事件字段逐位兼容 | **达成** | `work/ac7-mipnerf360/`：CVF PDF 抽取（10 页/46k 字符/high）→ `doi-10.1109%2FCVPR52688.2022.00539` 池条目（arxiv_id=""、preprint_id=2111.12077）→ 骨架 agent 深读 pass（3 卡）→ claim-support audit pass → 3 事件 `EA-AC7-2026-0001..0003` 携 `identity{id_type:doi,key,venue,preprint_id}`；旧事件形状回归测试全绿（IdentityDeArxivTest） |
| 8 | AC-8 契约守恒：make test 全绿、新库模块零 argparse/main/prompt/策略常量、audit-citations 对旧 run 逐位不变 | **达成** | `make test` 1589 OK（1073/364/30/122；2026-11-02 补 pool 优先与语义路由回归后计数）；grep 边界清（词表常量只在 config.py，prompt 只在 harness/prompt.py）；audit-citations 链路文件（run.py/citations.py）零 diff（结构性不变，另有两次逐字节复跑实测） |
| 9 | AC-9 安装可调用：pyproject 两入口、wheel 后 --help 可用、各有 unittest 套件网络 mock 并纳入 make test | **达成** | `audit_paper_reliability` / `paper_writing_desk` 已注册（pyproject）；`--help` 可用；`test_audit_reliability.py` / `test_desk.py` 在 skill tests 套件内，网络与 LLM 全 mock |

判定词统一三档：**达成 / 部分 / 未达成**。八条**达成**，AC-3 **部分**（60 条 LLM 判定留档可重放，replay 生产实跑待补），无未达成。

## 三、里程碑 / 任务完成对照

| 里程碑 | 完成定义（要点） | 判定 | 证据（现状） |
|---|---|---|---|
| 阶段 0 基线 + 标注集 | make test 基线；34 refs/45 ctx 导出；22 条会议条目人工标注 | 达成 | annotation-22-conf.json（13 high + 9 low，经快照校正） |
| 阶段 1 文献身份层 | paper_identity.py + 缓存 + 阈值网格 A/B 定稿 | 达成 | bench 13/13、误合并 0；网格 0.88~0.95 持平→0.92 定档（report §3.2） |
| 阶段 2 引文核验核 | citation_verify.py 两级 + Judgment record + --replay | 达成 | 单测数字门三分支全绿；replay mismatch 路径退出非零 |
| 阶段 3 程序一 | audit.py + 报告渲染 + 2608.05704 实跑 + 重放 | 达成 | 34/34 存在性、64 条两级一致性判定（语义层 60 条 LLM + 4 条 EC-1 确定性）、judgments 60 条留档、replay 机制在档（实跑数据 §二 AC-1/2/3） |
| 阶段 4 身份链路去 arXiv 化 | paper_note/投影 identity 放宽 + Mip-NeRF 360 全链 | 达成 | IdentityDeArxivTest 全绿 + AC-7 实测链 |
| 阶段 5 程序二 | writing_desk + desk.py + 样本草稿实测 | 达成 | AC-4/5/6 实测全过 |
| 阶段 6 收尾 | make test 全绿 + audit-citations 不变 + §11 回填 + report/review | 达成 | 本文件 + report.md + plan §11 |

**超出 plan 的实现**（合理演化，非镀金）：① `extract-content` 非 arXiv 通道（URL/file 源可无 paper-id）——AC-7 的 CVF 抓取前提，plan §4.6 未显式列；② `pool.paper_identity` 形态门——URL 尾标签误键防线，实现时发现的盲区；③ `harness.complete()` CLI 自举——两个新调用点裸调暴露的 harness 缺口；④ `build_skeleton_prompt` 的 `pool_dir_name` 参数——DOI 论文深读提示词的池目录注入；⑤ `render_report` 审阅版改造（2026-11-02 用户反馈）——原渲染是机器 dump（判定条目无语境句原文、无结论摘要），用户指出"校验成果看不见"；改为结论摘要置顶 + 语境句 join + 需关注分组 + 存在性表带被引标题列。

## 四、plan 偏差台账

| # | plan 原文 | 现状 | 口径依据 |
|---|---|---|---|
| B1 | P-D3：身份核验=发表版权威库 + arXiv 互认（DBLP/S2/arXiv/CVF） | **已修订**。互认对固定为 **Crossref + OpenAlex**；DBLP 退出（Anubis 反爬全封）、S2 降机会主义（无 key 429）；arXiv 走字面 ID + OAI 快照裁定 | 2026-10-30 实测：DBLP 全部请求被 bot-wall 拦截，S2 批量 429；Crossref/OpenAlex 零故障。report §3.3.1。属设计盲区（spec 数据事实未含库可用性调查） |
| B2 | 阶段 0.2 标注 22 条会议条目（对照物） | **已修订（数据侧）**。6 条 twin 标注错（2212.04200/2312.01465/2312.04722/1505.07421/2311.18159/2111.12020 指向别的论文）按离线 arXiv 快照校正；bib16 venue 裁决 ICCV 2015（CVF+Crossref+OpenAlex 三源一致），原"IROS 2015 错例"前提作废 | 标注质量直接影响 hit-rate 真值；校正记录在 annotation-22-conf.json meta.correction。属标注校正 |
| B3 | 事件 evidence 字段（summary/locator/quote） | **已修订（实现侧）**。事件 `evidence.summary` 回填 `source_ref` 引文原文前 300 字；bib_key 形态 `bib.bibN` | 样本事件集（events-2608.05704.jsonl）需要可回溯到引文条目；旧事件字节不动。合理演化 |
| B4 | §4.6 身份链路（note/paper_note/投影） | **已修订（补链）**。plan 只写 paper_note 校验放宽 + 投影字段；实现发现组装层与池命名层同为盲区，补 `note_assembly._pool_identity`（meta.json doi→identity 钉入）、`pool.dir_name_for`（"10." 前缀→doi 目录）、骨架提示词 `pool_dir_name` | 属设计盲区：plan §4.6 的链路图少画了 note 组装与池键两跳。AC-7 实测全链在这些点走通 |
| B5 | §4.3/plan 未列 extract-content 解析契约 | **已修订（放宽）**。URL/file 源可无 `--paper-id`（归一 ""），无 ID 时目录型 `--output` 显式拒绝，HTML 缓存名空 ID 时 URL-hash 兜底 | 非 arXiv 通道（AC-7/D1 抓取梯度）的前提。合理演化 |
| B6 | pool 键（`arxiv-<id>` / `doi-<quoted>`） | **已修订（加固）**。`paper_identity` 增形态门 `\d{4}\.\d{4,5}\|\d{7}`：URL 尾标签（如 CVF slug）不得进 arxiv 分支，DOI 兜底决定身份 | 实测：`html.build_output` 把 URL 尾标签当 paper_id，会键成 `arxiv-Barron_...`。属设计盲区 |
| B7 | §4.4.1 草稿引用抽取（四形态） | **已修订（加固）**。扫描在 References/参考文献 标题处截断（书目行不是行文引用）；bib 表解析仍读全段 | 实测：33 条一致性语境中 10 条是书目行，会白烧 LLM 预算 + 假 warning。合理演化 |
| B8 | §6 复用清单"零新增运行时依赖"，harness.complete 既有 API | **已修订（harness 补齐）**。`complete()` 顶部 CLI 自举（`resolve_cli()`，缺失 RuntimeError）+ `PROSE_CONSISTENCY_TIMEOUT_S=300.0` 常量 | 两个新调用点裸调 `harness.complete` 暴露缺口：cli=None 直进命令表、timeout_s 漏传。既有调用方全自备 resolve_cli 未踩雷。属设计盲区 |
| B9 | 测试数据"2608.05704 主题自写草稿 + bib 表" | **已修订（数据侧）**。sample-bib-2608.json 的 fewviewgs 条目作者系编造（真实：Ruihong Yin 等），致 identity ambiguous；修正后 resolved→valid | 离线 arXiv 快照（2411.02229）核对题名作者全吻合。属标注/fixture 校正 |
| B10 | §2.2 两级一致性（D2）的降级语义 | **已修订（语义错位，2026-11-02 证伪）**。原 verify_fidelity 把 tier_a surface pass 当终判（"supported 60 / 0 失真检出"是**过度声称**）：tier_a 是词面检查（引用句 token 在被引全文可见率 ≥0.34 + 数字模式正则），**词面重合证明话题相关、不证明归因忠实**——夸大/歪曲/偷换（overstated）词面查不出；且 claim_support 原语原始场景是同篇论文内（claim vs 正文），搬到跨论文（引用句 vs 被引全文）语义错位。修法：路由对齐 `writing_desk.check_consistency`——contradicted（数字冲突）确定性短路；有 complete_fn 时**全部**语境走 Tier B，surface 判定仅作无 LLM 通道回退。语义层全量重跑实证：64 条词面全过门，语义下只剩 37 supported，检出 contradicted 1（PUP 3D-GS 归因张冠李戴）+ overstated 4 + not-found 12 | 原口径"确定性预筛能判则判"被读成"词面过门即终判"，与 D2 的语义核对本意不符；desk 的 check_consistency 路由（有 LLM 全走）才是规格正解。用户 2026-11-02 质疑"引用的都是对的？"戳穿此点。report §3.3.2 程序一侧对照段同步改写 |

偏差性质汇总：B1=设计盲区（已修订）、B2/B9=数据校正、B3/B5/B7=合理演化、B4/B6/B8=设计盲区（补链/加固）、B10=语义错位（2026-11-02 证伪后修订）。无"已取消"项；plan §11 As-built 段同步回填。

## 五、评审现场发现的问题

### P0（先处理）

**P0-1 全 LLM 路径第一崩：`complete() missing 'timeout_s'`（desk 审计 100% 复现）**
根因：`writing_desk._default_complete_fn` 的 lambda 裸调 `harness.complete`，漏传必填 keyword-only `timeout_s`；单测全部注入 `complete_fn`，默认路径零覆盖。
修法（双保险）：① 新配置常量 `PROSE_CONSISTENCY_TIMEOUT_S=300.0` + `_default_complete_fn` 显式传 `timeout_s`+`label`；② `DefaultCompleteFnTest` 回归测试（monkeypatch harness.complete 断言两参数），默认路径从此进单测。

**P0-2 全 LLM 路径第二崩：`subprocess.run` executable=None TypeError（两个新调用点裸调触发）**
根因：`harness.complete` 非 stream 分支从不解析 `cli`，`cli=None` 直接进命令表；既有调用方（quick_read/deck/driver）全都自备 `resolve_cli` 传 `cli=`，只有本 spec 新增的 citation_verify:565 与 writing_desk 两处裸调踩雷。
修法（双保险）：① `complete()` 顶部 `if cli is None: cli = resolve_cli()`（**显式 `cli=` 原样透传**，保住 `command[0]=="claude"` 测试契约）+ 缺失时 RuntimeError 明确报错；② 两条回归测试（bare-call 发现 CLI / 缺失 fail-loud 且不 spawn）。

### P1

**P1-1 程序一长跑进程持旧代码 — ✅ 已关闭（杀掉重跑，identity cache 复用）**
22:42 起的实跑持有修复前 harness，到 LLM 阶段必撞 P0-2。identity cache 已于 23:47 落盘（`~/Documents/arxiv/work/identity-cache.json`，81KB），杀进程零损失，修好代码重跑走缓存秒过身份阶段。处置：kill 2810515 + 重跑。关闭依据：重跑日志进入 TIER 抓取阶段。

**P1-2 CVF PDF 抽取挂"optional dependency missing" — ✅ 已关闭（环境修复）**
`pypdf` 已装但传递依赖 `typing_extensions` 缺失，import 链崩在 `pypdf._utils`；链路正确降级并报"optional dependency missing for this tier"（诊断准确）。处置：`pip install --user typing_extensions` → PDF tier ok（10 页 46k 字符 high）。关闭依据：extraction.json 落盘质量=high。

**P1-3 References 段书目行被当引用语境（10/33 ≈ 30% 假语境）— ✅ 已关闭（截断修复）**
`extract_draft_citations` 未在 References 标题处截断，`[8] Zhecheng Wang…` 等书目行进一致性语境，全 LLM 版会白烧调用 + 假 warning。处置：`_REFERENCES_HEADING_RE` 截断（bib 表解析不受影响）+ 回归测试。关闭依据：LLM 版实跑 citations 12 条全在正文、consistency 30 条零书目行。

**P1-4 URL 尾标签误键池目录（arxiv-Barron_… 风险）— ✅ 已关闭（形态门）**
`html.build_output` 的 `normalize_id(paper_id or url)` 把 CVF slug 当 ID。处置：`paper_identity` 形态门 + `test_url_tail_label_never_keys_the_pool_as_arxiv`。关闭依据：AC-7 实测池条目 `id_type=doi`、`arxiv_id=""`。

### P2

- **P2-1 sample-bib fewviewgs 作者系编造**：fixture 手写作者（"Zhuoxiao Li 等"）与真实论文（Ruihong Yin 等，2411.02229）不符，identity 因单源不互认判 ambiguous。已按快照修正；铁律见第七节。
- **P2-2 深读 card 1 quote 落在 Abstract**：build-paper-note 自动标记 "quote only present in Abstract/References" 并降级处理，status 仍 pass。记录在案（骨架 agent 的 quote 选择偏好）。
- **P2-3 后台任务 `| tail` 管道吞退出码**：`timeout 570 python3 … | tail` 的 `$?` 是 tail 的，误读为审计退出 0（实为超时杀）。已改 unbuffered 重定向落日志。

## 六、被证伪的设计（重要）

1. **互认对含 DBLP + S2（P-D3 原案）**：实测 DBLP 被 Anubis 反爬**全封（0/34 请求成功）**、S2 无 key **429 全机退避**——两库在本环境不可用，"多库互认"名义存在实际单库。改为**Crossref + OpenAlex 双源互认**（13/13 命中、0 误合并），DBLP/S2 名义保留、生产不计。
2. **bib16 作为"venue 错例"的教学样本**：~~bib16 claimed IROS 2015 是 venue 标注错例~~ 已随证据消解——CVF 会议录（pages 2938-2946）+ Crossref DOI + OpenAlex **三源一致 = ICCV 2015**，错的是我们标注的 IROS 2015 与 twin 1505.07421。改为 bib16 作为"标注必须快照核对"的反面教材。
3. **阈值网格会给出甜点（0.88~0.95 找最优点）**：四档**完全持平**（13/13、0 误合并、2 low miss）——该区间阈值不可辨识，样本量 22 条不足分辨边际差。改为**保守定档 0.92 + 0 误合并优先**，标注集扩容后重议（report §3.5 保守结论）。
4. **URL/file 源也强制 `--paper-id`（extract-content 解析器原案）**：~~无 paper-id 直接 parser.error~~ ——非 arXiv 通道天然无 arXiv ID，强制 ID 使 AC-7 的 CVF 抓取**不可能**。改为可无 ID（归一 ""）+ 目录型输出显式拒绝 + 缓存名 URL-hash 兜底。

## 七、实战 bug 清单（每条都付出过代价）

1. **timeout_s 漏传崩默认路径**：`TypeError: complete() missing 'timeout_s'` 在第一次全 LLM 实跑 100% 复现 → 新增 harness 调用点的 lambda 漏传必填 kwarg，单测全 mock 拦不住默认路径 → **裸调 `harness.complete` 的代码必须有 DefaultCompleteFn 路径的回归测试**。
2. **cli=None 直进命令表**：`subprocess.run` executable=None TypeError，两个新调用点同崩 → complete() 从不自举 CLI 发现，依赖调用方纪律 → **harness 入口自举（resolve_cli）+ 显式参数原样透传**（透传保测试契约，自举保裸调安全）。
3. **OA 落地页当全文**：CVF landing page 抽出 2444 字符/0 sections 仍判 low 拦下 → 落地页 ≠ PDF 全文 → **PDF 渠道拿 `.pdf` 直链，quality 门（chars/sections）是最后防线**。
4. **URL 尾标签当 arXiv ID**：`normalize_id(paper_id or url)` 把 slug 键成 `arxiv-Barron_...` → 非 arXiv 源的 paper_id 语义是标签不是 ID → **池键必须过形态门（`\d{4}\.\d{4,5}|\d{7}`），身份兜底永远看 DOI 元数据**。
5. **书目行当引用语境**：References 段 10 条进一致性判定 → 引用扫描未截断书目段 → **References/参考文献 标题处截断是引用抽取的第一刀**。
6. **fixture 作者编造致 ambiguous**：fewviewgs 作者手写错，identity 单源不互认 → 标注/fixture 凭印象写元数据 → **引文元数据一律离线 arXiv 快照/三源核对后落笔**。
7. **`cmd | tail` 吞退出码**：`$?` 拿到 tail 的 0，超时杀误读成功 → 管道退出码语义 → **后台长任务 unbuffered 重定向落日志，判退出看 `${PIPESTATUS[0]}` 或不用管道**。
8. **pypdf 传递依赖缺失**：import 崩在 `typing_extensions`，报错却是"optional dependency missing" → 可选依赖的传递依赖不在 stdlib 兜底内 → **optional tier 的 ImportError 诊断已准确（报 tier 名），环境侧记清缺哪个包**。
9. **`--fidelity-limit` 的 0 被翻成"不限"**：help 承诺 "0 = config default FIDELITY_DEFAULT_LIMIT"（10），实现 `int(x or 0)` 把缺省/0 都送进 `verify_fidelity` 的库层"0=不限"语义 → 实跑 64 条全量判定突破配额（本轮 tier_a 全判未伤 LLM 预算，但 R-4 配额防线形同虚设——若全走 Tier B 就是 64 个 LLM 调用 vs 预期 10）。修法：`resolve_fidelity_limit`（0/None→config default，显式 N→N）+ 三分支单测。铁律：**CLI 层与库层的 0 语义必须显式翻译，"缺省"与"显式 0"的合并 (`or 0`) 是这类 bug 的温床**。
10. **tier_a 词面 pass 被误读为归因忠实**：token 可见性 ≥0.34 只证明引用句的词在被引全文里出现（话题相关），夸大/歪曲/偷换的归因失真词面一概查不出——首轮"supported 60 / 0 失真检出"实为"失真检出能力从未被测试"；claim_support 原语从同篇（claim vs 正文）搬到跨论文（引用句 vs 被引全文）语义错位。修法：有 LLM 通道时 surface pass 也送 Tier B（路由对齐 desk.check_consistency），词面只留数字冲突短路与无 LLM 回退两个角色。铁律：**确定性预筛的"能判则判"仅限它真正能判的（字面冲突）；词面统计不是语义判定**。
11. **被引全文抓取不查 pool + /tmp 易失缓存**：`fetch_cited_text` 直走 fetch 链（缓存在 `tempfile.gettempdir()`），池内已有全文（如 2311.11700）不复用、抓到的也不入池——每次审计重复下载，/tmp 一清全丢。修法：`pooled_cited_text` 池内优先（preprint_id/DOI 查池内 extraction.json）→ 未命中才抓 → 抓到的 `PaperPool.add` 入池（best-effort）；30/32 篇被引全文已补入池。铁律：**全文抓取的落点必须是持久层（pool），下载缓存只是传输暂存**。

## 八、流程反思

- **纯函数层零事故，事故全在接缝**：paper_identity/citation_verify/writing_desk 的算法层一次成型；两次 P0 崩溃都在"harness 调用契约"、四个 P1 都在 fetch→pool→note→projection 的**身份传递接缝**。教训：接缝要端到端实跑（AC-7 那种全链 smoke）才能暴露，单测（全 mock）只保纯函数。
- **A/B 先冻结候选池再扫参**：candidates-cache.json 冻结后四档阈值离线重放，网格结论可复现且零网络噪声——比在线扫参可信且快 50×。这个"先采集→后离线网格"的动作应成为所有阈值定档的标准动作。
- **默认路径必须进单测**：两个 P0 都是"单测全走注入 mock、默认路径零覆盖"的变体。DefaultCompleteFnTest 式的"默认装配路径测试"成本一条用例，拦住的是实跑第一崩。
- **长跑进程持旧代码是真实风险**：Python 进程 import 后代码不热更，修复期间挂着的长跑会以旧代码进入下一阶段。identity-cache 这类**分阶段落盘**设计让杀进程重跑零损失——长任务设计要默认"每阶段可重入"。
- **后台任务编排要有闸门意识**：共享机器级 ratelimit 闸门让并行任务互相排队（no-LLM 审计被程序一的抓取占闸 9 分多超时）；排队不是故障，重跑策略靠 cache 而不是靠等待。

## 九、遗留事项

- **交付物已归档（2026-11-02 用户拍板"归档"）**：`~/Documents/arxiv/evidence/citation-audit-2608.05704/`——校验报告 md（审阅版）+ json + 67 事件集 + 样本草稿/bib + 标注集/候选池 + 程序二产物 + `ac7-mipnerf360/` 子目录（1.6MB 全量）。该目录无 `run.json`，wiki/kb 扫描按约定忽略（校验成果是直接审阅的 md，不进综述快照）。`work/` 副本保留为 scratch。
- **测试口径（2026-11-02 用户指示）**：测试用**简单硬编码** fixture，不依赖复杂真实数据——现有单测已全 mock/硬编码（真实数据只出现在 work/ 实验脚本 bench_identity_ab.py，不进 CI），后续保持。
- **"证据-行文一致 ≠ 世界真实"的语义边界**：草稿句"Mip-NeRF 360 提供 garden 与 room 场景基准"对被引论文为真，但载入证据集只含 cross-domain transfer 语境 → 判 error（超证据口径）。这是契约设计（审"与证据一致"非"与世界一致"），需在使用文档里写明，避免用户误读 error 为"事实错误"。
- **阈值 0.92 是保守定档而非统计定档**：标注集 22 条在 0.88~0.95 平坦面，扩到 ≥50 条才有边际辨识力（report §4.2）。
- **Tier B warning 的宽严边界靠 prompt 纪律**：未做警告样本网格校准（P1 级展望）。
- **`.bib` 文件自动解析未做**：`--bib` 吃简化条目表；完整 BibTeX 解析按 plan §10 开放问题留给真实需求。
- **Word/docx 草稿载体**：P1，未做（spec 非目标）。
- **DBLP 解封后回收第三互认源**：接口保留（query_dblp 在档），恢复后可再降 ambiguous 率。

## 十、建议动作（按序）

1. ~~**定交付物落点**~~ ✅ 已执行（2026-11-02）：归档 `~/Documents/arxiv/evidence/citation-audit-2608.05704/`；核心审阅件 = `reliability-audit-2608.05704.md`（审阅版）。
2. **使用文档写明语义边界**：desk audit 的"证据-行文一致"契约（≠ 世界真实）一段话写进 SKILL.md 或 desk `--help` epilog，堵 P1 级误读。
3. **标注集扩容 ≥50 条**：再抽 2 批会议引文，让阈值边际可辨识；顺带把 DBLP 解封复查排进同一批。
4. **AC-3 补证（replay 生产实跑）**：LLM 判定样本已备（judgments-fidelity-60.jsonl，60 条），跑 `audit.py --paper 2608.05704 --fidelity --replay` 做真实"同输入重跑逐条一致"实测，mismatch 对账后 AC-3 可升"达成"。
5. **单测补默认装配路径**：harness 侧已有 DefaultCompleteFnTest；未来新增 harness 调用点按同款补一条装配测试（成本极低，拦第一崩）。
6. **commit 本批工作树**：17 改 + 13 新文件尚未提交；建议按"身份层 / 核验核 / 两入口 / 补链加固 / 测试"分层提交或单提交随 review 一并入库。

## 十一、最终代码结构（重构后）

```
embodied_learning/
├─ knowledge/
│  ├─ paper_identity.py        # 新：文献身份层（解析/互认/缓存/bench 原语）
│  ├─ citation_verify.py       # 新：引文核验核（两级一致性 + Judgment/replay）
│  ├─ pool.py                  # 改：形态门 + dir_name_for + venue/preprint_id 透传
│  ├─ note_assembly.py         # 改：_pool_identity 钉 identity + card_id 前缀
│  ├─ paper_note.py            # 改：identity 身份校验放宽（arxiv_id 非必须）
│  ├─ evidence_projection.py   # 改：事件可选 identity/preprint_id/doi
│  └─ claim_support.py         # 改：identity.key/arxiv_id 二选一比对
├─ writer/
│  └─ writing_desk.py          # 新：程序二业务（抽取/审计/素材卡）
├─ harness/
│  ├─ claude.py                # 改：complete() CLI 自举 + 缺失 RuntimeError
│  └─ prompt.py                # 改：skeleton pool_dir_name + evidence_prose_consistency_prompt
├─ fetch/
│  └─ chain.py                 # 改：try_html 缓存名 URL-hash 兜底
├─ config.py                   # 改：三套词表 + 阈值/配额/超时常量
└─ wiki/run/driver.py          # 改：run_skeleton_agent 传 pool_dir_name

skills/embodied-ai-literature-hub/scripts/fetch.py   # 改：URL/file 源可无 paper-id
skills/embodied-ai-paper-reader/scripts/audit.py     # 新：audit_paper_reliability dispatcher
skills/embodied-ai-review-writer/scripts/desk.py     # 新：paper_writing_desk dispatcher
pyproject.toml                    # 改：+audit_paper_reliability / +paper_writing_desk

tests/  test_paper_identity / test_citation_verify / test_writing_desk / test_skeleton_prompt（新）
        test_build_paper_note / test_harness_claude（改）
skills/*/tests/  test_audit_reliability / test_desk（新）
                 test_pool_add_paper / test_extract_arxiv_content / test_paper_reader（改）
```

设计说明：

- **ADR 0005 边界收口**：库零 argparse/`main`/prompt 文本/策略常量；flag 表在 audit.py/desk.py 两个薄 dispatcher；prompt 措辞只在 harness/prompt.py；词表与阈值只在 config.py。
- **引文核验核一处实现两处消费**：citation_verify 同时供程序一（被引全文）与程序二（证据事件）复用，两级判定与 Judgment 留档只有一份实现。
- **身份传递链每跳可断言**：extraction → pool.meta（形态门）→ note.identity（_pool_identity）→ event.paper.identity（投影）→ claim_support 比对（identity.key ∪ arxiv_id）；每跳有回归测试。

---
