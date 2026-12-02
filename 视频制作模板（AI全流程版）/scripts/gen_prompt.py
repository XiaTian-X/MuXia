#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_prompt.py — 从角色卡/场景卡组装生成提示词
用法: python gen_prompt.py <项目路径> --shot 镜头01 [--platform 可灵] [--print]
动作:
  读取 02_执行/{第XX集}/分镜.yaml 中镜头 + 01_内容/角色|场景/*.yaml
  → 按目标平台结构组装提示词（含品牌禁令、风格基底、质量词、负面词）
输出: 组装好的提示词文本（供 agent 直接提交平台）
"""
import os, sys, argparse, re, glob

from _common import load_y, find_episode_dir  # noqa: E402

def load_character_lock(proj, shot):
    """角色锁定块（character lock）：从角色卡 appearance.en 取，逐字复用保证跨镜头一致。
    优先按分镜描述中出现的角色名匹配；否则取第一个含外观描述的主要角色。"""
    import yaml as y
    desc = (shot.get('description_zh') or '') + (shot.get('description_en') or '')
    first_lock, fallback = None, None
    for f in glob.glob(os.path.join(proj, '01_内容', '角色', '*.yaml')):
        if '模板' in os.path.basename(f):
            continue
        try:
            d = y.safe_load(open(f, encoding='utf-8'))
        except Exception:
            continue
        role = d.get('role', {})
        name = role.get('name', '')
        lock = (d.get('appearance') or {}).get('en') or ''
        if not lock:
            continue
        if name and name in desc:          # 描述明确提到该角色 → 用它
            return lock
        if first_lock is None:
            first_lock = lock
    return first_lock or fallback or ''

def load_scene_style(proj, scene_id):
    """场景风格块：从场景卡 visual.style_prompt_en 取（按 script_scenes 匹配）"""
    import yaml as y
    for f in glob.glob(os.path.join(proj, '01_内容', '场景', '*.yaml')):
        if '模板' in os.path.basename(f):
            continue
        try:
            d = y.safe_load(open(f, encoding='utf-8'))
        except Exception:
            continue
        scenes = (d.get('scene') or {}).get('script_scenes') or []
        if scene_id in scenes:
            return (d.get('visual') or {}).get('style_prompt_en', '')
    return ''

# 运镜词汇（镜头语言 → 英文提示词；与 03_工具/提示词库/平台指南.yaml 运镜词汇表一致）
CAMERA_MAP = {
    '固定': 'fixed shot (locked-off camera)',
    '推': 'slow push-in',
    '拉': 'slow pull-back',
    '摇': 'panning shot',
    '移': 'tracking shot (lateral move)',
    '跟': 'follow shot',
    '环绕': 'orbit shot (slow circular movement)',
    '升': 'crane up',
    '降': 'crane down',
    '俯拍': 'high-angle shot',
    '仰拍': 'low-angle shot',
}

# 运动幅度词汇（分镜 generation.motion_intensity 低/中/高 → 英文；运动幅度匹配旁白情绪）
MOTION_INTENSITY_MAP = {
    '低': 'minimal subtle motion, calm and nearly static movement',
    '中': 'moderate natural movement',
    '高': 'dynamic energetic motion, pronounced movement',
}

def build_prompt(proj, shot, platform, quality='', negative='', brand_ban=''):
    """组装视频/图像提示词（可复用：gen_prompt 打印 & generate_asset 调用）
    公式：角色锁定块 + 镜头动作 + 景别/运镜 + 光影 + 场景风格 + 一致性约束 + 质量词 + 品牌禁令
    返回 (prompt, negative)"""
    import yaml as y
    style_ref = os.path.join(proj, '03_工具', '提示词库', '风格参考.yaml')
    style = {}
    if os.path.exists(style_ref):
        try:
            style = y.safe_load(open(style_ref, encoding='utf-8')) or {}
        except Exception:
            style = {}
    quality = quality or style.get('quality_words', 'high quality, detailed, professional, cinematic')
    # 增强负面提示词：强制包含水印/品牌/文字/变形（红线 R1/R2/R5）
    default_negative = 'blurry, low quality, watermark, text, logo, brand, trademark, deformed, distorted, extra limbs, bad anatomy'
    negative = negative or style.get('negative_prompt', default_negative)
    # 确保负面提示词包含关键安全词
    for kw in ['watermark', 'logo', 'brand', 'text', 'deformed']:
        if kw not in negative.lower():
            negative += f', {kw}'
    # 增强品牌禁令：所有平台强制生效（红线 R2）
    brand_ban = brand_ban or 'no brand logos, no trademarks, no text labels, no watermark, no visible brand names, plain solid color clothing without any logos'

    char_lock = load_character_lock(proj, shot)
    desc_en = shot.get('description_en') or shot.get('description_zh') or ''
    motion = shot.get('generation', {}).get('motion_prompt') or ''
    motion_intensity = MOTION_INTENSITY_MAP.get(shot.get('generation', {}).get('motion_intensity'), '')
    # 口型提示（对白镜头 lip_sync=true 时注入；缺省不注入，向后兼容）
    lip_sync_hint = ''
    if shot.get('generation', {}).get('lip_sync') is True:
        lip_sync_hint = ('character speaking on camera, accurate lip sync, '
                         'mouth movement matching the dialogue, natural facial expression')
    cam = CAMERA_MAP.get(shot.get('camera', ''), '')
    size = shot.get('shot_size', '')
    lighting = shot.get('lighting') or ''
    scene_style = load_scene_style(proj, shot.get('scene', ''))
    consistency_hint = 'keep the character identity, wardrobe and face exactly consistent'
    raw = [char_lock, desc_en, motion, motion_intensity, lip_sync_hint, size, cam, lighting, scene_style, consistency_hint, quality]
    # 品牌禁令对所有平台强制生效（红线 R2，不再限定平台）
    raw.append(brand_ban)
    tokens, seen = [], set()
    for chunk in raw:
        if not chunk:
            continue
        for tok in [t.strip() for t in chunk.split(',') if t.strip()]:
            key = tok.lower()
            if key not in seen:
                seen.add(key)
                tokens.append(tok)
    return ', '.join(tokens), negative

def main():
    from _common import yaml_or_exit; yaml_or_exit()  # 缺 pyyaml → exit 2 引导，避免惰性 import 处裸崩
    ap = argparse.ArgumentParser(description='组装镜头生成提示词')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--shot', required=True, help='镜头id（如 镜头01）')
    ap.add_argument('--episode', default=None, help='集数（默认自动找）')
    ap.add_argument('--platform', default='可灵', help='目标平台（可灵/即梦/本地ComfyUI）')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1

    # 读分镜
    story = os.path.join(ep, '分镜.yaml')
    if not os.path.exists(story):
        print(f'[错误] 未找到分镜: {story}'); return 1
    import yaml as y
    with open(story, encoding='utf-8') as f:
        data = y.safe_load(f)
    shot = next((s for s in data.get('shots', []) if s.get('id') == args.shot), None)
    if not shot:
        print(f'[错误] 未找到镜头 {args.shot}'); return 1

    # 读风格基底
    style_ref = os.path.join(proj, '03_工具', '提示词库', '风格参考.yaml')
    style = load_y(style_ref) if os.path.exists(style_ref) else {}
    quality = style.get('quality_words', 'high quality, detailed, professional, cinematic')
    negative = style.get('negative_prompt', 'blurry, low quality, watermark')
    brand_ban = 'no brand logos, no trademarks, no text labels'

    prompt, negative = build_prompt(proj, shot, args.platform, quality, negative, brand_ban)
    char_lock = load_character_lock(proj, shot)                        # 角色卡外观（判断注入状态）
    scene_style = load_scene_style(proj, shot.get('scene', ''))        # 场景卡风格（判断注入状态）

    print('=' * 50)
    print(f'镜头: {shot.get("id")} | 场景: {shot.get("scene")} | 平台: {args.platform}')
    print(f'生成方式: {shot.get("generation", {}).get("method", "?")}')
    if shot.get('generation', {}).get('keyframe_source'):
        print(f'首帧: {shot["generation"]["keyframe_source"]}')
    end_frame = shot.get('generation', {}).get('end_frame_source')
    if end_frame:
        print(f'尾帧: {end_frame}（首尾帧模式，模型插值中间运动）')
    print(f'角色锁定: {"✓ 已注入" if char_lock else "✗ 无角色卡外观（一致性靠参考图）"}')
    print(f'场景风格: {"✓ 已注入" if scene_style else "✗ 未匹配场景卡"}')
    mi = shot.get('generation', {}).get('motion_intensity')
    if mi:
        print(f'运动幅度: {mi}（{"✓ 已注入" if MOTION_INTENSITY_MAP.get(mi) else "✗ 非法档位，未注入"}）')
    else:
        print('运动幅度: 未声明（可选，低/中/高）')
    print('-' * 50)
    print('【正向提示词】')
    print(prompt)
    print('-' * 50)
    print('【负面提示词】')
    print(negative)
    print('=' * 50)
    return 0

if __name__ == '__main__':
    sys.exit(main())
