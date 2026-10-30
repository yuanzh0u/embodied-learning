# Wiki 导览：阅读与发起工作流

这份文档是**浏览器侧**的使用指南：怎么读一份已发布的综述、怎么在页面上发起一条新的综述工作流。
只讲**看什么、点哪里**，不涉及命令行运维。

启动方式有两条，先跑通任意一条再往下看。

## 启动 Wiki

### 路径 A：TEST 共享盘（推荐起步）

局域网共享盘上已经备好 wheel、知识库和 arXiv 元数据库，三步到位。

```bash
# 1. 挂载共享盘（$user / $password 换成你的凭据）
sudo mount -t cifs //192.168.3.2/TEST /mount/TEST \
  -o username=$user,password=$password,uid=$(id -u),gid=$(id -g),actimeo=0

# 2. 安装（自包含 wheel，含三棵技能树）
pip install embodied-learning -f /mount/TEST/python_packages/

# 3. 启动 Wiki，指向共享知识库
serve_research_wiki --open --kb-root /mount/TEST/public/wiki/
```

浏览器打开 `http://127.0.0.1:8018`。共享库上已有 settle 过的综述与论文池，页面直接可读。

> `--kb-root` 指向的目录必须已存在 `knowledge/literature-review-catalog.md`；
> **显式传入的 `--kb-root` 不会被自动创建**（只有不传参时的默认位置 `~/Documents/arxiv` 才会做首启骨架）。

### 路径 B：不挂载，自建本地环境

没有共享盘时，从 GitHub 装代码、从 Kaggle 拿 arXiv 元数据。

```bash
# 1. 安装（local-db 分支；wheel 自包含三棵技能树）
pip install git+https://github.com/yuanzh0u/embodied-learning.git@local-db

# 2. 下载 arXiv 元数据快照（Kaggle 数据集 Cornell-University/arxiv）
pip install kaggle                 # 若还没有 CLI；先在 Kaggle 网站生成 API token
kaggle datasets download -d Cornell-University/arxiv
unzip arxiv.zip -d ~/Documents/arxiv/

# 3. 转成本库依赖的 SQLite/FTS5 库（一次性，分钟级）
#    build-snapshot-db 未注册成控制台命令，从包内技能树调用：
SEARCH=$(python3 -c "import pathlib, wiki_scripts; print(pathlib.Path(wiki_scripts.__file__).resolve().parent / 'skills/embodied-ai-literature-hub/scripts/search.py')")
python3 "$SEARCH" build-snapshot-db \
  --snapshot-jsonl ~/Documents/arxiv/arxiv-metadata-oai-snapshot.json \
  --db             ~/Documents/arxiv/arxiv-metadata-oai-snapshot.sqlite

# 4. 启动（默认知识库就是 ~/Documents/arxiv）
serve_research_wiki --open
```

Kaggle 数据集 `Cornell-University/arxiv` 只有一个文件
`arxiv-metadata-oai-snapshot.json`（约 5.6 GB，**JSONL**——每行一个 JSON 对象，
字段含 `id` / `title` / `abstract` / `authors` / `categories` / `versions` / `update_date`）。
`build-snapshot-db` 吃这份 JSONL，产出约 7.5 GB 的 SQLite（FTS5 全文索引）；
**目标 `.sqlite` 路径必须不存在**（O_EXCL 建库，覆盖需先删旧文件）。

> 从 GitHub 克隆仓库也能跑同一个脚本
> （`python3 skills/embodied-ai-literature-hub/scripts/search.py …`），适合要看 `docs/` 与测试的开发者。
> 纯使用者走上面的 wheel 路径即可。

建好的库路径记下来，发起工作流时通过 `--arxiv-snapshot /path/to/arxiv-metadata-oai-snapshot.sqlite`
交给流水线做离线检索（无外网 / arXiv 限流时走这条路）。

### 建议：元数据库拷本地

**arXiv 元数据库放本地盘，不要长期挂在 CIFS 上跑检索。** 7.5 GB 的 FTS5 库随机读密集，
网络盘延迟会把「秒级查询」拖成分钟级。共享盘上的
`/mount/TEST/public/wiki/arxiv-metadata-oai-snapshot.sqlite` 拷一份到本地：

```bash
cp /mount/TEST/public/wiki/arxiv-metadata-oai-snapshot.sqlite ~/Documents/arxiv/
```

知识库本身也建议在本地工作。阅读已发布综述可以直接 `--kb-root /mount/TEST/public/wiki/`；
但**发起新工作流、跑速读、写修订**都写库，写在本地更快也更稳：

