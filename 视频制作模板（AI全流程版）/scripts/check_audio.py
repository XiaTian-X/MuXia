#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_audio.py — 音频生成后即时质检（早发现问题早整改）

在每个旁白/音频生成后立即运行，检查：
  1. 文件存在性与完整性（非空、可解析）
  2. 音频格式（wav/mp3/aac/m4a）
  3. 采样率（≥16000Hz，建议44100/48000）
  4. 声道数（单声道/立体声）
  5. 时长合理性（>0.5s，避免生成失败的空音频）
  6. 音量检测（平均音量，过低/过高警告）
  7. 静音检测（全静音或静音占比过高）

用法:
  python scripts/check_audio.py <项目路径> [--episode 第01集] [--shot 镜头01] [--output 报告.yaml]
  --shot: 只质检指定镜头（默认全部音频）
  --strict: 严格模式
输出: stdout报告 + 可选yaml报告；exit 0=通过, 2=有FAIL
"""
import os, sys, argparse, json, subprocess, tempfile

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _common import load_y, find_episode_dir  # noqa: E402

MIN_DURATION_S = 0.5
MIN_SAMPLE_RATE = 16000
MIN_VOLUME_DB = -40.0  # 低于此视为音量过低
MAX_SILENCE_RATIO = 0.8  # 静音占比超过80%视为异常
MIN_VOLUME_FAIL_DB = -25.0  # mean音量低于此=FAIL（原-40过宽）
VOLUME_CONSISTENCY_DB = 10.0  # 镜头间mean音量差异超过此=FAIL（一致性）
SPEECH_RATE_DRIFT = 0.15  # 镜头间语速（字/秒）相对漂移超过15%=FAIL（R5守卫：防手动变速/拉伸旁白破坏一致性）
STD_CHARS_PER_SECOND = 4.8  # 标准语速基线（与 tts.py --chars-per-second / 视听标准一致）


def ffprobe_available():
    try:
        return subprocess.run(['ffprobe', '-version'], capture_output=True, timeout=10).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def get_audio_info(path):
    """用ffprobe获取音频信息"""
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', '-show_streams', path],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout)
        for stream in data.get('streams', []):
            if stream.get('codec_type') == 'audio':
                return {
                    'codec': stream.get('codec_name', ''),
                    'sample_rate': int(stream.get('sample_rate', 0)),
                    'channels': stream.get('channels', 0),
                    'duration': float(data.get('format', {}).get('duration', 0)),
                    'bit_rate': int(data.get('format', {}).get('bit_rate', 0)),
                }
        return None
    except Exception:
        return None


def detect_volume_and_silence(path):
    """用ffmpeg volumedetect和silencedetect检测音量（mean+peak）和静音 → (mean_db, max_db, silence_s)"""
    try:
        # volumedetect
        r1 = subprocess.run(
            ['ffmpeg', '-nostdin', '-i', path, '-af', 'volumedetect', '-f', 'null', '-'],
            capture_output=True, text=True, timeout=60)
        mean_vol = None
        max_vol = None
        for line in (r1.stderr or '').splitlines():
            if 'mean_volume' in line:
                try:
                    mean_vol = float(line.split(':')[1].strip().split()[0])
                except (ValueError, IndexError):
                    pass
            elif 'max_volume' in line:
                try:
                    max_vol = float(line.split(':')[1].strip().split()[0])
                except (ValueError, IndexError):
                    pass
        # silencedetect
        r2 = subprocess.run(
            ['ffmpeg', '-nostdin', '-i', path, '-af', 'silencedetect=noise=-30dB:d=0.5', '-f', 'null', '-'],
            capture_output=True, text=True, timeout=60)
        silence_duration = 0.0
        for line in (r2.stderr or '').splitlines():
            if 'silence_duration' in line:
                try:
                    silence_duration += float(line.split(':')[1].strip())
                except (ValueError, IndexError):
                    pass
        return mean_vol, max_vol, silence_duration
    except Exception:
        return None, None, 0.0


def find_audio(ep, shot_id):
    """查找镜头的音频文件"""
    audio_dir = os.path.join(ep, '资产', '音频')
    if not os.path.isdir(audio_dir):
        return None
    import re
    m = re.search(r'(\d+)', shot_id)
    num = m.group(1) if m else shot_id
    # 命名约定：旁白_镜头01.wav, S01_01.wav
    candidates = [
        f'旁白_{shot_id}.wav',
        f'旁白_{shot_id}.mp3',
        f'S01_{num}.wav',
        f'S01_{num}.mp3',
    ]
    for c in candidates:
        p = os.path.join(audio_dir, c)
        if os.path.exists(p):
            return p
    # 兜底：目录中含镜头编号的音频
    for f in sorted(os.listdir(audio_dir)):
        if f.lower().endswith(('.wav', '.mp3', '.aac', '.m4a')) and (num in f or shot_id in f):
            return os.path.join(audio_dir, f)
    return None


def count_speech_chars(text):
    """统计有效发声字符数（中文按字、英文/数字按词），排除标点与空白，用于语速估算"""
    if not text:
        return 0
    import re
    n_cjk = len(re.findall(r'[\u4e00-\u9fff]', text))
    n_words = len(re.findall(r'[A-Za-z0-9]+', text))
    return n_cjk + n_words


AMBIENT_PREFIXES = ('环境音', 'ambient', '底噪', 'room', 'atmos', 'amb_')


def find_ambient_files(ep):
    """探测环境音底床文件（资产/音频 下 环境音/ambient/底噪/room/atmos/amb_ 前缀）"""
    audio_dir = os.path.join(ep, '资产', '音频')
    if not os.path.isdir(audio_dir):
        return []
    exts = ('.wav', '.mp3', '.m4a', '.aac')
    out = []
    for f in sorted(os.listdir(audio_dir)):
        low = f.lower()
        if low.endswith(exts) and any(low.startswith(p.lower()) for p in AMBIENT_PREFIXES):
            out.append(os.path.join(audio_dir, f))
    return out


def check_ambient_layer(ep, warns, issues, report):
    """环境音底床技术校验（P1 分层混音素材）：可解析/非空/时长合理/非全静音/无削波。
    电平在 edit_episode 混音时按 --ambient-db 施加，故此处只校验素材技术合格性。"""
    amb_files = find_ambient_files(ep)
    report['ambient'] = {'count': len(amb_files), 'items': {}}
    if not amb_files:
        return
    for path in amb_files:
        name = os.path.basename(path)
        meta = {}
        info = get_audio_info(path)
        if not info:
            issues.append(f'环境音 {name}: 无法解析（文件损坏或格式不支持）')
            report['ambient']['items'][name] = {'issues': [f'{name}: 无法解析'], 'meta': {}}
            continue
        meta['duration_s'] = round(info['duration'], 2)
        if info['duration'] < MIN_DURATION_S:
            warns.append(f'环境音 {name}: 时长过短 ({info["duration"]:.2f}s)，作为底床需可循环填充')
        mean_vol, max_vol, silence_dur = detect_volume_and_silence(path)
        if mean_vol is not None:
            meta['mean_volume_db'] = round(mean_vol, 1)
            if info['duration'] > 0 and (silence_dur / info['duration']) > MAX_SILENCE_RATIO:
                warns.append(f'环境音 {name}: 近乎全静音（静音占比 {silence_dur/info["duration"]:.0%}），无填充效果')
        if max_vol is not None:
            meta['max_volume_db'] = round(max_vol, 1)
            if max_vol > 0.0:
                issues.append(f'环境音 {name}: 削波（峰值 {max_vol:.1f}dB > 0dB），须归一后再入库')
        report['ambient']['items'][name] = {'meta': meta}


def check_one(path, shot_id, strict=False):
    """质检单个音频 → (issues, warns, meta)"""
    issues, warns, meta = [], [], {}
    if not os.path.exists(path):
        return [f'{shot_id}: 音频文件不存在'], [], {'file': path}

    size_kb = os.path.getsize(path) / 1024
    meta['size_kb'] = round(size_kb, 1)
    if size_kb < 1:
        issues.append(f'{shot_id}: 文件过小 ({size_kb:.1f}KB)，疑似生成失败')

    info = get_audio_info(path)
    if not info:
        issues.append(f'{shot_id}: 无法解析音频（文件损坏或格式不支持）')
        return issues, warns, meta

    meta['codec'] = info['codec']
    meta['sample_rate'] = info['sample_rate']
    meta['channels'] = info['channels']
    meta['duration_s'] = round(info['duration'], 2)

    # 时长检查
    if info['duration'] < MIN_DURATION_S:
        issues.append(f'{shot_id}: 时长过短 ({info["duration"]:.2f}s < {MIN_DURATION_S}s)，疑似生成失败')

    # 采样率检查（视听标准 3.1：48kHz 为权威入库采样率）
    if info['sample_rate'] < MIN_SAMPLE_RATE:
        issues.append(f'{shot_id}: 采样率过低 ({info["sample_rate"]}Hz < {MIN_SAMPLE_RATE}Hz)')
    elif info['sample_rate'] != 48000:
        warns.append(f'{shot_id}: 非标准采样率 ({info["sample_rate"]}Hz)，视听标准为 48000Hz（44100/24000 等请重采样后入库）')

    # 声道检查
    if info['channels'] == 0:
        issues.append(f'{shot_id}: 无音轨')
    elif info['channels'] == 1:
        warns.append(f'{shot_id}: 单声道，旁白可接受，音乐建议立体声')

    # 音量和静音检测（mean + peak；peak 执行 G4-3 入库电平 -12~-6dB 与削波底线）
    mean_vol, max_vol, silence_dur = detect_volume_and_silence(path)
    if mean_vol is not None:
        meta['mean_volume_db'] = round(mean_vol, 1)
        if mean_vol < MIN_VOLUME_DB:
            warns.append(f'{shot_id}: 音量过低 ({mean_vol:.1f}dB)，可能听不清')
        if info['duration'] > 0:
            silence_ratio = silence_dur / info['duration']
            meta['silence_ratio'] = round(silence_ratio, 2)
            if silence_ratio > MAX_SILENCE_RATIO:
                warns.append(f'{shot_id}: 静音占比过高 ({silence_ratio:.0%})，疑似旁白缺失')
    if max_vol is not None:
        meta['max_volume_db'] = round(max_vol, 1)
        if max_vol > 0.0:
            issues.append(f'{shot_id}: 削波（峰值 {max_vol:.1f}dB > 0dB，不可修复，须归一后重新入库）')
        elif not (-12.0 <= max_vol <= -6.0):
            warns.append(f'{shot_id}: 峰值 {max_vol:.1f}dB 不在入库电平 -12~-6dB（视听标准 3.3；过响先归一，过轻可提升）')

    # 格式检查
    ext = os.path.splitext(path)[1].lower()
    if ext not in ('.wav', '.mp3', '.aac', '.m4a'):
        warns.append(f'{shot_id}: 非标准音频格式 ({ext})')

    return issues, warns, meta


def main():
    from _common import yaml_or_exit; yaml_or_exit()  # 缺 pyyaml → exit 2 引导，避免惰性 import 处裸崩
    ap = argparse.ArgumentParser(description='音频生成后即时质检')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名')
    ap.add_argument('--shot', default=None, help='只质检指定镜头')
    ap.add_argument('--output', default=None, help='报告另存yaml路径')
    ap.add_argument('--strict', action='store_true', help='严格模式')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1

    story = load_y(os.path.join(ep, '分镜.yaml')) or {}
    shots = story.get('shots', [])
    if args.shot:
        shots = [s for s in shots if s.get('id') == args.shot]

    if not ffprobe_available():
        print('[错误] 未检测到 ffprobe/ffmpeg，无法进行音频质检')
        print('  安装: winget install Gyan.FFmpeg / brew install ffmpeg')
        return 1

    print(f'=== 音频质检: {os.path.basename(ep)} ===')
    print(f'严格模式: {"是" if args.strict else "否"}')
    print()

    all_issues, all_warns = [], []
    report = {'strict': args.strict, 'items': {}}

    for shot in shots:
        shot_id = shot.get('id', '')
        aud = shot.get('audio') or {}
        # 【空镜感知】无旁白(voice_over)且无对白(dialogue) → 本镜头无 TTS 旁白音频，旁白质检 N/A，跳过。
        #   （原生环境音/静音镜头不产 旁白_*.wav；旁白剧镜头有 voice_over/dialogue 仍走原检查）
        if not (aud.get('voice_over') or aud.get('dialogue')):
            report['items'][shot_id] = {'issues': [], 'warns': [],
                                        'meta': {'skipped': '无旁白/对白（空镜或原生音频）',
                                                 'ambient_source': aud.get('ambient_source')}}
            print(f'--- {shot_id} --- [跳过] 无旁白/对白（空镜或原生音频），旁白质检 N/A')
            continue
        audio_path = find_audio(ep, shot_id)
        issues, warns, meta = check_one(audio_path or '', shot_id, strict=args.strict)
        if args.strict:
            issues = issues + warns
            warns = []
        all_issues += issues
        all_warns += warns
        report['items'][shot_id] = {'issues': issues, 'warns': warns, 'meta': meta}
        print(f'--- {shot_id} ---')
        if audio_path:
            print(f'  文件: {os.path.basename(audio_path)} ({meta.get("size_kb","?")}KB, {meta.get("duration_s","?")}s, {meta.get("sample_rate","?")}Hz)')
        for i in issues:
            print(f'  [FAIL] {i}')
        for w in warns:
            print(f'  [warn] {w}')
        if not issues and not warns:
            print('  ✅ 技术参数通过')

    # 音量一致性检查（所有镜头 mean_volume 差异 >10dB = FAIL）
    vols = []
    for sid, info in report.get('items', {}).items():
        mv = info.get('meta', {}).get('mean_volume_db')
        if mv is not None:
            vols.append((sid, mv))
    if len(vols) >= 2:
        vals = [v for _, v in vols]
        spread = max(vals) - min(vals)
        if spread > VOLUME_CONSISTENCY_DB:
            msg = f'音量一致性FAIL: 镜头间mean音量差 {spread:.1f}dB（{min(vals):.1f} ~ {max(vals):.1f}），超过 {VOLUME_CONSISTENCY_DB}dB'
            all_issues.append(msg)
            print(f'  [FAIL] {msg}')
    # 单镜头音量过低（mean < -25dB）= FAIL（原-40仅warn）
    for sid, mv in vols:
        if mv < MIN_VOLUME_FAIL_DB:
            msg = f'{sid}: 音量过低 ({mv:.1f}dB < {MIN_VOLUME_FAIL_DB}dB)'
            all_issues.append(msg)
            print(f'  [FAIL] {msg}')

    # 语速一致性检查（字数÷时长；镜头间相对漂移 >15% = FAIL）
    # R5 守卫：捕捉手动变速/拉伸旁白导致的语速不一致（时间轴/剪辑不应改变旁白语速）
    rates = []
    for shot in shots:
        sid = shot.get('id', '')
        meta = report.get('items', {}).get(sid, {}).get('meta', {})
        dur = meta.get('duration_s')
        text = (shot.get('audio') or {}).get('voice_over') or ''
        chars = count_speech_chars(text)
        if dur and dur > 0 and chars > 0:
            rate = chars / dur
            meta['speech_char_count'] = chars
            meta['speech_rate_cps'] = round(rate, 2)
            rates.append((sid, rate))
    if len(rates) >= 2:
        vals = [r for _, r in rates]
        lo, hi = min(vals), max(vals)
        mean = sum(vals) / len(vals)
        drift = (hi - lo) / mean if mean > 0 else 0.0
        if drift > SPEECH_RATE_DRIFT:
            msg = (f'语速一致性FAIL: 镜头间语速漂移 {drift:.0%}（{lo:.2f}~{hi:.2f} 字/秒），'
                   f'超过 {SPEECH_RATE_DRIFT:.0%} 阈值（疑似手动变速/拉伸旁白，须统一语速重合成，'
                   f'时长差应由视频/剪辑/环境音吸收）')
            all_issues.append(msg)
            print(f'  [FAIL] {msg}')
    # 单镜头语速偏离标准基线 >25% = warn
    for sid, rate in rates:
        if abs(rate - STD_CHARS_PER_SECOND) / STD_CHARS_PER_SECOND > 0.25:
            w = (f'{sid}: 语速 {rate:.2f}字/秒 偏离标准基线 {STD_CHARS_PER_SECOND}（>25%），'
                 f'请核对是否被变速')
            all_warns.append(w)
            print(f'  [warn] {w}')

    # 环境音底床技术校验（P1 分层混音素材）
    check_ambient_layer(ep, all_warns, all_issues, report)
    amb_n = report.get('ambient', {}).get('count', 0)
    if amb_n:
        print(f'  环境音底床: {amb_n} 个（已技术校验）')
    else:
        print('  环境音底床: 0 个（分层混音将无环境音底床；如需沉浸感可补 资产/音频/环境音_*.wav）')

    report['pass'] = not all_issues
    if args.output:
        import yaml
        with open(args.output, 'w', encoding='utf-8') as f:
            yaml.dump(report, f, allow_unicode=True, sort_keys=False, default_flow_style=False)

    print()
    print(f'=== 质检汇总: FAIL {len(all_issues)} 项, warn {len(all_warns)} 项 ===')
    print('（FAIL=技术性不合格需立即返工；warn=提示项请人工确认）')
    if all_issues:
        print('❌ 有音频不合格，请立即返工后再进入剪辑环节！')
    return 2 if all_issues else 0


if __name__ == '__main__':
    sys.exit(main())
