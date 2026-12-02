#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_av_match.py — 音画匹配专项质检（时间轴 ↔ 实际视频/音频 落盘一致性）

在 adjust_video_duration 之后、edit_episode/G5 之前运行，专项核验「音画对齐」是否真正落地：
  1. 每镜头视频文件存在性（video_source / _adj / 源视频）
  2. 视频实际时长 vs 时间轴 video_target_duration_s（偏差 > 0.5s = FAIL，对应 G3-10）
  3. 慢放限幅：slow_factor > 1.2 = FAIL（超慢放限幅，破坏运动节奏）
  4. 原生音频禁慢放：native_audio 镜头 video_adjustment ∈ {slight_slow, slow} = FAIL
  5. 拆镜完备：split/concat_loop 应有 split_count ≥ 2；split 无 beat_alignment = warn
  6. 环境音覆盖：ambient_fill 镜头（旁白短于桶，缺口靠环境音填充）无环境音底床 = warn
  7. 时间轴自洽：Σ镜头目标时长 vs total_duration_s（偏差 > 0.5s = FAIL）
  8. 起止时间连续性：镜头 start_time_s 应衔接上一镜头 end_time_s（断裂 = FAIL）

用法:
  python scripts/check_av_match.py <项目路径> [--episode 第01集] [--output 报告.yaml]
