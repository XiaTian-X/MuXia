# 场景命令集 · 06 官方 Skill 生成（官方优先路径）

> 场景：生成素材时走"官方 Skill 优先"调用链（见 SKILL「平台接入」/协作规范「官方Skill映射」）。
> 调用链：**① 官方 Skill（已装）→ ② generate_asset.py → ③ 手动**

## 决策逻辑（agent 先判断）

```text
用户要生成素材
  ├─ 官方 Skill 已安装（该平台）→ 按官方 Skill 调用（意图路由/计费纪律/输出契约更完善）
  ├─ 官方 Skill 未装但 CLI/API 可用 → generate_asset.py（按 access 分发）
  └─ 都不可用 → 手动（输出提示词给用户）
```

## ① 官方 Skill 路径（推荐，优先）

```bash
# 检查官方 Skill 是否已安装（在 skills 目录查找）
ls ~/.qwenworkcn/skills/ | grep -iE "kling|libtv|jimeng|dreamina"  # 千问办公（本平台）
ls ~/.workbuddy/skills/ | grep -iE "kling|libtv|jimeng|dreamina"   # WorkBuddy
ls ~/.claude/skills/ | grep -iE "kling|libtv|jimeng|dreamina"      # Claude Code

# 未装 → 安装（任选平台的官方 Skill）
npx clawhub@latest --dir ~/.claude/skills install klingai         # 可灵官方（video/image/element/account 子命令）
npx skills add libtv-labs/libtv-skills                            # LibTV 官方（会话/上传/批量下载）
git clone github.com/full-aigc-skills/jimeng-skills              # 即梦生态（CLI+Prompt 双通道；clone 到 skills 目录，与 SKILL/协作规范一致）

# 按官方 Skill 的意图路由调用（示例：可灵图生视频+尾帧；尾帧 = 下一镜头首帧，用既有 S 命名，不另造 _end 后缀）
# 先 who_am_i 查可用模型 → image_to_video --image <首帧> --tailImage <尾帧>
kling image_to_video --image 资产/关键帧/S01_01_v1.png --tailImage 资产/关键帧/S01_02_v1.png \
  "缓慢走向窗边" --duration 5 --poll 300
```

## ② generate_asset 兜底路径

```bash
# 官方 Skill 未装时，用统一适配器（CLI/API/手动分发）
python scripts/generate_asset.py <项目> --shot 镜头01 --dry-run        # 预览
python scripts/generate_asset.py <项目> --shot 镜头01 --preflight      # 预检（平台显式登记/前置 Gate）后生成
python scripts/generate_asset.py <项目> --shot 镜头01                   # 执行
# 生成后：quality_check.py 自动质检 → run_gate GX 判定 → 返工闭环（见 examples/03）
```

## ③ 手动兜底

```bash
# 无 CLI/API：交付提示词 + 参数，用户平台生成后放入资产目录
python scripts/gen_prompt.py <项目> --shot 镜头01
# → 用户生成后按命名放入 02_执行/{集}/资产/，agent 登记 + ffmpeg 校验
```

## 完成后（无论哪条路径）

```bash
python scripts/run_gate.py <项目> --gate G3   # 生成判定模板（默认 05_审查/记录/）
python scripts/run_gate.py <项目> --gate G3 --apply --reviewer human    # G3 含红线项→A1 拒绝 agent 自审，须用户终审
```

## 完成标志
- [ ] 生成本身走官方 Skill（已装）或 generate_asset 分发
- [ ] 资产落盘 + ffmpeg 校验（时长/分辨率）
- [ ] Gate 审查闭环（记录 + 状态写回）