| 目录 | 作用 | 共享盘上大小 | 要不要拷 |
|---|---|---:|---|
| `knowledge/` | catalog 路由层 | 12 KB | 要（很小） |
| `wiki/` | 阅读前端与快照 | 23 MB | 要 |
| `evidence/` | 已 settle 的 run 交付物 | 420 MB | 建议 |
| `pool/` | 论文全文池 | 2.2 GB | 按需 |
| `work/` | 进行中的 run | 2.2 GB | 不用（工作产物） |
| `arxiv-metadata-oai-snapshot.sqlite` | 离线检索库 | 7.5 GB | **要（放本地盘）** |

起步最小集：`knowledge/` + `wiki/` + `evidence/` + 元数据库，约 8 GB。

## 阅读 Wiki

### 首页：按研究领域找

![Wiki 首页](assets/wiki-home.jpg)

左侧是**研究领域树**（`EA-DATA` / `EA-SENSOR` / … 路由到主题卡与综述），顶部是跨专题全文搜索框。
点领域展开综述列表，点条目进入正文。右上角「与 Claude 讨论」是研究助手入口。

### 三版本切换

![科研备忘录](assets/wiki-article-keyan.jpg)

![知乎解释版](assets/wiki-article-zhihu.jpg)

同源证据、三种文风，用正文上方的**风格标签**切换：

| 标签 | 文体 | 适合 |
|---|---|---|
| 科研备忘录（keyan） | 结论—机制—证据链 | 快速判断「信不信」 |
| 知乎解释版（zhihu） | 叙事长文，直觉误判开路 | 转述给同行 |
| 小红书版（xiaohongshu） | 短帖 | 社交渠道摘要 |

旁边的 **`V1` 下拉**是修订版本链（基底成稿 = v0，修订依次 v1、v2…）。
默认落在 **latest**，不会停在过期的 v0。

**修订成稿**（已 settle 的综述做追加式修订）：页面「修订成稿」开关 → 选文体 → 生成
`evidence/<run>/revisions/<style>-v<N>.md`。基底成稿 = v0，首次修订 = v1；
版本名机械化递增，版本变迁由研究范围描述承载。规则：

- 快照构建器把每个修订版本当作独立版本键（`keyan-v1`）排在基底文体之后；
- 基线交付物、`run.json`、`trace-map.json`、`evidence-appendix.md` **永不改写**；
- 修订只用该 run 已有的证据集，不引入新证据。

### 证据抽屉

![证据抽屉](assets/wiki-evidence-drawer.jpg)

正文里的每条综合判断都能点「查看证据」展开到**证据事件**：出自哪篇论文、定位锚（章节标题或
Q&A 编号）、stance（`support` / `limit` / `conditional` / `gap`）、confidence
（`direct` / `citation-supported` / `inference`）。

**标成 `inference` 的是推断，不是论文原话。** 这是本库的证据纪律——候选论文永远不是正式证据，
网页/社媒结果只是低置信度校准，升格条件是 arXiv 全文核验过且 claim-support audit 通过。

### 全文搜索

![全文搜索](assets/wiki-search.jpg)

顶部搜索框（或按 `/`）跨专题检索。结果按专题分组，点进对应版本正文。

## 创建 Wiki 工作流

首页 hero 框输入研究主题，回车进入**采访卡**。整条链路是：采访卡 → 无头流水线 → 阶段卡片 → 发布进快照。
与命令行 `run.py launch` 跑的是同一条链路，不必碰命令行。

### 采访卡：八个问题

![采访卡](assets/wiki-interview.jpg)

| # | 问题 | 选项 | 说明 |
|---|---|---|---|
| ① | 综述模式 | `rapid` / `scoping` / `systematic` | 对应引用篇数地板 6 / 10 / 15 |
| ② | 检索范围 | 近 1/3/5/10 年，或自定义 | 自定义填 `YYYY-MM-DD..YYYY-MM-DD` |
| ③ | 目标风格 | 仅科研备忘录 / 仅知乎解释版 / 三风格全套 | 不选全套 = 只交付一篇 |
| ④ | 检索策略 | 智能（推荐）/ 快速 / 种子扩张 | 智能走分类法 + 动态查询 |
| ⑤ | 选文策略 | `smart-jev`（推荐）/ 执行模型 / `bm25` / 影响力 / 关键词 | `smart-jev` 需 System One 端点 |
| ⑥ | 种子论文 | arXiv ID，逗号分隔（可选） | 强制排到深读队列最前 |
| ⑦ | 关注重点 | 自由文本（可跳过） | 写进 focus，约束检索与成稿 |
| ⑧ | 执行模型 | `glm-5.3-flash` / `deepseek-v4-flash-vision-exp` / `opus` | 写作会话与执行模型选文共用 |

