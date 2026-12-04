# 幕夏 MùXià

幕夏 MùXià 是一套由 Agent 协助的视频创作模板。你可以从一句想法或已有剧本开始，每一步决定自己做、与 AI 分工，或委托 AI 独立完成。同一集可以实拍人物、生成空镜、自己录旁白，再用同一份分镜和剪辑表把它们接起来。

## 开始第一集

让能读取本仓库的创作 Agent 使用幕夏主 Skill，告诉它手头有什么、想交什么。只要一份剧本、拍摄单或录音台本，都可以在拿到文字稿时收工。[幕夏主 Skill](.agents/skills/muxia/SKILL.md)

> 请用幕夏帮我做第一集。我只有一部手机和一间旧站房，想拍一个告别的故事。对白我来写，这次只要一张能带到现场的拍摄单。

Agent 会先问这一步谁做、谁定稿。已有剧本也可以直接交给它，说明这次是登记原稿、拆分镜，还是整理配音台本。实拍、生成和引用画面可以出现在同一集里。[创作与交接](.agents/skills/muxia/references/创作与交接.md)

### 在本地建立作品

当前仓库提供统一工作流的开发预览。使用 Python 3.11 或更高版本，在仓库根目录的虚拟环境中执行以下命令。最后一行会打开立项阶段，显示本轮问题，等待创作者答复。

```sh
python -m pip install .
python scripts/muxia_cli.py init "制作项目/旧站房"
python scripts/muxia_cli.py episode add "制作项目/旧站房" --episode EP01
python scripts/muxia_cli.py stage open "制作项目/旧站房" --stage 01
```

续作时，用 `python scripts/muxia_cli.py status "制作项目/旧站房"` 查看立项进度。要看第一集的阶段和分工，在命令末尾加上 `--episode EP01`。统一入口可按故事顺序和拍摄顺序出单、回收现场批注、整理四类提示词，也可在素材到位后做选条、剪辑和成片审查。[本地安装与首集演练](CONTRIBUTING.md) · [现场、剪辑与交付](.agents/skills/muxia/references/现场剪辑与交付.md)

已采用的工单可交给人工执行，也可在单独授权后交给已配置的 AWS CLI、Replicate 或 YouTube 接口。平台接入处于工程预览，真实账号与媒体验收待做。[生成与发布适配](.agents/skills/muxia/references/平台适配.md)

同一轮可以由你定角色图、AI 定旁白。回到项目时，Agent 可以指出哪一条素材还没交、哪一句改过词。选条后可先预览剪辑草稿，调整镜头时长时查看会移动的声音和字幕，再决定是否写入。[分项定稿与制作衔接](docs/设计/分项定稿与制作衔接.md)

## 续作或迁移 v1.0.0 项目

实拍版和 AI 全流程版保存在官方 `v1.0.0` 标签及该版发行附件中。已有项目可继续使用对应版本，也可以先用统一入口预览迁移，在新目录建立副本。[v1.0.0 发行附件](https://github.com/XiaTian-X/MuXia/releases/tag/v1.0.0) · [实拍版手册](https://github.com/XiaTian-X/MuXia/blob/v1.0.0/视频制作模板（实拍版）/README.md) · [AI 全流程版指南](https://github.com/XiaTian-X/MuXia/blob/v1.0.0/视频制作模板（AI全流程版）/SKILL.md) · [迁移步骤](CONTRIBUTING.md#从-v1-作品迁移)

## 在本地使用 Git

仓库已忽略 `制作项目/` 和 `private/`。制作副本放在 `制作项目/`，联系人、场地地址和授权凭证放在 `private/`。模板中的相应字段保留占位文字，平台密钥通过环境变量提供。

首次克隆后，在仓库根目录运行以下命令启用提交前检查。检查需要 Python 3，会拦截被强制暂存的忽略文件及常见明文密钥。

```sh
git config --local core.hooksPath .githooks
```

提交前可用 `git diff --cached` 核对即将提交的内容。
