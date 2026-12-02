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
  --run-quality: 现场运行关键帧、音频、视频和音画匹配四类质检
"""
import os, sys, argparse, datetime, glob
from pathlib import Path

TEMPLATE_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, TEMPLATE_DIR)
sys.path.insert(0, os.path.join(TEMPLATE_DIR, 'scripts'))
from _common import load_y, find_episode_dir  # noqa: E402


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


DELIVERY_GATES = ('G0', 'G1', 'G2', 'G3', 'G4', 'G5')


def resolve_review_path(project, reference):
    """新引用相对项目根；旧记录可能使用运行目录相对路径或迁移前的记录目录。"""
    path = Path(reference.replace('\\', '/'))
    parts = path.parts
    for index in range(len(parts) - 1):
        if parts[index:index + 2] == ('05_审查', '记录'):
            in_project = project.joinpath(*parts[index:])
            if in_project.is_file() or not path.is_file():
                return in_project
            break
    if path.is_absolute():
        return path
    local = project / path
    return local if local.is_file() or not path.is_file() else path.resolve()


def load_reviews(proj, ep):
    """返回本集每个交付 Gate 的状态、有效归属的判定表以及读取问题。"""
    project = Path(proj).resolve()
    episode = Path(ep).name
    directory = project / '05_审查' / '记录'
    status = load_y(Path(ep) / '状态.yaml', missing_ok=True).get('gates') or {}
    summary_path = directory / f'{episode}_gate.yaml'
    active = {}
    issues = []
    summary = None
    for gate in DELIVERY_GATES:
        state = status.get(gate) or {}
        current = state.get('active_records') if isinstance(state, dict) else None
        refs = (state.get('records') or []) if isinstance(state, dict) else []
        if isinstance(current, dict):
            refs = list(current.values())
        if not isinstance(refs, list):
            issues.append(f'{gate} 登记的审查记录列表格式无效')
            refs = []
        default = directory / f'{episode}_{gate}.yaml'
        paths = []
        for reference in refs:
            if not isinstance(reference, str) or not reference.strip():
                issues.append(f'{gate} 登记的审查记录路径无效')
                continue
            path = resolve_review_path(project, reference)
            if path not in paths:
                paths.append(path)
        if not refs and default.exists():
            paths.append(default)
        rows = []
        for path in paths:
            if not path.is_file():
                issues.append(f'{gate} 已登记的判定表不存在: {path}')
                continue
            record = load_y(path)
            if not isinstance(record, dict) or not record:
                issues.append(f'{gate} 判定表为空或格式无效: {path}')
                continue
            # 旧式标准文件可按固定文件名识别；自定义文件须有独立集号和 Gate。
            standard = path == default
            if (record.get('episode', episode if standard else None) != episode
                    or record.get('gate', gate if standard else None) != gate):
                issues.append(f'{gate} 判定表所属集或 Gate 与 {episode}/{gate} 不符: {path}')
                continue
            if not isinstance(record.get('items'), list) or not record['items']:
                issues.append(f'{gate} 判定表缺少逐项审查记录: {path}')
                continue
            rows.append(record)
        if not refs and not paths and summary_path.is_file():
            if summary is None:
                summary = load_y(summary_path)
            if isinstance(summary, dict) and summary.get('episode', episode) == episode:
                # 历史汇总按时间顺序追加。同一 Gate 和对象只取最后一次的判定。
                for row in summary.get('records', []):
                    if isinstance(row, dict) and row.get('gate') == gate and row.get('episode', episode) == episode:
                        rows.append(row)
                if not rows and summary.get('gate') == gate:
                    rows.append(summary)
        if not rows:
            issues.append(f'{gate} 无本集的有效审查记录')
        if current is None or not paths:
            # 旧记录没有 active_records，按签核时间及原登记顺序归并；未填表仍交回检查。
            latest = {}
            for row in sorted(rows, key=lambda r: str(r.get('review_time') or '9999')):
                scope = row.get('asset_key') or row.get('asset')
                if scope:
                    latest.pop(None, None)
                elif row.get('review_completed') is True:
                    latest.clear()
                latest[scope] = row
            rows = list(latest.values())
        active[gate] = rows
    return status, active, issues


def check_gates(proj, ep, reviews=None):
    """核对本集 G0–G5 的状态、签核和逐项判定；G6 在发布前执行。"""
    status, active, read_issues = reviews if reviews is not None else load_reviews(proj, ep)
    issues = list(read_issues)
    for gate, rows in active.items():
        state = status.get(gate)
        verdict = state.get('status') if isinstance(state, dict) else state
        if verdict not in ('通过', '已通过'):
            issues.append(f'{gate} 状态非通过（当前: {verdict or "未执行"}）')
        if rows and not any(not row.get('asset') for row in rows):
            issues.append(f'{gate} 仅有单资产审查，仍须整批签核')
        for rec in rows:
            if rec.get('review_completed') is not True:
                issues.append(f'{gate} 未完成审查（review_completed 须为 true）')
            for field in ('review_time', 'reviewer', 'review_note'):
                if not str(rec.get(field) or '').strip():
                    issues.append(f'{gate} 缺少签核字段 {field}')
            items = rec.get('items')
            if not items:
                # 旧汇总只按本 Gate 的有效通过条目及证据认定，不能拿整集的签核代替。
                notes = rec.get('notes')
                has_notes = isinstance(notes, list) and bool(notes) and all(isinstance(v, str) and v.strip() for v in notes)
                if rec.get('verdict') not in ('通过', '已通过') or rec.get('fail_items') or not has_notes:
                    issues.append(f'{gate} 缺少通过的逐项判定或有效的汇总证据')
            for item in items or []:
                note = str(item.get('note') or '').strip()
                if item.get('result') != 'pass' or len(note) < 8 or note.lower() in ('自动化审查通过', '自动审查通过'):
                    issues.append(f'{gate} {item.get("id")} 缺少通过判定或具体依据')
                if item.get('require_human'):
                    reviewer = str(rec.get('review_type') or rec.get('reviewer') or '').lower()
                    if reviewer in ('agent', 'ai') or str(rec.get('reviewer')).lower() in ('agent', 'ai'):
                        issues.append(f'{gate} {item.get("id")} 须由用户终审')
    return issues


def check_review_timeline(proj, ep, reviews=None):
    """逐 Gate 比较本集被审媒体与本关签核时间，其他关卡新开表不会刷新时序。"""
    from _common import FINGERPRINT_MEDIA_EXTS
    from run_gate import find_rules_file, collect_target_media, matching_assets

    _, active, _ = reviews if reviews is not None else load_reviews(proj, ep)
    rules_path = find_rules_file(proj)
    if not rules_path:
        return ['未找到本集 Gate 审查规则']
    rules = load_y(rules_path).get('gates') or {}
    issues = []
    for gate, rows in active.items():
        targets = collect_target_media(proj, Path(ep).name, rules.get(gate) or {})
        for record in rows:
            if record.get('review_completed') is not True or not record.get('review_time'):
                continue  # 缺少签核由 check_gates 报告。
            try:
                signed = int(datetime.datetime.fromisoformat(str(record['review_time'])).timestamp())
            except ValueError:
                issues.append(f'{gate} 已完成审查的 review_time 格式无效')
                continue
            asset = record.get('asset_key') or record.get('asset')
            files = matching_assets(proj, Path(ep).name, asset, targets) if asset else targets
            media = [f for f in files if f.lower().endswith(FINGERPRINT_MEDIA_EXTS)
                     and '_watermark_check' not in Path(f).parts]
            if record.get('review_scope') == 'batch':
                checked = record.get('asset_fingerprint') or {}
                for path in media:
                    if os.path.relpath(path, proj).replace(os.sep, '/') not in checked:
                        issues.append(f'{gate} 新增媒体未经整批签核: {os.path.basename(path)}')
            for path in media:
                if int(os.path.getmtime(path)) > signed:
                    issues.append(f'{gate} 审查时间早于 {os.path.basename(path)} 最后修改时间，请核对是否需要重审')
    return issues


def check_asset_fingerprint(proj, ep, reviews=None):
    """旧单资产记录可能存有整个目录的指纹，只复核真正签核的文件。"""
    from _common import verify_fingerprint
    from run_gate import matching_assets

    _, active, _ = reviews if reviews is not None else load_reviews(proj, ep)
    issues = []
    for gate, rows in active.items():
        for rec in rows:
            fp = rec.get('asset_fingerprint') or {}
            asset = rec.get('asset_key') or rec.get('asset')
            if asset and fp:
                paths = {os.path.join(proj, key): key for key in fp}
                selected = matching_assets(proj, Path(ep).name, asset, paths)
                if len(selected) != 1:
                    issues.append(f'{gate} 单资产记录缺少 {asset} 的明确指纹')
                    continue
                key = paths[selected[0]]
                fp = {key: fp[key]}
            changed = verify_fingerprint(fp, base=proj)
            if changed:
                issues.append(f'{gate} 被审资产在审查后被改动（内容指纹不符）：{", ".join(changed)} → 须重审该 Gate')
    return issues


def cached_quality_issues(path):
    """报告中的 pass 是整集结论，单镜 issues 仅用于解释失败原因。"""
    data = load_y(path)
    label = os.path.basename(path)
    if not isinstance(data, dict) or not isinstance(data.get('pass'), bool):
        return [f'{label} 缺少有效的整集质检结论，请重新质检']
    if data.get('shot_filter'):
        return [f'{label} 仅检查镜头 {data["shot_filter"]}，请移除 --shot 重新运行整集质检']
    if data['pass'] is True:
        return []
    issues = [f'{label} 整体质检未通过']
    if data.get('watermark_confirmed') is False:
        issues.append('当前受检视频的水印尚未确认')
    issues.extend(data.get('watermark_errors') or [])
    for sid, info in (data.get('items') or {}).items():
        issues.extend(f'{sid}: {reason}' for reason in info.get('issues') or [])
    return issues


def run_quality_script(script_name, proj, ep_name, *args):
    """运行质检并按退出码判断完成情况；输出用于解释失败原因。"""
    import subprocess
    script_path = os.path.join(TEMPLATE_DIR, 'scripts', script_name)
    if not os.path.isfile(script_path):
        return [f'{script_name} 脚本不存在'], ''
    print(f'  运行 {script_name}...')
    try:
        result = subprocess.run(
            [sys.executable, script_path, proj, '--episode', ep_name, *args],
            capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f'{script_name} 无法完成质检：{exc}'], ''
    output = result.stdout + result.stderr
    if result.returncode == 0:
        return [], output
    details = [line.strip() for line in output.splitlines()
               if any(tag in line for tag in ('[FAIL]', '[错误]', '[引导]'))]
    return [f'{script_name} 未通过（exit {result.returncode}）', *details[:5]], output


def check_quality(proj, ep, run_quality=False):
    report = os.path.join(ep, '质检报告.yaml')
    if not run_quality:
        for candidate in (report, os.path.join(ep, 'quality_report.yaml')):
            if os.path.isfile(candidate):
                return cached_quality_issues(candidate)
    # 保存本集报告，供水印确认和后续复查使用。
    issues, _ = run_quality_script('quality_check.py', proj, os.path.basename(ep), '--output', report)
    return issues


def check_keyframes_quality(proj, ep, run_quality=False):
    report = os.path.join(ep, '关键帧质检报告.yaml')
    if not run_quality and os.path.isfile(report):
        return cached_quality_issues(report)
    return run_quality_script('check_keyframes.py', proj, os.path.basename(ep))[0]


def check_audio_quality(proj, ep, run_quality=False):
    report = os.path.join(ep, '音频质检报告.yaml')
    if not run_quality and os.path.isfile(report):
        return cached_quality_issues(report)
    return run_quality_script('check_audio.py', proj, os.path.basename(ep))[0]


def check_av_match_quality(proj, ep, run_quality=False):
    report = os.path.join(ep, '音画匹配报告.yaml')
    if not run_quality and os.path.isfile(report):
        return cached_quality_issues(report)
    return run_quality_script('check_av_match.py', proj, os.path.basename(ep))[0]


def delivery_version(ep):
    """选择本集交付文件和对应的版本字段。仅无登记的单文件旧项目可直接查音画。"""
    folder = Path(ep) / '成片'
    record_path = folder / '成片记录.yaml'
    if not record_path.exists():
        files = [file for file in folder.glob('*.mp4') if file.is_file()]
        if len(files) == 1:
            return files[0], None
        if files:
            raise ValueError('成片目录有多个 MP4，请在成片记录中登记 latest_version 和版本文件')
        raise ValueError('成片目录无已登记或可用的 MP4 文件')

    record = load_y(record_path)
    if not isinstance(record, dict) or not isinstance(record.get('versions'), list):
        raise ValueError('成片记录缺少有效的 versions 列表')
    versions = record['versions']
    if not versions or not all(isinstance(v, dict) for v in versions):
        raise ValueError('成片记录无可用版本条目')
    latest = record.get('latest_version')
    if latest is not None:
        rows = [v for v in versions if v.get('version') == latest]
        if not rows:
            raise ValueError(f'成片记录 latest_version={latest!r} 没有对应版本')
    else:
        # 与 audit_project 的旧记录口径一致：先取“当前版本”，未标记时取末条。
        rows = [v for v in versions if v.get('status') == '当前版本'] or versions[-1:]
    if len(rows) != 1:
        raise ValueError('成片记录的当前版本不唯一，请核对版本登记')
    row = rows[0]
    name = row.get('file')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('当前版本缺少成片文件路径 file')
    path = Path(name.replace('\\', '/'))
    if path.is_absolute():
        selected = path
    elif path.parts and path.parts[0] == '成片':
        selected = Path(ep) / path
    else:
        selected = folder / path
    if folder.resolve() not in selected.resolve().parents:
        raise ValueError(f'登记文件不属于本集成片目录：{name}')
    if not selected.is_file():
        raise ValueError(f'成片记录指向文件不存在：{name}')
    return selected, row


def check_av_sync(ep, selected=None):
    """将当前交付文件的实测时长与本集时间轴比较。"""
    issues = []
    try:
        final, _ = selected or delivery_version(ep)
    except (OSError, ValueError) as exc:
        return [str(exc)]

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



def check_final_record_truth(ep, selected=None):
    """当前交付文件实测规格须与同一版本的登记值一致。"""
    issues = []
    try:
        fin, latest = selected or delivery_version(ep)
    except (OSError, ValueError) as exc:
        return [str(exc)]
    if latest is None:
        return []  # 无成片记录的单文件旧项目可检查时长，没有可比较的声明值。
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

def check_redlines(proj, ep, reviews=None):
    """仅核对本集交付 Gate 已登记、仍未通过的红线项。"""
    _, active, _ = reviews if reviews is not None else load_reviews(proj, ep)
    issues = []
    for gate, rows in active.items():
        for rec in rows:
            for item in rec.get('items', []):
                if item.get('result') != 'fail':
                    continue
                text = (item.get('check') or '') + (item.get('note') or '')
                if item.get('require_human') or any(r in text for r in ['R1', 'R2', 'R3', 'R4', 'R5', 'R6', '水印', '品牌', 'logo', '违规']):
                    issues.append(f'{gate} 红线违规未修复: {item.get("id")} - {item.get("check", "")[:60]}')
    return issues


def main():
    ap = argparse.ArgumentParser(description='交付前强制检查（防止跳过审查就交付）')
    ap.add_argument('project', help='项目路径')
    ap.add_argument('--episode', default=None, help='集名')
    ap.add_argument('--run-quality', action='store_true', help='现场运行四类质检（关键帧、音频、视频、音画匹配）')
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    ep = find_episode_dir(proj, args.episode)
    if not ep:
        print('[错误] 未找到集目录'); return 1
    ep_name = os.path.basename(ep)

    print(f'=== 交付前强制检查: {ep_name} ===')
    print()

    try:
        reviews = load_reviews(proj, ep)
    except Exception as exc:
        print(f'[错误] {ep_name} 的审查资料读取失败: {exc}')
        return 2
    all_issues = []
    try:
        selected = delivery_version(ep)
    except Exception as exc:
        final_checks = [('成片版本', lambda issue=str(exc): [issue])]
    else:
        final_checks = [
            ('音画同步', lambda: check_av_sync(ep, selected)),
            ('成片记录真实性', lambda: check_final_record_truth(ep, selected)),
        ]
    checks = [
        ('时间轴完整性', lambda: check_timeline(ep)),
        ('Gate 审查记录', lambda: check_gates(proj, ep, reviews)),
        ('审查时间戳', lambda: check_review_timeline(proj, ep, reviews)),
        ('审查后资产指纹', lambda: check_asset_fingerprint(proj, ep, reviews)),
        ('关键帧质检', lambda: check_keyframes_quality(proj, ep, run_quality=args.run_quality)),
        ('音频质检', lambda: check_audio_quality(proj, ep, run_quality=args.run_quality)),
        ('视频质检', lambda: check_quality(proj, ep, run_quality=args.run_quality)),
        ('音画匹配专项', lambda: check_av_match_quality(proj, ep, run_quality=args.run_quality)),
        *final_checks,
        ('红线违规', lambda: check_redlines(proj, ep, reviews)),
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
