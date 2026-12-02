# 场景命令集 · 06 官方 Skill 生成（官方优先路径）

> 场景：生成素材时走"官方 Skill 优先"调用链（见 SKILL「平台接入」/协作规范「官方Skill映射」）。
> 调用链：**① 官方 Skill（已装）→ ② generate_asset.py → ③ 手动**

从仓库根进入 `视频制作模板（AI全流程版）/` 后运行以下脚本。项目示例为 `../制作项目/示例短剧`，请换成自己的项目名。使用独立副本时，在项目根运行，把命令中的 `../制作项目/示例短剧` 换成 `.`。

## 决策逻辑（agent 先判断）

```text
用户要生成镜头视频
  ├─ 官方 Skill 已安装（该平台）→ 按官方 Skill 调用（意图路由/计费纪律/输出契约更完善）
  ├─ 官方 Skill 未装但 CLI/API 可用 → generate_asset.py（按 access 分发）
  └─ 都不可用 → 手动（输出提示词给用户）
```

## ① 官方 Skill 路径（推荐，优先）

在所用 Agent 的技能管理界面或用户技能目录检查可灵、LibTV、即梦技能。安装时选择该 Agent 的用户技能目录。各平台的技能名、来源和安装命令见「官方Skill映射」。[查看平台映射和安装说明](../standards/协作规范.yaml)

以可灵图生视频为例，先按官方技能说明确认可用模型。另开终端，从**制作项目根目录**进入本集再调用 CLI，使相对素材路径和 CLI 下载位置都落在制作项目中。

```sh
cd "02_执行/第01集"
kling image_to_video --image "资产/关键帧/S01_01_v1.png" --tailImage "资产/关键帧/S01_02_v1.png" "缓慢走向窗边" --duration 5 --poll 300
```

将生成结果按项目命名归入本集资产目录。下面的 Python 命令仍从页首所述的目录执行。

## ② 镜头视频的 generate_asset 兜底路径

```bash
# 官方 Skill 未装时，用统一适配器（CLI/API/手动分发）
python scripts/generate_asset.py "../制作项目/示例短剧" --shot 镜头01 --dry-run        # 预览
python scripts/generate_asset.py "../制作项目/示例短剧" --shot 镜头01 --preflight      # 预检通过后执行一次生成
# 生成后：quality_check.py 自动质检 → run_gate GX 判定 → 返工闭环（见 examples/03）
```

## ③ 手动兜底

```bash
# 无 CLI/API：交付提示词 + 参数，用户平台生成后放入资产目录
python scripts/gen_prompt.py "../制作项目/示例短剧" --shot 镜头01
# → 用户生成后按命名放入 02_执行/{集}/资产/，agent 登记 + ffmpeg 校验
```

## 镜头视频生成后

技术质检完成后，首次 G3 审查用下列命令生成判定表。续审已有记录时直接打开原表。

```bash
python scripts/run_gate.py "../制作项目/示例短剧" --gate G3
```

请用户逐项查看生成的镜头视频及质检证据。在该表逐项填 `result`、引用证据的 `note` 及全表的 `review_note`。完成后写回审查结果。

```bash
python scripts/run_gate.py "../制作项目/示例短剧" --gate G3 --apply --reviewer human
```

## 完成标志
- [ ] 生成本身走官方 Skill（已装）或 generate_asset 分发
- [ ] 资产落盘 + ffmpeg 校验（时长/分辨率）
- [ ] Gate 审查闭环（记录 + 状态写回）
