"""按素材版本、实际声画流与源区间保存审查。本模块不执行媒体检测。"""
from . import project, stages, storage


def actor_allowed(run, actor):
    return actor in ('human', 'ai') and (run['mode'] == actor or (
        run['mode'] == 'collaborative' and bool(run.get(actor + '_work'))))


def verify_source(root, episode, asset):
    from . import media
    path = media._source(root, episode, asset['path'])
    if not path.is_file() or path.stat().st_size != asset['size_bytes'] or media._digest(path) != asset['sha256']:
        raise ValueError(f"请放回与登记摘要相符的素材 {asset['id']} {asset['version']}")


def stream_for(asset, role):
    candidates = ('video', 'image') if role == 'picture' else ('audio',)
    for stream in candidates:
        if stream in asset['streams']:
            return stream
    raise ValueError(f"{asset['id']} {asset['version']} 没有所选声画流")


def bounds(asset, stream, start=None, end=None, *, still_display=False):
    if stream not in asset['streams'] or (start is None) != (end is None):
        raise ValueError('请核对实际声画流，并成对填写源入点和出点')
    if stream == 'image':
        if start is not None and (not still_display or start != 0 or end <= 0):
            raise ValueError('静帧审查覆盖整张图，显示时长从零开始')
        return 0, 1
    limit = asset.get('streams_ms', {}).get(stream, asset.get('duration_ms'))
    if not limit:
        raise ValueError('此素材缺少可核对的声画流时长')
    if start is None:
        return 0, limit
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= limit:
        raise ValueError(f'{stream} 的源区间超出登记时长 {limit} ms')
    return start, end


def coverage(reviews, asset, stream, start=None, end=None):
    """区间左闭右开，重审只替代自身覆盖部分。没有同资产审查历史的旧项目沿用原流程。"""
    history = [r for r in reviews if r['asset'] == asset['id']]
    if not history:
        return []
    start, end = bounds(asset, stream, start, end, still_display=True)
    intervals = [(start, end, 'pending', '')]
    for row in history:
        if row['version'] != asset['version'] or row['stream'] != stream:
            continue
        if row['sha256'] != asset['sha256']:
            raise ValueError('素材审查记录与登记原件的摘要不符')
        left, right = bounds(asset, stream, row.get('source_in_ms'), row.get('source_out_ms'))
        updated = []
        for a, b, verdict, identifier in intervals:
            if b <= left or right <= a:
                updated.append((a, b, verdict, identifier))
                continue
            if a < left:
                updated.append((a, left, verdict, identifier))
            updated.append((max(a, left), min(b, right), row['verdict'], row['id']))
            if right < b:
                updated.append((right, b, verdict, identifier))
        intervals = updated
    return [(a, b, verdict, identifier) for a, b, verdict, identifier in intervals if verdict != 'usable']


def require_usable(reviews, asset, stream, start=None, end=None):
    problems = coverage(reviews, asset, stream, start, end)
    if problems:
        a, b, verdict, _ = problems[0]
        raise ValueError(f"{asset['id']} {asset['version']} 的 {stream} 区间 {a}–{b} ms 素材审查为 {verdict}，请先核对")


def _scope(source, stream):
    if source.get('cue') and (stream == 'audio' or not source.get('shot')):
        return 'cue', source['cue']
    return 'shot', source.get('shot')


def validate_history(rows, assets, runs):
    seen = {}
    for row in rows:
        key = (row['asset'], row['version'])
        run = runs.get(row['run_id'])
        if row['id'] in seen or key not in assets or row['sha256'] != assets[key]['sha256']:
            raise ValueError('素材审查编号重复，或登记版本与原件摘要不符')
        if 'resolves' in row:
            old = seen.get(row['resolves'])
            if old:
                original = assets[(old['asset'], old['version'])]
                if any(field in original and assets[key].get(field) != original[field] for field in ('shot', 'cue')):
                    raise ValueError('补摄成品须对应原待办的镜头或声音事件')
            if (not old or old['verdict'] != 'retake' or row['verdict'] != 'usable' or old['stream'] != row['stream']
                    or (old['asset'], old['version']) == key):
                raise ValueError('完成补摄须关联较早的待补录记录，并实际核对另一素材版本的同种流')
        seen[row['id']] = row
        agreements = ([run] + [r['previous'] for r in run.get('revisions', [])]) if run else []
        kind, obj = _scope(assets[key], row['stream'])
        delegated = row.get('decision_ref')
        if (not run or run['stage'] != '05' or not run.get('user_reply')
                or not stages.decision_matches(run, kind, obj, row['decided_by'], delegated)
                or not any(actor_allowed(a, row['reviewer']) and (delegated or a['final_decider'] == row['decided_by'])
                           for a in agreements)):
            raise ValueError('素材审查的轮次、审查者或定稿人与当时分工不符')
        bounds(assets[key], row['stream'], row.get('source_in_ms'), row.get('source_out_ms'))
        if row['verdict'] == 'retake' and not row.get('follow_up', '').strip():
            raise ValueError('待补拍或补录的审查须说明待做事项')


