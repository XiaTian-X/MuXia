---
name: ai-video-series
description: 使用 AI 创作模板（AI创作模板/）引导式完成系列短视频的全流程 AI 制作：先提问确定主题/人物/事件/风格，再逐步引导创建剧本与各格式数据资产（角色卡/场景卡/分镜/任务/状态），生成素材、Gate 审查、剪辑成片、发布复盘。当用户要"用 AI 模板做一集短剧/开新 AI 创作项目/生成某镜头素材/审查生成结果/写分镜/拆剧本/做角色卡/建场景卡/生成关键帧/生成视频/审查水印品牌/跑 Gate 审查/剪辑成片/发布短视频/继续加一集"时触发。
---

# AI 创作模板 · Agent 使用指南（引导式）

本 skill 封装了 `AI全流程创作/AI创作模板/` 的完整执行契约。**核心工作方式：引导式**——像制片助理一样，先了解你的创作意图，再分阶段产出数据、逐步请你确认，最终完成可发布的成片与资产。

## 引导式创作原则（最高优先级）

1. **信息不足先提问，绝不臆造**：主题、人物（姓名/外貌/性格）、事件、风格基调等创作信息缺失时，必须先问，不能自己编一个出来。
2. **分批提问，一次一组**：用提问卡片（AskUserQuestion）分组收集，每批 ≤4 问；不要一次抛出全部问题。
3. **每个创作决策点请用户确认**：角色设定、剧本、分镜节奏、成片、发布信息——agent 先起草，请用户确认或修改后再定稿。
4. **用户可随时授权自主**：用户说"你来定/随便/按默认"时，agent 用合理默认继续，并**说明自己的选择**供用户事后调整。
5. **可跳过继续**：用户跳过某问时，用合理占位继续流程，后续阶段仍可补填。

---

## 意图路由表（先路由，再执行）

用户意图 → 直接定位执行入口（避免线性读全篇；借鉴 klingai/jimeng 官方 skill 的路由设计）：

| 用户意图 | 路由到 |
|---------|--------|
| 建新项目 / 开新剧 | examples/01_新建项目.md → `init_project.py` |
| 定角色 / 写剧本 / 拆剧情 | examples/02_定义内容.md（S1，先引导确认） |
| 拆分镜 / 列任务 / 初始化状态 | S2 → 分镜/任务/状态.yaml（参考 _集模板） |
| 生成素材（图/视频/音频） | **官方 Skill 优先**（见协作规范「官方Skill映射」）→ 无则 `generate_asset.py [--preflight]` → 手动 |
| 组装提示词 | `gen_prompt.py --shot 镜头01` |
| 生成旁白 / 配音 | `tts.py --shot 镜头01`（Edge TTS 免费，voice_over → wav；无 edge-tts 则手动剪映朗读） |
| 资产自动质检（时长/画幅/黑帧） | `quality_check.py --episode 第01集`（G3/G5 自动初审，FAIL 直接返工） |
| 审查（水印/品牌/变形/合理性） | `run_gate.py --gate GX` 生成判定表 → 逐项填 pass/fail+note → `--apply --reviewer agent\|human`（审查真实执行，红线/§R 请用户终审） |
| 全面一致性检查 | `audit_project.py`（剧本↔分镜↔任务↔状态↔资产↔索引） |
| 插件安全自检（加/改插件后必跑） | `selfcheck.py [--project 项目]`（schema/危险模式/endpoint 白名单/密钥泄露/注入用例） |
| 剪辑成片 / 混音 / 字幕 | examples/04_成片与发布.md（`edit_episode.py` 按时间轴标准化剪辑；备选 03_工具/ffmpeg命令库.yaml + generate_filelist.py [--latest]） |
| 发布 / 复盘 / 问题回流 | S5 → 成片记录/复盘.yaml |
| 继续加一集 | examples/05_新增集与系列化.md → `new_episode.py` |

> 路由原则：意图不清先确认（计费动作尤其）；单个意图只走一条路径。

---

## 模板路径

