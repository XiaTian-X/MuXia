# 开发幕夏 MùXià

维护者先按变更影响选择验证入口。创作演练从[第一张工作单](#从一部新作品走通第一张工作单)开始，已有作品可按[迁移步骤](#从-v1-作品迁移)操作。[仓库约定](AGENTS.md) · [工程结构与验证矩阵](docs/设计/工程结构与开发规范.md) · [创作与数据设计](docs/设计/统一创作模板重构方案.md)

## 安装与本地检查

在仓库根使用 Python 3.11 或更新版本运行 `python -m venv .venv`。macOS 和 Linux 用 `source .venv/bin/activate` 激活，Windows PowerShell 用 `.venv\Scripts\Activate.ps1`。

制作作品时，按[在本地建立作品](README.md#在本地建立作品)继续安装。维护仓库时，在虚拟环境中运行 `python -m pip install -e ".[dev]"` 安装开发依赖，并[启用提交前检查](#启用提交前检查)。

| 需要验证什么 | 命令 | 如何判断 |
| --- | --- | --- |
| 安装后或编辑文档、规则、模板时快速检查 | `python scripts/check_repo.py --static-only` | 核对文档、示例、schema、源码和包内资源。改过的章节锚点和使用路径需另行核对。 |
| 开发中需要禁用联网和子进程 | `python scripts/check_repo.py --offline` | 在静态检查基础上核验两个临时 ZIP 并运行隔离测试。输出逐项列明留待常规检查的用例与原因。 |
| 开发中只复验一组行为 | 如 `python -m unittest tests.workflow.test_stages` | 用同一输入复现问题，再核对修复、邻近阶段和失败路径。 |
| 常规检查（每次提交前必跑） | `python scripts/check_repo.py` | 运行静态检查和完整 v2 测试套件。记录执行结果和跳过原因，跳过的必验项须补跑。 |
| 发行检查（发行候选必跑） | `python scripts/check_repo.py --release` | v2 必须零跳过，另从固定标签临时展开并运行 v1 真实媒体回归。 |

媒体实测需要在 `PATH` 中能找到 `ffmpeg` 和 `ffprobe`。发行检查还需要本地 `v1.0.0` 标签，缺少时用 `git fetch origin tag v1.0.0` 获取。[旧版基线](https://github.com/XiaTian-X/MuXia/tree/v1.0.0)

### 启用提交前检查

本仓库的[提交前钩子](.githooks/pre-commit)需要 Python 3，会拦截被强制暂存的忽略文件和常见明文密钥。

在仓库根目录运行 `git config --show-origin --get core.hooksPath` 查看配置来源。即使没有自定义配置，也要用 `git rev-parse --git-path hooks` 找到当前钩子目录，检查已有钩子。

**下面的命令会覆盖本仓库的 `core.hooksPath` 设置，也会影响共用此配置的其他工作树。** 切换到 `.githooks/` 后，Git 将不再自动运行原目录中的钩子。确认已处理需要保留的钩子后再执行。

```sh
git config --local core.hooksPath .githooks
```

## 从变更到验收

先核对仓库、分支、起点、已暂存和未暂存差异以及未跟踪文件。说清谁要用哪个入口、预期看到什么、哪些已有行为必须保留。影响不明时先只读核查。先排查高风险，再判断是否满足小改条件，其余按普通改动处理。

| 影响 | 怎样推进 | 最少记录 |
| --- | --- | --- |
| 小改动，例如修正文档错字 | 范围明确、可撤回且行为和约定不变时，直接改并核对受影响的入口。 | 回复中写明改动、验证方式与结果。 |
| 普通改动，例如新增一种工单 | 先定位规则、母本和写入方，确定主路径、失败恢复和兼容性，再按依赖分步实施。 | 在工单、计划或交接记录中填写下方的普通改动记录。 |
| 高风险，例如迁移或删除既有数据、改变公开接口或权限、正式发布 | 先在隔离副本验证恢复或补救。执行每个高风险步骤前，核对该步明确授权、独立复审结论和前置必验结果。任一条件未满足就暂停该步及依赖动作。 | 在普通改动记录上补充受影响对象、分步验证、停止条件、复审结论、恢复证据和授权范围。 |

**普通改动记录**　写明现状与依据、目标、范围和非目标、不变项。实施前给每个预期结果标注必验或建议、验证入口和时点，完成后填状态与证据。已有记录能表达这些信息时无需另建文件。按[规夏取用约定](AGENTS.md#按任务取用规夏-1x-正式规范)查相应原文。

以同一轮重复提交答复为例。在临时作品中保存一次答复，再提交完全相同的答复。必须核对轮次和记录数量保持一致，并确认改分工仍可按原流程修订。修复缺陷时，记录触发输入、预期与实际结果、原因及修前修后证据，注明尚未验证的边界。[阶段回归](tests/workflow/test_stages.py)

### 协作与交接

并行开发先约定基线、各自负责的文件和整合人。生成页、许可清单、暂存区等共享输出各指定一方最终写入。需要独立复审时，由未参与被审部分实现的人或 Agent 核对。交接时说明已有差异、已完成工作、验证对象和结果、剩余事项、授权与停止条件。接手者先比对当前状态，再继续或复验。

### 验收判断

从实际交付入口逐项核验。结果符合预期记「通过」，已证实有偏差记「不通过」，证据不足记「待确认」，场景不存在记「不适用」并注明原因。涉及使用体验时，提供对应使用者的实际反馈。

汇总时只看必验项。有「不通过」就判不通过并列出缺证项，否则有「待确认」就判待确认。其余情况按适用项判通过，全部不适用时记「不适用」。建议项另列。受阻时写明限制、已交付部分、剩余条件和复验方法。

## 评审与发行

按请求执行相应步骤。一次请求可授权多步，后续操作以明确授权的范围为准。

1. **定稿与许可**　按[验证矩阵](docs/设计/工程结构与开发规范.md#开发评审和测试)检查受影响的入口。定稿后核对[项目清单](PROJECT-RIGHTS.md)和[补充清单](DISTRIBUTION.md)，按允夏流程和实际授权同步摘要。后续若再改文件，重新核对涉及的条目。
2. **暂存与提交**　只暂存获准文件或差异块。分别查看 `git diff`、`git diff --cached` 和 `git diff --cached --check`，核对未跟踪文件、公开内容和钩子副作用。对拟提交的文件树运行[常规检查](#安装与本地检查)。提交标题用中文动词开头，提交后核对实际提交号、父提交、文件树和剩余差异。
3. **推送**　核对实际目的地、完整目标引用、源提交和远端原值，审查将新增的全部历史。目标变化时重新核对。推送后逐一回读目标引用，与审定提交号比较。
4. **构建与发行**　开发期间可用 `python scripts/build_release.py --worktree` 本地预览。制作候选时，在干净检出中确认 `HEAD` 指向审定提交，运行[发行检查](#安装与本地检查)和 `python scripts/build_release.py --ref HEAD`。默认输出到 `dist/`，按[交付物类型](docs/设计/工程结构与开发规范.md#git-和发行)分别验收。打标签时让 `vX.Y.Z` 指向已验提交，按标签树复核附件。正式发布适用高风险条件，发布后回读远端标签并比对下载附件的 SHA-256。

## 从一部新作品走通第一张工作单

下面是虚构的演练。生产使用时先把开场问题交给创作者，把示例答复替换为该轮实际答复，并采用程序返回的轮次 ID。项目级立项省略集号，分集阶段始终带 `--episode`。

```sh
python scripts/muxia_cli.py init "制作项目/旧站房"
python scripts/muxia_cli.py episode add "制作项目/旧站房" --episode EP01
python scripts/muxia_cli.py stage open "制作项目/旧站房" --stage 01
python scripts/muxia_cli.py stage answer "制作项目/旧站房" --run R001 --mode ai --reply "本阶段由 AI 立项和定稿，只有一人一机"
```

按本轮委托在作品的 `立项稿.yaml` 填入故事和现实条件，再导出可带走的工作单。空白立项工作单可供填写，完成登记应指向实际定稿。

```sh
python scripts/muxia_cli.py export "制作项目/旧站房" --kind brief --run R001
python scripts/muxia_cli.py stage finish "制作项目/旧站房" --run R001 --artifact "立项稿.yaml" --decided-by ai
python scripts/muxia_cli.py status "制作项目/旧站房" --json
python scripts/muxia_cli.py check "制作项目/旧站房"
```

协作时使用 `--mode collaborative`，以 `--human-work`、`--ai-work`、`--final-decider` 和 `--handoff` 记录分工。缺项时保持待答。中途交接用 `stage revise` 记新答复。暂缓用 `stage pause`，继续用 `stage resume`。同集轮次中断后可从状态读取同一份约定。

### 从分镜导出拍摄单

可导入已经定下的分镜，或在阶段 03 明确分工后填写本集 `分镜.yaml`。下面的分镜有两个实拍镜头，现场先拍 SH02，文件中的故事顺序仍是 SH01、SH02。

```yaml
shots:
  - id: SH01
    scene: SC01
    picture: {method: capture, intent: 主角从门口走进候车室}
    shoot_order: 2
    camera: 手机固定在长椅对面
    sound: 录清开门声
    check: 回看人物是否完整入画
  - id: SH02
    scene: SC01
    picture: {method: capture, intent: 主角把钥匙放在长椅上}
    shoot_order: 1
    check: 落下后多留两秒
```

进入阶段 04，单独取得本轮分工，再用 `export --kind shooting` 输出。若发生现场批注，工具保留原文件。分镜可通过 `line_ids: [L017]` 引用本集 `剧本.fountain` 中显式标记的台词，说话人块前另起一行写 `[[line:L017]]`。缺少对应台词会给出镜头资料错误。

```sh
python scripts/muxia_cli.py stage open "制作项目/旧站房" --episode EP01 --stage 04
# 根据上一步的分集轮次和创作者的真实回答，先登记 stage answer
python scripts/muxia_cli.py export "制作项目/旧站房" --episode EP01 --run R001 --kind shooting
```

### 把剧本交给配音者

第 02 阶段从空白起稿时，可将剧本母本复制为本集的 `剧本.fountain`，填写场景、动作和对白。给要引用的台词加独立编号，同一句话出现两次也分别编号。只登记创作者原稿时保留原件，另用经过确认的工作副本加标记。[剧本母本](templates/episode/剧本.fountain)

```fountain
[[line:L017]]
@梅
你回来了。

[[line:L018]]
@梅
你回来了。
```

按需从[声音卡母本](templates/project/声音卡.yaml)和[语音任务母本](templates/episode/语音任务.yaml)起草。例如将跨集设定保存为作品的 `系列设定/声音卡.yaml`。

```yaml
voices:
  V01: {description: 声音自然偏低，吐字清楚, language: 普通话}
```

在 `分集/EP01/提示词/语音任务.yaml` 中登记本轮的交付。下面是把两句交给同一位演员的人工台本。独立委托或需要单独采用的声音可以各用一个任务。

```yaml
tasks:
  - id: A01
    target: {mode: manual}
    lines:
      - {line: L017, voice: V01}
      - {line: L018, voice: V01, performance: 轻声，句尾收住}
```

第 04 阶段登记创作者实际答复后，按返回的轮次导出。示例中的 `R001`、`A01` 和定稿人按实际分工替换。

```sh
python scripts/muxia_cli.py export "制作项目/旧站房" --episode EP01 --run R001 --kind voice --task A01 --json
python scripts/muxia_cli.py voice adopt "制作项目/旧站房" --episode EP01 --run R001 --task A01 --sha256 工单完整摘要 --decided-by human
```

只要台本可直接取走导出的 Markdown。采用时将 `--sha256` 替换为导出返回的 `sha256`。同一轮可分别采用多个任务。用语音工单完成阶段 04 也会登记该任务的采用版本。后续只改第二句的表演时保留两个台词编号，重新导出，`check` 会列出输入已变化的采用稿。重新开启已定稿的阶段按新轮次进行。

创作者明确选择通用提示词时用 `target.mode: generic`。指定平台时用 `platform` 模式填写平台、型号和实际入口。Grok 官方 TTS 的台词工单可凭明确入口省略未提供的型号，先导出待核对的交接材料。在 `target` 保存专用文字 `prepared_text` 和核对依据 `verified_against` 后再次导出。定稿方按实际入口核对本版，把这次返回的 `basis_sha256` 填回同名字段，再导出可供采用的工单。换台词、平台或专用文字都会使旧核对记录失效。专业包实际参与起草时，可按[语音任务字段](rules/schemas/voice-tasks.json)登记包摘要及读取的专题。音效任务用 `cue_ids` 引用本集分镜，由一项任务主责。

### 分集身份与调序

分集目录里的 `EP01` 是制作时使用的固定位置。需要调整展示顺序，或跨设备识别同一集时，可以给每集登记永久 UUID。旧作品可以继续按原目录制作。第一次登记请在选定的主副本办理。若其他设备已经登记过，先找回原身份表，避免同一集被分别编号。

下面以已有分集的作品为例。先打开第一条命令保存的预览，核对项目、分集和展示号，再执行确认。预览文件名应选本机尚未使用的名称。

```sh
python scripts/muxia_cli.py episode identity-plan "制作项目/旧站房" --json > "制作项目/本机预览.json"
python scripts/muxia_cli.py episode identity-apply "制作项目/旧站房" --ticket "制作项目/本机预览.json"
python scripts/muxia_cli.py episode identity "制作项目/旧站房" --episode EP01
```

新增分集或从旧版迁入新集后，可沿用相同步骤补号。调序时给预览命令增加 `--labels "制作项目/展示号.yaml"`，正文需列出全部实际目录。例如只有两集时，可填 `{EP01: 第二集, EP02: 第一集}`。核对新预览后再确认。用 `status` 查看目录号、展示号与本机核对状态。目录、剧本、历史工单和既有签核都保留原位置，其他命令的 `--episode` 继续使用目录号。

身份表保存在作品根的隐藏文件 `.muxia-episodes.yaml`。本机位置依据单独保存在 `private/`。登记身份的作品使用第 6 版记录包，继续支持读取第 1 至 5 版。换机后先核对确实是原作品和对应分集，再给预览命令增加 `--rebind` 并确认。重绑只核对已有编号的位置。若还有待补号的分集，请在选定的主副本单独预览并确认补号，调序也需单独办理。

若复制后要另拍一部新剧，请新建作品，只转入需要的创作资料。整包还原会延续原身份。

### 携带作品记录

`record pack` 将当前支持的文字记录保存到作品目录，结果中的 `path` 相对该作品根。声音卡、任务、已采用或阶段签核的语音工单随包带走。草稿可以用任务数据重新导出。用 `record restore` 在一个新的、尚不存在的目录恢复。参考录音与外部素材按原版本另行提供。分享前由创作者核对要交出的文本本身。

```sh
python scripts/muxia_cli.py record pack "制作项目/旧站房" --json
python scripts/muxia_cli.py record restore "制作项目/异地续作" --archive "收到的文件/作品记录.zip"
python scripts/muxia_cli.py check "制作项目/异地续作" --json
```

打包和还原都会列出 `included_files`（包内文件）、`artifact_checks`（签核版本与包内文件的对照）和 `companions`（按制作登记推导的另带文件）。清单不能证明原机文件仍在。按需核对路径和摘要，尤其注意同一路径的不同历史版本。只续写剧本可以暂缺媒体。续剪或核对发布时，带齐对应的素材、成片、手剪交接原件或粗剪导出记录、渠道材料。完成现场补词但尚未挂镜时，保留清单所列的行号核对原稿。

用素材索引或剪辑表完成阶段时，幕夏在本集的 `定稿原件/` 留存当时的原始字节。之后选条或调时会改变工作表，历史签核仍按原摘要核对。旧作品没有留存的版本需从原机备份查找。换机后看 `check` 返回的 `pending`，逐项处理影响本轮工作的缺件、退回和中断记录。`valid` 只表示结构和关联检查通过。

### 把分镜和批注带回作品

同一份分镜能生成两张单。阶段 03 用 `export --kind storyboard` 看故事顺序，阶段 04 用 `export --kind shooting` 看拍摄顺序。把现场原话和建议值登记到具体镜号或台词编号。改镜头须有本集进行中的阶段 03，改对白须有阶段 02，使用该轮的实际定稿人。以下假设 R002 是已答复的分镜轮次，工作单路径从该集实际导出结果中取得。

```sh
python scripts/muxia_cli.py note add "制作项目/旧站房" --episode EP01 --sheet "分集/EP01/工作单/替换为导出文件名.md" --id N01 --target shot --object SH01 --field camera --value "手机放到桌面高度" --comment "纸上原话：门把手被挡住了"
python scripts/muxia_cli.py note apply "制作项目/旧站房" --episode EP01 --id N01 --run R002 --decided-by human
```

### 从四个专业任务到素材

图像、视频和音乐使用本集 `提示词/创作任务.yaml`。可用 `series_refs` 引用作品 `系列设定/系列设定.yaml` 中的角色、世界观或事实依据。语音继续用 `语音任务.yaml`。可将创作者提供的完整专业包按原目录名放到 `.agents/skills/`，与 `muxia` 并列。四个可选专业包由本机管理，公开包携带通用母本与指南。[专业包来源与 Grok 工单](.agents/skills/muxia/references/创作与交接.md#专业包与-grok-工单) · [创作任务母本](templates/episode/创作任务.yaml) · [系列设定母本](templates/project/系列设定.yaml)

```yaml
tasks:
  - {id: I01, kind: image, target: {mode: generic}, shot_ids: [SH01], exact_text: [东站]}
  - {id: V01, kind: video, target: {mode: generic}, shot_ids: [SH01], references: [{role: first_frame, task: I01}]}
  - {id: M01, kind: music, target: {mode: generic}, cue_ids: [BG01]}
```

先在分镜登记所引用的镜号和声音事件。阶段 04 用 `export --kind creative --task I01` 导出单项，`creative adopt` 按本轮定稿人和工单摘要采用。视频真正提交给生成模型时还需可用的首帧图。收到实际图片、视频或录音后，可在 `media register` 中附加 `--prompt-kind`、`--prompt-task` 和 `--prompt-sha256` 保留制作依据。

macOS 上，如本阶段已委托本机试读，`voice synthesize` 可从已采用的通用稿读取指定一句。传入阶段 05 轮次、任务、台词编号、采用稿摘要，以及 `say -v "?"` 实际列出的 `--voice-name`。命令会回收一份本地候选录音，由创作者试听表演是否合适。

由创作者手动运行外部平台时，`job prepare` 把阶段 05 的实际授权、采用稿、平台入口、次数与费用范围登记到稳定请求号。点击平台生成之前用 `job dispatch` 取得本次交接状态；重复执行会返回 `send_now: false`。如果平台无响应，先在平台历史中查单，再用 `job reconcile` 登记已知结果。用 `media register` 登记实际产物和提示词来源后，`job recover` 逐项核对。这些命令用于人工送出和对账，不配置云端密钥。

### 选条、剪辑和审查实际交付版

本地媒体功能需要可运行的 FFprobe 和 FFmpeg，粗剪使用 H.264 和 AAC。各步骤使用本阶段实际答复取得的轮次。下列例子中，R003 是素材回收轮次，R004 是剪辑轮次。

```sh
python scripts/muxia_cli.py media register "制作项目/旧站房" --episode EP01 --run R003 --asset TAKE1 --version v1 --source capture --shot SH01 --path "分集/EP01/素材/门口.mp4"
python scripts/muxia_cli.py media select "制作项目/旧站房" --episode EP01 --run R004 --role picture --object SH01 --asset TAKE1 --version v1 --decided-by human
python scripts/muxia_cli.py edit handoff "制作项目/旧站房" --episode EP01 --run R004
```

复制交接文件交给剪辑者，保留基础版本与素材列表，只填写 `edit.placements`。例如需要从原片第 4 秒开始取 3 秒画面，放在成片第 12 秒，可填入下列剪辑项。需要同一文件的同期声可再加一条 `stream: audio`，声音有独立的入点、出点和轨道。每个条目的 ID 要唯一。

```yaml
timebase: ms
placements:
  - {id: P01, asset: TAKE1, version: v1, stream: video, track: V1, source_in_ms: 4000, source_out_ms: 7000, timeline_ms: 12000, object: SH01, selection: picture}
```

用 `edit receive --file 手剪回传.yaml` 在本轮定稿人核对后写回，`edit render` 输出粗剪和所用输入。空画区间显示黑场，不同画轨叠放时后列的画面在上层。每次放置明确选择所用流。导出后可在第 07 阶段用 `delivery review` 登记实际候选、审查者和真实声画证据。第 08 阶段的 `delivery prepare` 为指定渠道准备本地文件，真实手工发布后的回执用 `delivery receipt` 登记。第 09 阶段用 `delivery retrospect` 记录可核实的反馈和下集尝试。各子命令的 `--help` 列出所需字段。

如手剪影片要绑定本地剪辑，先在 `edit receive` 后再次执行 `edit handoff`，取得含最终选段和选条的交接原件。实际审查时把它交给 `delivery review --handoff` 并填写 `--edit-note`。独立外部影片只填写其来源与版本。换片或编辑选条后，再审相应版本。

粗剪渲染器第 3 版按实际视频流取画面，排除媒体容器附带的封面。首次重新导出会生成新的版本目录，旧粗剪和签核仍可追溯。自动回收的本机下载凭据保存在 `private/生成回收/`，换设备时按原订单和原件核对。

### 从 v1 作品迁移

```sh
python scripts/muxia_cli.py migrate plan "旧制作项目/片名" "制作项目/片名"
python scripts/muxia_cli.py migrate apply "旧制作项目/片名" "制作项目/片名"
```

源路径应指向自己的旧作品。两套原始模板及旧工具可从官方固定版本取得。[v1.0.0 发行附件](https://github.com/XiaTian-X/MuXia/releases/tag/v1.0.0)

先预览集号、旧采用文件、成片版本与待确认项。首次应用到新目录，后续重导按每份文件分别比较，保留双边改稿。每集 `旧版素材索引.yaml` 记录旧文件位置和采用关系；把需要的实际媒体放回本集素材目录后，按阶段 05 与 06 登记和选用。只有能指向实际文件版本的审查证据才用于新交付。

重导会保留已登记的交回稿和审查原件，并在临时目录预检改动后的文字关联。若外置台词编号、素材镜号等引用失效，受影响的一组改动列为冲突，现稿保留。系列资料一起更新时会核对所有分集。用 `migrate plan 旧作品 新作品 --diff` 查看逐行差异，另存新稿、处理引用后再预览。通过旧作品目录转入原件时会重新核对对应映射。旧时码和录音编号有明确冲突时，先核对原表和实际音轨。缺少明确编号时仍需人工确认。

要把已核实的历史条目转入当前制作，按[旧资料转入示例](docs/设计/分项定稿与制作衔接.md#旧资料转入示例)逐项办理。

旧作品移动到新位置后，可用 `migrate relink 新来源路径 已迁移作品路径` 按已登记的来源重新关联。该命令会核对旧项目资料与迁移基础，再更新本地关联。

## 分项协作、字幕和平台委托

| 需求 | 入口 |
| --- | --- |
| 人写对白，AI 写旁白，等两边交回再合并 | 范围变更可用 `stage rescope` 先按新范围重新开场。同一轮内用 `work assign --actor human 或 ai` 设负责人，合并项重复传 `--after 分项号` 声明依赖。`work start` 和 `work finish --artifact 相对路径` 跟踪进度。 |
| 同轮分别定稿 | `work decide` 绑定对象、负责人、决定人和实际答复，普通分项用 `work approve` 确认交回版本。整轮沿用阶段定稿人。 |
| 对比改稿 | `diff PROJECT --episode EP01 --kind voice --task A01` 默认比较最近采用版和当前草稿，支持另选两份导出原件。 |
| 现场临时加词 | `note insert-line PROJECT --episode EP01 --sheet 原工作单 --id N1 --shot SH01 --line L019 --speaker 兰 --text 原词 --comment 现场原话 --after-line L017`。也可用 `--after-row` 指定原稿行号。剧本和分镜分别合并 N1 与 N1-shot。 |
| 按选条生成剪辑表、调整时长 | `edit draft` 和 `edit retime --placement P01 --duration-ms 4000` 均先给出预览，补齐待办后以 `--apply` 加预览摘要确认。 |
| 登记只读剧本和事实 | `script bind --sha256 摘要 --file 台词行号.yaml`，例如映射 `{L017: 12}`。用 `script facts --line L017 --fact F01` 关联事实。 |
| 逐句录音与字幕 | 用 `media register --prompt-kind voice --prompt-task 任务号 --prompt-sha256 工单摘要 --prompt-line 台词号` 登记逐句来源。在剪辑轮用 `subtitle set` 指定台词和入出点，`subtitle export --format srt` 或 `vtt` 导出。 |
| 回收现场镜次和审查 | `media review` 分开登记视频、音频和图片的证据。`note take` 原样登记现场意见及同步偏移，`note merge-take` 在剪辑轮次确认选段。 |
| 阶段专项审查 | `stage review` 记录具体文件、对象、审查者、依据与结论，只登记人稿时选 `registered`。成片整版终审使用 `delivery review`。 |
| 外置盘换机 | `media bind-root PROJECT --episode EP01 --directory 原片目录`。共享根用 `--shared`，同集多盘可指定 `--prefix`。记录包带走逻辑路径与摘要。 |
| 合成素材和手剪时间码 | `media register --source composite --layers 层清单.yaml` 登记实际输入版本。`edit handoff --fps 25` 在毫秒原表旁列出对应帧码。 |
| 复盘后续集 | `delivery retrospect` 的依据可选择已完成制作轮次、成片审查或实际发布回执。可登记 `--costs`、`--hypothesis` 和经本轮同意纳入系列的 `--lesson`。 |

API 的模型、账号与输入映射从本机配置读取。配置样例、提交次数与中断恢复见[生成与发布适配](.agents/skills/muxia/references/平台适配.md)。
