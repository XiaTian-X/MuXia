#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adjust_video_duration.py — 根据时间轴自动适配视频时长（解决音画不对齐）

读取 时间轴.yaml，对每个镜头的原始视频进行时长调整。
时间轴 method（build_timeline 决策树产出）→ 本脚本执行动作映射：
  - direct / ambient_fill → 无需拉伸：视频已按目标桶生成，直接使用源视频
      （ambient_fill 的旁白缺口由环境音在 edit_episode 阶段填充，视频层不动）
  - slight_slow           → slow：视频层 setpts 慢放（旁白不变速）；系数须 ≤ 1.2x 限幅
  - split / concat_loop   → concat：多段拼接/循环到目标时长（拆镜优先，保运动节奏）
  - crop                  → crop：裁剪到目标时长
  - 旧式 slow / concat    → 兼容保留
守卫：带原生音频（native_audio）的镜头禁止慢放，自动改用 concat；
      慢放系数超 1.2x 限幅一律拒绝（应走拆镜）。

输出: 资产/镜头视频/{镜头id}_adj.mp4（适配后视频）
更新: 时间轴.yaml 的 video_source 字段

用法:
  python scripts/adjust_video_duration.py <项目路径> [--episode 第01集] [--dry-run]
依赖: ffmpeg
"""
import os, sys, argparse, subprocess, json, tempfile

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _audio import has_audio_stream
from _common import EpisodeMedia, media_sha256, adaptation_inputs, adaptation_matches, load_y, find_episode_dir  # noqa: E402


def ffprobe_available():
    try:
        return subprocess.run(['ffprobe', '-version'], capture_output=True, timeout=10).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def get_video_duration(path):
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', path],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        return float(json.loads(r.stdout).get('format', {}).get('duration', 0))
    except Exception:
        return None


# 慢放限幅：与 build_timeline.SLOW_LIMIT 一致，超过则拒绝慢放（应走拆镜/拼接）
SLOW_LIMIT = 1.2


def adjust_crop(src, dst, target_dur):
    """裁剪到目标时长（取前 target_dur 秒）"""
    cmd = ['ffmpeg', '-y', '-i', src, '-t', str(target_dur),
           '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
           '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', dst]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    return r.returncode == 0, r.stderr[-500:] if r.stderr else ''


def adjust_slow(src, dst, target_dur, src_dur, max_factor=SLOW_LIMIT):
    """慢放到目标时长：视频 setpts = target/src * PTS。
    守卫：① 系数 > max_factor（默认1.2x）拒绝——大幅慢放破坏运动节奏，应改拆镜；
          ② target < src（系数<1）拒绝——那是加速/裁剪范畴，不适用慢放。
    静音视频（无音频流）仅慢放视频并 -an，避免 [0:a] 滤镜崩溃；有音频才 atempo 同步。"""
    factor = target_dur / src_dur if src_dur > 0 else 1.0
    if factor > max_factor + 1e-6:
        return False, (f'慢放系数 {factor:.2f}x 超过限幅 {max_factor}x，禁止大幅慢放'
                       f'（会拖慢运动、破坏节奏一致性），应改用拆镜/拼接')
    if factor < 1.0 - 1e-6:
        return False, (f'目标时长 {target_dur:.1f}s 短于源 {src_dur:.1f}s（系数{factor:.2f}x），'
                       f'不适用慢放，应裁剪')

    vf = f'setpts={factor:.6f}*PTS'

    if has_audio_stream(src):
        # 音频同步放慢：atempo 是「播放速度倍率」，视频拉长 factor 倍 → 音频须 atempo=1/factor
        # atempo 只支持 0.5-2.0，超过需链式
        tempo = 1.0 / factor if factor > 0 else 1.0
        af_parts = []
        remaining = tempo
        while remaining > 2.0:
            af_parts.append('atempo=2.0')
            remaining /= 2.0
        while remaining < 0.5:
            af_parts.append('atempo=0.5')
            remaining /= 0.5
        af_parts.append(f'atempo={remaining:.6f}')
        af = ','.join(af_parts)
        cmd = ['ffmpeg', '-y', '-i', src,
               '-filter_complex', f'[0:v]{vf}[v];[0:a]{af}[a]',
               '-map', '[v]', '-map', '[a]',
               '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
               '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', dst]
    else:
        # 静音视频：仅视频慢放，不映射音频（修复 [0:a] 崩溃）
        cmd = ['ffmpeg', '-y', '-i', src,
               '-filter:v', vf,
               '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
               '-an', '-movflags', '+faststart', dst]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    return r.returncode == 0, r.stderr[-500:] if r.stderr else ''


def adjust_concat(src, dst, target_dur, src_dur):
    """多段拼接：循环原始视频直到达到目标时长（适合动作类，可能有接缝）"""
    if src_dur <= 0:
        return False, '源视频时长为0'
    loops = int(target_dur / src_dur) + 1
    # 生成 concat 列表
    list_file = tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8')
    escaped = os.path.abspath(src).replace(os.sep, '/').replace("'", "'\\''")
    for _ in range(loops):
        list_file.write(f"file '{escaped}'\n")
    list_file.close()
    # 拼接后裁剪
    tmp_concat = dst + '.tmp.mp4'
    cmd1 = ['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', list_file.name,
            '-c', 'copy', tmp_concat]
    r1 = subprocess.run(cmd1, capture_output=True, text=True, timeout=300)
    os.unlink(list_file.name)
    if r1.returncode != 0:
        return False, r1.stderr[-500:]
    # 裁剪到目标时长
    ok, msg = adjust_crop(tmp_concat, dst, target_dur)
    if os.path.exists(tmp_concat):
        os.unlink(tmp_concat)
    return ok, msg


def main():
    from _common import yaml_or_exit; yaml_or_exit()  # 缺 pyyaml → exit 2 引导，避免惰性 import 处裸崩
    ap = argparse.ArgumentParser(description='根据时间轴自动适配视频时长')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名')
    ap.add_argument('--dry-run', action='store_true', help='只打印将执行的动作')
    ap.add_argument('--force', action='store_true', help='覆盖已存在的 _adj.mp4')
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
        print('[错误] 未检测到 ffprobe/ffmpeg'); return 1

    timeline = load_y(timeline_file, missing_ok=True) or {}   # 时间轴 S4 才生成；缺→{} 走清晰「无镜头」报错而非 traceback
    shots = timeline.get('shots', [])
    video_dir = os.path.join(ep, '资产', '镜头视频')
    os.makedirs(video_dir, exist_ok=True)

    print(f'=== 视频时长适配: {timeline.get("episode", "")} ===')
    print(f'镜头数: {len(shots)}')
    print()

    success, skipped, failed = [], [], []

    media = EpisodeMedia(ep)
    for item in shots:
        shot_id = item.get('shot', '')
        raw_method = item.get('video_adjustment', 'direct')
        native_audio = bool(item.get('native_audio'))
        target_dur = float(item.get('video_target_duration_s', 0))
        out_name = f'{shot_id}_adj.mp4'
        out_path = os.path.join(video_dir, out_name)

        # 规范化新旧 method 名 → 执行动作
        method = raw_method
        if raw_method == 'slight_slow':
            method = 'slow'
        elif raw_method in ('split', 'concat_loop'):
            method = 'concat'
        elif raw_method == 'ambient_fill':
            method = 'direct'   # 视频已按桶生成，缺口由环境音填充，视频层不拉伸

        # 守卫：带原生音频禁止慢放
        if method == 'slow' and native_audio:
            print(f'--- {shot_id} ---')
            print(f'  ⚠️ 原生音频镜头禁止慢放，slight_slow 改用 concat 拼接')
            method = 'concat'

        print(f'--- {shot_id} ---')
        print(f'  目标时长: {target_dur:.1f}s | 适配方式: {raw_method}→{method}'
              + (' | 原生音频' if native_audio else ''))

        try:
            src = media.original_video(shot_id, item)
        except ValueError as exc:
            print(f'  ❌ {exc}')
            failed.append(shot_id)
            continue
        if not src or not os.path.isfile(src):
            print(f'  ❌ 缺少原始视频：{src or shot_id}')
            failed.append(shot_id)
            continue
        src_dur = get_video_duration(src)
        if not src_dur or target_dur <= 0:
            print(f'  ❌ 原片时长不可读或目标时长无效：{src}')
            failed.append(shot_id)
            continue
        source_rel = os.path.relpath(src, ep).replace(os.sep, '/')
        if method == 'direct' and abs(src_dur - target_dur) <= 0.5:
            item['video_original'] = item['video_source'] = source_rel
            item.pop('video_adaptation', None)
            print(f'  ✅ 直接使用原片: {os.path.basename(src)} ({src_dur:.1f}s)')
            success.append(shot_id)
            continue
        if method == 'direct':
            ratio = target_dur / src_dur
            method = 'slow' if not native_audio and 1 <= ratio <= SLOW_LIMIT else 'concat'

        try:
            inputs = adaptation_inputs(ep, src, item)
            if not args.force and adaptation_matches(inputs, item, out_path):
                item['video_original'] = source_rel
                item['video_source'] = os.path.relpath(out_path, ep).replace(os.sep, '/')
                print(f'  ✅ 复用已核对原片与参数的适配视频: {out_name}')
                skipped.append(shot_id)
                continue
            if args.dry_run:
                print(f'  [dry-run] {os.path.basename(src)} → {method} → {out_name}')
                success.append(shot_id)
                continue
            with tempfile.TemporaryDirectory(dir=video_dir, prefix='.adapt-') as work:
                output = os.path.join(work, 'output.mp4')
                if method == 'crop':
                    ok, msg = adjust_crop(src, output, target_dur)
                elif method == 'slow':
                    ok, msg = adjust_slow(src, output, target_dur, src_dur)
                elif method == 'concat':
                    ok, msg = adjust_concat(src, output, target_dur, src_dur)
                else:
                    ok, msg = False, f'未知适配方式: {method}'
                if not ok:
                    raise ValueError(msg[:200])
                output_duration = get_video_duration(output)
                if not output_duration or abs(output_duration - target_dur) > 0.5:
                    raise ValueError(f'产物时长 {output_duration!r}s 未达到目标 {target_dur:g}s，请调整策略或更换原片')
                if inputs['source_sha256'] != media_sha256(src):
                    raise ValueError('适配期间原片已改变，请重新执行')
                output_hash = media_sha256(output)
                os.replace(output, out_path)
            item['video_original'] = source_rel
            item['video_source'] = os.path.relpath(out_path, ep).replace(os.sep, '/')
            item['video_adaptation'] = {'inputs': inputs, 'output_duration_s': output_duration,
                                        'output_sha256': output_hash}
            print(f'  ✅ 已适配 {os.path.basename(src)} → {out_name}')
            success.append(shot_id)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f'  ❌ 适配失败: {exc}')
            failed.append(shot_id)

    # 更新时间轴
    import yaml
    if not args.dry_run and (success or skipped):
        with tempfile.TemporaryDirectory(dir=ep, prefix='.timeline-') as work:
            pending = os.path.join(work, '时间轴.yaml')
            with open(pending, 'w', encoding='utf-8') as f:
                yaml.safe_dump(timeline, f, allow_unicode=True, sort_keys=False)
            os.replace(pending, timeline_file)

    print()
    print(f'=== 适配完成: 成功 {len(success)}, 跳过 {len(skipped)}, 失败 {len(failed)} ===')
    if failed:
        print(f'失败镜头: {", ".join(failed)}')
    if success and not failed:
        print('下一步: python scripts/edit_episode.py <项目>  （按时间轴剪辑成片）')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