```
AI全流程创作/AI创作模板/
├── MANIFEST.yaml           ← 模板契约（文件地图/阶段/依赖/状态机/红线）
├── 01_内容/               ← 内容定义层（剧集总览/角色卡/场景卡/剧本）
├── 02_执行/               ← 每集工作区（状态.yaml/分镜.yaml/任务.yaml/资产/成片）
├── 03_工具/               ← 平台/模型/提示词库（yaml）
├── 04_素材库/             ← 共享资产索引（参考图/音乐/音效/AI资产）
├── standards/               ← 机器规则库（视听/发布/协作/备份/fountain）
├── 05_审查/               ← 审查规则（红线/Gate/§R合理性/内容审核清单/记录模板）
├── scripts/               ← agent 调用脚本（工具层，统一从模板调用）
├── examples/              ← 6个场景命令集（01新建项目→06官方Skill生成，可复制命令+预期输出）
└── docs/                  ← 历史文档（旧结构→新结构映射，迁移参考，非 agent 运行依赖）
```

## 项目 = 纯数据工作区（重要）

`init_project.py` 生成的项目**只有目录骨架 + 剧集总览数据**（不含任何模板占位文件）——项目是 agent 逐步写入生产数据的**数据工作区**，不是模板拷贝：

```
项目/（init 产物）
├── 01_内容/剧集总览/剧集总览.yaml   ← 数据起点（已登记第01集）
├── 01_内容/{角色,场景,剧本}/         ← 空目录，agent 写真实数据
├── 02_执行/第01集/{资产,成片}/       ← 空目录，agent 生成资产
├── 03_工具/{平台,模型,提示词库}/     ← 空目录，agent 登记平台/提示词
├── 04_素材库/{参考图,音乐,音效,AI资产}/
└── 05_审查/记录/                     ← 审查记录落点
```

**模板文件是"参考样例"**（角色模板.yaml/场景模板.yaml/剧本模板.fountain/平台.yaml 等留在模板）：agent 写数据时**从模板读取参考**，再在项目里创建真实数据（如 `01_内容/角色/角色A.yaml`，不复用模板文件名）。

工具命令统一**从模板目录运行**：`cd AI全流程创作/AI创作模板 && python scripts/{具体脚本名}.py <项目路径>`
- 项目契约（阶段/状态机/命名）、审查规则、标准库均从模板读取（脚本自动定位）
- 审查记录写入项目 `05_审查/记录/`；新建集 `python scripts/new_episode.py <项目路径> 第02集 --title 标题`（从模板 _集模板 复制）
- 若需项目自包含（脱离模板运行，含模板副本）：`python scripts/init_project.py <目标> --standalone`

## 项目接手协议（新会话/续跑必读）

进入**已有项目**时，按序读取定位当前阶段，从断点继续（借鉴 ArcReel 状态感知恢复）：

1. 读 `01_内容/剧集总览/剧集总览.yaml` → 项目配置 + 集列表
2. 读目标集 `02_执行/{集}/状态.yaml`：`timeline/gates`（已完成阶段/审查）、`shots/batches` 状态（待生成/返工中资产）
3. 读 `成片/成片记录.yaml`（如有）→ 版本与发布状态；读 `复盘.yaml`（如有）→ 上集问题回流
4. **定位续跑点**：
   - `gates` 空 → 从 S1/S2 开始
   - G1-G4 部分完成 → 从**下一个未完成 Gate 的批次**继续（S3）
   - G5 通过 → S4 试看/发布；G6 通过 → S5 发布/复盘
5. 向用户**简报当前进度 + 下一步**，确认后继续（不臆断、不重复已完成步骤）

## 平台接入（S0 阶段前必做——决定生成能力）

生成平台（可灵/即梦等）需先接入才能实际产出资产。**五种接入方式，按可用能力选择**（生成路由无关音画对齐：无论走哪条，都以平台条目 `audio_capability` 声明为准，走同一套时长桶/对齐/混音契约）：

