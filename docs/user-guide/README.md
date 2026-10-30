# 使用文档

具身智能证据知识库（Embodied AI Evidence Hub）的使用指南。文档按任务组织，从安装到跑通一条完整综述。

## 目录

| 章节 | 内容 |
|---|---|
| [安装](installation.md) | 环境要求、克隆、可选的 `pip install` 与控制台命令 |
| [快速上手](getting-started.md) | 本地打开 Wiki、跑测试、构建发布站 |
| [Wiki 导览](wiki-walkthrough.md) | **截图带路**：读综述、发起工作流；TEST 挂载与 Kaggle 自建两条启动路径 |
| [综述流水线](review-pipeline.md) | 从研究问题到已发布综述：`run.py launch` / `run.py pipeline` |
| [单篇工具](single-paper.md) | 速读卡、汇报 deck、论文对话 |
| [Wiki 使用](wiki.md) | 本地研究 Wiki 参考：服务端参数、阶段卡片语义、修订成稿 |
| [CLI 参考](cli-reference.md) | 六域 dispatcher 与全部子命令 |

## 先读哪一篇

- **只想读综述**：直接打开[在线站点](https://yuanzh0u.github.io/embodied-learning/)，或看[Wiki 导览](wiki-walkthrough.md)。
- **想在浏览器里跑一篇新综述**：[Wiki 导览](wiki-walkthrough.md)的「创建 Wiki 工作流」。
- **想跑一篇新综述（命令行）**：[综述流水线](review-pipeline.md)。
- **想精读一篇论文**：[单篇工具](single-paper.md)。
- **想接入 Agent**：[快速上手](getting-started.md)的「交给 AI Agent」一节，以及仓库根的 `AGENTS.md`。

## 文档与代码的边界

- 本目录是**给人看的使用文档**。
- `scripts/README.md` 是运维层脚本地图（含并发锁、harness、能力状态表），面向维护者。
- `CLAUDE.md` / `AGENTS.md` 是 Agent 的上下文加载约定，不是用户手册。
- `docs/adr/` 是架构决策记录，解释「为什么」。
- `docs/seo-geo-release-runbook.md` 是发布后的搜索引擎 / GEO 监测手册。