def review(root, episode, run, note_id, asset, version, stream, sha256, reviewer, decided_by,
           verdict, evidence, *, start=None, end=None, follow_up=None, resolves=None):
    from . import media
    with project.project_lock(root):
        agreement = media._run(root, episode, run, '05')
        if not actor_allowed(agreement, reviewer):
            raise ValueError('审查人不在本轮已授权的工作分工内')
        ledger = media._ledger(root, episode)
        assets, _ = media._indexes(root, episode, ledger)
        source = assets.get((asset, version))
        if not source or source['sha256'] != sha256:
            raise ValueError('请明确本集已登记的素材版本与原件摘要')
        kind, obj = _scope(source, stream)
        if decided_by != stages.decider_for(agreement, kind, obj):
            raise ValueError('素材审查应由本轮该镜头或声音约定的定稿人确认')
        if verdict == 'usable':
            stages.require_review_clear(project.open_record(root, episode), sha256)
        entry = dict(id=note_id, asset=asset, version=version, sha256=sha256, stream=stream, run_id=run,
                     reviewer=reviewer, decided_by=decided_by, verdict=verdict, evidence=evidence,
                     **stages.decision_fields(agreement, kind, obj))
        if start is not None or end is not None:
            entry.update(source_in_ms=start, source_out_ms=end)
        if follow_up is not None:
            entry['follow_up'] = follow_up
        if resolves is not None:
            entry['resolves'] = resolves
        rows = ledger.setdefault('reviews', [])
        old = next((r for r in rows if r['id'] == note_id), None)
        if old == entry:
            return old
        if old:
            raise ValueError('该审查编号已登记其他内容；复核请另用编号')
        if verdict != 'pending':
            verify_source(root, episode, source)
            if stream in ('video', 'audio') and stream not in source.get('streams_ms', {}):
                observed = media._probe(media._source(root, episode, source['path']))
                if stream not in observed.get('streams_ms', {}):
                    raise ValueError('原件的所审流无可验证时长')
                source.setdefault('streams_ms', {}).update(observed['streams_ms'])
        rows.append(entry)
        storage.validate_data(ledger, 'media.json')
        validate_history(rows, assets, {r['run_id']: r for r in project.open_record(root, episode)['stage_runs']})
        media._save(root, episode, '素材索引.yaml', ledger)
        return entry


def add_commands(materials, notes, leaf):
    parser = leaf(materials, 'review', '记录一条素材版本的画面或声音审查', episodes='required')
    for name in ('id', 'asset', 'version', 'sha256', 'run', 'evidence'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--stream', choices=('video', 'audio', 'image'), required=True)
    parser.add_argument('--verdict', choices=('usable', 'reject', 'retake', 'pending'), required=True)
    for name in ('reviewer', 'decided-by'):
        parser.add_argument('--' + name, choices=('human', 'ai'), required=True)
    parser.add_argument('--follow-up', help='补拍、补录或复核事项')
    parser.add_argument('--resolves', help='本可用替代版本实际完成的待补拍／补录审查编号')
    query = leaf(materials, 'reviews', '查看按版本和源区间登记的素材证据与待办', episodes='required')
    query.add_argument('--asset')
    query.add_argument('--version')
    select = materials.choices['select']
    for obj in (parser, select):
        obj.add_argument('--in-ms', type=int)
        obj.add_argument('--out-ms', type=int)
    take = leaf(notes, 'take', '从本集现场工单登记镜次与选段原话', episodes='required')
    for name in ('id', 'sheet', 'shot', 'take', 'asset', 'version', 'sha256', 'comment', 'run'):
        take.add_argument('--' + name, required=True)
    take.add_argument('--role', choices=('picture', 'sound'), required=True)
    take.add_argument('--actor', choices=('human', 'ai'), required=True)
    for name in ('in-ms', 'out-ms'):
        take.add_argument('--' + name, required=True, type=int)
    for name in ('sync-asset', 'sync-version', 'sync-sha256'):
        take.add_argument('--' + name)
    take.add_argument('--sync-offset-ms', type=int, help='外录音源位置＝画面源位置＋此偏移')
    merge = leaf(notes, 'merge-take', '按阶段 06 约定采用现场镜次和同步选段', episodes='required')
    for name in ('id', 'run'):
        merge.add_argument('--' + name, required=True)
    merge.add_argument('--decided-by', choices=('human', 'ai'), required=True)


def dispatch(args):
    from . import media, takes
    if args.command == 'media' and args.action == 'reviews':
        source = media._ledger(args.project, args.episode)
        media._indexes(args.project, args.episode, source)
        return {'reviews': [r for r in source.get('reviews', [])
                            if (not args.asset or args.asset == r['asset']) and
                               (not args.version or args.version == r['version'])]}
    if args.command == 'media' and args.action == 'review':
        return review(args.project, args.episode, args.run, args.id, args.asset, args.version, args.stream,
                      args.sha256, args.reviewer, args.decided_by, args.verdict, args.evidence,
                      start=args.in_ms, end=args.out_ms, follow_up=args.follow_up, resolves=args.resolves)
    if args.command == 'media' and args.action == 'select':
        return media.select(args.project, args.episode, args.run, args.role, args.object, args.asset,
                            args.version, args.decided_by, start=args.in_ms, end=args.out_ms)
    if args.action == 'merge-take':
        return takes.apply(args.project, args.episode, args.id, args.run, args.decided_by)
    parts = [args.sync_asset, args.sync_version, args.sync_sha256, args.sync_offset_ms]
    if any(p is not None for p in parts) and not all(p is not None for p in parts):
        raise ValueError('外录同步须提供完整声音版本、摘要及偏移')
    sync = dict(zip(('asset', 'version', 'sha256', 'offset_ms'), parts)) if parts[0] is not None else None
    return takes.add(args.project, args.episode, args.run, args.actor, args.sheet, args.id, args.shot,
                     args.take, args.role, args.asset, args.version, args.sha256, args.in_ms, args.out_ms,
                     args.comment, sync=sync)
