# -*- coding: utf-8 -*-
"""
tts.py — 免费旁白生成（Edge TTS）
借鉴 MoneyPrinterTurbo 的免费 TTS 链：分镜 voice_over/dialogue → wav 落盘。
edge-tts 为可选依赖：未安装时输出安装引导（exit 2），不影响手动剪映朗读路径。

【声音一致性要求】（重要）：
  - 批量生成（--all）时，所有镜头必须使用相同的 --voice/--rate/--volume/--pitch，确保音色一致
  - 使用本平台 text_to_audio_plus 生成时：所有镜头必须使用完全相同的声音描述（音色/语速/语调/环境，
    写入 声音配置.yaml）；第一个镜头生成后，后续镜头沿用同一声音描述。
    （注：audio_to_audio_plus 参考URL方案已弃用，不再使用——见 SKILL.md S3 声音一致性纪律）
  - 生成后运行 check_audio.py 质检，重点检查音色一致性（G4-4）
  - 剪辑时使用 edit_episode.py --crossfade 进行旁白在相邻片段的边界淡入淡出，保留镜头入点

用法:
  python scripts/tts.py <项目路径> --shot 镜头01 [--voice zh-CN-XiaoxiaoNeural] [--dry-run]
  python scripts/tts.py <项目路径> --all [--voice zh-CN-XiaoxiaoNeural] [--rate +0%] [--volume +0%] [--pitch +0Hz]
输入: 02_执行/{集}/分镜.yaml shots[].audio.voice_over / dialogue
输出: 本集任务登记的配音路径，未登记时沿用 资产/音频/旁白_{镜头id}.wav
"""
import os
import sys
import argparse

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _audio import audio_targets
from _common import load_y, find_episode_dir  # noqa: E402

DEFAULT_VOICE = 'zh-CN-XiaoxiaoNeural'
VOICE_PROFILE_FILE = '声音配置.yaml'


def save_voice_profile(ep, voice, rate, volume, pitch, chars_per_second=4.8):
    """保存统一声音配置到音频目录，确保批量生成时所有镜头使用相同配置。
    rate_lock=true：旁白语速全季锁定，绝不为对齐视频时长而逐镜头变速/拉伸（音画对齐铁律）。
    chars_per_second：语速标定（字/秒），供分镜 narration_char_budget 与 build_timeline 时长估算。"""
    import yaml
    audio_dir = os.path.join(ep, '资产', '音频')
    os.makedirs(audio_dir, exist_ok=True)
    profile = {
        'voice': voice,
        'rate': rate,
        'volume': volume,
        'pitch': pitch,
        'rate_lock': True,
        'chars_per_second': chars_per_second,
        'note': '批量生成时所有镜头必须使用此配置，确保音色一致；rate_lock=true 表示语速全季锁定，禁止逐镜头变速拉伸旁白对齐视频时长（时长差由环境音/拆镜吸收）'
    }
    with open(os.path.join(audio_dir, VOICE_PROFILE_FILE), 'w', encoding='utf-8') as f:
        yaml.dump(profile, f, allow_unicode=True, sort_keys=False, default_flow_style=False)


def tts_available():
    try:
        import edge_tts  # noqa: F401
        return True
    except ImportError:
        return False


