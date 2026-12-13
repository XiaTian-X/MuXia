# 幕夏 MùXià 仓库开发约定

本文件供修改仓库的开发 Agent 使用。制作一部作品从[创作 Skill](.agents/skills/muxia/SKILL.md)开始。环境与检查命令见[贡献指南](CONTRIBUTING.md)。

- 改阶段提问和产物名称先看 `rules/stages.yaml`，改记录结构先看 `rules/schemas/`。母本在 `templates/`，Python 逻辑在 `src/muxia/`，CLI 只负责输入输出。统一源码和母本在当前工作树维护；旧模板及样本以官方 [v1.0.0 标签](https://github.com/XiaTian-X/MuXia/tree/v1.0.0) 为基线。
- 写作品仅使用显式的作品根。开发和测试用临时目录与虚构资料。改状态须复用项目锁、原子写入和 schema 校验。读取状态和检查命令保持只读。
- 每个适用阶段都先问、等待用户实际答复并按轮次登记。生成工作单、批准外部生成、取得素材、完成定稿是不同的行为。只登记人稿时保留原始字节。
- 一次改动围绕一个可检验的结果。新增或修改阶段、写入、打包行为时补相应回归。提交前运行 `python scripts/check_repo.py`。发行候选运行 `python scripts/check_repo.py --release`，脚本从本地 `v1.0.0` 标签临时展开旧回归。缺标签时先用 `git fetch origin tag v1.0.0` 获取。分别记录实际执行和跳过的项目。
- 公开包通过 `packaging/` 清单构建。作品、私人 Skill ZIP、媒体、凭据和开发机绝对路径留在本地。提交、推送、打标签和发布分别按请求执行。

## 采用规夏 README 规范

- 编写、修改或审查根目录 `README.md`，以及改动会影响该页的配置、模板或生成逻辑时，先按下列方式取用规夏 `docs/project-readme.md`。仅查启动命令、处理无关代码或用已确认的本地输入离线重建时跳过。
- 每次任务只读取一次[规夏正式清单](https://raw.githubusercontent.com/XiaTian-X/GuiXia/main/latest/manifest.json)，只接受 `version`、`released_at`、`source_commit`、`files` 四个字段，所有层级禁止重复键。`version` 须为主版本 1 的三段十进制正式号，各段无前导零。`released_at` 须为不晚于北京时间当天的有效日期 `YYYY-MM-DD`。
- 用清单中 40 位小写十六进制的 `source_commit` 和规范原路径替换 `https://raw.githubusercontent.com/XiaTian-X/GuiXia/{source_commit}/{path}` 中的占位符，先按 `files` 中该路径的 64 位小写十六进制 SHA-256 校验原始字节，再读正文。任务内复用同一清单和提交，记录实际版本、完整提交与校验结果。
- 核对名称或跨仓关系时，另从同一提交读取 `registry/projects.toml`，核对 `projects.muxia` 的仓库为 `https://github.com/XiaTian-X/MuXia`。登记独立于 `files`。身份不明时单列「待确认」。
- 清单或来源无法核实、缺项、版本越界或摘要不符时，相关符合性记「待确认」，说明原因并暂停相关写入。跨主版本需评估迁移。仅在维护者明确指定固定回退后，整次按该提交重新核对并记录原因。保留[原固定副本](docs/standards/guixia/project-readme.md)供历史对照。
- 明确审查范围，核对页面来源及各区域的最终写入方。区分必须项与建议项，逐项记录规则、位置、证据、结论与建议。只读审查时不改文件。