| 方式 | 说明 | 接入步骤（agent 引导） |
|------|------|------------------------|
| **0. 本平台内置（agent 自带生成，推荐主路径）** | agent 自带图像/视频/语音/音乐生成工具（如 千问办公 `qwenwork_video_generate`/`qwenwork_image_generate`/`qwenwork_music_generate`；WorkBuddy 同类内置能力），无需外部 CLI/API/Key | ① 在 `03_工具/平台/平台.yaml` 登记条目 `access: 本平台内置` + `builtin_tools` 映射 + `audio_capability`（原生音频能力据实声明，缺省=保守回退统一TTS）② `generate_asset.py` 命中该 access → 产出**结构化「生成工单」**（落盘 `02_执行/{集}/资产/生成工单_{镜头}.yaml` + stdout，退出码 **3=待 agent 执行**）③ agent 据工单调内置工具生成（选对 mode/时长桶/是否 generate_audio），按权威命名落盘 ④ 跑 build_timeline / edit_episode / run_gate G5 |
| **A. 连接器 / MCP** | WorkBuddy 连接器市场连接生成平台；或自建 MCP server（官方/开源 MCP） | ① agent 检测连接状态（未连接则提示）② 引导「连接器管理」连接（如 可灵 kling-ai）；或按开源 MCP 文档配置 `~/.workbuddy/mcp.json`（command + env API Key）后信任启用 ③ `generate_asset.py` 对 `access: 连接器/MCP` 同样出**生成工单**（退出码 3），agent 用已连接工具按工单生成后落盘 |
| **B. 官方 CLI（国内主流，Agent 原生）** | 即梦/可灵/通义万相官方命令行工具，终端内生成，Agent 友好 | ① 安装：`curl -fsSL https://jimeng.jianying.com/cli \| bash`（即梦）/ `npm i -g @klingai/cli-cn`（可灵中国站）/ DashScope CLI（通义）② `dreamina login` / `kling login` 浏览器 OAuth 授权（自动同步凭证）③ agent 命令行调用：`dreamina text2video --prompt="..." --duration=5 --poll=300` / `kling text_to_video "..." --duration 5 --poll 300`，异步任务轮询 |
| **C. API Key** | 平台开放平台 API + AgentKey 等能力市场承载 | ① 用户到平台开放平台申请 API Key ② Key 存入密码管理器/环境变量/AgentKey（**绝不写入项目文件**）③ 在 `03_工具/平台/平台.yaml` 登记 `access: API` + `api_ref: API文档` ④ agent 组装请求调用 |
| **D. 手动生成** | 用户手动在平台生成，产物放入项目 | ① agent 交付提示词（含参数/参考图路径）② 用户平台生成后按命名约定放入 `02_执行/{集}/资产/` ③ agent 登记到任务批次 + 校验文件 |

**官方 CLI 平台清单（截至 2026-08，均支持浏览器 OAuth 授权）**：

| 平台 | CLI | 能力亮点 |
|------|-----|---------|
| 即梦（字节） | `dreamina`（curl 一行装） | text2image/text2video/image2image/image2video/超分/**multimodal2video 多模态**/**multiframe2video 多帧连贯故事**；异步任务+submit_id+`--poll` 自动轮询；Seedance 2.0/Fast；并发≤3；macOS/Linux |
| 可灵（快手） | `kling`（`npm i -g @klingai/cli-cn`） | 文生图/图生图/文生视频/图生视频（`--image` 首帧 + `--tailImage` 尾帧）/任务查询/账户；`kling login` OAuth、`kling who_am_i` 查模型；提示词技巧：**运动与镜头语言放提示词开头** |
| 通义万相（阿里） | DashScope CLI / qwen-video skill | 异步提交/轮询/下载 mp4；**wan2.6 多镜头叙事**（prompt_extend+shot_type:multi）；自动配音 |
| LibTV（LiblibAI） | `libtv`（macOS/Linux：curl 一行装；Windows：PowerShell `iwr https://liblibai-web-static.liblib.cloud/cli/1.1.1/install-libtv-cli.ps1 -useb \| iex`） | 画布节点全操作；`libtv script storyboard` 剧本→分镜图组；批量视频拼接 |

> 同一平台 MCP 与 CLI 二选一（避免 agent 随机选用）；CLI 支持 `--poll` 自动等待或返回 submit_id 手动轮询。
>
> **平台插件化**：生成能力声明在 `03_工具/平台插件/`（每平台一个 yaml：命令模板/参数/限制/官方skill），`generate_asset.py` 声明驱动分发——**加新平台 = 复制插件模板写一个 yaml，零代码**；项目侧 `平台.yaml` 只登记选用哪些平台（access/api_ref）。
>
> **插件安全（对标 DeepSeek Harness 插件化审计教训）**：插件 yaml 视同代码——只装可信来源、项目侧覆盖先审 capabilities/endpoint；命令模板的动态参数（prompt/路径）已自动 shell 转义（`&|;$` 与反引号等元字符剥离），勿自行关闭；API Key 仅走环境变量；下载仅允许媒体扩展名白名单。详见协作规范「插件与命令执行安全」。

**平台官方 Skill（生成时优先加载，比自研命令更可靠）**：
- 可灵：`klingai`（Official Kling AI Skill：video/image/element/account 子命令 + 意图路由）——`npx clawhub@latest --dir <skills目录> install klingai`
- LibTV：`libtv-skills`（官方组织，SKILL.md + commands + examples）——`npx skills add libtv-labs/libtv-skills`
- 即梦：`jimeng-skills`（Full-AIGC-Skills 生态，CLI+Prompt 双通道）——git clone github.com/full-aigc-skills/jimeng-skills
- 通义：`qwen-video`（社区，DashScope 封装）

