# -*- coding: utf-8 -*-
"""
quality_check.py — 资产自动质检（借鉴 OpenMontage 质量门禁）
G3/G5 自动初审：ffprobe 校验生成资产的技术参数，输出质检报告供人工只审红线项。

检查项（可 --only 单选）:
  duration  时长 ≈ 分镜 duration_s（容差 ±1s，可 --tolerance 调整）
  aspect    画幅宽高比 ≈ 剧集总览 main_aspect（16:9 / 9:16，容差 5%）
  fps       帧率 >= 24（warn 级）
  audio     视频含音轨（存在性；G3 可忽略用 --skip audio）
  black     黑帧检测（ffmpeg blackdetect，尽力而为：ffmpeg 不可用/失败则跳过）

ffprobe 缺失时输出安装引导并 exit 2（agent 捕获后跳过质检继续流程，不阻断）。

用法:
  python scripts/quality_check.py <项目路径> [--episode 第01集] [--shot 镜头01] [--output 报告.yaml]
输入: 02_执行/{集}/任务.yaml（镜头视频 target）+ 资产文件 + 剧集总览.yaml（main_aspect）
输出: stdout 报告；--output 时另存 yaml；exit 0=通过 2=有 FAIL
"""
import os
import sys
import argparse
import json
import re
import subprocess
import io

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _common import load_y, find_episode_dir, note_references_evidence  # noqa: E402

# 技术参数（与 standards/视听标准.yaml 保持一致；此处硬编码为基础常量，避免质检脚本依赖外部文件读取失败）
# - ASPECTS: 对应视听标准.yaml「拍摄.画幅」（16:9/9:16 为系列定位画幅，4:3/1:1 为兼容检测）
# - MIN_FPS: 对应视听标准.yaml「拍摄.帧率」（常规30fps，24fps为最低可接受阈值，低于此warn）
# - BLACK_TOL: 黑帧检测亮度阈值（对应视听标准.yaml「导出.导出后检查.无黑帧」）
ASPECTS = {'16:9': 16 / 9, '9:16': 9 / 16, '4:3': 4 / 3, '1:1': 1.0}
MIN_FPS = 24.0
BLACK_TOL = 0.10  # 黑帧检测亮度阈值