默认组合（`rapid` + 近 3 年 + 智能检索 + `smart-jev`）适合先探一探；要出可引用的系统综述再选
`systematic`。**填完点「确认，开始综述」才会真正起跑**——采访卡本身是纯前端的，不确认不会有任何动作。

前置条件：

- 本机 `claude` 在 PATH 上并已登录（无头代理要跑深读与成稿）；
- 选文策略选 `smart-jev` 时还要 System One 端点环境变量
  （`EMBODIED_SYSTEM_ONE_URL` / `EMBODIED_SYSTEM_ONE_API_KEY`，缺省可从 `ANTHROPIC_*` 推导）。

### 阶段卡片：看进度

![工作流面板（停靠）](assets/wiki-workflow.jpg)

![阶段卡片（全宽）](assets/wiki-workflow-focus.jpg)

确认后侧面板自动打开，按时间顺序吐出**阶段卡片**：

```
初始化 → 查询规划 → arXiv 检索 → 全文挖掘 → 综述包 → 成稿撰写 → 审计门 → 落盘发布
```

每张卡片只放它自己的动作；工具行按命令/文件名归属阶段，归属不了的进中性的「其他动作」卡。
**审计门卡片会折叠显示 `check-bundle` / `audit-citations` / `finalize` 的输出**，失败时展开看原因。

几点体感预期：

- **长时间静默是正常的**——深读与成稿是长任务，页面保持可见即可。
- **页面刷新不丢进度**：重新打开会从 `api/workflow/state` 回放 `dialog/journal.jsonl`，接续当前工作流。
- **对大纲提修改意见**：中途在输入框打字即可，或回复「继续」。收尾消息重述阶段链只是叙述，
  不会把工作流拨回已完成阶段。
- **不要对同一主题重复启动**：并发 launch 会截断 registry。看到已有 in-progress run 就用续跑。
- 跑完（`落盘发布`）自动重建 wiki 快照，新综述出现在左侧列表。

工作流面板右上角还有三个按钮：**主题对话**（聊这篇综述）、**论文对话**（按 arXiv ID 聊单篇）、
**工作流**（本面板）；⤢ 是全宽切换。

### 引用篇数地板

`finalize` 有一道**引用篇数地板**门禁，数的是不重复的已引用论文：

| 综述模式 | 深读上限 | 引用篇数地板 |
|---|---:|---:|
| `rapid` | 12 | 6 |
| `scoping` | 22 | 10 |
| `systematic` | 43 | 15 |

不足则提示续跑补深读。精读数量不够时会停轮汇报已读列表，等你决策（扩大范围 / 补充信息），
不会薄审落盘。

## 常见问题

**页面打不开 / 端口冲突**：`serve_research_wiki --open --port 8020`，或先
`serve_research_wiki --close`。端口被占时会先核对占用者服务的是不是同一个知识库；
**同一个库**就复用并提示，**不同的库**直接报错退出并给出关闭或换端口两条路。

**「工作流」按钮是灰的**：工作流需要 `claude` CLI + 可解析的流水线根目录。
`pip install` 出的 wheel 自带技能树，只要 `claude` 在 PATH 上就能开；纯阅读模式
（`--no-chat`）下工作流不可用。

**检索很慢**：元数据库在 CIFS 上。拷到本地盘后把路径传给
`--arxiv-snapshot /path/to/arxiv-metadata-oai-snapshot.sqlite`。

**Kaggle 下载失败**：确认 `~/.kaggle/kaggle.json` 凭据存在，或直接在网页上下载
`arxiv-metadata-oai-snapshot.json` 后走 `build-snapshot-db` 那一步。

**新综述没出现在页面上**：跑完落盘会重建快照；等一下或重启 serve。

**想换知识库**：`serve_research_wiki --open --kb-root /path/to/kb`，路径下要有
`knowledge/` 与 `evidence/`。

**多机共用一个库**：知识库放 CIFS 挂载上多机共用是安全的（跨进程协调走
`<kb-root>/.locks/` 的锁文件，不用 flock）；但**同一个 run 目录**仍只应由一个工作流驱动。
