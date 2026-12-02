# 幕夏 MùXià 仓库开发约定

本文件供修改仓库的开发 Agent 使用。制作一部作品从[创作 Skill](.agents/skills/muxia/SKILL.md)开始。环境与检查命令见[贡献指南](CONTRIBUTING.md)。

- 改阶段提问和产物名称先看 `rules/stages.yaml`，改记录结构先看 `rules/schemas/`。母本在 `templates/`，Python 逻辑在 `src/muxia/`，CLI 只负责输入输出。统一源码和母本在当前工作树维护；旧模板及样本以官方 [v1.0.0 标签](https://github.com/XiaTian-X/MuXia/tree/v1.0.0) 为基线。
- 写作品仅使用显式的作品根。开发和测试用临时目录与虚构资料。改状态须复用项目锁、原子写入和 schema 校验。读取状态和检查命令保持只读。
- 每个适用阶段都先问、等待用户实际答复并按轮次登记。生成工作单、批准外部生成、取得素材、完成定稿是不同的行为。只登记人稿时保留原始字节。
- 一次改动围绕一个可检验的结果。新增或修改阶段、写入、打包行为时补相应回归。提交前运行 `python scripts/check_repo.py`。发行候选运行 `python scripts/check_repo.py --release`，脚本从本地 `v1.0.0` 标签临时展开旧回归。缺标签时先用 `git fetch origin tag v1.0.0` 获取。分别记录实际执行和跳过的项目。
- 公开包通过 `packaging/` 清单构建。作品、私人 Skill ZIP、媒体、凭据和开发机绝对路径留在本地。提交、推送、打标签和发布分别按请求执行。