def _audio_duration(path):
    """ffprobe 测音频时长（秒）；失败返回 None"""
    import subprocess, json
    try:
        r = subprocess.run(['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', path],
                           capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        return float(json.loads(r.stdout).get('format', {}).get('duration', 0))
    except Exception:
        return None


def report_duration_alignment(ep, shots, audio_dir, chars_per_second, voice_prefix='旁白_'):
    """时长偏差报告（音画对齐铁律：只报告、绝不拉伸旁白）。
    对每个有旁白的镜头：比较 旁白实际时长 vs 分镜 target_duration_bucket、旁白字数 vs narration_char_budget，
    给出「拆镜/环境音填充/精简」建议，提示回分镜或 build_timeline 处理，而非改音频语速。"""
    print('\n=== 时长偏差报告（旁白 vs 时长桶；禁拉伸，余量交环境音/拆镜）===')
    registered = audio_targets(ep)
    flagged = 0
    for s in shots:
        text = get_tts_text(s)
        if not text:
            continue
        shot_id = s.get('id', '未知')
        bucket = s.get('target_duration_bucket')
        budget = s.get('narration_char_budget')
        wav = tts_destination(ep, s, registered)
        dur = _audio_duration(wav) if os.path.exists(wav) else None
        nchar = len(text.strip())
        # 字数 vs 预算
        if budget and nchar > budget:
            print(f'  [{shot_id}] ⚠️ 旁白 {nchar} 字 > 预算 {budget} 字 → 建议精简或按 beat_markers 拆镜（勿变速）')
            flagged += 1
        # 时长 vs 桶
        if dur and bucket:
            if dur > bucket * 1.2:
                print(f'  [{shot_id}] ⚠️ 旁白 {dur:.1f}s > 桶 {bucket}s×1.2 → build_timeline 将拆镜（禁慢放拉伸旁白）')
                flagged += 1
            elif dur < bucket - 0.5:
                print(f'  [{shot_id}] ℹ️ 旁白 {dur:.1f}s < 桶 {bucket}s（余 {bucket-dur:.1f}s）→ 由环境音/停顿/末帧定格填充')
            else:
                print(f'  [{shot_id}] ✅ 旁白 {dur:.1f}s ≈ 桶 {bucket}s（对齐良好）')
        elif dur and not bucket:
            est = round(dur / chars_per_second * chars_per_second, 1)  # 提示估算
            print(f'  [{shot_id}] ℹ️ 旁白 {dur:.1f}s（分镜未设 target_duration_bucket，build_timeline 按平台范围适配）')
    if flagged == 0:
        print('  全部镜头旁白与时长桶对齐良好，无需拆镜/精简。')
    else:
        print(f'  共 {flagged} 处需源头调整（回分镜精简/拆镜，或交 build_timeline 拆镜）；严禁逐镜头变速拉伸旁白。')


def get_tts_text(shot):
    """从分镜镜头取旁白文本：voice_over > dialogue"""
    audio = shot.get('audio') or {}
    text = audio.get('voice_over') or audio.get('dialogue') or ''
    if isinstance(text, list):
        text = ' '.join(str(t) for t in text)
    return str(text).strip()


def tts_destination(ep, shot, targets):
    """旁白使用任务文件名；仅对白时可使用登记的独立配音目标，兼容旧默认名。"""
    fields = targets.get(shot['id'], {})
    key = 'voice_over_file' if (shot.get('audio') or {}).get('voice_over') else 'dialogue_file'
    return os.path.join(ep, fields.get(key) or f'资产/音频/旁白_{shot["id"]}.wav')


def synth(text, voice, out_path, dry_run, rate='+0%', volume='+0%', pitch='+0Hz'):
    """调用 edge_tts 生成旁白，并转码为 48kHz/16bit/mono WAV（视听标准 3.1）。
    注意：edge_tts save() 实际输出 24kHz MP3 音频流（与扩展名无关），必须经 ffmpeg 转码；
    ffmpeg 不可用或转码失败时保留原产物并明确警告（check_audio 会报非标准采样率）。"""
    if dry_run:
        print(f'  [dry-run] edge_tts voice={voice} rate={rate} → {os.path.relpath(out_path)}')
        return 0, ''
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    import asyncio
    import edge_tts

    async def _run():
        communicate = edge_tts.Communicate(text, voice, rate=rate, volume=volume, pitch=pitch)
        await communicate.save(out_path)

    asyncio.run(_run())
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        return 2, '生成失败：文件不存在或为空'
    # edge-tts 实际产物为 24kHz MP3 流：转 48kHz/16bit/mono WAV（视听标准 3.1）
    if out_path.lower().endswith('.wav'):
        import subprocess
        import shutil as _sh
        if _sh.which('ffmpeg'):
            tmp = out_path + '.tts_raw'
            try:
                os.replace(out_path, tmp)
                r = subprocess.run(['ffmpeg', '-nostdin', '-y', '-i', tmp, '-ar', '48000',
                                    '-sample_fmt', 's16', '-ac', '1', out_path],
                                   capture_output=True, text=True, timeout=120)
                if r.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                    os.remove(tmp)   # 自产转码中间件，内容已完整落入 out_path
                else:
                    os.replace(tmp, out_path)   # 转码失败：回退原产物
                    print('  [warn] ffmpeg 转 48kHz WAV 失败，保留 edge-tts 原产物（24kHz MP3 流，check_audio 将报非标准）')
            except Exception as e:
                if os.path.exists(tmp) and not os.path.exists(out_path):
                    os.replace(tmp, out_path)
                print(f'  [warn] 转码异常（{e}），保留原产物')
        else:
            print('  [warn] 未检测到 ffmpeg：保留 edge-tts 原产物（24kHz MP3 流存为 .wav 名）；建议安装 ffmpeg 后重跑以获得标准 48kHz WAV')
    return 0, out_path


def main():
    ap = argparse.ArgumentParser(description='免费旁白生成（Edge TTS）：分镜 voice_over → wav')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--shot', default=None, help='镜头 id（默认取第一个有旁白的镜头；--all 时忽略）')
    ap.add_argument('--all', action='store_true', help='批量生成所有有旁白的镜头（推荐：先全部生成，再 build_timeline 测时长）')
    ap.add_argument('--voice', default=DEFAULT_VOICE, help=f'TTS 音色（默认 {DEFAULT_VOICE}）')
    ap.add_argument('--rate', default='+0%', help='语速（如 +10%%/-20%%，默认 +0%%）')
    ap.add_argument('--volume', default='+0%', help='音量（如 +10%%/-20%%，默认 +0%%）')
    ap.add_argument('--pitch', default='+0Hz', help='音调（如 +10Hz/-20Hz，默认 +0Hz）')
    ap.add_argument('--chars-per-second', type=float, default=4.8, help='语速标定（字/秒，默认4.8）：写入声音配置，供分镜字数预算与时长偏差报告')
    ap.add_argument('--output', default=None, help='输出 wav 路径（默认取任务登记的文件名，--all 时忽略此选项）')
    ap.add_argument('--episode', default=None, help='集名（默认第一个非 _ 集目录）')
    ap.add_argument('--dry-run', action='store_true', help='只打印将执行的动作')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1

    story = load_y(os.path.join(ep, '分镜.yaml')) or {}
    shots = story.get('shots', [])

    registered = audio_targets(ep)
    if not args.dry_run and not tts_available():
        print('[引导] edge-tts 未安装 → 执行: pip install edge-tts；或降级为手动剪映文本朗读（现状路径不变）')
        print('[提示] 使用本平台 text_to_audio_plus 生成时，请确保所有镜头使用相同音色参考，详见脚本头部说明')
        return 2

    # 批量模式
    if args.all:
        targets = [s for s in shots if get_tts_text(s)]
        if not targets:
            print('[提示] 分镜镜头均无旁白/对白文本，无需生成')
            return 0
        if not args.dry_run:
            save_voice_profile(ep, args.voice, args.rate, args.volume, args.pitch, args.chars_per_second)
            print(f'声音配置已保存: 资产/音频/{VOICE_PROFILE_FILE}')
        print(f'=== 批量 TTS 生成: {len(targets)} 个镜头 | 音色: {args.voice} | 语速: {args.rate} | 音量: {args.volume} ===')
        audio_dir = os.path.join(ep, '资产', '音频')
        success, failed = [], []
        for s in targets:
            shot_id = s.get('id', '未知')
            text = get_tts_text(s)
            out = tts_destination(ep, s, registered)
            print(f'\n--- {shot_id} ---')
            print(f'文本: {text[:50]}{"..." if len(text) > 50 else ""}')
            if args.dry_run:
                print(f'  [dry-run] → {os.path.relpath(out, proj)}')
                success.append(shot_id)
                continue
            code, msg = synth(text, args.voice, out, False, args.rate, args.volume, args.pitch)
            if code == 0:
                print(f'  ✅ {os.path.relpath(msg, proj)}')
                success.append(shot_id)
            else:
                print(f'  ❌ {msg}')
                failed.append(shot_id)
        print(f'\n=== 批量完成: 成功 {len(success)}, 失败 {len(failed)} ===')
        if success and not args.dry_run:
            # 时长偏差报告（音画对齐：只报告不拉伸；提示拆镜/环境音填充/精简）
            report_duration_alignment(ep, targets, audio_dir, args.chars_per_second)
        if success:
            print('下一步: python scripts/check_audio.py <项目>  （音频即时质检：音色一致 + 语速一致性）')
            print('      python scripts/build_timeline.py <项目>  （测量旁白时长，构建音画时间轴：拆镜优先于慢放）')
        return 1 if failed else 0

    # 单镜头模式
    if args.shot:
        shots = [s for s in shots if s.get('id') == args.shot]
        if not shots:
            print(f'[错误] 分镜中未找到镜头 {args.shot}'); return 1

    target = None
    for s in shots:
        text = get_tts_text(s)
        if not text:
            continue
        target = s
        break
    if not target:
        print('[提示] 分镜镜头均无旁白/对白文本（audio.voice_over / dialogue），无需生成')
        return 0

    text = get_tts_text(target)
    shot_id = target.get('id', '镜头01')
    out = args.output or tts_destination(ep, target, registered)

    print(f'=== TTS 生成: {shot_id} | 音色: {args.voice} | 语速: {args.rate} ===')
    print(f'文本: {text[:40]}{"..." if len(text) > 40 else ""}')
    print(f'落盘: {os.path.relpath(out, proj)}')

    code, msg = synth(text, args.voice, out, args.dry_run, args.rate, args.volume, args.pitch)
    if code != 0:
        print(f'[错误] {msg}'); return code
    if msg:
        print(f'✅ 已生成 {os.path.relpath(msg, proj)}')
    print('提示: 生成后可运行 python scripts/check_audio.py <项目> 进行音频质检')
    return 0


if __name__ == '__main__':
    sys.exit(main())