> agent 生成资产时：先看该平台是否有官方 Skill 已安装 → 有则按官方 Skill 调用；无则用 `generate_asset.py`（CLI/API 分发）；**若平台为 `access: 本平台内置` 或 `连接器/MCP`，`generate_asset.py` 不直接生成，而是产出「生成工单」（退出码 3），由 agent 据工单调自带/已连接工具生成后落盘**；详见协作规范「官方Skill映射」。

**主流视频生成 MCP（开源，可自建接入）**：
- Runway 官方 MCP（text/image-to-video、多镜头序列、角色一致长镜头）
- 199-mcp/mcp-kling（可灵 v1-v2.6：视频/图生视频/口型/运镜/多图生成）
- mcp-luma（Luma Dream Machine：图生视频、首尾帧、循环、延长）
- Sora MCP（OpenAI Sora 2 生成与 remix）

> API Key 均经环境变量配置（如 `KLING_ACCESS_KEY`、`LUMA_API_KEY`），见各项目 README；配置到 mcp.json 后由用户信任启用。

**agent 引导规则**：
1. **检测能力**：优先检查已连接的连接器/MCP（方式 A）或已安装的官方 CLI（方式 B）；无则询问用户选 C 或 D
2. **密钥安全**：API Key/密码只存密码管理器或环境变量；CLI 用 OAuth 授权（`login` 浏览器授权），**任何情况下不写入项目文件**（`standards/备份规范.yaml`「敏感信息不入库」节红线；人读对照版见 `../../视频制作模板（实拍版）/标准文档/备份与归档规范.md` 第七节）
3. **登记接入**：每个平台在 `03_工具/平台/平台.yaml` 登记 `access`（连接器/MCP/CLI/API/手动）与 `api_ref`（连接器名或 MCP 名或 CLI 命令/API 文档），agent 据此决定调用方式
4. 接入细节（MCP 配置、CLI 安装、开放平台申请）见 `standards/协作规范.yaml`「平台接入与 API 管理」

---

# 引导式执行流程

> 每阶段格式：**先引导确认 → 再执行 → 产出数据 → 请确认 → 推进**。
> 阶段间用一句话说明下一步要做什么，让用户始终知道进度。

## S0.5 创作需求引导（开局必做）

拿到创作意图后，**先收集需求再动手**，分批提问：

**第一批 · 项目级（定位）**：

| 问题 | 选项示例 | 用途 |
|------|---------|------|
| 题材/风格基调 | 治愈系/悬疑/搞笑/都市情感… | 剧集总览 genre + 风格参考 |
| 发布平台与画幅 | B站16:9 / 抖音9:16 / 小红书3:4 | 平台规格 + 主画幅 |
| 单集目标时长 | 10s/30s/50s/1-3min | episode_duration |
| 计划集数与预算 | 1集/12集；每集积分预算 | planned_episodes + budget |

**第二批 · 内容级（这集讲什么）**：

| 问题 | 说明 |
|------|------|
| 主题/故事（一句话） | 每集的核心事件或情绪 |
| 主要角色 | 数量、姓名、性格/外貌关键词 |
| 主要场景 | 场景名称与氛围 |
| 叙事方式 | 旁白驱动（默认）/ 对白驱动 / 纯画面 |
| 视觉参考 | 参考影片/色调偏好（可选） |

**提问纪律**：一次只发一批（≤4 问）；用户跳过 → 用默认继续；用户说"你来定" → 合理默认并在回复中说明选择；**任何创作信息都不能自己编**（姓名/事件/风格）。

收集完成后：`init_project.py` 建项目（自动生成 `01_内容/确认记录.yaml` 骨架）→ 按确认信息填剧集总览 → **把九问答案 + 确认主体/时间写入 `确认记录.yaml` 需求引导段**（留痕；`validate.py` 校验：剧集总览填实后需求引导未留痕即报错）。

## S1 定义内容（逐项起草 → 确认 → 定稿）

