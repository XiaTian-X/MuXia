#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pre_deliver_check.py — 交付前强制检查（防止跳过审查就交付）

在交付成片前必须运行本脚本，验证：
  1. 时间轴存在且完整（每个镜头有 video_source）
  2. 交付前 Gate（G0-G5）有对应的审查记录文件，且状态为"通过"（G6 属发布门，发布前另行执行）
  3. 审查记录时间戳在关键资产生成时间之后（防止先标记通过后生成）
  4. 四类质检无 FAIL（关键帧 check_keyframes + 音频 check_audio + 视频 quality_check + 音画匹配专项 check_av_match，需存在报告或现场跑；现场跑自动落盘报告）
  5. 音画同步：成片视频时长 ≈ 旁白总时长（容差 1s）
  6. 成片文件存在且非空
  7. 无红线违规记录（R1-R6 任一命中则阻断）

任何一项不通过 → exit 2，禁止交付。
全部通过 → exit 0，输出"交付前检查通过"。

用法:
  python scripts/pre_deliver_check.py <项目路径> [--episode 第01集] [--run-quality]
  --run-quality: 现场运行 quality_check（无报告时使用）
"""
import os, sys, argparse, datetime, glob

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _common import load_y, find_episode_dir  # noqa: E402


def get_file_mtime(path):
    """获取文件修改时间，不存在返回 None"""
    if not os.path.exists(path):
        return None
    return datetime.datetime.fromtimestamp(os.path.getmtime(path))


def check_timeline(ep):
    """检查时间轴存在且完整"""
    issues = []
    timeline_file = os.path.join(ep, '时间轴.yaml')
    if not os.path.exists(timeline_file):
        issues.append('时间轴.yaml 不存在（请先运行 build_timeline.py）')
        return issues
    timeline = load_y(timeline_file) or {}
    shots = timeline.get('shots', [])
    if not shots:
        issues.append('时间轴中无镜头数据')
        return issues
    missing_video = [s.get('shot') for s in shots if not s.get('video_source')]
    if missing_video:
        issues.append(f'以下镜头未适配视频（video_source 为空）: {", ".join(missing_video)}')
    return issues


def check_gates(proj, ep):
    """检查交付前 Gate（G0-G5）有审查记录、状态为通过、且完成真实审查确认
    （G6 是发布门，交付时尚未执行，不在交付门要求；发布前另行 run_gate --gate G6）
    审查执行强制校验：每个 Gate 记录必须 review_completed=true + review_time/reviewer/review_note 非空，
    否则视为"未执行审查"，阻断交付。
    """
    issues = []
    record_dir = os.path.join(proj, '05_审查', '记录')
    status_file = os.path.join(ep, '状态.yaml')
    status = load_y(status_file) or {} if os.path.exists(status_file) else {}
    gates_status = status.get('gates', {}) or {}

    for gate in ['G0', 'G1', 'G2', 'G3', 'G4', 'G5']:
        # 检查状态文件
        gs = gates_status.get(gate)
        if isinstance(gs, dict):
            gs_status = gs.get('status', '')
        else:
            gs_status = str(gs or '')
        if gs_status not in ('通过', '已通过'):
            issues.append(f'{gate} 状态非通过（当前: {gs_status or "未执行"}）')

        # 检查审查记录文件
        pattern = os.path.join(record_dir, f'*_{gate}.yaml')
        records = glob.glob(pattern)
        # 也检查总记录文件
        total_record = os.path.join(record_dir, f'{os.path.basename(ep)}_gate.yaml')
        if not records and not os.path.exists(total_record):
            issues.append(f'{gate} 无审查记录文件')
            continue

        # 【强制】审查执行校验：读取该 Gate 审查记录，必须完成真实审查
        rec = None
        if records:
            rec = load_y(records[0]) or {}
        elif os.path.exists(total_record):
            rec = load_y(total_record) or {}
        if rec:
            review_ok = rec.get('review_completed') is True
            review_time = rec.get('review_time') or ''
            reviewer = rec.get('reviewer') or ''
            review_note = rec.get('review_note') or ''
            if not review_ok:
                issues.append(f'{gate} 未完成审查（review_completed=false）：审查必须真实执行（agent或human逐项查看资产后判定）')
            if not review_time:
                issues.append(f'{gate} 缺少审查时间（review_time 为空）')
            if not reviewer:
                issues.append(f'{gate} 缺少审查主体记录（reviewer 为空，须为 agent 或 human）')
            if not review_note.strip():
                issues.append(f'{gate} 缺少审查综述（review_note 为空，须说明审查了哪些资产、确认了什么）')
            # A1（向后兼容）：仅当审查记录**自身 items 带 require_human 标记**（新版 run_gate 生成）才复核审查主体；
            # 存量旧记录无此字段 → 跳过，不因新门禁突然 FAIL（守「旧项目不突然 FAIL」红线）。
            # 红线人审的强制点在 run_gate --apply（前向拦截 agent 自审）；此处仅兜底手改记录。
            rec_human_items = [str(it.get('id')) for it in (rec.get('items') or []) if isinstance(it, dict) and it.get('require_human')]
            rtype = str(rec.get('review_type') or '').strip().lower()
            rvr = str(reviewer).strip().lower()
            if rec_human_items and (rtype in ('agent', 'ai') or rvr in ('agent', 'ai')):
                issues.append(f'{gate} 含红线项 {",".join(rec_human_items)}（R1-R6 一票否决）却由 agent 自审'
                              f'（reviewer={reviewer or rtype}）→ 必须 --reviewer human 用户终审后重跑本 Gate')
            # 逐项判定依据校验：pass/fail 项必须带具体 note
            fake_notes = ['自动化审查通过', '自动审查通过', 'pass', 'ok', '通过', '合格', 'auto']
            for it in rec.get('items', []):
                note = (it.get('note') or '').strip()
                if note and (note.lower() in fake_notes or len(note) < 8):
                    issues.append(f'{gate} {it.get("id")} note 疑似默认文案（须写明具体判定依据）')
    return issues


def check_review_timeline(proj, ep):
    """检查审查记录时间戳在关键资产生成之后"""
    issues = []
    record_dir = os.path.join(proj, '05_审查', '记录')
    # 找最晚的资产生成时间
    asset_dirs = [
        os.path.join(ep, '资产', '关键帧'),
        os.path.join(ep, '资产', '镜头视频'),
        os.path.join(ep, '资产', '音频'),
    ]
    latest_asset = None
    for d in asset_dirs:
        if os.path.isdir(d):
            for f in os.listdir(d):
                mt = get_file_mtime(os.path.join(d, f))
                if mt and (latest_asset is None or mt > latest_asset):
                    latest_asset = mt

    # 找最晚的审查记录时间。用「最晚审查 vs 最晚资产」而非「最早审查 vs 最晚资产」：
    #   规划闸(G0)/资产闸(G1/G2) 早于后续资产生成属正常多批次流程，用「最早审查」会对任何
    #   多批次项目恒误报；真正可疑的是「最晚资产之后不存在任何审查」（先标记通过后生成/返工未重审）。
    latest_review = None
    if os.path.isdir(record_dir):
        for f in os.listdir(record_dir):
            if f.endswith('.yaml'):
                mt = get_file_mtime(os.path.join(record_dir, f))
                if mt and (latest_review is None or mt > latest_review):
                    latest_review = mt

    if latest_asset and latest_review and latest_review < latest_asset:
        # 最晚审查早于最晚资产 → 最新资产未被其后任何审查覆盖，可能是先标记通过后生成/返工未重审
        # 只 warn 不 fail（C2 内容指纹已对带指纹记录做精确复核）
        issues.append(f'提示: 最晚审查记录({latest_review.strftime("%m-%d %H:%M")})早于最晚资产({latest_asset.strftime("%m-%d %H:%M")})，最新资产未被其后任何审查覆盖，若有返工请确认重新审查')
    return issues


def check_asset_fingerprint(proj, ep):
    """C2：对带 asset_fingerprint 的审查记录，复核被审媒体资产内容是否在审查后被改动（抗 mtime 篡改）。
    强于 check_review_timeline 的 mtime 启发式：touch/复制改不了内容哈希。
    存量旧记录无 asset_fingerprint 字段 → 跳过（向后兼容，仍由 mtime 启发式兜底）。"""
    issues = []
    record_dir = os.path.join(proj, '05_审查', '记录')
    if not os.path.isdir(record_dir):
        return issues
    try:
        from _common import verify_fingerprint
    except Exception:
        return issues
    for f in sorted(os.listdir(record_dir)):
        if not f.endswith('.yaml'):
            continue
        data = load_y(os.path.join(record_dir, f)) or {}
        fp = data.get('asset_fingerprint')
        if not fp or not isinstance(fp, dict):
            continue                      # 存量/无指纹记录（含 {集}_gate.yaml 总记录）→ 跳过
        gate = data.get('gate') or os.path.basename(f)
        changed = verify_fingerprint(fp, base=proj)
        if changed:
            issues.append(f'{gate} 被审资产在审查后被改动（内容指纹不符）：{", ".join(changed[:6])}'
                          + ('…' if len(changed) > 6 else '') + ' → 审查结论失效，须重审该 Gate')
    return issues


def check_quality(proj, ep, run_quality=False):
    """检查 quality_check 无 FAIL"""
    issues = []
    # 查找质检报告
    report_patterns = [
        os.path.join(ep, '质检报告.yaml'),
        os.path.join(ep, 'quality_report.yaml'),
    ]
    report = None
    for p in report_patterns:
        if os.path.exists(p):
            report = p
            break

    if run_quality or not report:
        # 现场运行 quality_check（--output 落盘到集目录，供水印确认与后续复查读取，避免报告缺失死锁）
        print('  运行 quality_check.py...')
        import subprocess
        report_out = os.path.join(ep, '质检报告.yaml')
        r = subprocess.run(
            [sys.executable, os.path.join(TEMPLATE_DIR, 'scripts', 'quality_check.py'),
             proj, '--episode', os.path.basename(ep), '--output', report_out],
            capture_output=True, text=True, timeout=120)
        output = r.stdout + r.stderr
        if 'FAIL 0 项' not in output:
            # 提取 FAIL 项
            import re
            fails = re.findall(r'\[FAIL\].+', output)
            if fails:
                issues.append(f'quality_check 有 {len(fails)} 项 FAIL:')
                for f in fails[:5]:
                    issues.append(f'  - {f.strip()}')
            else:
                issues.append('quality_check 未通过（请检查输出）')
    else:
        # 读取报告
        data = load_y(report) or {}
        if data.get('pass') is False:
            items = data.get('items', {})
            for shot_id, info in items.items():
                for i in info.get('issues', []):
                    issues.append(f'{shot_id}: {i}')
    return issues


def run_quality_script(script_name, proj, ep_name):
    """运行质检脚本，返回 (issues, output)"""
    import subprocess, re
    script_path = os.path.join(TEMPLATE_DIR, 'scripts', script_name)
    if not os.path.exists(script_path):
        return [f'{script_name} 脚本不存在'], ''
    print(f'  运行 {script_name}...')
    r = subprocess.run(
        [sys.executable, script_path, proj, '--episode', ep_name],
        capture_output=True, text=True, timeout=120)
    output = r.stdout + r.stderr
    issues = []
    if r.returncode != 0 and 'FAIL 0 项' not in output:
        fails = re.findall(r'\[FAIL\].+', output)
        if fails:
            issues.append(f'{script_name} 有 {len(fails)} 项 FAIL:')
            for f in fails[:5]:
                issues.append(f'  - {f.strip()}')
        elif r.returncode == 2:
            issues.append(f'{script_name} 未通过（exit {r.returncode}）')
    return issues, output


def check_keyframes_quality(proj, ep, run_quality=False):
    """检查关键帧质检无 FAIL"""
    issues = []
    report = os.path.join(ep, '关键帧质检报告.yaml')
    if run_quality or not os.path.exists(report):
        issues, _ = run_quality_script('check_keyframes.py', proj, os.path.basename(ep))
    else:
        data = load_y(report) or {}
        if data.get('pass') is False:
            for shot_id, info in (data.get('items') or {}).items():
                for i in info.get('issues', []):
                    issues.append(f'{shot_id}: {i}')
    return issues


def check_audio_quality(proj, ep, run_quality=False):
    """检查音频质检无 FAIL"""
    issues = []
    report = os.path.join(ep, '音频质检报告.yaml')
    if run_quality or not os.path.exists(report):
        issues, _ = run_quality_script('check_audio.py', proj, os.path.basename(ep))
    else:
        data = load_y(report) or {}
        if data.get('pass') is False:
            for shot_id, info in (data.get('items') or {}).items():
                for i in info.get('issues', []):
                    issues.append(f'{shot_id}: {i}')
    return issues


def check_av_match_quality(proj, ep, run_quality=False):
    """检查音画匹配专项质检无 FAIL（check_av_match.py：时长偏差/慢放限幅/原生音频禁慢放/拆镜完备/时间轴自洽）"""
    issues = []
    report = os.path.join(ep, '音画匹配报告.yaml')
    if run_quality or not os.path.exists(report):
        issues, _ = run_quality_script('check_av_match.py', proj, os.path.basename(ep))
    else:
        data = load_y(report) or {}
        if data.get('pass') is False:
            for shot_id, info in (data.get('items') or {}).items():
                for i in info.get('issues', []):
                    issues.append(f'{shot_id}: {i}')
    return issues


def check_av_sync(ep):
    """检查音画同步"""
    issues = []
    # 成片
    import glob as _glob
    final_videos = _glob.glob(os.path.join(ep, '成片', '*.mp4'))
    if not final_videos:
        issues.append('成片目录无 mp4 文件')
        return issues
    final = max(final_videos, key=os.path.getmtime)

    # 测量成片时长
    try:
        import subprocess, json
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', final],
            capture_output=True, text=True, timeout=30)
        v_dur = float(json.loads(r.stdout).get('format', {}).get('duration', 0))
    except Exception:
        issues.append('无法测量成片时长')
        return issues

    # 测量旁白总时长（从时间轴）
    timeline_file = os.path.join(ep, '时间轴.yaml')
    if os.path.exists(timeline_file):
        timeline = load_y(timeline_file) or {}
        a_dur = timeline.get('total_duration_s', 0)
        if a_dur > 0:
            diff = abs(v_dur - a_dur)
            if diff > 1.0:
                issues.append(f'音画时长差 {diff:.1f}s（视频 {v_dur:.1f}s / 旁白 {a_dur:.1f}s，容差 1s）')
    return issues



def check_final_record_truth(ep):
    """成片记录真实性：成片记录声明的 fps/duration/resolution 必须与 ffprobe 实测一致
    防止手写成片记录时虚报规格（如声明 fps=30 实际 24）"""
    issues = []
    rec_file = os.path.join(ep, '成片', '成片记录.yaml')
    if not os.path.exists(rec_file):
        return issues  # 无记录不判（check_av_sync 已查成片存在）
    rec = load_y(rec_file) or {}
    versions = rec.get('versions') or []
    if not versions:
        return issues
    latest = versions[-1]
    _f = latest.get('file', '') or ''
    # 兼容两种 file 口径（与 audit R2 对齐）：相对集目录（成片/xxx.mp4，模板注释口径）与相对成片目录（xxx.mp4，本函数原口径）
    _cand = [os.path.join(ep, _f), os.path.join(ep, '成片', _f)]
    fin = next((c for c in _cand if os.path.exists(c)), os.path.join(ep, '成片', _f))
    if not os.path.exists(fin):
        issues.append(f'成片记录指向文件不存在: {latest.get("file")}')
        return issues
    try:
        import subprocess, json
        r = subprocess.run(['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', '-show_streams', fin],
                           capture_output=True, text=True, timeout=30)
        d = json.loads(r.stdout)
        fmt = d.get('format', {})
        real_dur = round(float(fmt.get('duration', 0)), 1)
        real_size_mb = round(int(fmt.get('size', 0)) / 1024 / 1024, 2)
        v = [s for s in d.get('streams', []) if s.get('codec_type') == 'video']
        real_fps = None
        real_res = None
        if v:
            fr = (v[0].get('r_frame_rate') or '').split('/')
            if len(fr) == 2 and float(fr[1]) > 0:
                real_fps = round(float(fr[0]) / float(fr[1]), 1)
            real_res = f"{v[0].get('width')}x{v[0].get('height')}"
        # 比对
        declared_dur = latest.get('duration_s')
        declared_fps = latest.get('fps')
        declared_res = latest.get('resolution')
        declared_size = latest.get('size_mb')
        if declared_dur is not None and abs(float(declared_dur) - real_dur) > 0.5:
            issues.append(f'成片记录 duration_s={declared_dur} 与实测 {real_dur}s 不符（记录不实）')
        if declared_fps is not None and real_fps and abs(float(declared_fps) - real_fps) > 0.5:
            issues.append(f'成片记录 fps={declared_fps} 与实测 {real_fps}fps 不符（记录不实）')
        if declared_res and real_res and declared_res != real_res:
            issues.append(f'成片记录 resolution={declared_res} 与实测 {real_res} 不符（记录不实）')
        if declared_size is not None and real_size_mb and abs(float(declared_size) - real_size_mb) > 1.0:
            issues.append(f'成片记录 size_mb={declared_size} 与实测 {real_size_mb}MB 不符（记录不实）')
    except Exception as e:
        issues.append(f'成片记录实测比对失败: {e}')
    return issues

def check_redlines(proj, ep):
    """检查无红线违规记录。
    B3 定性：本检查是「**记录级**」而非「**探测级**」——只拦截已被 Gate 审查记为 fail 的红线项，
    不独立探测违规。若审查把全部项标 pass，此处无从发现。真正的红线防线是：
    A1（含红线项的 Gate 强制 --reviewer human 用户终审）+ B1/B2（判定依据/水印确认须引用具体证据）。
    本函数作为最后一道「已记录违规未修复」的兜底，不替代人审。"""
    issues = []
    record_dir = os.path.join(proj, '05_审查', '记录')
    if not os.path.isdir(record_dir):
        return issues
    for f in os.listdir(record_dir):
        if not f.endswith('.yaml'):
            continue
        data = load_y(os.path.join(record_dir, f)) or {}
        # 检查 items 中的 fail 项是否涉及红线
        for item in data.get('items', []):
            if item.get('result') == 'fail':
                check_text = (item.get('check') or '') + (item.get('note') or '')
                if any(r in check_text for r in ['R1', 'R2', 'R3', 'R4', 'R5', 'R6', '水印', '品牌', 'logo', '违规']):
                    issues.append(f'红线违规未修复: {item.get("id")} - {item.get("check", "")[:60]}')
    return issues


def main():
    ap = argparse.ArgumentParser(description='交付前强制检查（防止跳过审查就交付）')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名')
    ap.add_argument('--run-quality', action='store_true', help='现场运行三类质检（关键帧+音频+视频）')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1
    ep_name = os.path.basename(ep)

    print(f'=== 交付前强制检查: {ep_name} ===')
    print()

    all_issues = []
    checks = [
        ('时间轴完整性', lambda: check_timeline(ep)),
        ('Gate 审查记录', lambda: check_gates(proj, ep)),
        ('审查时间戳', lambda: check_review_timeline(proj, ep)),
        ('审查后资产指纹', lambda: check_asset_fingerprint(proj, ep)),
        ('关键帧质检', lambda: check_keyframes_quality(proj, ep, run_quality=args.run_quality)),
        ('音频质检', lambda: check_audio_quality(proj, ep, run_quality=args.run_quality)),
        ('视频质检', lambda: check_quality(proj, ep, run_quality=args.run_quality)),
        ('音画匹配专项', lambda: check_av_match_quality(proj, ep, run_quality=args.run_quality)),
        ('音画同步', lambda: check_av_sync(ep)),
        ('成片记录真实性', lambda: check_final_record_truth(ep)),
        ('红线违规', lambda: check_redlines(proj, ep)),
    ]

    for name, check_fn in checks:
        print(f'[{name}]')
        try:
            issues = check_fn()
        except Exception as e:
            issues = [f'检查异常: {e}']
        if issues:
            for i in issues:
                print(f'  ❌ {i}')
                all_issues.append(f'[{name}] {i}')
        else:
            print(f'  ✅ 通过')
        print()

    print(f'=== 检查结果: {len(all_issues)} 项问题 ===')
    if all_issues:
        print('❌ 交付前检查未通过，请修复以上问题后再交付')
        print('   常见修复路径:')
        print('   - 时间轴缺失 → python scripts/build_timeline.py <项目>')
        print('   - 视频未适配 → python scripts/adjust_video_duration.py <项目>')
        print('   - Gate未通过 → python scripts/run_gate.py <项目> --gate GX')
        print('   - 关键帧质检FAIL → python scripts/check_keyframes.py <项目> 查看详情后返工')
        print('   - 音频质检FAIL → python scripts/check_audio.py <项目> 查看详情后返工')
        print('   - 视频质检FAIL → python scripts/quality_check.py <项目> 查看详情后返工')
        print('   - 音画匹配FAIL → python scripts/check_av_match.py <项目> 查看时长偏差/慢放超限/原生音频后返工（必要时回 build_timeline 拆镜）')
        print('   - 音画不同步 → 检查时间轴与旁白是否完整')
        return 2
    print('✅ 交付前检查全部通过，可以交付')
    return 0


if __name__ == '__main__':
    sys.exit(main())
