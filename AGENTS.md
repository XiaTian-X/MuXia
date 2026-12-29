# 幕夏 MùXià 仓库开发约定

本文件供开发 Agent 维护仓库时使用。制作作品从[创作 Skill](.agents/skills/muxia/SKILL.md)开始。涉及已有栏目设计、动效选用或跨项目返修、交接时，即使创作者没提设计方，也按其中的[关联设计核对](.agents/skills/muxia/references/创作与交接.md#只读核对关联设计)主动查证。维护系统本身不触发查询。

- 改阶段提问和产物名称先看 `rules/stages.yaml`，改记录结构先看 `rules/schemas/`。母本在 `templates/`，Python 逻辑在 `src/muxia/`，CLI 只负责输入输出。统一源码和母本在当前工作树维护；旧模板及样本以官方 [v1.0.0 标签](https://github.com/XiaTian-X/MuXia/tree/v1.0.0) 为基线。
- 写作品仅使用显式的作品根。开发和测试用临时目录与虚构资料。改状态须复用项目锁、原子写入和 schema 校验。读取状态和检查命令保持只读。
- 维护创作流程时，确保每个适用的创作阶段都先提问、等待创作者实际答复并按轮次登记。分别记录生成工作单、批准外部生成、取得素材和完成定稿。只登记人稿时保留原始字节。
- 一次改动围绕一个可检验的结果。新增或修改阶段、写入、打包行为时补相应回归。提交前必须运行常规检查，发行候选必须运行发行检查。命令、前置条件和结果记录见[安装与本地检查](CONTRIBUTING.md#安装与本地检查)。
- 公开包按 `packaging/release.toml` 构建。作品、私人 Skill ZIP、媒体、凭据和开发机绝对路径留在本地。提交、推送、打标签和发布分别按请求执行。

<a id="采用规夏-readme-规范"></a>

## 按任务取用规夏 1.x 正式规范

执行前按目标仓、操作对象和预期影响（含间接写入）逐项核对下表，任一变化时重新判断。读取所有命中项，未命中时跳过清单和正文。跨仓分别核对入口、授权和结果，不互相继承。

- 仅用现有功能创作或交接作品（含作品目录的 `README.md`）、记录反馈、查询用法、启动命令或普通历史、用已确认的本地输入离线重建时跳过。为推送审查新增历史仍属 Git 任务。
- 从反馈转入修复工具或修改母本前核对授权。回到作品时核对原轮次、原稿和待答事项，修复授权不含改写作品或代答。

| 何时读取 | 规夏原路径 | 在幕夏如何执行 |
| --- | --- | --- |
| 规划、实施、修复或验收开发变更 | `docs/development-workflow.md` | 按[变更风险](CONTRIBUTING.md#从变更到验收)确定必验项与记录。普通或高风险改动需要模板时再取 `docs/templates/change-brief.md`。 |
| 开发任务的分工、交接、整合或独立复审 | `docs/agent-collaboration.md` | 按[协作与交接](CONTRIBUTING.md#协作与交接)确定写入方、整合人和复审者。 |
| 准备、审查或执行提交与推送，或核对远端交付 | `docs/git-workflow.md` | 按[评审与发行](CONTRIBUTING.md#评审与发行)中获准的步骤执行。 |
| 编写、修改或审查仓库根 `README.md`，或更改影响该页的配置、模板、生成逻辑 | `docs/project-readme.md` | 明确页面范围、生成来源及各区最终写入方。区分必须项与建议项，逐项记规则、位置、证据、结论和建议。只读审查不改文件。 |

1. 每个新任务首次触发时读取一次[正式清单](https://raw.githubusercontent.com/XiaTian-X/GuiXia/main/latest/manifest.json)。同一任务追加范围或交接时复用已核验的清单和提交，按职责只补读缺少的适用原文。清单必须恰含 `version`、`released_at`、`source_commit`、`files` 四个字段，所有层级禁止重复键。版本须为主版本 1 的三段十进制正式号，各段无前导零。发布日期须为不晚于北京时间当天的有效日期 `YYYY-MM-DD`。
2. 用 40 位小写十六进制的 `source_commit` 和上表原路径替换 `https://raw.githubusercontent.com/XiaTian-X/GuiXia/{source_commit}/{path}` 中的占位符。先按 `files` 中该路径的 64 位小写十六进制 SHA-256 核对原始字节，再读正文。记录实际版本、完整提交和校验结果。
3. 涉及名称或跨仓关系时，从同一提交另读 `registry/projects.toml`，核对 `projects.muxia` 的仓库为 `https://github.com/XiaTian-X/MuXia`。登记独立于 `files`，身份不明时单列「待确认」。
4. 清单无效、版本越界、缺少必需文件、摘要不符或来源无法核实时，相关符合性记「待确认」，说明原因并暂停相关写入。跨主版本先评估迁移。仅在维护者明确指定固定回退后，整次按该提交重核并记录原因。新增规范需另行确认采用。

[原固定副本](docs/standards/guixia/project-readme.md)仅供历史对照，来自[规夏原提交](https://github.com/XiaTian-X/GuiXia/blob/bf82acb772fc4686289cfed02d87ea21fb8f68d9/docs/project-readme.md)，SHA-256 为 `23579f0ccbe8d8ce95341966372fef952a4e047e4df176ee7a7e69e7af6c44f4`。
