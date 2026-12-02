#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_timeline.py — 构建音画时间轴（解决音画不对齐的核心脚本）

工作流变更：先音频 → 后视频。
  1. 读取分镜.yaml，确认每个镜头有 voice_over
  2. 检查旁白音频文件（tts.py 按镜头生成）是否存在
  3. 用 ffprobe 测量每个旁白的实际时长
  4. 读取平台能力声明（min_video_duration），确定视频适配策略
  5. 计算每个镜头的起止时间、视频目标时长、适配方式
  6. 写入 时间轴.yaml

音画对齐适配决策树（铁律：旁白永不为时长拉伸，语速锁定；时长差由视频/剪辑/环境音吸收；拆镜优先于慢放）：
  - direct       最长独立声轨比目标桶短至多 0.5s，或长至多 0.05s→ 按桶直接生成，无需调整
  - ambient_fill 旁白短于桶 → 视频按桶生成，缺口由环境音/静帧微动填充（旁白不拉伸）
  - slight_slow  旁白略超桶（≤1.2x 限幅）且无原生音频/无节拍 → 视频层轻微慢放兜底（旁白不变速）
  - split        旁白明显超桶或超平台最高 → 拆成多段分别生成再拼接（拆镜优先，保运动节奏；有节拍标记按节拍切）
  - concat_loop  无法拆镜时的循环/多段拼接兜底
  - crop         旧式兼容：无桶声明且旁白<=平台最低 → 生成最低时长后裁剪
  注：带原生音频（对白/lip_sync/ambient_source=native）的镜头禁止慢放，一律走拆镜。

用法:
  python scripts/build_timeline.py <项目路径> [--episode 第01集] [--min-video-duration 5] [--strategy auto]
  --strategy: auto（默认，按决策树自动选适配）| concat（超桶优先多段拼接）| slow（超桶时倾向慢放兜底，仍受1.2x限幅约束）
