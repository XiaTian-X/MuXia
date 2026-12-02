#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
edit_episode.py — 按时间轴标准化剪辑成片（解决音画不对齐的最终环节）

读取 时间轴.yaml，执行：
  1. 按镜头顺序拼接适配后的视频（_adj.mp4，优先；无则用源视频）
  2. 按镜头顺序拼接旁白音频（旁白_{镜头}.wav），支持交叉淡入淡出(crossfade)和音量标准化，确保衔接自然、音色一致
  3. 混合视频+音频，导出成片
  4. 验证：视频总时长 ≈ 音频总时长（容差 0.5s），音画同步

可选:
  --bgm <path>       添加背景音乐（自动降低音量 -20dB 做侧链）
  --subtitle          生成软字幕（从旁白文本生成 .srt，按时间轴时间戳）
  --output <name>     成片文件名（默认 {集}_v1.mp4）
  --crossfade <秒>    旁白交叉淡入淡出时长（默认0.3秒，0=直接拼接）
  --no-normalize      关闭音量标准化（默认开启loudnorm统一音量）

用法:
  python scripts/edit_episode.py <项目路径> [--episode 第01集] [--dry-run]
依赖: ffmpeg
"""
import os, sys, argparse, subprocess, json, tempfile

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _common import load_y, find_episode_dir  # noqa: E402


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
    """查找镜头视频：优先时间轴记录的video_source，其次 _adj.mp4（已适配），再次 _OK.mp4/_v1.mp4。
    支持 镜头01_adj.mp4 和 S01_01_OK.mp4 两种命名格式，不硬编码场景前缀。"""
    video_dir = os.path.join(ep, '资产', '镜头视频')
    if not os.path.isdir(video_dir):
        return None
    import re
    m = re.search(r'(\d+)', shot_id)
    num = m.group(1) if m else shot_id

    # 1. 优先从时间轴读取 video_source
    if timeline:
        for item in timeline.get('shots', []):
            if item.get('shot') == shot_id and item.get('video_source'):
                vs = item['video_source']
                full_path = vs if os.path.isabs(vs) else os.path.join(ep, vs)
                if os.path.exists(full_path):
                    return full_path

    # 2. 查找适配后的视频（镜头01_adj.mp4 或 _01_adj.mp4）
    for f in sorted(os.listdir(video_dir)):
        if f.endswith('.mp4') and ('_adj.mp4' in f) and (num in f or shot_id in f):
            return os.path.join(video_dir, f)

    # 3. 按优先级查找原始视频
    priority_suffixes = ['_OK', '_v1', '_v2', '_v3']
    for suffix in priority_suffixes:
        for f in sorted(os.listdir(video_dir)):
            if f.endswith('.mp4') and (f'{num}{suffix}.mp4' in f or f'{shot_id}{suffix}.mp4' in f):
                return os.path.join(video_dir, f)

    # 4. 兜底：任意含镜头编号的 mp4
    for f in sorted(os.listdir(video_dir)):
        if f.endswith('.mp4') and (num in f or shot_id in f):
            return os.path.join(video_dir, f)
    return None


def concat_videos(video_list, output, work_dir):
    """拼接视频列表（重新编码，确保参数一致）"""
    list_file = os.path.join(work_dir, 'concat_videos.txt')
    with open(list_file, 'w', encoding='utf-8') as f:
        for v in video_list:
            # ffmpeg concat 语法中反斜杠是转义符：Windows 路径统一转正斜杠
            f.write(f"file '{str(v).replace(chr(92), '/')}'\n")
    cmd = ['ffmpeg', '-nostdin', '-y', '-f', 'concat', '-safe', '0', '-i', list_file,
           # 【L4】导出码率落入 视听标准 1080p30 区间 10-20Mbps：改用 ABR -b:v 12M（原 -crf 23 对低运动
           #   空镜等内容会压到 ~3Mbps，低于母版标准）；-maxrate/-bufsize 限峰保持区间内。
           '-c:v', 'libx264', '-preset', 'fast', '-b:v', '12M', '-maxrate', '20M', '-bufsize', '40M', '-r', '30',
           '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', output]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    return r.returncode == 0, r.stderr[-800:] if r.stderr else ''


def concat_audios(audio_list, output, work_dir, crossfade=0.3, normalize=True):
    """拼接旁白音频列表，支持交叉淡入淡出和音量标准化
    crossfade: 交叉淡入淡出时长（秒），0表示直接拼接
    normalize: 是否统一音量（loudnorm滤镜）"""
    if len(audio_list) == 1:
        af = 'loudnorm=I=-16:TP=-1.5:LRA=11' if normalize else None
        cmd = ['ffmpeg', '-y', '-i', audio_list[0]]
        if af:
            cmd.extend(['-af', af])
        cmd.extend(['-c:a', 'pcm_s16le', output])
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        return r.returncode == 0, r.stderr[-500:] if r.stderr else ''

    if crossfade > 0 and len(audio_list) > 1:
        # 使用 acrossfade 滤镜进行交叉淡入淡出拼接
        filter_parts = []
        for i in range(len(audio_list)):
            filter_parts.append(f'[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{i}]')
        prev = 'a0'
        for i in range(1, len(audio_list)):
            cf_name = f'cf{i}'
            filter_parts.append(f'[{prev}][a{i}]acrossfade=d={crossfade}:c1=tri:c2=tri[{cf_name}]')
            prev = cf_name
        if normalize:
            filter_parts.append(f'[{prev}]loudnorm=I=-16:TP=-1.5:LRA=11[aout]')
            out_label = 'aout'
        else:
            out_label = prev
        filter_complex = ';'.join(filter_parts)
        cmd = ['ffmpeg', '-y']
        for a in audio_list:
            cmd.extend(['-i', a])
        cmd.extend(['-filter_complex', filter_complex, '-map', f'[{out_label}]',
                   '-c:a', 'pcm_s16le', output])
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            print(f'  ⚠️ crossfade 拼接失败，降级为直接拼接: {r.stderr[-200:]}')
            return _concat_audios_direct(audio_list, output, work_dir, normalize)
        return True, ''
    else:
        return _concat_audios_direct(audio_list, output, work_dir, normalize)


def _concat_audios_direct(audio_list, output, work_dir, normalize=True):
    """直接拼接旁白音频（降级方案）"""
    list_file = os.path.join(work_dir, 'concat_audios.txt')
    with open(list_file, 'w', encoding='utf-8') as f:
        for a in audio_list:
            f.write(f"file '{str(a).replace(chr(92), '/')}'\n")
    if normalize:
        cmd = ['ffmpeg', '-nostdin', '-y', '-f', 'concat', '-safe', '0', '-i', list_file,
               '-af', 'loudnorm=I=-16:TP=-1.5:LRA=11', '-c:a', 'pcm_s16le', output]
    else:
        cmd = ['ffmpeg', '-nostdin', '-y', '-f', 'concat', '-safe', '0', '-i', list_file,
               '-c:a', 'pcm_s16le', output]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    return r.returncode == 0, r.stderr[-500:] if r.stderr else ''


def mux(video, audio, output, bgm=None):
    """混合视频+音频（+可选BGM）——旧式单层混音，作为 mix_layers 的降级兜底保留"""
    if bgm:
        cmd = ['ffmpeg', '-nostdin', '-y', '-i', video, '-i', audio, '-i', bgm,
               '-filter_complex',
               '[2:a]volume=0.15[bgm];[1:a][bgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]',
               '-map', '0:v:0', '-map', '[aout]',
               '-c:v', 'copy', '-c:a', 'aac', '-b:a', '320k',
               '-shortest', '-movflags', '+faststart', output]
    else:
        cmd = ['ffmpeg', '-y', '-i', video, '-i', audio,
               '-map', '0:v:0', '-map', '1:a:0',
               '-c:v', 'copy', '-c:a', 'aac', '-b:a', '320k',
               '-shortest', '-movflags', '+faststart', output]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    return r.returncode == 0, r.stderr[-500:] if r.stderr else ''


def db_to_vol(db):
    """dB → 线性音量系数"""
    try:
        return 10 ** (float(db) / 20.0)
    except (TypeError, ValueError):
        return 1.0


def _has_audio_stream(path):
    """用 ffprobe 检测视频文件是否含音频流（决定是否保留原生音频层）"""
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json',
             '-select_streams', 'a', '-show_streams', path],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return False
        return len(json.loads(r.stdout).get('streams', [])) > 0
    except Exception:
        return False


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
               native_audio=False, narr_db=0.0, ambient_db=-21.0, bgm_db=-20.0,
               native_db=-12.0, duck=True, dialogue=None, dialogue_db=0.0):
    """分层混音（P1/P2）：旁白 + 对白 + 环境音底床 + BGM + 可选原生音频，旁白/对白做侧链 ducking。

    层级电平（视听标准·分层混音）：旁白 0dB / 对白 0dB / 环境音 -18~-24dB / BGM -20dB / 原生音频 -12dB。
    duck=True：旁白/对白（voice 层）出现时用 sidechaincompress 压低「环境音+BGM」底床（降 6~10dB），保证人声清晰。
    以视频为时长锚（-t video_dur）：ambient_fill 的旁白缺口由环境音底床填充，而非被旁白截断。
    向后兼容：无 dialogue/ambient/bgm/native 时等价于旁白单层混音。
    """
    has_narr = bool(narration and os.path.exists(narration))
    has_dlg = bool(dialogue and os.path.exists(dialogue))
    has_native = bool(native_audio and _has_audio_stream(video))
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
        vi['native'] = 0  # 原生音频取自视频输入 0:a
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
        fc.append(f'[0:a]volume={natv:.4f},aformat=sample_rates=48000:channel_layouts=stereo[nativev]')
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
            text = shot.get('voice_over_text', '').strip()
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
    ap.add_argument('--output', default=None, help='成片文件名（默认 {集}_v1.mp4）')
    ap.add_argument('--bgm', default=None, help='背景音乐路径（可选）')
    ap.add_argument('--ambient', default=None, help='环境音底床路径（可选，默认自动探测 资产/音频/环境音_*）')
    ap.add_argument('--ambient-db', type=float, default=-21.0, help='环境音底床电平dB（默认-21，视听标准-18~-24）')
    ap.add_argument('--bgm-db', type=float, default=-20.0, help='BGM电平dB（默认-20）')
    ap.add_argument('--native-db', type=float, default=-12.0, help='原生音频层电平dB（默认-12）')
    ap.add_argument('--keep-native-audio', action='store_true', help='保留镜头视频原生音频层（对白/环境原生声）')
    ap.add_argument('--no-duck', action='store_true', help='关闭旁白侧链ducking（默认开启：旁白压低环境音+BGM）')
    ap.add_argument('--subtitle', action='store_true', help='生成 .srt 字幕文件')
    ap.add_argument('--crossfade', type=float, default=0.3, help='旁白交叉淡入淡出时长（秒，默认0.3，0=直接拼接）')
    ap.add_argument('--no-normalize', action='store_true', help='关闭音量标准化（默认开启）')
    ap.add_argument('--voice-prefix', default='旁白_', help='旁白文件名前缀（默认旁白_，与 build_timeline --voice-prefix 一致）')
    ap.add_argument('--dialogue-prefix', default='对白_', help='对白文件名前缀（默认对白_，收集 对白_{镜头}.wav 作 0dB voice 层参与混音/ducking）')
    ap.add_argument('--dry-run', action='store_true', help='只打印将执行的动作')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1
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
    work_dir = os.path.join(ep, '成片', '_work')
    os.makedirs(work_dir, exist_ok=True)
    out_dir = os.path.join(ep, '成片')
    os.makedirs(out_dir, exist_ok=True)

    output_name = args.output or f'{ep_name}_v1.mp4'
    final_output = os.path.join(out_dir, output_name)
    normalize = not args.no_normalize

    print(f'=== 剪辑成片: {ep_name} ===')
    print(f'镜头数: {len(shots)}')
    print(f'目标总时长: {timeline.get("total_duration_s", 0):.1f}s')
    print(f'旁白交叉淡入淡出: {args.crossfade}s | 音量标准化: {"开启" if normalize else "关闭"}')
    print()

    # 1. 收集视频和音频
    video_list, audio_list, dialogue_list = [], [], []
    missing_v, missing_a = [], []

    for shot in shots:
        shot_id = shot.get('shot', '')
        v = find_video_for_shot(ep, shot_id, timeline)
        if v:
            video_list.append(v)
        else:
            missing_v.append(shot_id)
        a = os.path.join(ep, '资产', '音频', f'{args.voice_prefix}{shot_id}.wav')
        if os.path.exists(a):
            audio_list.append(a)
        else:
            missing_a.append(shot_id)
        d = os.path.join(ep, '资产', '音频', f'{args.dialogue_prefix}{shot_id}.wav')
        if os.path.exists(d):
            dialogue_list.append(d)

    print(f'找到视频: {len(video_list)}/{len(shots)}')
    print(f'找到旁白: {len(audio_list)}/{len(shots)}')
    if dialogue_list:
        print(f'找到对白: {len(dialogue_list)}/{len(shots)}')
    if missing_v:
        print(f'⚠️ 缺失视频: {", ".join(missing_v)}')
    if missing_a:
        print(f'⚠️ 缺失旁白: {", ".join(missing_a)}')
    if not video_list:
        print('[错误] 没有可用视频，无法剪辑'); return 1

    # 分层混音探测（P1）：环境音底床 + 原生音频 + ducking
    ambient_bed = args.ambient or find_ambient_bed(ep)
    ambient_explicit = bool(args.ambient and os.path.exists(args.ambient))
    if args.ambient and not os.path.exists(args.ambient):
        print(f'⚠️ 指定的环境音不存在，忽略: {args.ambient}')
        ambient_bed = find_ambient_bed(ep)
    native_wanted = bool(args.keep_native_audio and any(s.get('native_audio') for s in shots))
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
    print(f'  原生音频混音层: {"启用" if native_wanted else "未叠加"}（{args.native_db}dB）'
          + ('｜含原生环境音' if (native_wanted and native_ambient) else '')
          # 【L3】措辞澄清：「未叠加」仅指不另加重新混音的原生音频层；视频自带原生音轨仍经拼接透传保留，
          #   并非丢弃原生音（旧措辞「关闭」易误读为成片静音/丢音）。
          + ('' if native_wanted else ('｜视频原生音轨经拼接透传保留（未重新混音）' if native_ambient else '')))
    print(f'  旁白侧链ducking: {"开启" if duck else "关闭"}')

    if args.dry_run:
        print('\n[dry-run] 将执行:')
        print(f'  1. 拼接 {len(video_list)} 个视频 → video_concat.mp4')
        print(f'  2. 拼接 {len(audio_list)} 个旁白（crossfade={args.crossfade}s, normalize={normalize}）→ voice_concat.wav')
        layers = ['旁白'] + (['环境音'] if ambient_bed else []) + (['BGM'] if args.bgm else []) + (['原生音频'] if native_wanted else [])
        print(f'  3. 分层混音（{"+".join(layers)}{", ducking" if duck and ambient_bed or args.bgm else ""}）→ {output_name}')
        if args.subtitle:
            print(f'  4. 生成字幕 → {ep_name}.srt')
        return 0

    # 2. 拼接视频
    print('\n[1/4] 拼接视频...')
    video_concat = os.path.join(work_dir, 'video_concat.mp4')
    ok, msg = concat_videos(video_list, video_concat, work_dir)
    if not ok:
        print(f'  ❌ 视频拼接失败: {msg[:300]}'); return 1
    v_dur = get_duration(video_concat) or 0
    print(f'  ✅ 视频拼接完成: {v_dur:.1f}s')

    # 3. 拼接旁白（交叉淡入淡出+音量标准化）
    audio_concat = os.path.join(work_dir, 'voice_concat.wav')
    if audio_list:
        print('[2/4] 拼接旁白（crossfade+normalize）...')
        ok, msg = concat_audios(audio_list, audio_concat, work_dir,
                                  crossfade=args.crossfade, normalize=normalize)
        if not ok:
            print(f'  ❌ 旁白拼接失败: {msg[:300]}'); return 1
        a_dur = get_duration(audio_concat) or 0
        print(f'  ✅ 旁白拼接完成: {a_dur:.1f}s')
    else:
        print('[2/4] 无旁白音频，跳过')
        a_dur = 0

    # 3b. 拼接对白轨（若有；同 crossfade/normalize，作 0dB voice 层）
    dialogue_concat = None
    if dialogue_list:
        dialogue_concat = os.path.join(work_dir, 'dialogue_concat.wav')
        ok, msg = concat_audios(dialogue_list, dialogue_concat, work_dir,
                                crossfade=args.crossfade, normalize=normalize)
        if not ok:
            print(f'  ⚠️ 对白拼接失败，忽略对白轨: {msg[:200]}')
            dialogue_concat = None
        else:
            d_dur = get_duration(dialogue_concat) or 0
            print(f'  ✅ 对白拼接完成: {d_dur:.1f}s')

    # 4. 音画同步验证
    print('[3/4] 音画同步验证...')
    if a_dur > 0:
        diff = abs(v_dur - a_dur)
        if diff > 1.0:
            print(f'  ❌ 音画时长差过大 {diff:.1f}s（视频 {v_dur:.1f}s / 旁白 {a_dur:.1f}s）')
            print('     导出将被 -shortest 截断到较短时长，可能导致画面或旁白不完整！')
            print('     建议: 先运行 adjust_video_duration.py 适配视频时长，或检查旁白是否缺失')
        elif diff > 0.5:
            print(f'  ⚠️ 音画时长差 {diff:.1f}s（视频 {v_dur:.1f}s / 旁白 {a_dur:.1f}s，容差 0.5s）')
            print('     建议检查 adjust_video_duration 是否全部完成')
        else:
            print(f'  ✅ 音画同步: 差 {diff:.2f}s（容差 0.5s）')
    else:
        print('  ⚠️ 无旁白，跳过音画同步验证')

    # 5. 分层混音导出
    print('[4/4] 分层混音导出成片...')
    narration_in = audio_concat if a_dur > 0 else None
    ok, msg = mix_layers(video_concat, narration_in, final_output, video_dur=v_dur,
                         ambient=ambient_bed, bgm=args.bgm, native_audio=native_wanted,
                         ambient_db=args.ambient_db, bgm_db=args.bgm_db, native_db=args.native_db,
                         duck=duck, dialogue=dialogue_concat)
    if not ok:
        # 降级兜底：旧式单层 mux（保证成片仍能导出）
        print(f'  ⚠️ 分层混音失败，降级为单层混音: {msg[:200]}')
        if a_dur > 0:
            ok, msg = mux(video_concat, audio_concat, final_output, bgm=args.bgm)
        else:
            import shutil
            shutil.copy2(video_concat, final_output)
            ok, msg = True, ''
    if not ok:
        print(f'  ❌ 导出失败: {msg[:300]}'); return 1

    final_dur = get_duration(final_output) or 0
    final_size = os.path.getsize(final_output) / (1024 * 1024)
    print(f'  ✅ 成片导出: {output_name}')
    print(f'     时长: {final_dur:.1f}s | 大小: {final_size:.1f}MB')

    # 6. 可选字幕
    if args.subtitle:
        srt_path = os.path.join(out_dir, f'{ep_name}.srt')
        generate_srt(shots, srt_path)
        print(f'  ✅ 字幕文件: {os.path.basename(srt_path)}')

    print()
    print(f'=== 剪辑完成 ===')
    print(f'成片: {os.path.relpath(final_output, proj)}')
    print(f'时长: {final_dur:.1f}s')
    if a_dur > 0:
        print(f'音画差: {abs(final_dur - a_dur):.2f}s')
    print('下一步: python scripts/run_gate.py <项目> --gate G5  （成片审查）')
    print('        python scripts/pre_deliver_check.py <项目>  （交付前强制检查）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
