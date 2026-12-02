#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
init_project.py — 初始化 AI 创作项目（纯数据工作区）
用法:
  python init_project.py <目标项目路径> [--name 项目名] [--standalone]
动作:
  1. 创建项目目录骨架（01_内容/02_执行/03_工具/04_素材库/05_审查/记录）——只建结构，不复制模板占位文件
  2. 生成 01_内容/剧集总览/剧集总览.yaml（登记第01集，项目数据起点）
  3. 创建第01集执行目录骨架（资产/成片 子目录）
  --standalone: 额外完整复制模板（数据模板 + 工具层 + MANIFEST），项目自包含（脱离模板可运行）
设计原则：
  - 项目 = 纯数据工作区：只含 agent 逐步生成的生产数据（剧集总览/角色卡/场景卡/剧本/分镜/任务/状态/资产/成片）
  - 模板文件（角色模板/场景模板/剧本模板/平台模板/提示词库/索引模板）留在模板作为「参考样例」，
    agent 写数据时从模板读取参考（SKILL.md / MANIFEST.yaml 指引）
退出码: 0=成功, 1=失败
"""
import os, sys, shutil, argparse

# 项目目录骨架（只建目录，不放模板文件）
PROJECT_DIRS = [
    '01_内容/剧集总览', '01_内容/角色', '01_内容/场景', '01_内容/剧本',
    '02_执行', '03_工具/平台', '03_工具/模型', '03_工具/提示词库',
    '04_素材库/参考图', '04_素材库/音乐', '04_素材库/音效', '04_素材库/AI资产',
    '05_审查/记录',
]
# 第01集执行目录骨架
EP01_DIRS = [
    '资产/角色资产', '资产/场景资产', '资产/道具资产', '资产/关键帧',
    '资产/镜头视频', '资产/合成素材/背景扩展', '资产/合成素材/特效元素', '资产/音频', '成片',
]

def main():
    ap = argparse.ArgumentParser(description='初始化 AI 创作项目（纯数据工作区）')
    ap.add_argument('target', help='目标项目路径')
    ap.add_argument('--name', default=None, help='项目名（写入剧集总览 project.name，默认取目录名）')
    ap.add_argument('--standalone', action='store_true', help='完整复制模板（含数据模板/工具层/MANIFEST），自包含')
    args = ap.parse_args()

    target = os.path.abspath(args.target)
    if os.path.exists(target):
        print(f'[错误] 目标路径已存在: {target}')
        return 1

    template = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
    if not os.path.exists(os.path.join(template, 'MANIFEST.yaml')):
        print(f'[错误] 未找到模板 MANIFEST.yaml: {template}')
        return 1

    mode = 'standalone' if args.standalone else '轻量(纯数据工作区)'
    print(f'[模式] {mode}')

    # ---- 创建目录骨架 ----
    for d in PROJECT_DIRS:
        os.makedirs(os.path.join(target, d), exist_ok=True)
    for d in EP01_DIRS:
        os.makedirs(os.path.join(target, '02_执行', '第01集', d), exist_ok=True)
    print('[OK] 目录骨架已创建（01_内容/02_执行/03_工具/04_素材库/05_审查/记录）')

    # ---- 先复制模板（standalone 整体复制 / 轻量仅平台.yaml），再生成权威项目数据 ----
    # 顺序关键（修复：standalone 覆盖 bug）：模板含占位 01_内容/剧集总览/剧集总览.yaml（episodes: []），
    #   _copy_standalone 用 dirs_exist_ok=True 整体复制；若先生成剧集总览再复制，占位模板会**覆盖**已登记的
    #   第01集与项目名。故须「先复制模板、后写生成文件」，令 init 生成的权威数据取胜。
    project_name = args.name or os.path.basename(target.rstrip('/\\'))
    if args.standalone:
        _copy_standalone(template, target)
    else:
        # 轻量模式：复制平台.yaml 模板到项目侧（G0-1/G6-6 审查与 audit 第9类校验需要项目侧登记文件）
        import shutil as _sh
        tpl_platform = os.path.join(template, '03_工具', '平台', '平台.yaml')
        proj_platform = os.path.join(target, '03_工具', '平台', '平台.yaml')
        if os.path.exists(tpl_platform) and not os.path.exists(proj_platform):
            _sh.copyfile(tpl_platform, proj_platform)
            print('[OK] 已生成 03_工具/平台/平台.yaml（模板默认值，请登记实际选用平台与规格）')

    # ---- 生成剧集总览（项目数据起点）----
    _write_overview(target, project_name)
    # ---- 生成确认记录骨架（A2：引导式流程的用户确认留痕）----
    _write_confirmations(target, project_name)

    print()
    print('下一步（agent 执行）:')
    print('  1. 已生成 01_内容/剧集总览/剧集总览.yaml（项目数据起点，可修改项目名/平台/画幅/预算）')
    print('  2. 定义角色/场景/剧本：从模板参考样例创建真实数据——')
    print('     参考 AI创作模板/01_内容/角色/角色模板.yaml → 写 01_内容/角色/{角色名}.yaml')
    print('     参考 AI创作模板/01_内容/场景/场景模板.yaml → 写 01_内容/场景/{场景名}.yaml')
    print('     参考 AI创作模板/01_内容/剧本/剧本模板.fountain → 写 01_内容/剧本/第01集.fountain')
    print('  3. 分集策划：从模板 _集模板 参考创建 02_执行/第01集/ 的分镜/任务/状态')
    if args.standalone:
        print('  4. [standalone模式] 模板已复制到项目内，工具/规则/标准均可项目内调用')
    else:
        print('  4. [轻量模式] 03_工具/目录留空（平台/模型/提示词库从模板读取，不复制到项目）：')
        print('     - 平台接入登记：模板侧 03_工具/平台插件/ 已声明能力，项目侧只需在 03_工具/平台/平台.yaml 登记选用平台')
        print('     - 提示词库：gen_prompt 读**项目侧** 03_工具/提示词库/风格参考.yaml；轻量项目该目录留空 → 用内置默认质量词/负面词')
        print('       如需项目专属风格，S1 参照模板样例在项目侧创建 03_工具/提示词库/风格参考.yaml（模板侧文件不被 gen_prompt 直接读取）')
        print('     - ffmpeg命令库：模板侧 03_工具/ffmpeg命令库.yaml 直接读取')
    print('  5. 工具统一从模板调用：')
    print('     python AI创作模板/scripts/run_gate.py <项目> --gate G0')
    print('     python AI创作模板/scripts/validate.py <项目> / audit_project.py <项目>')
    print('     python AI创作模板/scripts/new_episode.py <项目> 第02集 --title 标题')
    return 0

def _write_overview(target, project_name):
    """生成剧集总览（登记第01集），项目数据起点"""
    overview = os.path.join(target, '01_内容', '剧集总览', '剧集总览.yaml')
    content = f'''# 剧集总览 · {project_name}
# 项目数据起点（由 init_project.py 生成）。agent 按需修改项目配置，并随 S1-S5 推进更新各集状态。
project:
  name: {project_name}
  genre: （填写题材，如：治愈系生活短剧）
  platforms: [（填写平台，如：B站）]
  main_aspect: 16:9          # 16:9 或 9:16，全系列不变
  episode_duration: （如：50s）
  planned_episodes: （如：12）
  budget_per_episode: （如：XX积分）
  ai_strategy:
    image_platform: （填写图像平台，如：即梦）
    video_platform: （填写视频平台，如：可灵）
    tts_platform: （填写配音平台，如：剪映文本朗读）
    narration_driven: true
    consistency: 固定描述模板+参考图锚定

# 每集一条。后续集用 scripts/new_episode.py 自动追加（从模板登记）。
episodes:
  - episode: 第01集
    title: （填写标题）
    synopsis: （一句话梗概）
    status: 待策划
    depends_on: []
    milestones:
      - 剧本定稿
      - 生成完成
      - 审查通过
      - 发布
'''
    with open(overview, 'w', encoding='utf-8', newline='') as f:
        f.write(content)
    print(f'[OK] 剧集总览已生成（登记 第01集）: {overview}')

def _write_confirmations(target, project_name):
    """A2：生成确认记录骨架——引导式流程「请用户确认」的可审计留痕。
    缺文件=旧项目（validate 仅 warn）；新项目经 init_project 必有 → validate 按 stage 强制对应段非占位。
    confirmed_by: user（用户直接确认）| agent代填（agent 依据用户表述代记，validate 会额外 warn 提示复核）。"""
    conf = os.path.join(target, '01_内容', '确认记录.yaml')
    content = f'''# 确认记录 · {project_name}
# 引导式流程的用户确认留痕（由 init_project.py 生成骨架，agent 随各阶段确认后填写）。
# 纪律：任何创作信息不得臆造；confirmed_by=agent代填 表示 agent 依据用户表述代记，建议用户复核。
需求引导:                    # S0.5 九问（项目级4 + 内容级5）
  项目级:
    题材风格: （填写）
    平台画幅: （填写）
    单集时长: （填写）
    集数预算: （填写）
  内容级:
    主题故事: （填写）
    主要角色: （填写）
    主要场景: （填写）
    叙事方式: （填写）
    视觉参考: （填写，可选）
  confirmed_by: （user | agent代填）
  confirmed_at: （YYYY-MM-DD）
剧本确认:                    # S1：每集剧本定稿后追加一条
  - episode: 第01集
    confirmed_by: （user | agent代填）
    confirmed_at: （YYYY-MM-DD）
    note: （确认了剧情/台词的什么）
分镜确认:                    # S2：每集分镜节奏确认后追加一条
  - episode: 第01集
    confirmed_by: （user | agent代填）
    confirmed_at: （YYYY-MM-DD）
    note: （确认了镜头数/时长分配的什么）
成片确认:                    # S4：每集成片试看确认后追加一条
  - episode: 第01集
    confirmed_by: （user | agent代填）
    confirmed_at: （YYYY-MM-DD）
    note: （试看确认了什么）
'''
    with open(conf, 'w', encoding='utf-8', newline='') as f:
        f.write(content)
    print(f'[OK] 确认记录已生成（用户确认留痕骨架）: {conf}')

def _copy_standalone(template, target):
    """standalone：完整复制模板（数据模板 + 工具层 + MANIFEST）"""
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc')
    for name in os.listdir(template):
        src = os.path.join(template, name)
        if name.startswith('.') or name in ('scripts',) and False:
            continue
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(target, name), ignore=ignore,
                            dirs_exist_ok=True)
        elif os.path.isfile(src):
            shutil.copy2(src, os.path.join(target, name))
    # 占位替换：第01集集模板 → 第01集
    ep = os.path.join(target, '02_执行', '第01集')
    tpl = os.path.join(target, '02_执行', '_集模板')
    if os.path.exists(tpl):
        for root, dirs, files in os.walk(tpl):
            rel = os.path.relpath(root, tpl)
            dst = ep if rel == '.' else os.path.join(ep, rel)
            os.makedirs(dst, exist_ok=True)
            for f in files:
                if f.endswith(('.yaml', '.yml')):
                    shutil.copy2(os.path.join(root, f), os.path.join(dst, f))
                    fp = os.path.join(dst, f)
                    with open(fp, encoding='utf-8') as fh:
                        c = fh.read()
                    if '第XX集' in c:
                        c = c.replace('第XX集', '第01集')
                        with open(fp, 'w', encoding='utf-8') as fh:
                            fh.write(c)
    print('[OK] standalone：模板完整复制（数据模板+工具层+MANIFEST）')

if __name__ == '__main__':
    sys.exit(main())
