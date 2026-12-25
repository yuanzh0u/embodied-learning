# 外部数据源管理

所有对外部数据源的登记、限流分组与轮询方式集中在这里：

- **登记表**（谁、走哪个 host/endpoint、什么访问方式、轮询怎么分页）→ `embodied_learning/sources.py`
- **限流执行**（机器级闸门、429 冷却、间隔）→ `embodied_learning/ratelimit.py`，默认间隔在 `config.DEFAULT_INTERVALS`
- **对人和运维的入口** → `search.py list-sources [--probe]`

新增/改动数据源时三处一起改：`sources.py` 加条目 → `config.DEFAULT_INTERVALS` 加对应 `rate_group` → 调用点走 `ratelimit.gated_urlopen(..., group=...)`（`group` 缺省会按 URL host 从目录解析）。`test_data_sources.py` 会校验每个条目的 `rate_group` 在 `DEFAULT_INTERVALS` 里有默认值。

## 登记表

| id | 访问方式 | 限流组 | 端点 / 主机 | 轮询与续跑 |
|---|---|---|---|---|
| `arxiv` | api | `arxiv` (3.0s) | `export.arxiv.org/api/query`、`arxiv.org/{abs,html,pdf}` | 每条 query 单次调用（`start`/`limit` 翻页）；离线换 OAI 快照或 `build-snapshot-db` 的 SQLite/FTS5 |
| `semanticscholar` | api | `semanticscholar` (1.0s) | `api.semanticscholar.org/graph/v1` | `paper/search` 单页 `limit=100`，逐 query 请求；429 退避尊重 `Retry-After` |
| `arxiv2md` | api | `arxiv2md` (2.0s) | `arxiv2md.org/api/markdown` | 每篇一次 GET，无翻页；30 req/min per IP |
| `mymemory` | api | `mymemory` (1.0s) | `api.mymemory.translated.net/get` | 按查询串单次 GET；匿名 `q` ≤ 500 字节 |
| `github` | api | `github` (1.0s) | `api.github.com`、`raw.githubusercontent.com` | `git/trees` 列全库 blob 后逐文件拉文本；只产候选不产证据；`GITHUB_TOKEN` 可选 |
| `paperswithcode` | api | `paperswithcode` (1.0s) | `paperswithcode.com/api/v1` | 按 arXiv id/标题逐篇查指标 |
| `systemone` | llm | `systemone` (0.25s) | 环境变量决定（`EMBODIED_SYSTEM_ONE_URL`） | 每 chunk 一次 one-shot 决策调用；密钥 `EMBODIED_SYSTEM_ONE_API_KEY` |
| `openalex` | api | `openalex` (1.0s) | `api.openalex.org/works`、`/sources` | `/works` 按 source.id + 日期过滤，`page=1..N`（per-page 200，无 key 最多前 10000 条；cursor 分页需 key）；摘要为 `abstract_inverted_index` 重建文本 |
| `openreview` | api | `openreview` (4.0s) | `api2.openreview.net/notes/search`、`/notes` | 见下节「会议清单抓取」 |
| `papercopilot` | ajax | `papercopilot` (1.5s) | `papercopilot.com/wp-admin/admin-ajax.php` | 见下节「会议清单抓取」 |
| `cvf_openaccess` | html | `cvf` (1.0s) | `openaccess.thecvf.com` | `{VENUE}{year}?day=all` 列表页给全部录用论文标题+详情页 URL；逐篇详情页取 abstract（无翻页）。CVPR/ICCV 官方开放获取站，用于补 papercopilot 缺失的摘要 |
| `springer_link` | html | `springer` (1.0s) | `link.springer.com/article/<doi>` | 逐篇文章页 GET，从 `<meta name="dc.description">` 取摘要（无翻页）；用于回填 OpenAlex 缺摘要的 Springer 期刊（IJCV、Autonomous Robots） |

`rate_group` 同名策略组由机器级闸门统一排队：`EMBODIED_RATELIMIT_<GROUP>_INTERVAL` 可临时覆盖间隔，429/503 会写共享冷却让同机所有进程一起退避。`ratelimit.group_for_url(url)` 按主机后缀查本表：`arxiv.org` → `arxiv`、`api2.openreview.net` → `openreview`、`papercopilot.com` → `papercopilot`；未登记 host 退化成「host 自成一组的字符串」。

排查：`python3 skills/embodied-ai-literature-hub/scripts/search.py list-sources`（`--format json` 看全部字段，`--source <id>` 过滤，`--probe` 对首个 endpoint 发一次走闸门的连通性 GET）。

## 会议清单抓取（ICLR 2027 沉淀的两套轮询）

目标：拿到某届会议的全部投稿（以及录用/评审分）。两个数据源各管一半——