1. **角色卡**：参考模板样例，按确认的角色信息起草 `01_内容/角色/{角色名}.yaml` → **请用户确认**（外貌描述/性格/声音）→ 调整后定稿
2. **场景卡**：起草 `01_内容/场景/{场景名}.yaml`（氛围/光照/风格提示词）→ 请用户确认
3. **剧本**：按故事梗概写 `01_内容/剧本/第01集.fountain`（旁白 `@旁白 (V.O.)` / 对白 `(O.S.)`）→ **请用户确认剧情与台词** → 定稿 → **写入 `确认记录.yaml` 剧本确认段**（episode/confirmed_by/confirmed_at/note）
4. 验证：`validate.py --stage S1`

## S2 分集策划（确认节奏后拆解）

1. 起草 `分镜.yaml`（每镜头：景别/运镜/时长/画面/生成方式/首帧来源/**尾帧来源（可选，首尾帧模式）**/音频；**音画对齐源头字段（可选但强烈建议）**：`shot_type`（narration/dialogue/mixed）、`target_duration_bucket`（平台原生时长桶）、`narration_char_budget`（旁白字数上限=桶×语速）、`beat_markers`（语义节拍，驱动拆镜切点）、`generation.motion_intensity`（低/中/高，运动幅度匹配旁白情绪）、`generation.lip_sync`+`audio.ambient_source`（对白/原生音频声明））→ **请用户确认镜头节奏**（镜头数/时长分配）→ **写入 `确认记录.yaml` 分镜确认段**
2. 起草 `任务.yaml`（批次一~四 + 平台/预算/依赖；批次序为**先音频后视频**）→ 说明生成计划
3. 初始化 `状态.yaml`（镜头清单 + 批次状态）
4. 验证：`validate.py --stage S2`（含 **A4 平台接入硬校验**：项目侧 `平台.yaml` 存在却无任一平台登记 access → 报错）；随后跑 `run_gate.py <项目路径> --gate G0`（策划规格审查：平台规格匹配/品牌禁令词/风格锚定/预算代数），通过后方可进入 S3 生成

> **首尾帧提示**：连续动作跨镜头时，给镜头填 `end_frame_source`（尾帧 = 下一镜头首帧），平台按首尾帧插值生成——多段拼接比单帧生成更流畅、接缝不跳变。
>
> **音画对齐·源头约束纪律（强制执行）**：对齐必须在**源头**（分镜字数 ↔ 时长桶）解决，而非事后拉伸音频。
> ① **旁白语速全季锁定**（`声音配置.yaml rate_lock`）：绝不为对齐某个镜头的视频时长而逐镜变速/拉伸旁白——变速直接破坏跨镜头声音一致性。
> ② **旁白过长 → 拆镜**：单镜旁白超过 `narration_char_budget`（桶×语速）时，在 `beat_markers` 语义边界把镜头拆成多段，每段一个平台原生时长视频；**拆镜优先于慢放**。
> ③ **时长余量由非旁白层吸收**：旁白短于桶时，缺口交给环境音底床/自然停顿/末帧定格，视频按桶生成，旁白不动。
> ④ **慢放仅限幅兜底**：只有轻微超桶（≤1.2x）且无原生音频/无节拍时才允许视频层轻微慢放（旁白仍不变速）；带原生音频（对白/lip_sync）的镜头**禁止慢放**，一律拆镜。
> 这些字段驱动 `build_timeline.py` 的适配决策树（direct/ambient_fill/slight_slow/split/concat_loop）与 `check_audio.py` 的语速一致性守卫（镜头间语速漂移>15% 即 FAIL），并被 `validate.py --stage S2` 校验合法性。

## S3 生成与审查（核心循环，每批请用户把关）

> **【重要】工作流变更：先音频 → 后视频。** 旁白时长决定视频时长，确保音画同步。

| 批次 | 生成内容 | Gate | 数据源 |
|------|---------|------|--------|
| 批次一 | 角色/场景一致性资产 | G1 | 角色卡/场景卡 → gen_prompt.py |
| 批次二 | 关键帧（按场景成组） | G2 + §R | 分镜 + 氛围图 |
| 批次三（先） | **旁白音频（按镜头批量生成）** | G4 | 分镜 audio.voice_over → tts.py --all |
| 批次三（后） | **构建时间轴** | — | 旁白音频 → build_timeline.py（测量每镜头旁白时长，按决策树输出适配方式：direct/ambient_fill/slight_slow≤1.2x/split拆镜/concat_loop，含拆镜段数/慢放系数/环境音填充缺口） |
| 批次四 | 镜头视频（按时间轴目标时长/拆镜段数生成） | G3 + §R | 关键帧 → 图生视频 → adjust_video_duration.py（裁剪/轻微慢放/拼接适配；拆镜优先、原生音频禁慢放、慢放≤1.2x限幅） |

