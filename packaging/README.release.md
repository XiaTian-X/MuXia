# 幕夏 MùXià 创作模板

本包带有统一创作指南、空白母本、规则和本地项目工具。让创作 Agent 使用幕夏，再说出这次想交什么。例如“我只有一部手机和一间旧站房，想拿到第一集的拍摄单”。Agent 会先和你约定分工。[主 Skill](.agents/skills/muxia/SKILL.md)

## 许可

夏 Xià 对本包中有权授权的幕夏原创内容采用《允夏宽松许可证》。本包随附基准版 `2026.12.12`，接收者可完整选用该版或同一协议的任一后续正式版。[许可全文](LICENSE.md) · [授权范围与选版声明](PROJECT-RIGHTS.md) · [主 Skill 授权与包内路径](DISTRIBUTION.md)

## 建立作品与首集

在解压目录打开终端，使用 Python 3.11 或更新版本。先安装[项目依赖](pyproject.toml)，再新建作品和第 01 集。

示例是独立短片，EP01 只用于存放材料。拍系列时改为 `--kind series`。已授权的新作默认会在创建时记录，空白集首次确认开工分工才固定。未启用内容提示核查时可以直接创作。

```sh
python -m pip install .
python scripts/muxia_cli.py init "../制作项目/我的短片" --kind single
python scripts/muxia_cli.py episode add "../制作项目/我的短片" --episode EP01
python scripts/muxia_cli.py stage open "../制作项目/我的短片" --stage 01
```

开场命令保存项目级立项问题，等创作者的实际答复再开始。纯文字工作可以直接使用[创作与交接指南](.agents/skills/muxia/references/创作与交接.md)。独立专业提示词包由使用者另行提供。作品记录、原片和生成素材保存在自己的制作目录。

系列需要调序时，先用 `episode identity-plan` 预览分集登记或展示号变化，核对后用 `episode identity-apply` 确认。日常制作继续使用原目录号。带永久编号的作品使用第 6 版记录包，换机后核对原集，再用 `--rebind` 预览位置绑定并确认。

### 可选的内容提示核查