- **OpenReview** 有全部投稿与摘要，但没有可读的 decision（`Decision` invitation 被 Cloudflare challenge 拦成 403，`/notes/search` 对 Decision 返回 0）。
- **papercopilot** 同步了 OpenReview 的 decision / rating / session / keywords / abstract，但没有「检索」语义，只能整表分批拉。

### 支持的会议

会议目录在 `embodied_learning/search/conferences.py`，`search.py list-conferences` 可列出（`--format json` 看全字段）。当前登记：

| id | papercopilot `conf` | OpenReview invitation 模板 | 最新可得年份（2026-12 实测） |
|---|---|---|---|
| `iclr` | `iclr` | `ICLR.cc/{year}/Conference/-/Submission` | 2027 |
| `cvpr` | `cvpr` | `thecvf.com/CVPR/{year}/Conference/-/Submission` | 2026（2027 组已建，投稿未公开） |
| `iccv` | `iccv` | `thecvf.com/ICCV/{year}/Conference/-/Submission` | 2025 |
| `eccv` | `eccv` | `thecvf.com/ECCV/{year}/Conference/-/Submission` | 2024 / 2026 |
| `3dv` | `3dv` | `3DV/{year}/Conference/-/Submission` | 2025 |
| `iros` | `iros` | —（PaperPlaza；forum 值是 IEEE Xplore 文档号） | 2024 |
| `icra` | `icra` | —（PaperPlaza；同上） | 2024 |
| `siggraph` | `siggraph` | —（不在 OpenReview；摘要走 OpenAlex TOG/SIGGRAPH source） | 2026 |
| `siggraph-asia` | `siggraphasia`（页面路径 slug 仍是 `siggraph-asia`） | —（同上） | 2026 |

- **OpenReview 侧的域名因会议而异**：ICLR 是 `ICLR.cc/...`，CVPR/ICCV/ECCV 是 **`thecvf.com/{VENUE}/{year}/Conference`**（如 `thecvf.com/CVPR/2027/Conference`），3DV 是 `3DV/{year}/Conference`（不带 `.cc`）。笔记是否可搜索取决于上游：venue 组存在 + 该年投稿已公开——例如 2026-12 时 CVPR 2026 / 3DV 2025 / ICLR 2027 的 `/notes/search` 能返回笔记，而 CVPR 2027 组已建但投稿尚未公开（所有 term 返回 0）。
- **ICRA / IROS 不在 OpenReview**（PaperPlaza 投稿，OpenReview 上只有 DBLP 记录）→ 传 `--conference` 会明确报错并提示改用 papercopilot。
- **papercopilot 是九个会议通用的**：`--conf cvpr --year 2026`（也接受 `--conference`）；年份是否已同步是上游状态，页面不存在时会 404/空表。papercopilot 还支持更多会议（neurips、icml、aaai、ijcai、rss、wacv、bmvc 等），不在目录里的 slug 原样透传。
- 表格各会议差异（解析已处理）：
  - **ICCV 2023** 大部分行没有 `forum` id（空链接）→ 行仍保留，`forum` 列留空，合并时按 `idx` 作键。
  - **ECCV** 部分标题带外层双引号 → 去掉引号。
  - **CVPR 2025/2026、ICCV 2025** 的 papercopilot 行是匿名占位（标题与 forum 均为 `GF_<hash>`，decision 多为 `Unknown`）——上游当前状态；要真实标题/摘要可在 OpenReview 有公开投稿的年份用 `harvest-openreview`。
  - **ICRA / IROS** 的 `forum` 列是 IEEE Xplore 文档号；`rating` 常为 `0`（该会议不公开评审分）。
  - decision 词表随会议不同：ICLR 是 Accept/Conditional Accept/Reject；CVPR/ICCV/ECCV/3DV 是 Oral/Poster（部分含 Highlight）；ICRA/IROS 为 Poster。

### OpenReview：`notes/search` 词表扇出

`search.py harvest-openreview`（实现 `embodied_learning/search/openreview.py`）：

```bash
python3 skills/embodied-ai-literature-hub/scripts/search.py harvest-openreview \
  --invitation ICLR.cc/2027/Conference/-/Submission \
  --use-vocabulary \
  --output work/iclr2027/notes.jsonl

# 或按会议 id 自动拼 invitation（仅支持有 OpenReview venue 的会议）
python3 skills/embodied-ai-literature-hub/scripts/search.py harvest-openreview \
  --conference 3dv --year 2025 --use-vocabulary --output work/3dv2025/notes.jsonl
```

为什么不是简单翻页：

1. `/notes/search` **必须给 `term`**，且按相关度排序，没有「列出全部」的入口 → 全量覆盖只能来自很多宽词的并集。
2. 单个 term family 上限 **10000**：`offset >= 10000` 返回 400 `SearchError`。
3. 深页很慢（offset 2000 ≈ 11s、3000 ≈ 26s）→ 默认只取两页头页（`limit=1000`，offset 0 / 1000），
   靠 **185 个宽词表的词表扇出**换覆盖；2026-12 的 ICLR 2027 实测拿到 **42,548** 条不重复 notes（会议总投稿 42,762）。