执行动作（**每类资产生成后立即质检，不合格立即返工，不进入下一环节**）：
1. `gen_prompt.py` 组装提示词 → **可先请用户过目关键提示词**（或授权直接生成）
2. **批次一：一致性资产** → 生成 → G1审查
3. **批次二：关键帧** → 生成 → **立即质检** `python scripts/check_keyframes.py <项目> --episode 第01集 --output <项目>/02_执行/第01集/关键帧质检报告.yaml`（分辨率/画幅/格式/完整性/**角色锚定**/**B4感知哈希一致性**；**--output 必须落到集目录**，否则 run_gate G2 的 B4 存疑拦截与 pre_deliver 都找不到报告）→ FAIL立即返工 → **水印/品牌/变形逐项确认** → G2审查
   > **关键帧锚定纪律（强制执行）**：关键帧必须基于角色参考图生成并锚定——分镜每镜 `generation.character_anchor: 资产/角色资产/<角色>_v1_正面.png`（用 image_edit 参考图生图，或文生图后与参考图比对确认一致），否则 check_keyframes 报 FAIL，人物一致性无法保证
   > **感知哈希一致性粗判（B4，Pillow 可选）**：`check_keyframes.py` 在锚定校验之外，额外用 dHash 把关键帧与其 `character_anchor` 参考图做**粗粒度**比对——距离超保守阈值则记入报告的 `consistency_suspect` 并**转人审**（`run_gate G2 --apply` 遇存疑项拒绝 `--reviewer agent`，须 `human` 定向比对），但**绝不自动 FAIL**（即便 `--strict` 也不进 exit code，避免误杀风格化/角度/景别差异）；未装 Pillow 则静默降级跳过。**方法学局限（务必知悉）**：整幅 dHash 比的是「场景关键帧」与「角色正面参考图」，构图本就不同、合规内容距离天然偏大（实测存量 17–29），故 B4 只能抓「错图/占位/损坏」这类**结构性严重不符**，**不能判别人物身份或细微漂移**；人物一致性仍**必须**靠 A1 人审 / AI 视觉确认，B4 不可替代。