用 `python scripts/muxia_cli.py special defaults --json` 只读查看个人默认。正式核查另需按[规夏取用说明](https://github.com/XiaTian-X/GuiXia/blob/cb1164cf3d67c171451e7b73429cbf9bb09e420a/docs/special/README.md#取用)核准完整的 `apply-video-notice-standard` 0.1.0 和同版规范。两者均不随幕夏分发。独立导入幕夏 Skill 只提供操作指引，不能代替本地工具执行核查。

首次设置用 `special defaults --help`，已有作品用 `special policy --help`。先看当前选择和操作范围，仅在本人明确授权后变更。运行、保存、原件找回销项分别决定。换版与重复报缺详见[专项核查与恢复](.agents/skills/muxia/references/专项核查与恢复.md)。

后版取代旧试排时，可按本人逐项决定用 `special supersede` 预览，撤回取代用 `special reopen`。原批准条件不变。写入此类事件后请继续使用能读取新事件的版本。详见[旧试排的取代与重开](.agents/skills/muxia/references/专项核查与恢复.md#已由后版取代的旧试排)。

在同一台 Mac 的启动 APFS 数据卷上，可用 `special location 作品根 --json` 预览原目录的专项位置核验。每个作品在原址分别固定后，设备号变化时可自动核实原件。同卷改址须另行确认，先读[本机位置与迁址步骤](.agents/skills/muxia/references/专项核查与恢复.md#核对本机位置与迁址)。复制、换机和跨卷不得自动沿用旧授权。

## 从台词生成配音工单

从空白起稿时可先取用剧本母本。将带台词编号的工作稿放在本集 `剧本.fountain`，用语音任务母本填写本集 `提示词/语音任务.yaml`。角色需要统一声线时，可填写作品的 `系列设定/声音卡.yaml`。[剧本母本](templates/episode/剧本.fountain) · [语音任务母本](templates/episode/语音任务.yaml) · [声音卡母本](templates/project/声音卡.yaml)

取得第 04 阶段的实际答复后，用 `export` 取走人工录音台本或模型文字稿。下面假定当前轮次是 R001，本集已有任务 A01。

```sh
python scripts/muxia_cli.py export "../制作项目/我的短片" --episode EP01 --run R001 --kind voice --task A01 --json
```

由约定的定稿人选定后，可用 `voice adopt` 登记导出结果中的完整摘要。跨设备的记录包会带上已采用的语音工单及其历史版本。录音与实际合成另在素材制作阶段办理。

## 资料盘点与增量保存

用 `python scripts/muxia_cli.py library --help` 查看盘点、增量保存、角色整理和波形缓存隔离入口。先核对预览，保留原作品，用新目录还原。详见[资料保存与独立恢复](.agents/skills/muxia/references/现场剪辑与交付.md#盘点与保存作品资料)。

## 本地互动审阅

完整解压包可运行 `python scripts/muxia_cli.py review --help`。用 `board` 逐镜看图、预演和导出批注，`cue` 对画跟读，`watch` 看单版或对照两版。用 `desk` 按核准的剪辑计划把三者连起来。生成独立目录后先用 `verify` 核对作品与副本，或用 `inspect` 仅核对副本。打开 `index.html` 审阅，关闭前保存进度。全开源用字请指定核准的字体及配套许可。媒体需要 FFmpeg 和 FFprobe。详见[离线审阅的输入、时码与交接](.agents/skills/muxia/references/现场剪辑与交付.md#离线审阅副本)。

## 分镜、后期与旧项目

阶段 03 导出故事顺序的分镜表，阶段 04 导出现场顺序的拍摄单。纸面改动可以按镜头或台词编号登记，再交对应阶段的定稿人合入。图像、视频与音乐任务使用同一份分集任务表，语音使用独立台本。本地入口为 `export --kind storyboard`、`export --kind shooting` 和 `export --kind creative`。[创作任务母本](templates/episode/创作任务.yaml)

已有实际素材时，可用 `media register` 登记文件，用 `media select` 选用镜次。第 06 阶段先 `edit handoff`、后 `edit receive` 交接剪辑表，再用 `edit render` 生成粗剪。媒体功能需要 FFprobe、FFmpeg，粗剪使用 H.264 与 AAC。第 07 阶段登记实际导出版的审查依据，第 08 阶段可准备离线渠道材料。各命令所需参数见 `python scripts/muxia_cli.py --help` 及子命令的帮助。[现场、剪辑与交付](.agents/skills/muxia/references/现场剪辑与交付.md)

已采用的工单可交给人工执行，也可在单独授权后交给已配置的 AWS CLI、Replicate 或 YouTube 接口。平台接入处于工程预览，真实账号与媒体验收待做。[生成与发布适配](.agents/skills/muxia/references/平台适配.md)

需要分别定稿时用 `work decide`，对照已采用稿用 `diff`。开始回收素材后，`check` 会列出待交或待复核的镜头及声音。选条后可用 `edit draft` 预览剪辑表，修改时长用 `edit retime` 查看关联时间位置。按本轮约定确认后才写回。

两套 v1 模板可从官方固定版本取得。[v1.0.0 发行附件](https://github.com/XiaTian-X/MuXia/releases/tag/v1.0.0)

已有 v1 作品时，先运行 `python scripts/muxia_cli.py migrate plan 旧作品路径 新作品路径` 查看映射与冲突，再用同样的路径执行 `migrate apply`。重导冲突可在预览时加 `--diff` 查看双方内容。`migrate catalog` 列出可转入的旧条目，`migrate transfer` 按预览摘要确认具体原件、选段或候选成片。

## 带走制作记录

在解压目录运行 `python scripts/muxia_cli.py record pack "../制作项目/我的短片" --json`。返回的 `data.path` 相对作品根目录。将记录包交给另一台电脑后，用下列命令恢复到新目录，把最后的示例路径换成收到的 ZIP。

```sh
python scripts/muxia_cli.py record restore "../制作项目/我的短片续作" --archive "../收到的文件/作品记录.zip"
```