输出: 02_执行/{集}/时间轴.yaml
退出码: 0=成功, 1=错误, 2=有旁白音频缺失
"""
import os, sys, argparse, json, subprocess

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _audio import audio_targets, shot_tracks
from _common import EpisodeMedia, load_y, find_episode_dir, shot_intends_native_audio  # noqa: E402


def ffprobe_available():
    try:
        return subprocess.run(['ffprobe', '-version'], capture_output=True, timeout=10).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def get_audio_duration(path):
    """用 ffprobe 测量音频时长（秒）"""
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', path],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout)
        return float(data.get('format', {}).get('duration', 0))
    except Exception:
        return None


def _read_plat_dur(p, names):
    """从平台条目取时长值：先查平铺键，再查 output.<key>。
    平台.yaml 实际把 min/max_duration_s 嵌在 output 子映射下（如 output: {max_duration_s: 15, min_duration_s: 4}），
    此前只查平铺键 → 平台时长声明永不生效。两种结构都认，向后兼容；取不到返回 None。"""
    if not isinstance(p, dict):
        return None
    for key in names:
        if key in p:
            try:
                return float(p[key])
            except (TypeError, ValueError):
                pass
    out = p.get('output')
    if isinstance(out, dict):
        for key in names:
            if key in out:
                try:
                    return float(out[key])
                except (TypeError, ValueError):
                    pass
    return None


def get_platform_min_duration(proj):
    """从平台登记文件读取最低视频时长；未声明则返回 None（由 --min-video-duration 参数兜底）"""
    platform_file = os.path.join(proj, '03_工具', '平台', '平台.yaml')
    if not os.path.exists(platform_file):
        return None
    data = load_y(platform_file) or {}
    # 兼容多种结构
    for key in ('min_video_duration', 'min_duration', 'min_duration_s', 'video_min_duration'):
        if key in data:
            try:
                return float(data[key])
            except (TypeError, ValueError):
                pass
    platforms = data.get('platforms') or data.get('enabled') or []
    if isinstance(platforms, list):
        for p in platforms:
            v = _read_plat_dur(p, ('min_video_duration', 'min_duration', 'min_duration_s'))
            if v is not None:
                return v
    return None


def get_platform_max_duration(proj):
    """从平台登记文件读取最高视频时长（max_duration_s 等，多平台取最大值）；
    未声明则返回 None（由 --max-video-duration 参数兜底）——使平台能力声明真实参与时长策略"""
    platform_file = os.path.join(proj, '03_工具', '平台', '平台.yaml')
    if not os.path.exists(platform_file):
        return None
    data = load_y(platform_file) or {}
    vals = []
    for key in ('max_video_duration', 'max_duration', 'max_duration_s'):
        if key in data:
            try:
                vals.append(float(data[key]))
            except (TypeError, ValueError):
                pass
    platforms = data.get('platforms') or data.get('enabled') or []
    if isinstance(platforms, list):
        for p in platforms:
            v = _read_plat_dur(p, ('max_video_duration', 'max_duration', 'max_duration_s'))
            if v is not None:
                vals.append(v)
    return max(vals) if vals else None



# 慢放限幅：轻微慢放的时长比例上限（>1.2x 会明显拖慢运动、破坏节奏一致性）
SLOW_LIMIT = 1.2


def _derive_bucket(vo_dur, min_dur, max_dur, bucket=None):
    """确定镜头目标时长桶（bucket）。
    分镜声明 target_duration_bucket 优先；否则从平台时长范围推导：
      vo_dur <= min_dur → min_dur（按平台最低生成，多余由环境音/裁剪吸收）
      vo_dur <= max_dur → vo_dur（旁白时长即目标）
      否则             → max_dur（超平台最高，需拆镜/循环拼接）
    """
    if bucket is not None:
        try:
            b = float(bucket)
            if b > 0:
                return b
        except (TypeError, ValueError):
            pass
    if vo_dur <= 0:
        return min_dur
    if vo_dur <= min_dur:
        return min_dur
    if vo_dur <= max_dur:
        return vo_dur
    return max_dur


def _split_count(vo_dur, bucket, beat_markers=None):
    """确定拆镜段数（split）。
    有 beat_markers（节拍标记）优先按其分段数（节拍驱动切镜，对齐语义）；
    否则按 ceil(vo_dur / bucket) 估算，至少 2 段。
    """
    import math
    n_beats = 0
    if isinstance(beat_markers, list):
        n_beats = len([b for b in beat_markers if isinstance(b, dict) or b])
    if n_beats >= 2:
        return n_beats
    if bucket and bucket > 0 and vo_dur > bucket:
        return max(2, math.ceil(vo_dur / bucket))
    return 2


def determine_adjustment(vo_dur, min_dur, max_dur, strategy,
                         bucket=None, beat_markers=None, native_audio=False):
    """根据旁白时长、平台限制、分镜时长桶/节拍/原生音频声明，确定视频适配方式。

    核心铁律：旁白永不为时长拉伸（语速锁定）；时长差由视频/剪辑/环境音吸收；
    拆镜优先于慢放；慢放仅限幅兜底（factor≤SLOW_LIMIT）且带原生音频禁止慢放。

    返回: (target_duration, method, note, split_count)
      method:
        direct       — 最长独立声轨距目标桶为 -0.5 至 +0.05 秒，直接按桶生成，无需调整
        ambient_fill — 旁白短于桶，视频按桶生成，缺口由环境音/静帧微动填充
        slight_slow  — 旁白略超桶（≤SLOW_LIMIT 倍）且无原生音频/无节拍，轻微慢放兜底
        split        — 旁白明显超桶，拆成多段分别生成再拼接（拆镜优先，保运动节奏）
        concat_loop  — 无法拆镜时的循环/多段拼接兜底
        crop         — 旧式兼容：无桶声明且 vo_dur<=min_dur，生成 min_dur 后裁剪
    """
    import math

    if vo_dur <= 0:
        return min_dur, 'direct', '无旁白，按最低时长生成', 1

    has_bucket = bucket is not None
    b = _derive_bucket(vo_dur, min_dur, max_dur, bucket)

    # 无桶声明的旧式路径：保持向后兼容（vo_dur<=min 时裁剪）
    if not has_bucket and vo_dur <= min_dur:
        return vo_dur, 'crop', f'旁白{vo_dur:.1f}s <= 平台最低{min_dur}s，生成{min_dur}s后裁剪到{vo_dur:.1f}s', 1

    diff = vo_dur - b

    # ① 余量不超过 0.5s，可直接生成；声音超出目标 0.05s 时需延长画面。
    if -0.5 <= diff <= 0.05:
        return b, 'direct', f'旁白{vo_dur:.1f}s ≈ 目标桶{b:.1f}s，直接生成', 1

    # ② 旁白短于桶 → 视频按桶生成，缺口由环境音填充（绝不拉伸旁白）
    if diff < -0.5:
        gap = b - vo_dur
        return b, 'ambient_fill', f'旁白{vo_dur:.1f}s < 目标桶{b:.1f}s，缺口{gap:.1f}s由环境音/静帧微动填充（旁白不拉伸）', 1

    # ③ 旁白超过桶
    over_ratio = vo_dur / b if b > 0 else float('inf')

    # ③a 超出平台最高时长（vo_dur > max_dur）或超桶较多 → 优先拆镜
    if vo_dur > max_dur or over_ratio > SLOW_LIMIT:
        if beat_markers or strategy == 'concat' or over_ratio > SLOW_LIMIT:
            n = _split_count(vo_dur, b, beat_markers)
            seg = round(vo_dur / n, 1)
            beat_note = '按节拍标记分段' if beat_markers else f'均分{n}段（每段≈{seg}s）'
            if vo_dur > max_dur:
                return vo_dur, 'split', f'旁白{vo_dur:.1f}s > 平台最高{max_dur}s，拆镜{n}段分别生成后拼接（{beat_note}，保运动节奏）', n
            return vo_dur, 'split', f'旁白{vo_dur:.1f}s 超目标桶{b:.1f}s（{over_ratio:.2f}x > {SLOW_LIMIT}x限幅），拆镜优先：拆{n}段（{beat_note}）', n
        # 无法拆镜（无节拍、非concat策略、倍数不大）→ 循环拼接兜底
        n = max(2, math.ceil(vo_dur / max_dur)) if max_dur > 0 else 2
        return vo_dur, 'concat_loop', f'旁白{vo_dur:.1f}s 超桶且不宜慢放，循环/多段拼接兜底（{n}段）', n

    # ③b 轻微超桶（<=SLOW_LIMIT）且无原生音频、无节拍、策略非concat → 轻微慢放兜底
    if not native_audio and not beat_markers and strategy != 'concat':
        return vo_dur, 'slight_slow', f'旁白{vo_dur:.1f}s 略超目标桶{b:.1f}s（{over_ratio:.2f}x ≤ {SLOW_LIMIT}x限幅），轻微慢放兜底（视频层慢放，旁白不变速）', 1

    # ③c 带原生音频或已有节拍：禁止慢放 → 拆镜
    n = _split_count(vo_dur, b, beat_markers)
    reason = '带原生音频禁止慢放' if native_audio else '按节拍切镜'
    return vo_dur, 'split', f'旁白{vo_dur:.1f}s 超桶{b:.1f}s（{over_ratio:.2f}x），{reason}，拆镜{n}段', n


def main():
    from _common import yaml_or_exit; yaml_or_exit()  # 缺 pyyaml → exit 2 引导，避免惰性 import 处裸崩
    ap = argparse.ArgumentParser(description='构建音画时间轴：先音频后视频，解决音画不对齐')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名（默认第一个非 _ 集目录）')
    ap.add_argument('--min-video-duration', type=float, default=5.0,
                    help='平台最低视频时长（秒，默认5；平台.yaml已声明则以平台为准）')
    ap.add_argument('--max-video-duration', type=float, default=15.0,
                    help='平台最高视频时长（秒，默认15）')
    ap.add_argument('--strategy', default='auto', choices=['slow', 'concat', 'auto'],
                    help='超最高时长时的适配策略（默认auto）')
    ap.add_argument('--voice-prefix', default='旁白_', help='旁白文件名前缀（默认旁白_）')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1
    ep_name = os.path.basename(ep)

    # 读取分镜
    story_file = os.path.join(ep, '分镜.yaml')
    if not os.path.exists(story_file):
        print(f'[错误] 分镜文件不存在: {story_file}'); return 1
    story = load_y(story_file) or {}
    shots = story.get('shots', [])
    if not shots:
        print('[错误] 分镜中无镜头'); return 1

    # 平台时长能力：声明优先，参数兜底
    min_dur = get_platform_min_duration(proj) or args.min_video_duration
    max_dur = get_platform_max_duration(proj) or args.max_video_duration
    print(f'=== 构建时间轴: {ep_name} ===')
    print(f'平台视频时长范围: {min_dur}s ~ {max_dur}s')
    print(f'超最高时长策略: {args.strategy}')
    print()

    # 检查 ffprobe
    if not ffprobe_available():
        print('[错误] 未检测到 ffprobe（ffmpeg 未安装），无法测量音频时长')
        print('  安装: winget install Gyan.FFmpeg / brew install ffmpeg')
        return 1

    # 遍历镜头，测量旁白时长
    registered_audio = audio_targets(ep)
    timeline = []
    current_time = 0.0
    missing_audio = []

    media = EpisodeMedia(ep)
    previous = load_y(os.path.join(ep, '时间轴.yaml'), missing_ok=True) or {}
    previous_shots = {s.get('shot'): s for s in previous.get('shots') or []}
    for shot in shots:
        shot_id = shot.get('id', '')
        audio = shot.get('audio') or {}
        vo_text = audio.get('voice_over') or ''
        declared = registered_audio.get(shot_id, {})
        voice, dialogue = shot_tracks(ep, shot_id, declared, audio, voice_prefix=args.voice_prefix,
                                      native=shot_intends_native_audio(shot))
        durations = {}
        for key, path in [('voice_over_file', voice), ('dialogue_file', dialogue)]:
            if path:
                dur = get_audio_duration(os.path.join(ep, path)) or 0.0
                if dur:
                    durations[key] = dur
                else:
                    missing_audio.append(f'{shot_id}（{path}）')
        expects_narration = bool(voice or dialogue)
        voice_duration = durations.get('voice_over_file', 0.0)
        dialogue_duration = durations.get('dialogue_file', 0.0)
        vo_dur = max(voice_duration, dialogue_duration) or float(shot.get('duration_s', min_dur) or min_dur)

        # 读取音画对齐源头字段（全部可选，向后兼容）
        bucket = shot.get('target_duration_bucket')
        beat_markers = shot.get('beat_markers') or None
        shot_type = shot.get('shot_type') or ''
        # 原生音频**意图**判定：对白镜头 / 声明 lip_sync / ambient_source=native
        # （判据下沉 _common.shot_intends_native_audio，与 validate/audit 意图↔能力交叉校验共用单一真相）
        # 注：此处只判「意图」，平台是否**具备**原生音频能力由 validate/audit 交叉告警（意图 AND 能力才走原生音频路径）
        native_audio = shot_intends_native_audio(shot)

        # 确定视频适配方式（4元组：目标时长/方式/说明/拆镜段数）
        target_dur, method, note, split_count = determine_adjustment(
            vo_dur, min_dur, max_dur, args.strategy,
            bucket=bucket, beat_markers=beat_markers, native_audio=native_audio)

        start = round(current_time, 3)
        end = round(current_time + target_dur, 3)

        # 派生字段：慢放系数（slight_slow）、环境音填充缺口（ambient_fill）、节拍对齐
        slow_factor = round(vo_dur / _derive_bucket(vo_dur, min_dur, max_dur, bucket), 3) \
            if method == 'slight_slow' else None
        ambient_fill_s = round(target_dur - vo_dur, 3) if method == 'ambient_fill' and target_dur > vo_dur else None
        beat_alignment = 'beat_markers' if beat_markers else None

        try:
            original = media.original_video(shot_id, previous_shots.get(shot_id))
        except ValueError as exc:
            print(f'[错误] {exc}')
            return 1
        original_rel = os.path.relpath(original, ep).replace(os.sep, '/') if original else None
        timeline.append({
            'shot': shot_id,
            'shot_type': shot_type or None,
            'voice_over_text': vo_text,
            'voice_over_file': voice,
            'dialogue_file': dialogue,
            'dialogue_text': audio.get('dialogue') or '',
            'dialogue_duration_s': round(dialogue_duration, 3),
            'voice_over_duration_s': round(voice_duration, 3),
            'video_target_duration_s': round(target_dur, 3),
            'video_adjustment': method,
            'split_count': split_count if split_count > 1 else None,
            'slow_factor': slow_factor,
            'ambient_fill_s': ambient_fill_s,
            'beat_alignment': beat_alignment,
            'native_audio': native_audio or None,
            # direct/ambient_fill：视频按桶直出无需 adjust，自动填充原始视频路径；其余方式由 adjust_video_duration 填写
            'video_original': original_rel,
            'video_source': original_rel if original and os.path.isfile(original) and method in ('direct', 'ambient_fill') else None,
            'start_time_s': start,
            'end_time_s': end,
            'note': note,
        })
        current_time = end
        extra = f' ×{split_count}段' if split_count > 1 else (f' {slow_factor}x' if slow_factor else '')
        _dur_label = '旁白' if expects_narration else '时长基准(无旁白/原生音频)'   # 【L3】空镜无旁白，不称「旁白」
        print(f'  [{shot_id}] {_dur_label}{vo_dur:.1f}s → 视频{target_dur:.1f}s ({method}{extra}) [{start:.1f}s-{end:.1f}s]')

    total_dur = round(current_time, 3)
    print()
    print(f'=== 时间轴汇总 ===')
    print(f'镜头数: {len(timeline)}')
    print(f'总时长: {total_dur}s ({total_dur/60:.1f}min)')
    if missing_audio:
        print(f'⚠️ 缺失旁白音频的镜头: {", ".join(missing_audio)}')
        print('   请按任务补齐旁白或对白，然后重建时间轴。')

    # 写入时间轴.yaml
    timeline_file = os.path.join(ep, '时间轴.yaml')
    data = {
        'episode': ep_name,
        'total_duration_s': total_dur,
        'platform_min_video_duration_s': min_dur,
        'platform_max_video_duration_s': max_dur,
        'adjustment_strategy': args.strategy,
        'audio_sample_rate': None,  # 可由后续填充
        'shots': timeline,
    }
    import yaml
    with open(timeline_file, 'w', encoding='utf-8') as f:
        yaml.dump(data, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
    print(f'\n✅ 时间轴已写入: {os.path.relpath(timeline_file, proj)}')

    return 2 if missing_audio else 0


if __name__ == '__main__':
    sys.exit(main())
