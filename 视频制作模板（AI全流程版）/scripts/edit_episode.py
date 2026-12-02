#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
edit_episode.py — 按时间轴标准化剪辑成片（解决音画不对齐的最终环节）

读取 时间轴.yaml，执行：
  1. 按镜头顺序拼接已选视频，需适配的镜头使用与原片匹配的适配结果
  2. 按时间轴入点混合旁白、对白及需要保留的原生声轨，空镜及未说话区间保留静音
  3. 混合视频+音频，导出成片
  4. 核对各声轨起止及拼接视频总时长，保留镜头间的停顿

可选:
  --bgm <path>       添加背景音乐（自动降低音量 -20dB 做侧链）
  --subtitle          生成软字幕（从旁白文本生成 .srt，按时间轴时间戳）
  --output <name>     成片文件名（默认下一版本 {集}_vN.mp4）
  --crossfade <秒>    相邻声音片段的淡入淡出时长（默认0.3秒，0=关闭）
  --no-normalize      关闭音量标准化（默认开启loudnorm统一音量）

用法:
  python scripts/edit_episode.py <项目路径> [--episode 第01集] [--dry-run]
依赖: ffmpeg
"""
import os, sys, argparse, subprocess, json, tempfile, math, re, shutil

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _audio import audio_targets, has_audio_stream, requires_native_dialogue, shot_tracks
from _common import EpisodeMedia, file_lock, load_y, find_episode_dir  # noqa: E402


def ffprobe_available():
    try:
        return subprocess.run(['ffprobe', '-version'], capture_output=True, timeout=10).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def get_duration(path):
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', path],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        return float(json.loads(r.stdout).get('format', {}).get('duration', 0))
    except Exception:
        return None


def find_video_for_shot(ep, shot_id, timeline=None):
    item = next((s for s in (timeline or {}).get('shots', []) if s.get('shot') == shot_id), None)
    return EpisodeMedia(ep).playback_video(shot_id, item)


def concat_videos(video_list, output, work_dir, video_only=False):
    """拼接视频列表（重新编码，确保参数一致）"""
    list_file = os.path.join(work_dir, 'concat_videos.txt')
    with open(list_file, 'w', encoding='utf-8') as f:
        for v in video_list:
            # ffmpeg concat 语法中反斜杠是转义符：Windows 路径统一转正斜杠
            escaped = os.path.abspath(v).replace(os.sep, '/').replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")
    cmd = ['ffmpeg', '-nostdin', '-y', '-f', 'concat', '-safe', '0', '-i', list_file,
           # 【L4】导出码率落入 视听标准 1080p30 区间 10-20Mbps：改用 ABR -b:v 12M（原 -crf 23 对低运动
           #   空镜等内容会压到 ~3Mbps，低于母版标准）；-maxrate/-bufsize 限峰保持区间内。
           '-c:v', 'libx264', '-preset', 'fast', '-b:v', '12M', '-maxrate', '20M', '-bufsize', '40M', '-r', '30',
           '-movflags', '+faststart']
    cmd.extend(['-an'] if video_only else ['-c:a', 'aac', '-b:a', '192k'])
    cmd.append(output)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    return r.returncode == 0, r.stderr[-800:] if r.stderr else ''


def render_voice_track(clips, output, timeline_end, fade, normalize):
    """按时间轴的绝对入点放置音频，空镜及短音频的余量保留静音。"""
    cmd = ['ffmpeg', '-nostdin', '-y']
    previous_end = None
    filters = [f'anullsrc=r=48000:cl=stereo:d={timeline_end:.6f}[silence]']
    for i, (path, start, end) in enumerate(clips):
        duration = get_duration(path)
        if not duration:
            return False, f'无法读取声音文件：{path}'
        if start + duration > end + 0.05:
            return False, f'声音超出镜头出点，请调整时间轴：{path}（{duration:.3f}s，可用 {end-start:.3f}s）'
        cmd.extend(['-i', path])
        chain = ['asetpts=PTS-STARTPTS', 'aformat=sample_rates=48000:channel_layouts=stereo']
        ramp = min(fade, duration / 2)
        if ramp > 0 and previous_end is not None and abs(previous_end - start) < 0.05:
            chain.append(f'afade=t=in:st=0:d={ramp:.6f}')
        if ramp > 0 and i + 1 < len(clips) and abs(start + duration - clips[i+1][1]) < 0.05:
            chain.append(f'afade=t=out:st={duration-ramp:.6f}:d={ramp:.6f}')
        previous_end = start + duration
        chain.append(f'adelay={round(start * 48000)}S:all=1')
        filters.append(f'[{i}:a]' + ','.join(chain) + f'[clip{i}]')
    labels = '[silence]' + ''.join(f'[clip{i}]' for i in range(len(clips)))
    mix = f'amix=inputs={len(clips)+1}:duration=first:normalize=0'
    if normalize:
        mix += ',loudnorm=I=-16:TP=-1.5:LRA=11'
    filters.append(labels + mix + '[out]')
    cmd.extend(['-filter_complex', ';'.join(filters), '-map', '[out]', '-ar', '48000',
                '-c:a', 'pcm_s16le', output])
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    return result.returncode == 0, result.stderr[-500:]


def next_export_name(out_dir, episode):
    """已落盘和历史已导出的版本号都保留。母本未填写的 v1 是待办占位。"""
    numbers = [0]
    for name in os.listdir(out_dir) if os.path.isdir(out_dir) else ():
        match = re.fullmatch(re.escape(episode) + r'_v(\d+)\.(?:mp4|srt)', name, re.I)
        if match:
            numbers.append(int(match[1]))
    record = load_y(os.path.join(out_dir, '成片记录.yaml'), missing_ok=True) or {}
    for item in record.get('versions') or []:
        version = re.fullmatch(r'v(\d+)', str(item.get('version', '')))
        if version and (item.get('export_time') or item.get('duration_s') or item.get('size_mb')):
            numbers.append(int(version[1]))
    return f'{episode}_v{max(numbers) + 1}.mp4'


def db_to_vol(db):
    """dB → 线性音量系数"""
    try:
        return 10 ** (float(db) / 20.0)
    except (TypeError, ValueError):
        return 1.0


def find_ambient_bed(ep):
    """探测环境音底床：资产/音频/ 下匹配 环境音/ambient/底噪/room/atmos 前缀的音频，返回第一个存在的"""
    audio_dir = os.path.join(ep, '资产', '音频')
    if not os.path.isdir(audio_dir):
        return None
    prefixes = ('环境音', 'ambient', '底噪', 'room', 'atmos', 'amb_')
    exts = ('.wav', '.mp3', '.m4a', '.aac')
    for f in sorted(os.listdir(audio_dir)):
        low = f.lower()
        if low.endswith(exts) and any(low.startswith(p.lower()) for p in prefixes):
            return os.path.join(audio_dir, f)
    return None


def _episode_has_native_ambient(ep):
    """该集分镜是否有镜头声明 audio.ambient_source=native（视频**自带**原生环境音）。
    D3 混音取舍依据：为真且启用原生音频层时，抑制 library 环境音底床避免双层浑浊。
    分镜缺失/不可解析 → False（保守：不抑制，维持既有 library 环境音行为）。"""
    sp = os.path.join(ep, '分镜.yaml')
    if not os.path.isfile(sp):
        return False
    try:
        d = load_y(sp) or {}
    except Exception:
        return False
    for s in d.get('shots') or []:
        if isinstance(s, dict) and (s.get('audio') or {}).get('ambient_source') == 'native':
            return True
    return False


def mix_layers(video, narration, output, video_dur=0.0, ambient=None, bgm=None,
               native_track=None, narr_db=0.0, ambient_db=-21.0, bgm_db=-20.0,
               native_db=-12.0, duck=True, dialogue=None, dialogue_db=0.0):
    """分层混音（P1/P2）：旁白 + 对白 + 环境音底床 + BGM + 可选原生音频，旁白/对白做侧链 ducking。

    层级电平（视听标准·分层混音）：旁白 0dB / 对白 0dB / 环境音 -18~-24dB / BGM -20dB / 原生音频 -12dB。
    duck=True：旁白/对白（voice 层）出现时用 sidechaincompress 压低「环境音+BGM」底床（降 6~10dB），保证人声清晰。
    以视频为时长锚（-t video_dur）：ambient_fill 的旁白缺口由环境音底床填充，而非被旁白截断。
    向后兼容：无 dialogue/ambient/bgm/native 时等价于旁白单层混音。
    """
    has_narr = bool(narration and os.path.exists(narration))
    has_dlg = bool(dialogue and os.path.exists(dialogue))
    has_native = bool(native_track)
    beds = []  # 参与 ducking 的底床层（环境音/BGM）
    if ambient and os.path.exists(ambient):
        beds.append(('amb', ambient, ambient_db))
    if bgm and os.path.exists(bgm):
        beds.append(('bgm', bgm, bgm_db))

    # 无任何音频层：直接复制视频
    if not has_narr and not has_dlg and not has_native and not beds:
        cmd = ['ffmpeg', '-nostdin', '-y', '-i', video, '-c', 'copy',
               '-movflags', '+faststart', output]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        return r.returncode == 0, r.stderr[-500:] if r.stderr else ''

    # 组装输入（底床循环到视频长度）
    cmd = ['ffmpeg', '-nostdin', '-y', '-i', video]
    vi = {'video': 0}
    n = 1
    if has_narr:
        cmd += ['-i', narration]; vi['narr'] = n; n += 1
    if has_dlg:
        cmd += ['-i', dialogue]; vi['dlg'] = n; n += 1
    if has_native:
        cmd += ['-i', native_track]; vi['native'] = n; n += 1
    for key, path, _db in beds:
        cmd += ['-stream_loop', '-1', '-i', path]; vi[key] = n; n += 1

    fc = []
    mix_inputs = []  # 最终 amix 的标签

    # voice 层（旁白 + 对白，均 0dB，apad 补到视频长度）：统一成 [voicev]，兼作混音与 ducking 侧链 key
    voice_parts = []
    if has_narr:
        nv = db_to_vol(narr_db)
        fc.append(f'[{vi["narr"]}:a]apad,volume={nv:.4f},aformat=sample_rates=48000:channel_layouts=stereo[narrv]')
        voice_parts.append('[narrv]')
    if has_dlg:
        dv = db_to_vol(dialogue_db)
        fc.append(f'[{vi["dlg"]}:a]apad,volume={dv:.4f},aformat=sample_rates=48000:channel_layouts=stereo[dlgv]')
        voice_parts.append('[dlgv]')
    has_voice = bool(voice_parts)
    if has_voice:
        if len(voice_parts) > 1:
            fc.append(f'{" ".join(voice_parts)}amix=inputs={len(voice_parts)}:normalize=0[voicev]')
        else:
            fc.append(f'{voice_parts[0]}anull[voicev]')
        if duck and beds:
            fc.append('[voicev]asplit=2[voicemix][voicekey]')
            mix_inputs.append('[voicemix]')
        else:
            mix_inputs.append('[voicev]')

    # 原生音频层（不参与 ducking：原生声应清晰）
    if has_native:
        natv = db_to_vol(native_db)
        fc.append(f'[{vi["native"]}:a]volume={natv:.4f},aformat=sample_rates=48000:channel_layouts=stereo[nativev]')
        mix_inputs.append('[nativev]')

    # 底床层（环境音+BGM）：各自调电平后 amix 成 bed，再被 voice 侧链压低
    if beds:
        for i, (key, _path, db) in enumerate(beds):
            bv = db_to_vol(db)
            fc.append(f'[{vi[key]}:a]volume={bv:.4f},aformat=sample_rates=48000:channel_layouts=stereo[bed{i}]')
        bed_labels = ''.join(f'[bed{i}]' for i in range(len(beds)))
        if len(beds) > 1:
            fc.append(f'{bed_labels}amix=inputs={len(beds)}:normalize=0[bed]')
        else:
            fc.append(f'[bed0]anull[bed]')
        if duck and has_voice:
            # voice（旁白/对白）侧链压低底床（threshold 线性；ratio 8 ≈ 降 ~6-10dB）
            fc.append('[bed][voicekey]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=300:makeup=1[bedduck]')
            mix_inputs.append('[bedduck]')
        else:
            mix_inputs.append('[bed]')

    # 最终混合
    if len(mix_inputs) == 1:
        fc.append(f'{mix_inputs[0]}anull[aout]')
    else:
        fc.append(f'{" ".join(mix_inputs)}amix=inputs={len(mix_inputs)}:normalize=0[aout]')

    cmd += ['-filter_complex', ';'.join(fc), '-map', '0:v:0', '-map', '[aout]',
            '-c:v', 'copy', '-c:a', 'aac', '-b:a', '320k']
    if video_dur and video_dur > 0:
        cmd += ['-t', f'{video_dur:.3f}']
    cmd += ['-movflags', '+faststart', output]

    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    return r.returncode == 0, r.stderr[-800:] if r.stderr else ''


def generate_srt(timeline_shots, output_path):
    """根据时间轴生成字幕文件"""
    def fmt(t):
        h = int(t // 3600)
        m = int((t % 3600) // 60)
        s = int(t % 60)
        ms = int((t - int(t)) * 1000)
        return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'

    with open(output_path, 'w', encoding='utf-8') as f:
        for i, shot in enumerate(timeline_shots, 1):
            start = shot.get('start_time_s', 0)
            end = shot.get('end_time_s', 0)
            text = str(shot.get('voice_over_text') or '').strip()
            if not text:
                continue
            f.write(f'{i}\n')
            f.write(f'{fmt(start)} --> {fmt(end)}\n')
            f.write(f'{text}\n\n')
    return True


def main():
    ap = argparse.ArgumentParser(description='按时间轴标准化剪辑成片')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名')
    ap.add_argument('--output', default=None, help='成片文件名（默认下一版本 {集}_vN.mp4）')
    ap.add_argument('--overwrite', action='store_true', help='允许替换 --output 明确指定的既有成片和同名字幕')
    ap.add_argument('--bgm', default=None, help='背景音乐路径（可选）')
    ap.add_argument('--ambient', default=None, help='环境音底床路径（可选，默认自动探测 资产/音频/环境音_*）')
    ap.add_argument('--ambient-db', type=float, default=-21.0, help='环境音底床电平dB（默认-21，视听标准-18~-24）')
    ap.add_argument('--bgm-db', type=float, default=-20.0, help='BGM电平dB（默认-20）')
    ap.add_argument('--native-db', type=float, default=-12.0, help='原生音频层电平dB（默认-12）')
    ap.add_argument('--keep-native-audio', action='store_true', help='保留镜头视频原生音频层（对白/环境原生声）')
    ap.add_argument('--no-duck', action='store_true', help='关闭旁白侧链ducking（默认开启：旁白压低环境音+BGM）')
    ap.add_argument('--subtitle', action='store_true', help='生成 .srt 字幕文件')
    ap.add_argument('--crossfade', type=float, default=0.3, help='声轨片段的淡入淡出时长（秒，默认0.3，0=关闭），不改变入点')
    ap.add_argument('--no-normalize', action='store_true', help='关闭音量标准化（默认开启）')
    ap.add_argument('--voice-prefix', default='旁白_', help='旁白文件名前缀（默认旁白_，与 build_timeline --voice-prefix 一致）')
    ap.add_argument('--dialogue-prefix', default='对白_', help='对白文件名前缀（默认对白_，收集 对白_{镜头}.wav 作 0dB voice 层参与混音/ducking）')
    ap.add_argument('--dry-run', action='store_true', help='只打印将执行的动作')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1
    if args.overwrite and not args.output:
        ap.error('--overwrite 需要用 --output 指定文件名')
    if not math.isfinite(args.crossfade) or args.crossfade < 0:
        ap.error('--crossfade 须为非负有限秒数')
    work_dir = os.path.join(ep, '成片', '_work')
    if args.dry_run:
        return export_episode(ep, args, work_dir)
    os.makedirs(work_dir, exist_ok=True)
    with file_lock(os.path.join(work_dir, '.export.lock')):
        return export_episode(ep, args, work_dir)


def export_episode(ep, args, work_dir):
    ep_name = os.path.basename(ep)

    timeline_file = os.path.join(ep, '时间轴.yaml')
    if not os.path.exists(timeline_file):
        print(f'[错误] 时间轴文件不存在: {timeline_file}')
        print('  请先运行: python scripts/build_timeline.py <项目>')
        print('  然后运行: python scripts/adjust_video_duration.py <项目>')
        return 1

    if not ffprobe_available():
        print('[错误] 未检测到 ffprobe/ffmpeg'); return 1

    timeline = load_y(timeline_file, missing_ok=True) or {}   # 时间轴可选（空镜/未 build_timeline 时缺→{} 清晰报错）
    shots = timeline.get('shots', [])
    out_dir = os.path.join(ep, '成片')
    output_name = args.output or next_export_name(out_dir, ep_name)
    final_output = os.path.abspath(os.path.join(out_dir, output_name))
    srt_path = os.path.splitext(final_output)[0] + '.srt'
    if args.overwrite and os.path.lexists(srt_path) and not args.subtitle:
        print('[错误] 该版本已有字幕；请加 --subtitle 同时更新字幕，或改用新的成片版本。')
        return 1
    if not args.overwrite and (os.path.lexists(final_output) or (args.subtitle and os.path.lexists(srt_path))):
        print(f'[错误] 输出已存在：{output_name}。请另选版本，或显式使用 --output 与 --overwrite。')
        return 1
    normalize = not args.no_normalize

    print(f'=== 剪辑成片: {ep_name} ===')
    print(f'镜头数: {len(shots)}')
    print(f'目标总时长: {timeline.get("total_duration_s", 0):.1f}s')
    print(f'声轨边界淡变: {args.crossfade}s | 音量标准化: {"开启" if normalize else "关闭"}')
    print()

    # 1. 收集视频和音频
    video_list, audio_list, dialogue_list = [], [], []
    missing_v, missing_a = [], []

    media = EpisodeMedia(ep)
    declared_audio = audio_targets(ep)
    story = load_y(os.path.join(ep, '分镜.yaml'), missing_ok=True) or {}
    sound_by_shot = {s['id']: s.get('audio') or {} for s in story.get('shots') or []}
    cursor = 0.0
    video_cursor = 0.0
    native_clips = []
    native_dialogue = False
    for shot in shots:
        shot_id = shot.get('shot', '')
        try:
            v = media.playback_video(shot_id, shot)
        except (ValueError, OSError) as exc:
            print(f'[错误] {exc}')
            v = None
        if v:
            video_list.append(v)
        else:
            missing_v.append(shot_id)
        start = float(shot.get('start_time_s', cursor))
        end = float(shot.get('end_time_s', start + (shot.get('video_target_duration_s') or 0)))
        if not math.isfinite(end) or not math.isfinite(start) or end <= start or abs(start - cursor) > 0.05:
            print(f'[错误] {shot_id} 时间轴起止不连续或无效，请重建时间轴')
            return 1
        if v:
            duration = get_duration(v)
            if not duration:
                print(f'[错误] {shot_id} 所选视频无法测量时长：{v}')
                return 2
            video_cursor += duration
            if abs(video_cursor - end) > 0.5:
                print(f'[错误] {shot_id} 视频出点 {video_cursor:.3f}s 与时间轴 {end:.3f}s 不符，请重新适配')
                return 2
        cursor = end
        audio = sound_by_shot.get(shot_id, {})
        declared = declared_audio.get(shot_id, {})
        voice, dialogue = shot_tracks(ep, shot_id, declared, audio, shot, args.voice_prefix, args.dialogue_prefix)
        needs_native = requires_native_dialogue(shot, audio, voice, dialogue)
        if v and (needs_native or (args.keep_native_audio and shot.get('native_audio'))):
            if has_audio_stream(v):
                native_clips.append((v, start, end))
                native_dialogue |= bool(needs_native)
            elif needs_native:
                missing_a.append(f'{shot_id}（视频没有声明的原生对白音轨）')
        for path, lane in [(voice, audio_list), (dialogue, dialogue_list)]:
            if path:
                full = os.path.join(ep, path)
                if os.path.isfile(full):
                    lane.append((full, start, end))
                else:
                    missing_a.append(f'{shot_id}（{path}）')

    print(f'找到视频: {len(video_list)}/{len(shots)}')
    print(f'找到旁白: {len(audio_list)}/{len(shots)}')
    if dialogue_list:
        print(f'找到对白: {len(dialogue_list)}/{len(shots)}')
    if missing_v:
        print(f'[错误] 以下镜头无可用视频，剪辑已停止：{", ".join(missing_v)}')
        return 2
    if missing_a:
        print(f'[错误] 声轨文件缺失: {", ".join(missing_a)}')
        return 2
    if not video_list:
        print('[错误] 没有可用视频，无法剪辑'); return 1

    # 分层混音探测（P1）：环境音底床 + 原生音频 + ducking
    ambient_bed = args.ambient or find_ambient_bed(ep)
    ambient_explicit = bool(args.ambient and os.path.exists(args.ambient))
    if args.ambient and not os.path.exists(args.ambient):
        print(f'⚠️ 指定的环境音不存在，忽略: {args.ambient}')
        ambient_bed = find_ambient_bed(ep)
    native_wanted = bool(native_clips)
    native_gain = 0 if native_dialogue and not args.keep_native_audio else args.native_db
    duck = not args.no_duck

    # D3 混音取舍：视频**确实携带原生环境音**（分镜 audio.ambient_source=native）且启用原生音频层时，
    # 不再叠加 library 环境音底床（避免双层环境音浑浊）。显式 --ambient = 用户强制覆盖 → 保留但告警。
    native_ambient = _episode_has_native_ambient(ep)
    if native_wanted and native_ambient and ambient_bed:
        if ambient_explicit:
            print('  ⚠️ 取舍告警：视频已带原生环境音（ambient_source=native）且启用原生音频层，'
                  '又显式指定 --ambient → 双层环境音可能浑浊；如非刻意请去掉 --ambient')
        else:
            print(f'  🔇 混音取舍（D3）：视频携带原生环境音 → 抑制自动探测的 library 环境音底床'
                  f'（{os.path.basename(ambient_bed)}），避免双层环境音；如需强制叠加请用 --ambient 指定')
            ambient_bed = None

    print('--- 分层混音 ---')
    print(f'  旁白: {"有" if audio_list else "无"}（0dB）')
    print(f'  环境音底床: {os.path.basename(ambient_bed) if ambient_bed else "无（自动探测未命中/已被原生环境音取舍抑制）"}（{args.ambient_db}dB）')
    print(f'  BGM: {os.path.basename(args.bgm) if args.bgm else "无"}（{args.bgm_db}dB）')
    print(f'  原生音频混音层: {"启用" if native_wanted else "未叠加"}（{native_gain}dB）'
          + ('｜含原生环境音' if (native_wanted and native_ambient) else '')
          # 【L3】措辞澄清：「未叠加」仅指不另加重新混音的原生音频层；视频自带原生音轨仍经拼接透传保留，
          #   并非丢弃原生音（旧措辞「关闭」易误读为成片静音/丢音）。
          + ('' if native_wanted else ('｜视频原生音轨经拼接透传保留（未重新混音）' if native_ambient else '')))
    print(f'  旁白侧链ducking: {"开启" if duck else "关闭"}')

    if args.dry_run:
        print('\n[dry-run] 将执行:')
        print(f'  1. 拼接 {len(video_list)} 个视频 → video_concat.mp4')
        print(f'  2. 按时间轴放置 {len(audio_list)} 个旁白和 {len(dialogue_list)} 个对白，保留空镜停顿')
        layers = ['旁白'] + (['环境音'] if ambient_bed else []) + (['BGM'] if args.bgm else []) + (['原生音频'] if native_wanted else [])
        print(f'  3. 分层混音（{"+".join(layers)}{", ducking" if duck and (ambient_bed or args.bgm) else ""}）→ {output_name}')
        if args.subtitle:
            print(f'  4. 生成字幕 → {srt_path}')
        return 0

    # 2. 拼接视频
    print('\n[1/4] 拼接视频...')
    video_concat = os.path.join(work_dir, 'video_concat.mp4')
    ok, msg = concat_videos(video_list, video_concat, work_dir, video_only=native_wanted)
    if not ok:
        print(f'  ❌ 视频拼接失败: {msg[:300]}'); return 1
    v_dur = get_duration(video_concat) or 0
    print(f'  ✅ 视频拼接完成: {v_dur:.1f}s')

    if not v_dur or abs(v_dur - cursor) > 0.5:
        print(f'[错误] 拼接视频 {v_dur:.3f}s 与时间轴 {cursor:.3f}s 不符，请核对镜头适配')
        return 2

    audio_concat = os.path.join(work_dir, 'voice_concat.wav') if audio_list else None
    dialogue_concat = os.path.join(work_dir, 'dialogue_concat.wav') if dialogue_list else None
    native_track = os.path.join(work_dir, 'native.wav') if native_clips else None
    if native_track:
        ok, msg = render_voice_track(native_clips, native_track, cursor, 0, False)
        if not ok:
            print(f'[错误] 原生音轨生成失败：{msg}')
            return 1
    for lane, output in [(audio_list, audio_concat), (dialogue_list, dialogue_concat)]:
        if lane:
            ok, msg = render_voice_track(lane, output, cursor, args.crossfade, normalize)
            if not ok:
                print(f'[错误] 声轨生成失败：{msg}')
                return 1

    # 在目标文件系统上完成编码后发布；失败时保留已有成片。
    with tempfile.TemporaryDirectory(prefix='.export-', dir=os.path.dirname(final_output)) as temp:
        rendered = os.path.join(temp, 'render' + os.path.splitext(final_output)[1])
        ok, msg = mix_layers(video_concat, audio_concat, rendered, video_dur=v_dur,
                             ambient=ambient_bed, bgm=args.bgm, native_track=native_track,
                             ambient_db=args.ambient_db, bgm_db=args.bgm_db, native_db=native_gain,
                             duck=duck, dialogue=dialogue_concat)
        if not ok:
            print(f'[错误] 分层混音失败：{msg}')
            return 1
        rendered_srt = os.path.join(temp, 'render.srt')
        previous_srt = os.path.join(temp, 'previous.srt')
        if args.subtitle:
            generate_srt(shots, rendered_srt)
            if os.path.isfile(srt_path):
                shutil.copy2(srt_path, previous_srt)
            os.replace(rendered_srt, srt_path)
        try:
            os.replace(rendered, final_output)
        except OSError:
            if args.subtitle:
                if os.path.isfile(previous_srt):
                    os.replace(previous_srt, srt_path)
                else:
                    os.unlink(srt_path)
            raise
        if args.subtitle:
            print(f'字幕：{srt_path}')

    final_dur = get_duration(final_output) or 0
    final_size = os.path.getsize(final_output) / (1024 * 1024)
    print(f'  ✅ 成片导出: {output_name}')
    print(f'     时长: {final_dur:.1f}s | 大小: {final_size:.1f}MB')

    print()
    print(f'=== 剪辑完成 ===')
    print(f'成片: {os.path.relpath(final_output, os.path.abspath(args.project))}')
    print(f'时长: {final_dur:.1f}s')
    print('下一步: python scripts/run_gate.py <项目> --gate G5  （成片审查）')
    print('        python scripts/pre_deliver_check.py <项目>  （交付前强制检查）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