依赖: ffprobe（测量视频实际时长）
退出码: 0=通过, 1=错误（缺时间轴/缺ffprobe）, 2=有FAIL
"""
import os, sys, argparse, json, subprocess, math

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _audio import audio_targets, has_audio_stream, requires_native_dialogue, shot_tracks
from _common import EpisodeMedia, load_y, find_episode_dir  # noqa: E402

SLOW_LIMIT = 1.2          # 慢放限幅（与 build_timeline/adjust_video_duration 一致）
DUR_TOLERANCE = 0.5       # 视频时长偏差容差（G3-10 时长偏差 ≤ 0.5s）
TOTAL_TOLERANCE = 0.5     # 时间轴总时长自洽容差
SLOW_METHODS = ('slight_slow', 'slow')
SPLIT_METHODS = ('split', 'concat_loop')
AMBIENT_PREFIXES = ('环境音', 'ambient', '底噪', 'room', 'atmos', 'amb_')


def ffprobe_available():
    try:
        return subprocess.run(['ffprobe', '-version'], capture_output=True, timeout=10).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def get_media_duration(path):
    """用 ffprobe 测量媒体时长（秒）"""
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', path],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        return float(json.loads(r.stdout).get('format', {}).get('duration', 0))
    except Exception:
        return None


def has_ambient_bed(ep):
    """是否存在环境音底床文件"""
    audio_dir = os.path.join(ep, '资产', '音频')
    if not os.path.isdir(audio_dir):
        return False
    exts = ('.wav', '.mp3', '.m4a', '.aac')
    for f in os.listdir(audio_dir):
        low = f.lower()
        if low.endswith(exts) and any(low.startswith(p.lower()) for p in AMBIENT_PREFIXES):
            return True
    return False


def check_shot(ep, item, ambient_present, media=None):
    """核验单镜头音画匹配 → (issues, warns, meta)"""
    issues, warns, meta = [], [], {}
    shot_id = item.get('shot', '?')
    method = item.get('video_adjustment', 'direct')
    target = float(item.get('video_target_duration_s', 0) or 0)
    native = bool(item.get('native_audio'))
    slow_factor = item.get('slow_factor')
    split_count = item.get('split_count')
    meta['method'] = method
    meta['target_duration_s'] = target

    # 3. 慢放限幅
    if slow_factor is not None:
        try:
            sf = float(slow_factor)
            meta['slow_factor'] = sf
            if sf > SLOW_LIMIT + 1e-6:
                issues.append(f'{shot_id}: 慢放系数 {sf:.2f}x 超限幅 {SLOW_LIMIT}x（破坏运动节奏，应拆镜）')
        except (TypeError, ValueError):
            warns.append(f'{shot_id}: slow_factor 非数值（{slow_factor}）')

    # 4. 原生音频禁慢放
    if native and method in SLOW_METHODS:
        issues.append(f'{shot_id}: 原生音频镜头使用了慢放（{method}），违反禁慢放铁律，应改拆镜/拼接')

    # 5. 拆镜完备
    if method in SPLIT_METHODS:
        sc = int(split_count) if split_count else 0
        meta['split_count'] = sc
        if sc < 2:
            warns.append(f'{shot_id}: 拆镜方式 {method} 但 split_count={sc or "无"}（应 ≥ 2 段）')
        if method == 'split' and not item.get('beat_alignment'):
            warns.append(f'{shot_id}: split 未声明 beat_alignment（建议在 beat_markers 语义边界切镜，对齐运动节拍）')

    # 6. 环境音覆盖（ambient_fill 缺口靠环境音填充）
    if method == 'ambient_fill' and not ambient_present:
        warns.append(f'{shot_id}: ambient_fill 缺口 {item.get("ambient_fill_s", "?")}s 需环境音填充，'
                     f'但未发现环境音底床（资产/音频/环境音_*.wav），成片该段可能空场')

    # 1+2. 视频存在性与实际时长
    try:
        video = (media or EpisodeMedia(ep)).playback_video(shot_id, item)
    except (ValueError, OSError) as exc:
        video = None
        issues.append(str(exc))
    else:
        if not video:
            issues.append(f'{shot_id}: 未找到视频文件，无法核验实际时长')
    if video:
        meta['video_file'] = os.path.relpath(video, ep).replace(os.sep, '/')
        actual = get_media_duration(video)
        if not actual:
            issues.append(f'{shot_id}: 视频无法测量时长（{os.path.basename(video)}）')
        else:
            meta['actual_duration_s'] = actual
            diff = abs(actual - target)
            meta['duration_diff_s'] = round(diff, 2)
            if target > 0 and diff > DUR_TOLERANCE:
                issues.append(f'{shot_id}: 视频实际时长 {actual:.1f}s 与目标 {target:.1f}s 偏差 {diff:.1f}s '
                              f'> {DUR_TOLERANCE}s（音画时长不匹配，需 adjust_video_duration 适配）')
    return issues, warns, meta


def main():
    from _common import yaml_or_exit; yaml_or_exit()
    ap = argparse.ArgumentParser(description='音画匹配专项质检（时间轴↔实际视频/音频）')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名')
    ap.add_argument('--output', default=None, help='报告另存yaml路径')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1

    timeline_file = os.path.join(ep, '时间轴.yaml')
    if not os.path.exists(timeline_file):
        print(f'[错误] 时间轴文件不存在: {timeline_file}')
        print('  请先运行: python scripts/build_timeline.py <项目>')
        return 1

    if not ffprobe_available():
        print('[错误] 未检测到 ffprobe/ffmpeg，无法核验视频实际时长')
        print('  安装: winget install Gyan.FFmpeg / brew install ffmpeg')
        return 1

    timeline = load_y(timeline_file, missing_ok=True) or {}   # 时间轴 S4 才生成；缺→{} 走清晰「时间轴无镜头」报错而非 traceback
    shots = timeline.get('shots', [])
    if not shots:
        print('[错误] 时间轴无镜头'); return 1

    print(f'=== 音画匹配专项质检: {timeline.get("episode", os.path.basename(ep))} ===')
    print(f'镜头数: {len(shots)} | 慢放限幅 {SLOW_LIMIT}x | 时长容差 {DUR_TOLERANCE}s')
    print()

    ambient_present = has_ambient_bed(ep)
    all_issues, all_warns = [], []
    report = {'episode': timeline.get('episode'), 'ambient_bed_present': ambient_present, 'items': {}}

    prev_end = 0.0
    video_end = 0.0
    sum_target = 0.0
    media = EpisodeMedia(ep)
    declared = audio_targets(ep)
    story = load_y(os.path.join(ep, '分镜.yaml'), missing_ok=True) or {}
    shot_audio = {s['id']: s.get('audio') or {} for s in story.get('shots') or []}
    for item in shots:
        shot_id = item.get('shot', '?')
        issues, warns, meta = check_shot(ep, item, ambient_present, media)
        audio = shot_audio.get(shot_id, {})
        tracks = shot_tracks(ep, shot_id, declared.get(shot_id, {}), audio, item)
        if requires_native_dialogue(item, audio, *tracks) and meta.get('video_file'):
            if not has_audio_stream(os.path.join(ep, meta['video_file'])):
                issues.append(f'{shot_id}: 所选视频缺少原生对白音轨')
        for role, path in zip(('旁白', '对白'), tracks):
            if path:
                duration = get_media_duration(os.path.join(ep, path))
                if not duration:
                    issues.append(f'{shot_id} {role}缺失或不可读取：{path}')
                elif duration > meta['target_duration_s'] + 0.05:
                    issues.append(f'{shot_id} {role}超出时间轴出点：{path}（{duration:.3f}s）')
        start = float(item.get('start_time_s', 0) or 0)
        end = float(item.get('end_time_s', 0) or 0)
        target = meta['target_duration_s']
        sum_target += target
        if not all(math.isfinite(x) for x in (start, end, target)) or end <= start or abs(end-start-target) > 0.05:
            issues.append(f'{shot_id}: 镜头起止 {start:.2f}–{end:.2f}s 与目标时长 {target:.2f}s 不符')
        if abs(start - prev_end) > 0.05:
            issues.append(f'{shot_id}: 起始 {start:.2f}s 与上一镜头结束 {prev_end:.2f}s 不衔接（时间轴断裂）')
        if video_end is not None and meta.get('actual_duration_s'):
            video_end += meta['actual_duration_s']
            if abs(video_end-end) > DUR_TOLERANCE:
                issues.append(f'{shot_id}: 视频累计出点 {video_end:.2f}s 与时间轴 {end:.2f}s 不符')
        else:
            video_end = None  # 前序有未测得的时长，后续累计值无法计算。
        all_issues.extend(issues)
        all_warns.extend(warns)
        report['items'][shot_id] = {'issues': issues, 'warns': warns, 'meta': meta}
        prev_end = end

        print(f'--- {shot_id} ---')
        print(f'  方式: {meta.get("method")} | 目标: {meta.get("target_duration_s")}s | '
              f'实际: {meta.get("actual_duration_s", "未测")}s')
        for i in issues:
            print(f'  [FAIL] {i}')
        for w in warns:
            print(f'  [warn] {w}')
        if not issues and not warns:
            print('  ✅ 音画匹配通过')

    # 7. 时间轴自洽
    total = float(timeline.get('total_duration_s', 0) or 0)
    if not math.isfinite(total) or total <= 0 or abs(sum_target - total) > TOTAL_TOLERANCE:
        msg = (f'时间轴不自洽: Σ镜头目标时长 {sum_target:.1f}s 与 total_duration_s {total:.1f}s '
               f'偏差 > {TOTAL_TOLERANCE}s')
        all_issues.append(msg)
        print(f'  [FAIL] {msg}')
    report['sum_target_duration_s'] = round(sum_target, 2)
    report['total_duration_s'] = total

    report['pass'] = not all_issues
    if args.output:
        import yaml
        out = args.output
        if not os.path.isabs(out):
            out = os.path.join(ep, out)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, 'w', encoding='utf-8') as f:
            yaml.dump(report, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
        print(f'\n报告已写入: {os.path.relpath(out, proj)}')

    print()
    print(f'=== 音画匹配汇总: FAIL {len(all_issues)} 项, warn {len(all_warns)} 项 ===')
    print('（FAIL=音画不匹配需返工；warn=提示项请人工确认）')
    if all_issues:
        print('❌ 存在音画匹配问题，请返工后再进入剪辑/成片审查！')
    else:
        print('✅ 音画匹配专项质检通过')
    return 2 if all_issues else 0


if __name__ == '__main__':
    sys.exit(main())
