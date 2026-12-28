<div align="center">

<img src="https://raw.githubusercontent.com/XiaTian-X/xia-logo/main/muxia/latest/muxia-primary-latest.svg" alt="幕夏 MùXià" width="360">

# 幕夏 MùXià

**和 AI 一起，把你的故事拍成视频。**

[开始第一集](#开始第一集) · [制作](#制作与交接) · [旧作迁移](#续作或迁移-v100-项目) · [Git](#在本地使用-git) · [许可](#许可)

</div>

## 开始第一集

幕夏是一套视频创作模板，从一个想法或一份剧本就能开始。让能读取本仓库的 Agent 使用[幕夏主 Skill](.agents/skills/muxia/SKILL.md)，告诉它你手头有什么、这次想拿到什么。

> 请用幕夏帮我做第一集。我只有一部手机和一间旧站房，想拍一个告别的故事。对白我来写，这次只要一张能带到现场的拍摄单。

每个阶段开始前，Agent 都会先问谁来做、谁定稿，等你答复后再继续。你可以自己做、与 AI 分工，或把这一步交给 AI 独立完成。

以这场告别为例，[从分镜导出的拍摄单](CONTRIBUTING.md#从分镜导出拍摄单)会按现场拍摄顺序排列镜头，方便逐条核对机位和收音。

已有剧本也可以直接交给 Agent，说明这次是登记原稿、拆分镜，还是整理配音台本。拿到约定的稿件就可以收工。[创作与交接](.agents/skills/muxia/references/创作与交接.md)

### 在本地建立作品

当前仓库提供统一工作流的开发预览。使用 Python 3.11 或更高版本，在仓库根目录[创建并激活虚拟环境](CONTRIBUTING.md#安装与本地检查)，再运行以下命令。最后一行会打开整部作品的立项阶段，列出本轮问题。

示例按系列建第一集。独立短片把 `--kind series` 换成 `--kind single`，仍用 EP01 存放材料。内容提示核查可选。已授权新作默认时，创建作品会记录采用设置，空白分集在首次完成开工分工时固定。类型不确定先核实，已有作品见[三级设置](CONTRIBUTING.md#正式内容提示的三级设置)。

```sh
python -m pip install .
python scripts/muxia_cli.py init "制作项目/旧站房" --kind series
python scripts/muxia_cli.py episode add "制作项目/旧站房" --episode EP01
python scripts/muxia_cli.py stage open "制作项目/旧站房" --stage 01
```

收到创作者的答复后，按本轮编号登记分工。下次继续时，用第一条命令查看作品的立项进度，用第二条查看第一集的阶段和分工。[首集演练](CONTRIBUTING.md#从一部新作品走通第一张工作单)

```sh
python scripts/muxia_cli.py status "制作项目/旧站房"
python scripts/muxia_cli.py status "制作项目/旧站房" --episode EP01
```

## 制作与交接

拍旧站房那场告别时，你可以实拍站台上的人，用 AI 生成列车远去的空镜，再亲自录一段旁白。剪辑时，照着同一份分镜和剪辑表把画面与声音接起来。

| 想做什么 | 如何继续 |
| --- | --- |
| 把分镜带到现场 | 按故事顺序导出分镜表，按拍摄顺序导出拍摄单。把现场批注记回对应的镜头或台词。[现场、剪辑与交付](.agents/skills/muxia/references/现场剪辑与交付.md) |
| 分工制作与定稿 | 为图像、视频、音乐或语音准备工单。同一轮可以由你定角色图、AI 定旁白，续作时可核对缺哪些素材、哪句台词改过。[分项定稿与制作衔接](docs/设计/分项定稿与制作衔接.md) |
| 选条、剪辑与审片 | 素材到位后先选条、预览剪辑草稿。调整镜头时长时可先查看受影响的声音和字幕，再决定是否写入。本地媒体检查与粗剪需要 FFprobe 和 FFmpeg。[剪辑与成片审查](CONTRIBUTING.md#选条剪辑和审查实际交付版) |
| 调整分集顺序 | 可以给分集登记永久编号。调整播出顺序时改展示号，原目录和历史工单继续有效。[分集身份与调序](CONTRIBUTING.md#分集身份与调序) |
| 换设备续作 | 导出作品记录包，在新目录恢复。按清单另带本次剪辑或交付所需的原片、录音和成片。[携带作品记录](CONTRIBUTING.md#携带作品记录) |

已采用的工单可以交给人工执行。委托平台生成素材时，需单独授权，可通过 AWS CLI 调用 Nova Reel，或使用 Replicate。发布到 YouTube 需先审查成片，再按目标频道和可见性单独授权。平台接入处于工程预览，真实账号与媒体验收待做。[生成与发布适配](.agents/skills/muxia/references/平台适配.md)

## 续作或迁移 v1.0.0 项目

实拍版和 AI 全流程版保存在官方 `v1.0.0` 标签及该版发行附件中。[v1.0.0 发行附件](https://github.com/XiaTian-X/MuXia/releases/tag/v1.0.0)

- **按旧版续作**。沿用原项目对应的[实拍版手册](https://github.com/XiaTian-X/MuXia/blob/v1.0.0/视频制作模板（实拍版）/README.md)或 [AI 全流程版指南](https://github.com/XiaTian-X/MuXia/blob/v1.0.0/视频制作模板（AI全流程版）/SKILL.md)。
- **迁入统一工作流**。先预览分集映射与待确认项，核对后在新目录建立副本。[迁移步骤](CONTRIBUTING.md#从-v1-作品迁移)

## 在本地使用 Git

制作副本放在 `制作项目/`，联系人、场地地址和授权凭证放在 `private/`。Git 已忽略这两个目录。模板中保留占位文字，平台凭据通过本机 CLI 配置或环境变量提供。

首次克隆后，按贡献指南[启用提交前检查](CONTRIBUTING.md#启用提交前检查)。用 `git diff --cached` 核对即将提交的内容。

## 许可

夏 Xià 对幕夏的原创代码、文档、模板、规则、主 Skill、测试和配套工具采用《允夏宽松许可证》。本项目随附基准版 `2026.12.12`，接收者可对本次授权的内容完整选用该版或同一协议的任一后续正式版。[许可全文](LICENSE.md) · [授权范围与选版声明](PROJECT-RIGHTS.md) · [主 Skill 与 Git 钩子授权补充](DISTRIBUTION.md)

幕夏标识 r1 由夏 Xià 单独授权展示。本页采用《允夏品牌标识展示许可证》`2026.12.12`。在标识使用声明确定的范围内，接收者可完整选用该版或同一协议的任一后续正式版。[图样来源](https://github.com/XiaTian-X/xia-logo/tree/995827067f4b7fc45d83517e84de0846dcfe5d97/muxia/releases/r1) · [标识使用声明](https://github.com/XiaTian-X/xia-logo/blob/6956e82be53fcbc9f6db488017f78422436dbae6/README.md#使用声明) · [标识许可全文](https://github.com/XiaTian-X/xia-logo/blob/6956e82be53fcbc9f6db488017f78422436dbae6/LICENSE.md)

规夏规范副本和第三方依赖沿用各自的使用条件。[规夏规范来源与采用方式](https://github.com/XiaTian-X/GuiXia/blob/bf82acb772fc4686289cfed02d87ea21fb8f68d9/docs/README.md#其他项目怎么采用)