def ffprobe_available():
    try:
        return subprocess.run(['ffprobe', '-version'], capture_output=True, timeout=10).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def get_probe(path):
    """ffprobe JSON：format + streams"""
    r = subprocess.run(
        ['ffprobe', '-v', 'quiet', '-print_format', 'json',
         '-show_format', '-show_streams', path],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        return None
    return json.loads(r.stdout)


def probe_duration(probe):
    try:
        return float(probe.get('format', {}).get('duration', 0))
    except (TypeError, ValueError):
        return 0.0


def probe_video_stream(probe):
    for st in probe.get('streams', []):
        if st.get('codec_type') == 'video':
            return st
    return None


def probe_audio_exists(probe):
    return any(st.get('codec_type') == 'audio' for st in probe.get('streams', []))


def probe_fps(stream):
    try:
        num, den = stream.get('avg_frame_rate', '0/0').split('/')
        fps = float(num) / float(den) if float(den) else 0.0
        return fps
    except (ValueError, ZeroDivisionError):
        return 0.0


def check_black(path, duration):
    """ffmpeg blackdetect 尽力而为；返回黑帧占比或 None（无法检测）"""
    try:
        r = subprocess.run(
            ['ffmpeg', '-v', 'info', '-i', path,
             '-vf', f'blackdetect=d=0.5:pix_th={BLACK_TOL}',
             '-an', '-f', 'null', '-'],
            capture_output=True, text=True, timeout=120)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    black = 0.0
    for line in r.stderr.splitlines():
        if 'black_start' in line and 'black_end' in line:
            try:
                s = float(line.split('black_start:')[1].split()[0])
                e = float(line.split('black_end:')[1].split()[0])
                black += max(0.0, e - s)
            except (IndexError, ValueError):
                continue
    return (black / duration) if duration > 0 else 0.0


def check_one(path, shot, aspect, tolerance, only):
    """单项资产质检 → (issues, warns, meta)"""
    issues, warns, meta = [], [], {}
    if not os.path.exists(path):
        return [f'{os.path.basename(path)} 文件不存在'], [], {'file': path}

    probe = get_probe(path)
    if probe is None:
        return [f'{os.path.basename(path)} ffprobe 解析失败（文件损坏或非媒体）'], [], {'file': path}

    duration = probe_duration(probe)
    vstream = probe_video_stream(probe)
    meta = {'file': os.path.relpath(path), 'duration_s': round(duration, 2)}
    if vstream:
        meta['resolution'] = f"{vstream.get('width')}x{vstream.get('height')}"

    if 'duration' in only:
        expect = float(shot.get('duration_s', 0) or 0)
        if expect > 0 and abs(duration - expect) > tolerance:
            issues.append(f'时长 {duration:.1f}s 偏离目标 {expect}s（容差 {tolerance}s）')
    if 'aspect' in only and vstream:
        w, h = vstream.get('width') or 0, vstream.get('height') or 0
        if w and h:
            got = w / h
            target_val = ASPECTS.get(aspect)
            if target_val is not None:
                diff = abs(got - target_val)
                if diff > 0.05:
                    best = min(ASPECTS, key=lambda n: abs(ASPECTS[n] - got))
                    issues.append(f'画幅 {w}x{h} 偏离项目 {aspect}（差 {diff:.2f}，最接近 {best}）')
    if 'fps' in only and vstream:
        fps = probe_fps(vstream)
        meta['fps'] = round(fps, 2)
        if fps and fps < MIN_FPS:
            warns.append(f'帧率 {fps:.1f} < {MIN_FPS:.0f}（低帧率，检查平台设置）')
    if 'audio' in only:
        meta['has_audio'] = probe_audio_exists(probe)
        if not probe_audio_exists(probe):
            warns.append('无音轨（若画面素材本身无声，属正常；旁白/音乐走 G4 单独生成）')
    if 'black' in only:
        ratio = check_black(path, duration)
        meta['black_ratio'] = round(ratio, 3) if ratio is not None else None
        if ratio is not None and ratio > 0.15:
            issues.append(f'黑帧占比 {ratio:.0%} > 15%（疑似黑帧/卡帧）')
        elif ratio is None:
            warns.append('黑帧检测跳过（ffmpeg 不可用或检测失败）')
    # 深度内容审核提示（需人工逐项确认）
    shot_id = shot.get('id', os.path.basename(path))
    warns.append(f'{shot_id}: 【动作连贯性】动作起始-过程-结束连贯，无突然跳变/瞬移/断裂')
    warns.append(f'{shot_id}: 【运动合理性】人物运动符合物理规律/重心转移自然/无反物理')
    warns.append(f'{shot_id}: 【运动中肢体完整】运动过程中手指/四肢保持完整，无畸形/穿模/关节反折')
    warns.append(f'{shot_id}: 【与关键帧一致】视频首帧与关键帧一致，人物/场景无漂移/变脸')
    warns.append(f'{shot_id}: 【场景元素一致】背景道具/光线/空间在运动中保持一致，无闪烁/消失')
    warns.append(f'{shot_id}: 【主体稳定】无变形/闪烁/跳帧/面部崩坏/运镜失控')
    warns.append(f'{shot_id}: 【红线检查】无第三方品牌水印/角标/违规内容（R1/R2/R3）；平台烧录『AI生成』披露角标属G6-1合规保留、不计水印违规（见红线规则R1）')
    return issues, warns, meta


def find_video_targets(ep):
    """取镜头视频类任务 → {shot: target_rel}
    优先级：时间轴video_source（适配后视频）> 任务.yaml target > 自动匹配
    确保质检的是最终剪辑使用的视频文件。
    """
    out = {}
    # 1. 优先从时间轴.yaml读取video_source（适配后视频，最终剪辑使用）
    #    时间轴.yaml 在 S4 build_timeline 才生成；S3 质检时尚不存在 → 须守卫，缺则跳过本步
    #    （load_y 只捕 ImportError 不捕 FileNotFoundError，故此处显式判存在，避免 S3 早于 S4 时崩溃）
    tl_path = os.path.join(ep, '时间轴.yaml')
    timeline = (load_y(tl_path) if os.path.exists(tl_path) else None) or {}
    for s in timeline.get('shots', []):
        shot_id = s.get('shot') or s.get('shot_id')
        vsource = s.get('video_source')
        if shot_id and vsource:
            out[shot_id] = vsource
    # 2. 从任务.yaml读取（补充时间轴中缺失的）
    d = load_y(os.path.join(ep, '任务.yaml')) or {}
    for b in d.get('batches', []):
        for t in b.get('tasks', []):
            if not (t.get('shot') and t.get('target')):
                continue
            if t['shot'] in out:
                continue  # 时间轴已有，不覆盖
            method = str(t.get('method') or '')
            if '视频' in method or '视频' in str(t['target']):
                out.setdefault(t['shot'], t['target'])
    # 3. 从分镜.yaml读取所有镜头，自动匹配视频文件（补充缺失的）
    story = load_y(os.path.join(ep, '分镜.yaml')) or {}
    shots = story.get('shots', []) or []
    video_dir = os.path.join(ep, '资产', '镜头视频')
    for s in shots:
        shot_id = s.get('id')
        if not shot_id or shot_id in out:
            continue
        m = re.search(r'(\d+)', shot_id)
        num = m.group(1) if m else shot_id
        # 段级精确匹配：复用 adjust_video_duration.find_source_video（权威命名 S{场景}_{镜头}_{代}_OK，
        # 兼容 _adj/_vN/无代次旧式/镜头NN 变体；防子串串味与 S01 硬编码漏检）
        found = None
        try:
            from adjust_video_duration import find_source_video
            found = find_source_video(ep, shot_id)
        except Exception:
            found = None
        if found:
            out[shot_id] = os.path.relpath(found, ep).replace(os.sep, '/')
            continue
        candidates = [
            f'{shot_id}_adj.mp4',
            f'S01_{num}_adj.mp4',
            f'S01_{num}_OK.mp4',
            f'S01_{num}_v1.mp4',
            f'S01_{num}_v2.mp4',
            f'S01_{num}.mp4',
        ]
        for cand in candidates:
            p = os.path.join(video_dir, cand)
            if os.path.exists(p):
                out[shot_id] = os.path.join('资产', '镜头视频', cand)
                break
    return out


def main():
    from _common import yaml_or_exit; yaml_or_exit()  # 缺 pyyaml → exit 2 引导，避免惰性 import 处裸崩
    ap = argparse.ArgumentParser(description='资产自动质检（ffprobe）：G3/G5 自动初审')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名（默认第一个非 _ 集目录）')
    ap.add_argument('--shot', default=None, help='只质检指定镜头')
    ap.add_argument('--output', default=None, help='报告另存 yaml 路径')
    ap.add_argument('--tolerance', type=float, default=1.0, help='时长容差（秒，默认 1）')
    ap.add_argument('--skip', default='', help='跳过的检查项，逗号分隔（如 audio,black）')
    ap.add_argument('--only', default='', help='只做指定检查项，逗号分隔（默认全部）')
    ap.add_argument('--watermark-ok', default=None,
                    help='确认水印检查通过并注明依据（须查看水印证据后填写，如：已查看8镜头首中尾帧及四角裁剪图，无水印）')
    args = ap.parse_args()

    # 水印确认写回（单独模式）：读取质检报告，标记 watermark_confirmed
    if args.watermark_ok:
        import yaml as _y
        rep_path = args.output
        if not rep_path:
            for _p in [os.path.join(find_episode_dir(os.path.abspath(args.project), args.episode) or '', '质检报告.yaml')]:
                if os.path.exists(_p):
                    rep_path = _p
                    break
        if not rep_path or not os.path.exists(rep_path):
            print('[错误] 未找到质检报告（先用 --output 生成报告，再确认水印）')
            return 1
        with io.open(rep_path, encoding='utf-8') as _f:
            rep = _y.safe_load(_f) or {}
        # B2：水印确认须引用抽帧证据（抬高造假成本；纯"无水印/已确认"不合格）。
        # 仅约束本次新确认；存量已确认状态在重跑质检时保留（不追溯失效），向后兼容。
        wm_note = (args.watermark_ok or '').strip()
        generic_wm = {'无水印', '已确认', '确认', '通过', 'ok', '无', '已查看', '水印正常', '无水印。', '已确认。'}
        if len(wm_note) < 10 or wm_note.lower() in generic_wm or not note_references_evidence(wm_note):
            ev = rep.get('watermark_evidence') or []
            print('[错误] B2 水印确认依据不足：须说明查看了哪些抽帧证据（引用证据文件名/数量/部位），不能只写「无水印」')
            if ev:
                print(f'  本报告抽帧证据 {len(ev)} 项，例如: {ev[0]}')
            print('  合格示例：--watermark-ok "已查看8镜头首中尾帧及四角裁剪图(_corner1.png)，右下角无平台水印"')
            return 1
        rep['watermark_confirmed'] = True
        rep['watermark_note'] = args.watermark_ok
        rep['watermark_time'] = __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        with io.open(rep_path, 'w', encoding='utf-8') as _f:
            _y.dump(rep, _f, allow_unicode=True, sort_keys=False)
        print(f'✅ 水印确认已记录: {args.watermark_ok}')
        return 0

    if not ffprobe_available():
        print('[引导] 未检测到 ffprobe（ffmpeg 未安装）→ 安装 FFmpeg 后重试；跳过质检不影响生成/审查主流程')
        print('  Windows: winget install Gyan.FFmpeg / scoop install ffmpeg；macOS: brew install ffmpeg')
        return 2

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1

    ov = load_y(os.path.join(proj, '01_内容', '剧集总览', '剧集总览.yaml')) or {}
    aspect = (ov.get('project') or {}).get('main_aspect') or '16:9'
    targets = find_video_targets(ep)
    if args.shot:
        targets = {k: v for k, v in targets.items() if k == args.shot}
    if not targets:
        print('[提示] 任务.yaml 无镜头视频类任务（method 含视频/target 含镜头视频），无可质检资产')
        return 0

    skip = set(x.strip() for x in args.skip.split(',') if x.strip())
    only = set(x.strip() for x in args.only.split(',')) if args.only else \
        {'duration', 'aspect', 'fps', 'audio', 'black'}
    only -= skip

    all_issues, all_warns = [], []
    report = {'aspect': aspect, 'tolerance_s': args.tolerance, 'items': {}}
    # 预加载时间轴（优先使用时间轴目标时长）和分镜（兜底）
    # 时间轴.yaml 在 S4 build_timeline 才生成；S3 质检时可能不存在 → 守卫，缺则用分镜时长兜底
    _tl_path = os.path.join(ep, '时间轴.yaml')
    timeline = (load_y(_tl_path) if os.path.exists(_tl_path) else None) or {}
    timeline_durations = {}
    for s in timeline.get('shots', []):
        sid = s.get('shot') or s.get('shot_id')
        if sid and s.get('video_target_duration_s'):
            timeline_durations[sid] = s['video_target_duration_s']
    story = load_y(os.path.join(ep, '分镜.yaml')) or {}
    story_durations = {}
    for s in story.get('shots', []):
        if s.get('id') and s.get('duration_s'):
            story_durations[s['id']] = s['duration_s']
    for shot_id in sorted(targets):
        path = os.path.join(ep, targets[shot_id])
        # 时长期望：优先时间轴目标时长，其次分镜原始时长
        expect_dur = timeline_durations.get(shot_id) or story_durations.get(shot_id)
        shot_meta = {'id': shot_id, 'duration_s': expect_dur}
        issues, warns, meta = check_one(path, shot_meta, aspect, args.tolerance, only)
        all_issues += [f'{shot_id}: {i}' for i in issues]
        all_warns += [f'{shot_id}: {i}' for i in warns]
        report['items'][shot_id] = {'issues': issues, 'warns': warns, 'meta': meta}
        print(f'--- {shot_id} ---')
        for i in issues: print(f'  [FAIL] {i}')
        for w in warns: print(f'  [warn] {w}')
        if not issues and not warns:
            print('  ✅ 技术参数通过')

    # 水印检查（证据抽帧 + 确认机制，未确认=FAIL）
    wm_issues, wm_evidence = check_watermark(proj, ep)
    for i in wm_issues:
        print(f'  [FAIL] {i}')
        all_issues.append(i)
    # 保留既有水印确认状态（重跑质检不得抹掉人工确认，否则交付门反复 FAIL）
    prev_conf, prev_note, prev_time = False, None, None
    for _p in [os.path.join(ep, '质检报告.yaml'), os.path.join(ep, 'quality_report.yaml')]:
        if os.path.exists(_p):
            _prev = load_y(_p) or {}
            prev_conf = bool(_prev.get('watermark_confirmed'))
            prev_note = _prev.get('watermark_note')
            prev_time = _prev.get('watermark_time')
            break
    report['watermark_confirmed'] = prev_conf
    if prev_note:
        report['watermark_note'] = prev_note
    if prev_time:
        report['watermark_time'] = prev_time
    report['watermark_evidence'] = wm_evidence

    report['pass'] = not all_issues
    if args.output:
        import yaml as _y
        # --output 为纯文件名（无目录分隔符）时，自动解析到集目录，避免按 cwd 落错位置
        # （pre_deliver_check 只读 {集}/质检报告.yaml，二者须为同一文件）
        out_path = args.output
        if not (os.path.dirname(out_path) or os.path.isabs(out_path)):
            out_path = os.path.join(ep, out_path)
        with io.open(out_path, 'w', encoding='utf-8', newline='') as _f:
            _y.dump(report, _f, allow_unicode=True, sort_keys=False)
        print(f'质检报告已保存: {out_path}')
    print()
    print(f'=== 质检汇总: FAIL {len(all_issues)} 项, warn {len(all_warns)} 项 ===')
    print('（FAIL=技术性不合格需返工；warn=提示项请结合审查判断；红线/§R 仍由 run_gate 人工终审）')
    return 2 if all_issues else 0



def check_watermark(proj, ep):
    """水印证据抽帧 + 确认机制
    平台生成视频默认可能带水印（如"豆包AI生成"），本函数：
    1. 对每个镜头视频抽首/中/尾3帧 + 右下角区域裁剪，保存为证据
    2. 检查质检报告 watermark_confirmed；未确认 → FAIL（须 agent/人工查看证据后确认）
    """
    issues, evidence = [], []
    wm_dir = os.path.join(ep, '资产', '镜头视频', '_watermark_check')
    os.makedirs(wm_dir, exist_ok=True)
    vdir = os.path.join(ep, '资产', '镜头视频')
    import glob as _g
    # 全量枚举（不硬编码场景前缀，多场景项目不漏检）；排除证据子目录与 _adj 派生件
    vids = sorted(_g.glob(os.path.join(vdir, '*.mp4')))
    vids = [v for v in vids if '_watermark_check' not in v and '_adj' not in os.path.basename(v)]
    for v in vids:
        base = os.path.splitext(os.path.basename(v))[0]
        try:
            r = subprocess.run(['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', v],
                               capture_output=True, text=True, timeout=30)
            dur = float(json.loads(r.stdout).get('format', {}).get('duration', 0))
            times = [min(0.5, max(0, dur/2 - 1)), max(0, dur/2), max(0, dur - 1)]
            for i, t in enumerate(times):
                out = os.path.join(wm_dir, f'{base}_wm{i+1}.png')
                crop = os.path.join(wm_dir, f'{base}_corner{i+1}.png')
                subprocess.run(['ffmpeg', '-y', '-v', 'error', '-ss', str(t), '-i', v,
                                '-frames:v', '1', out], capture_output=True, timeout=30)
                # 右下角区域（画面右1/3 下1/4，720x1280 → crop=240:320）
                subprocess.run(['ffmpeg', '-y', '-v', 'error', '-ss', str(t), '-i', v,
                                '-vf', 'crop=iw/3:ih/4:iw*2/3:ih*3/4', '-frames:v', '1', crop],
                               capture_output=True, timeout=30)
            evidence.append(f'{base}: {os.path.join(wm_dir, base + "_corner1.png")} 等')
        except Exception as e:
            issues.append(f'{os.path.basename(v)}: 水印抽帧失败 ({e})')
    # 读取确认状态（质检报告）
    report = None
    for p in [os.path.join(ep, '质检报告.yaml'), os.path.join(ep, 'quality_report.yaml')]:
        if os.path.exists(p):
            report = load_y(p) or {}
            break
    confirmed = bool(report and report.get('watermark_confirmed'))
    if confirmed:
        note = report.get('watermark_note') or ''
        print(f'  ✅ 水印已确认: {note}')
    else:
        issues.append(f'水印未确认：已抽帧证据到 {wm_dir}，须逐帧查看四角后运行 quality_check --watermark-ok "确认说明"')
    return issues, evidence


if __name__ == '__main__':
    sys.exit(main())
