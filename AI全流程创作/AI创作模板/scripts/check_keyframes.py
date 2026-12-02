#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_keyframes.py — 关键帧生成后即时质检（早发现问题早整改）

在每个关键帧生成后立即运行，检查：
  1. 文件存在性与完整性（非空、可解析）
  2. 分辨率与项目主画幅一致（main_aspect，容差5%）
  3. 图片格式（jpg/png/webp）
  4. 文件大小合理性（>10KB，避免生成失败的空文件）
  5. 可选：AI内容安全检测提示（水印/品牌logo/变形/合理性，需人工确认）

用法:
  python scripts/check_keyframes.py <项目路径> [--episode 第01集] [--shot 镜头01] [--output 报告.yaml]
  --shot: 只质检指定镜头（默认全部关键帧）
  --strict: 严格模式，任何warn都视为FAIL（用于关键镜头）
输出: stdout报告 + 可选yaml报告；exit 0=通过, 2=有FAIL
退出码: 0=全部通过, 2=有FAIL项
"""
import os, sys, argparse, json, subprocess

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _common import load_y, find_episode_dir, image_consistency_suspect  # noqa: E402

ASPECTS = {'16:9': 16/9, '9:16': 9/16, '4:3': 4/3, '1:1': 1.0, '3:4': 3/4}
MIN_FILE_SIZE_KB = 10  # 最小文件大小，低于此视为生成失败


def ffprobe_available():
    try:
        return subprocess.run(['ffprobe', '-version'], capture_output=True, timeout=10).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def get_image_info(path):
    """用ffprobe获取图片信息（分辨率、格式）"""
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_streams', path],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout)
        for stream in data.get('streams', []):
            if stream.get('codec_type') == 'video':
                return {
                    'width': stream.get('width', 0),
                    'height': stream.get('height', 0),
                    'codec': stream.get('codec_name', ''),
                }
        return None
    except Exception:
        return None


def find_keyframe(ep, shot_id):
    """查找镜头的关键帧文件"""
    kf_dir = os.path.join(ep, '资产', '关键帧')
    if not os.path.isdir(kf_dir):
        return None
    import re
    m = re.search(r'(\d+)', shot_id)
    num = m.group(1) if m else shot_id
    # 命名约定：S01_01_v1.png, S01_01_OK.png
    for suffix in ['_OK.png', '_v1.png', '_v2.png', '_v3.png', '.png']:
        for prefix in [f'S01_{num}', f'S{num}']:
            p = os.path.join(kf_dir, f'{prefix}{suffix}')
            if os.path.exists(p):
                return p
    # 兜底：目录中含镜头编号的png/jpg
    for f in sorted(os.listdir(kf_dir)):
        if f.lower().endswith(('.png', '.jpg', '.jpeg', '.webp')) and num in f:
            return os.path.join(kf_dir, f)
    return None


def check_one(path, shot_id, aspect, strict=False):
    """质检单个关键帧 → (issues, warns, meta)"""
    issues, warns, meta = [], [], {}
    if not os.path.exists(path):
        return [f'{shot_id}: 关键帧文件不存在'], [], {'file': path}

    # 文件大小
    size_kb = os.path.getsize(path) / 1024
    meta['size_kb'] = round(size_kb, 1)
    if size_kb < MIN_FILE_SIZE_KB:
        issues.append(f'{shot_id}: 文件过小 ({size_kb:.1f}KB < {MIN_FILE_SIZE_KB}KB)，疑似生成失败')

    # 图片信息
    info = get_image_info(path)
    if not info:
        issues.append(f'{shot_id}: 无法解析图片（文件损坏或格式不支持）')
        return issues, warns, meta

    meta['resolution'] = f"{info['width']}x{info['height']}"
    meta['codec'] = info['codec']

    # 分辨率检查
    w, h = info['width'], info['height']
    if w > 0 and h > 0:
        got = w / h
        target_val = ASPECTS.get(aspect)
        if target_val is not None:
            diff = abs(got - target_val)
            if diff > 0.05:
                best = min(ASPECTS, key=lambda n: abs(ASPECTS[n] - got))
                issues.append(f'{shot_id}: 画幅 {w}x{h} 偏离项目 {aspect}（差 {diff:.2f}，最接近 {best}）')
        # 最低分辨率检查
        if w < 720 or h < 720:
            warns.append(f'{shot_id}: 分辨率较低 ({w}x{h})，建议 ≥720p')

    # 格式检查
    ext = os.path.splitext(path)[1].lower()
    if ext not in ('.png', '.jpg', '.jpeg', '.webp'):
        warns.append(f'{shot_id}: 非标准图片格式 ({ext})')

    # 深度内容审核提示（人工核对清单：单独输出并随 meta 记录，不计入 warn——否则 --strict 永败）
    meta['manual_checks'] = [
        '【人物一致性】五官/脸型/发型/服装/肤色与角色卡及前序镜头一致',
        '【肢体完整性】手指数量(5根)/四肢完整/关节结构合理/无畸形',
        '【动作合理性】姿态符合动作描述/重心稳定/肌肉发力合理/无反关节',
        '【构图合理性】景别/角度/主体位置/留白与分镜shot_size/camera一致',
        '【场景合理性】空间透视/光线/道具/背景与场景卡及前序镜头一致',
        '【人-物关系】人物与道具接触合理/支撑关系正确/无穿模/无悬空',
        '【红线检查】无水印/品牌logo/文字标识/违规内容（R1/R2/R3/R6）',
    ]

    return issues, warns, meta


def main():
    from _common import yaml_or_exit; yaml_or_exit()  # 缺 pyyaml → exit 2 引导，避免惰性 import 处裸崩
    ap = argparse.ArgumentParser(description='关键帧生成后即时质检')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名')
    ap.add_argument('--shot', default=None, help='只质检指定镜头')
    ap.add_argument('--output', default=None, help='报告另存yaml路径')
    ap.add_argument('--strict', action='store_true', help='严格模式（warn也视为FAIL）')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1

    # 读取项目主画幅
    ov = load_y(os.path.join(proj, '01_内容', '剧集总览', '剧集总览.yaml')) or {}
    aspect = (ov.get('project') or {}).get('main_aspect') or '16:9'   # 默认与 quality_check/init_project 一致（16:9）

    # 读取分镜获取镜头列表
    story = load_y(os.path.join(ep, '分镜.yaml')) or {}
    shots = story.get('shots', [])
    if args.shot:
        shots = [s for s in shots if s.get('id') == args.shot]

    if not ffprobe_available():
        print('[警告] 未检测到 ffprobe，图片信息检测将跳过（仅检查文件存在性和大小）')

    print(f'=== 关键帧质检: {os.path.basename(ep)} ===')
    print(f'项目主画幅: {aspect} | 严格模式: {"是" if args.strict else "否"}')
    print()

    all_issues, all_warns = [], []
    report = {'aspect': aspect, 'strict': args.strict, 'items': {}, 'consistency_suspect': []}

    for shot in shots:
        shot_id = shot.get('id', '')
        gen = shot.get('generation') or {}
        anchor = gen.get('character_anchor') or gen.get('reference_character') or ''
        method = str(gen.get('method') or '')
        # 【空镜感知】文生视频且无关键帧来源、无角色锚定 → 本镜头不产关键帧，关键帧/锚定质检 N/A，跳过。
        #   触发条件严格（method=文生视频 且 keyframe_source 与 character_anchor 均空），
        #   旁白剧镜头（图生视频/文生图/有 anchor）不受影响，仍走原强制检查。
        expects_kf = bool(gen.get('keyframe_source')) or bool(anchor) or ('图生' in method) or ('文生图' in method)
        if not expects_kf:
            report['items'][shot_id] = {'issues': [], 'warns': [],
                                        'meta': {'skipped': '空镜/文生视频无关键帧', 'method': method}}
            print(f'--- {shot_id} --- [跳过] 文生视频且无关键帧来源/角色锚定（空镜），关键帧质检 N/A')
            continue
        kf_path = find_keyframe(ep, shot_id)
        issues, warns, meta = check_one(kf_path or '', shot_id, aspect, strict=args.strict)
        # 【强制】参考图锚定检查：关键帧必须声明 character_anchor（角色参考图），否则人物一致性无法保证
        if not anchor:
            issues.append(f'{shot_id}: 关键帧未声明角色参考图锚定（generation.character_anchor 缺失）——人物与角色卡一致性无法保证，须用角色参考图锚定生成或补声明')
        elif not os.path.exists(os.path.join(ep, anchor)) and not os.path.exists(os.path.join(proj, anchor)):
            issues.append(f'{shot_id}: 声明的角色参考图不存在: {anchor}（相对集目录: 资产/角色资产/...）')
        # 【B4】感知哈希一致性粗判：关键帧 vs 角色参考图（Pillow 缺失/读图失败→优雅降级跳过）
        #   仅作「存疑」提示并写入 report['consistency_suspect']，交 run_gate G2 强制人审；
        #   **绝不加入 issues/warns**（即便 --strict 也不自动 FAIL），避免误杀风格化/角度/景别差异。
        anchor_abs = ''
        if anchor:
            for base in (ep, proj):
                cand = os.path.join(base, anchor)
                if os.path.exists(cand):
                    anchor_abs = cand
                    break
        if anchor_abs and kf_path and os.path.exists(kf_path):
            suspect, dist, reason = image_consistency_suspect(kf_path, anchor_abs)
            meta['phash_distance'] = dist
            meta['phash_reason'] = reason
            meta['consistency_suspect'] = bool(suspect)
            if suspect:
                report['consistency_suspect'].append(shot_id)
        if args.strict:
            issues = issues + warns  # 严格模式下warn也视为FAIL
            warns = []
        all_issues += issues
        all_warns += warns
        report['items'][shot_id] = {'issues': issues, 'warns': warns, 'meta': meta}
        print(f'--- {shot_id} ---')
        if kf_path:
            print(f'  文件: {os.path.basename(kf_path)} ({meta.get("size_kb", "?")}KB, {meta.get("resolution", "?")})')
        for i in issues:
            print(f'  [FAIL] {i}')
        for w in warns:
            print(f'  [warn] {w}')
        if meta.get('consistency_suspect'):
            print(f'  [存疑·须人审] 关键帧与角色参考图差异偏大（{meta.get("phash_reason")}）——B4粗判，G2须 --reviewer human 终审（不自动FAIL）')
        elif meta.get('phash_distance') is not None:
            print(f'  [B4一致性] {meta.get("phash_reason")}，未见明显异常')
        for mc in (meta.get('manual_checks') or []):
            print(f'  [人工核对] {mc}')
        if not issues and not warns:
            print('  ✅ 技术参数通过')

    report['pass'] = not all_issues
    if args.output:
        import yaml
        with open(args.output, 'w', encoding='utf-8') as f:
            yaml.dump(report, f, allow_unicode=True, sort_keys=False, default_flow_style=False)

    print()
    print(f'=== 质检汇总: FAIL {len(all_issues)} 项, warn {len(all_warns)} 项 ===')
    print('（FAIL=技术性不合格需立即返工；warn=提示项请人工确认；红线R1-R6仍需run_gate人工终审）')
    suspects = report.get('consistency_suspect') or []
    if suspects:
        print(f'⚠️ B4一致性存疑 {len(suspects)} 项: {", ".join(suspects)}')
        print('   （关键帧与角色参考图感知哈希差异偏大；G2须 --reviewer human 终审，不计入FAIL）')
    if all_issues:
        print('❌ 有关键帧不合格，请立即返工后再进入视频生成环节！')
    return 2 if all_issues else 0


if __name__ == '__main__':
    sys.exit(main())