4. 每页落盘一次（`notes.jsonl`，原子写），按 note id 去重；`<output-stem>.progress.json`（如 `notes.progress.json`）记 `done_terms` / `last_term`，
   中途被打断后重跑从没完成的词继续；失败的词不记为 done，下次重试。
5. 400 当作「该词到此为止」，429 按 `Retry-After` 等待，403/5xx 与传输错误退避重试。

常用参数：`--term`（重复）做定向补词，`--terms-file`（JSON 数组或每行一词），`--max-offset` 改每词取几页，`--limit` 改页大小，`--progress` 改进度文件位置。

### papercopilot：admin-ajax 批轮询

`search.py harvest-papercopilot`（实现 `embodied_learning/search/papercopilot.py`）：

```bash
python3 skills/embodied-ai-literature-hub/scripts/search.py harvest-papercopilot \
  --conf iclr --year 2027 \
  --raw-dir work/iclr2027/papercopilot \
  --output work/iclr2027/papercopilot_rows.csv

# 其他会议：换 conf/year 即可（--conf 也可写作 --conference）
python3 skills/embodied-ai-literature-hub/scripts/search.py harvest-papercopilot \
  --conference cvpr --year 2026 \
  --raw-dir work/cvpr2026/papercopilot --output work/cvpr2026/rows.csv
```

- 请求：`wp-admin/admin-ajax.php?action=load_paperlist&batch=N&mode=detail&conf=iclr&year=2027&track=main`，
  响应是 HTML 表格 + `offset` / `loaded_to` / `has_more` / `total`。
- **分页不固定**：`batch 0` 只给 100 行，之后每批 1500 行；一直拉到 `has_more` 为 false。
- 每个 batch 原始响应缓存在 `--raw-dir/batch_0000.json`…：被打断后重跑，已缓存的批直接读文件，只请求缺失批。
- 最后按 OpenReview `forum` id 去重合并、按 `idx` 排序写 CSV：
  `forum, idx, title, session, decision, rating, keywords, abstract`。
  2026-12 实测 30 批 → 42,762 条，与之前手工抓的 `papercopilot_rows.csv` **42,762 行逐字段 0 差异**
  （Accept 10,876 / Conditional Accept 19 / Reject 22,056 / Withdraw 7,561 / Desk Reject 2,250）。
- 局限性：Reject 只统计「作者选择公开」的投稿，实际 reject 可能更多；录用以服务端同步为准（OpenReview 官方 venue 回填较晚）。

## 期刊与 SIGGRAPH（OpenAlex / TOG）

期刊与 ACM TOG 轨的摘要来自 **OpenAlex**（`search.py harvest-openalex --journal <id>`，实现 `embodied_learning/search/openalex.py`）：

```bash
python3 skills/embodied-ai-literature-hub/scripts/search.py harvest-openalex \
  --journal tpami --from-date 2024-01-01 --to-date 2026-12-31 \
  --output work/journals/tpami/works.jsonl
```

- 期刊目录：`search.py list-journals` —— 当前 12 个：`tpami`、`ijcv`、`tog`、`ral`、`tro`、`ijrr`、`tip`、`tits`、`pattern-recognition`、`autonomous-robots`、`isprs-jprs`、`t-ase`（各自 OpenAlex source id 见 `embodied_learning/search/journals.py`）。
- 翻页：`page=1..N` + `per-page=200`（**cursor 分页超过第一页需要 API key**；无 key 时 page 分页可到 10000 条，够单个期刊 3 年窗口）。设置 `OPENALEX_API_KEY` 会带上 key。进度文件记 `page`，中断后重跑续页。
- 摘要：OpenAlex 返回 `abstract_inverted_index`（word→位置），`reconstruct_abstract` 还原成文本；记录字段 `journal, year, openalex_id, doi, title, abstract, abstract_source, authors, type, url`。
- Elsevier 期刊（Pattern Recognition / ISPRS JPRS）在 OpenAlex 缺摘要时，可用本地 arXiv 快照按标题匹配回填（`work/journals/backfill_arxiv_snapshot.py`，约 12% 可补；要补齐需 Elsevier ScienceDirect API key）。Springer 期刊（IJCV / Autonomous Robots）用 SpringerLink 文章页回填（`backfill_springer.py`）。
- SIGGRAPH / SIGGRAPH Asia：`papercopilot` 有录用列表（`conf=siggraph` / `siggraphasia`；2024、2025 可得），但**没有摘要**——摘要按标题/DOI 对到 OpenAlex 的 TOG works 补（`work/conferences/build_siggraph.py`）。

> 这两个抓取器只负责把「会议原始清单」落成本地文件，产出的行是**候选**而不是证据；按题面筛选、分类、写综述仍走正常流程（产物放 `work/`，不入 `evidence/`）。