4. **【先音频】批次三：旁白音频** → `python scripts/tts.py <项目> --all` 批量生成 → **立即质检** `python scripts/check_audio.py <项目> --episode 第01集`（时长/采样率/音量/静音/**镜头间音量一致性**/**语速一致性（字÷秒，镜头间漂移>15%即FAIL）**）→ FAIL立即返工 → G4审查 → `python scripts/build_timeline.py <项目>` 构建音画时间轴（若 tts 的时长偏差报告或时间轴显示某镜头旁白超桶/字数超预算 → **回到分镜拆镜或精简旁白，绝不拉伸/变速音频**）
5. **【后视频】批次四：镜头视频** → 按时间轴目标时长生成 → **立即质检** `python scripts/quality_check.py <项目> --episode 第01集 --output <项目>/02_执行/第01集/质检报告.yaml`（时长/画幅/帧率/黑帧/**水印证据抽帧**；--output 必须落到集目录，否则 pre_deliver 找不到报告）→ FAIL立即返工 → `python scripts/adjust_video_duration.py <项目>` 适配时长 → **音画匹配专项质检** `python scripts/check_av_match.py <项目> --episode 第01集`（视频实际时长vs时间轴目标偏差≤0.5s/慢放≤1.2x/原生音频禁慢放/拆镜完备/时间轴自洽）→ FAIL立即返工 → **查看水印证据后确认** `python scripts/quality_check.py <项目> --watermark-ok "确认说明"` → G3审查
   > **🔴 水印确认须引用证据（B2）**：`--watermark-ok` 的确认说明**必须引用所查抽帧证据**（文件名/数量/部位，如「已查看8镜头首中尾帧及四角裁剪图(_corner1.png)，右下角无平台水印」）；裸写「无水印/已确认」会被拒绝（不置 `watermark_confirmed`）。仅约束新确认，存量已确认状态重跑保留。
6. `run_gate.py --gate GX` 生成判定表 → 逐项填 pass/fail + **实事求是 note（判定依据）** + **review_note（审查综述）** → `--apply --reviewer agent|human`（**审查主体可为 agent 或 human，但审查必须真实执行：逐项查看资产后判定，禁止空note批量通过、禁止伪造判定依据**）
   > **🔴 红线项强制用户终审（A1）**：含红线项（`gate规则.yaml` 标 `require_human: true`，即水印/品牌/变形/违规/免责/发布合规，对应 R1–R6 一票否决）的 Gate——G1/G2/G3/G5/G6——**不可由 `--reviewer agent` 自审通过**，`run_gate --apply` 会拒绝，必须 `--reviewer human` 由用户逐项查看资产后终审。`pre_deliver_check.py` 对**新版记录**（items 带 require_human 标记）复核审查主体；存量旧记录无此字段则不追溯（向后兼容）。
   > **判定依据须引用证据（B1）**：每条 note 不能只写形容词（「符合要求/无异常」会被拒），**须命名所查的具体证据**——资产文件名（`S01_01_v1.png`）/路径（`资产/关键帧/`）/时间码（`00:12`）/脚本报告（`check_audio.py 实测漂移3%`）/数据源（`分镜.yaml`/`声音配置.yaml`）。仅在 `--apply` 写入时强制，不追溯存量既有记录。
   > **审查后资产防篡改（C2）**：`--apply` 会记录被审媒体资产的**内容指纹**（size + 头尾 64KB sha256，抗 mtime 篡改）；`pre_deliver_check.py` 交付前复核——若已过审资产在审查后被改动/替换（touch 改 mtime 也逃不过内容哈希），则判「审查结论失效，须重审该 Gate」并阻断交付。存量旧记录无指纹字段 → 跳过（向后兼容）。
7. 不合格 → 状态标「返工中」→ 调整重生成（≤3代，**质检通过后才能进入下一环节**）
8. 每集生成阶段结束跑 `audit_project.py` 全面一致性审查
   > **跨集角色一致性（C4，提示级）**：系列化（≥2 集）项目，audit 会把**同名角色参考图**跨集做 dHash 视觉比对（like-with-like，比关键帧粗判更可靠），疑似漂移 → `[提示]`（**永不 FAIL、不阻断交付**），点名角色/两集/距离，须人工或 AI 视觉确认是否同一角色。单集项目 / 无角色资产 / 缺 Pillow → 自动跳过。阈值为临时保守值，产出多集后应据实校准；pHash 抓不住细微五官漂移，系列人物一致性仍以 G1 人审为准。

> **声音一致性纪律（强制执行）**：**旁白语速全季锁定（`声音配置.yaml rate_lock`），时长差由视频/剪辑/环境音吸收——绝不逐镜变速或拉伸旁白音频**（`check_audio.py` 自动检测：镜头间语速漂移>15% 即 FAIL）。所有镜头旁白必须使用相同音色/语速/音量配置（tts.py --all 自动写入 声音配置.yaml）；使用本平台 text_to_audio_plus 时，所有镜头必须使用完全相同的声音描述（音色/语速/语调/环境，写入 声音配置.yaml），第一个镜头生成后，后续镜头生成 prompt 沿用同一声音描述（audio_to_audio_plus 参考URL方案已被弃用，不再使用）；剪辑时使用 edit_episode.py --crossfade（默认0.3秒）进行旁白交叉淡入淡出，--no-normalize 关闭音量标准化（默认开启）。
>
> **深度内容审核纪律（强制执行）**：技术质检通过 ≠ 内容审核通过。每个资产生成后必须按 05_审查/内容审核清单.md 逐项确认：关键帧7大类（人物一致/肢体完整/动作合理/构图合理/场景合理/人-物关系/红线），视频7大类（动作连贯/运动合理/运动中肢体完整/与关键帧一致/场景元素一致/主体稳定/红线），音频6大类（音色一致/语速一致/情绪连贯/内容准确/音频质量/衔接自然）。任何一项不通过必须立即返工。

## S4 剪辑成片（确认方案后导出）

1. 提出剪辑方案（时间线结构/混音/字幕/调色）→ 请用户确认
2. **标准化剪辑**：`python scripts/edit_episode.py <项目>`（按时间轴拼接适配后视频+旁白，可选 --bgm/--subtitle，自动验证音画同步）→ 导出 `成片/{集}_v1.mp4`
3. 验证：`run_gate.py <项目> --gate G5` → **请用户试看成片确认**
4. **交付前强制检查**：`python scripts/pre_deliver_check.py <项目> --run-quality`（时间轴完整+G0-G5通过+四类质检无FAIL+音画同步+无红线违规；G6 属发布门，发布前另行执行）
5. **状态流转**：剪辑中 → G5 通过且 pre_deliver 无 FAIL → 置 `状态.yaml` episode.status = **待发布**（等待 S5 发布决策）

## S5 发布与复盘（确认发布信息）

1. `run_gate.py <项目> --gate G6` 发布合规（AI声明/免责/品牌/授权）
2. **请用户确认发布信息**（平台/标题/标签/封面）→ 发布 → 置 episode.status = **已发布**
3. 记录发布数据 → 填写 `复盘.yaml` → **问题回流**（更新提示词库/审查规则）→ 置 episode.status = **已复盘**

> episode 状态机（MANIFEST state_machine）：待策划 → 策划中 → 生成中 → 审查中 → 剪辑中 → **待发布** → 已发布 → 已复盘。`待发布` 为 S4 剪辑完成、交付检查通过、等待 S5 发布的中间态；audit_project 的生命周期闭环终检在 **`待发布` 及以上**触发（`待发布` 查交付级证据：G0–G5 通过 + 成片存在；`已发布/已复盘` 查全链路一致）。

---

## 新增集（继续系列时）

`new_episode.py <项目路径> 第02集 --title 标题` → 对新集重复 S1 内容的"梗概确认 → 剧本确认"引导（角色/场景可复用已有卡，确认是否需要调整）。

## 场景命令集（examples/）

常用操作有**可直接复制的命令集**（借鉴 LibTV 的 Skill 工程化范式：每场景一文件）：

| 场景 | 文件 |
|------|------|
| 新建项目（init + 平台接入 + 校验） | `examples/01_新建项目.md` |
| 定义内容（角色/场景/剧本，角色锁定块） | `examples/02_定义内容.md` |
| 生成与审查（批次循环/返工/排查顺序） | `examples/03_生成与审查.md` |
| 成片与发布（edit_episode 剪辑/混音/字幕/发布） | `examples/04_成片与发布.md` |
| 新增集与系列化（复用/变体/回流） | `examples/05_新增集与系列化.md` |
| 官方Skill生成（可灵/LibTV/即梦官方Skill调用） | `examples/06_官方Skill生成.md` |

> 每个文件含：步骤命令 + 预期输出 + 完成标志（checkbox）。agent 实操时直接按对应场景文件执行。

## 关键约定

- **单一状态文件**：每集 `状态.yaml` 是 agent 唯一写点，推进全程
- **文件系统即事实**：资产落盘路径 = 存在依据，不建登记表
- **命名**：`S01_01_02_OK.mp4`（场景01_镜头01_第2代_采用）、关键帧 `S01_01_v1.png`
- **状态枚举**：待生成/已生成待审/审查中/已通过/返工中/作废
- **预算**：每镜头 ≤3 代；超 20% 暂停，主理人裁决
- **版本**：成片 v1→v2 递增，旧版保留标注废弃

## 依赖

- Python 3 + pyyaml（scripts 运行；缺失时相关脚本给安装引导并 exit 2）
- ffmpeg（G3/G5 时长/规格校验、tts 产物转 48kHz WAV）
- 平台账号（03_工具/平台/平台.yaml）

## 规范引用（内置 standards/ 机器规则库）

规范已机器化为模板内置 `standards/` 下的 YAML 规则，agent 直接读取，**无需外部映射**：

| 内置规则 | 用途 |
|---------|------|
| `standards/视听标准.yaml` | 参数权威：帧率/电平/响度/编码/导出（G3/G4/G5 依据） |
| `standards/发布规范.yaml` | 平台规格表/合规/账号安全/版权（G6 依据） |
| `standards/协作规范.yaml` | 多平台 AI 协作：溯源/一致性/成本/版权 |
| `standards/备份规范.yaml` | 备份分级/时机/验证 |
| `standards/fountain规则.yaml` | 剧本格式规则（.SC01/@旁白 (V.O.) 等） |
| `MANIFEST.yaml` naming 节 | 命名唯一权威（AI 版自立口径，见该节注释） |

> 本工作区有两套并行模板体系：**AI创作模板**（本 Skill 体系，agent 操作权威 = 内置 `standards/` 机器规则 + `MANIFEST.yaml` naming 节）与 **`../../视频制作模板（实拍版）/`**（人读/实拍为主体系，其人读标准文档在 `../../视频制作模板（实拍版）/标准文档/`）。两套模板分别规定实拍和全 AI 素材的验收方式。standards/*.yaml 头注链接到对应的人读文档。**在本 Skill 体系内，agent 以 standards/ 与 MANIFEST naming 为操作权威**，审查规则（05_审查/）已引用内置标准路径。
