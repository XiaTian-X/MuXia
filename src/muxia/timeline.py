"""按分镜跟踪缺件，从已选版本预览剪辑，按显式关系联动时码。"""
from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import hashlib

from . import asset_review, media, project, stages, storage, subtitles, views


def production_run(record):
    return next((r for r in reversed(record['stage_runs']) if r['stage'] == '05'
                 and r.get('user_reply') and r.get('final_decider')
                 and not r.get('missing_fields') and not r.get('continued_as')), None)


def _key(row):
    return row['asset'], row['version']


def _anchor(cue):
    return cue.get('start', {}).get('shot') or cue.get('span', {}).get('from_shot')


def _native(cue, choices):
    """单镜原声须明确选中同一版画面和声音。跨镜事件仍须单独选声。"""
    if cue.get('owner') != 'video' or 'span' in cue:
        return None
    picture = choices.get(('picture', _anchor(cue)))
    sound = choices.get(('sound', _anchor(cue)))
    return sound if picture and sound and _key(picture) == _key(sound) else None


def missing(episode, run, board, assets, choices, reviews, offline, issues):
    """有选条只查所选版本。没有选条时，任何同对象的可用候选都算已交。"""
    follow = {r['id']: r.get('follow_up') for r in reviews}
    objects = [('shot', s, s['picture']['method']) for s in board['shots']]
    objects += [('cue', c, c['source']) for c in board.get('sound_cues', [])]
    for kind, obj, method in objects:
        name = obj['id']
        role = 'picture' if kind == 'shot' else 'sound'
        selected = choices.get((role, name))
        candidates = [key for key, a in assets.items() if a.get(kind) == name]
        if kind == 'cue' and obj.get('owner') == 'video' and (shot := _anchor(obj)):
            selected = selected or _native(obj, choices)
            candidates += [key for key, a in assets.items() if a.get('shot') == shot and 'video' in a['streams']]
            if picture := choices.get(('picture', shot)):
                candidates.append(_key(picture))
        if selected:
            candidates = [_key(selected)]
        failures, received = [], []
        for key in dict.fromkeys(candidates):
            asset = assets[key]
            item = {'asset': key[0], 'version': key[1], 'path': asset['path']}
            try:
                stream = asset_review.stream_for(asset, role)
            except ValueError as exc:
                failures.append(dict(item, state='stream', reason=str(exc)))
                continue
            if key in offline:
                failures.append(dict(item, state='offline', reason='已登记，请接回原盘或核对文件版本'))
                continue
            if key in issues:
                failures.append(dict(item, state='review', reason='、'.join(issues[key])))
                continue
            interval = selected or {}
            try:
                problems = asset_review.coverage(reviews, asset, stream, interval.get('source_in_ms'),
                                                 interval.get('source_out_ms'))
            except ValueError as exc:
                failures.append(dict(item, state='review', reason=str(exc)))
                continue
            if problems and not selected:
                a, b = asset_review.bounds(asset, stream)
                if sum(y - x for x, y, _, _ in problems) < b - a:
                    problems = []  # 已有可用区间，其他区间的补录意见仍由逐版检查列出。
            if problems:
                reasons = [follow.get(rid) or f'{stream} {a}–{b} ms 待核（{verdict}）'
                           for a, b, verdict, rid in problems]
                failures.append(dict(item, state='review', reason='、'.join(reasons)))
                continue
            if kind == 'shot' and (sync := interval.get('sync')):
                audio = assets[_key(sync)]
                a, b = (interval[k] + sync['offset_ms'] for k in ('source_in_ms', 'source_out_ms'))
                if _key(sync) in offline:
                    failures.append(dict(item, state='offline', reason='已选画面的外录待放回', path=audio['path']))
                    continue
                bad = asset_review.coverage(reviews, audio, 'audio', a, b)
                if bad or _key(sync) in issues:
                    failures.append(dict(item, state='review', reason='外录待核或补录，详见对应声音版本'))
                    continue
            if selected:
                break
            received.append(item)
        else:
            ref = stages.decision_fields(run, kind, name)
            owner = run['decisions'][ref['decision_ref'] - 1]['owner'] if ref else run['mode']
            state = failures[0]['state'] if failures else 'missing'
            reason = '；'.join(f"{f['asset']} {f['version']} {f['reason']}" for f in failures)
            if received:
                state, reason = 'unselected', '已交素材，待明确选条和区间'
            yield {'episode': episode, 'task': name, 'kind': kind, 'method': method, 'run_id': run['run_id'],
                   'owner': owner, 'final_decider': stages.decider_for(run, kind, name), **ref,
                   'state': state, 'candidates': received + failures,
                   'reason': reason or f'{method} 尚未交付对应的{"画面" if kind == "shot" else "声音"}素材'}


def _end(row):
    return row['timeline_ms'] + row['source_out_ms'] - row['source_in_ms']


def _problem(pending, name, reason):
    pending.append({'task': name, 'reason': reason})


def _draft(board, assets, choices, pending):
    placements, pictures = [], {}

    def add(pick, name, role, pos, timing, *, duration=None, sync_to=None):
        asset = assets[_key(pick)]
        stream = asset_review.stream_for(asset, role)
        a = pick.get('source_in_ms', 0)
        limit = pick.get('source_out_ms')
        if limit is None and stream != 'image':
            limit = asset.get('streams_ms', {}).get(stream)
        b = a + duration if duration is not None else limit
        if b is None or b <= a:
            _problem(pending, name, '请明确选段或显示时长')
            return
        if limit is not None and b > limit:
            _problem(pending, name, f'所选区间时长不足，需要 {b-a} ms，可用 {limit-a} ms')
            return
        picture = role == 'picture'
        identifier = ('V' if picture else 'A') + str(len(placements) + 1)
        row = dict(id=identifier, asset=pick['asset'], version=pick['version'], stream=stream,
                   track='V' if picture else identifier, timeline_ms=pos, source_in_ms=a, source_out_ms=b,
                   timing=timing)
        if sync_to:
            row['sync_to'] = sync_to
        else:
            row.update(selection=role, object=name)
        placements.append(row)
        return row

    pos, previous = 0, None
    for shot in board['shots']:  # 叙事顺序，忽略 shoot_order。
        name = shot['id']
        pick = choices.get(('picture', name))
        planned = round(shot['planned_duration_s'] * 1000) if 'planned_duration_s' in shot else None
        pic = None
        if not pick:
            _problem(pending, name, '待选画面版本')
        elif pos is None:
            _problem(pending, name, '前镜时长未定，无法确定起点')
        else:
            timing = {'after': previous} if previous else {'fixed': True}
            duration = pick['source_out_ms'] - pick['source_in_ms'] if 'source_out_ms' in pick else planned
            if planned and duration < planned:
                _problem(pending, name, f'明确选段 {duration} ms 短于分镜计划 {planned} ms，请核对')
            pic = add(pick, name, 'picture', pos, timing, duration=duration)
        if not pic:
            pos = pos + planned if pos is not None and planned else None
            continue
        pictures[name] = pic
        previous, pos = pic['id'], _end(pic)
        linked = {'align': previous, 'through': previous}
        synced = None
        if sync := pick.get('sync'):
            audio = dict(sync, source_in_ms=pic['source_in_ms'] + sync['offset_ms'])
            synced = add(audio, name, 'sound', pic['timeline_ms'], linked, duration=pos-pic['timeline_ms'], sync_to=previous)
        if (sound := choices.get(('sound', name))) and not any(c['id'] == name for c in board.get('sound_cues', [])):
            if synced and _key(sound) == _key(synced):
                # 同一外录既是同步声又是本镜选声。保留两处依赖，只混入一次。
                if 'source_in_ms' in sound and any(sound[k] != synced[k] for k in ('source_in_ms','source_out_ms')):
                    _problem(pending, name, '外录同步与同源选声区间不同，请核对需保留的范围')
                synced.update(selection='sound', object=name)
            elif _key(sound) == _key(pick):
                native = dict(sound, source_in_ms=pic['source_in_ms'])
                add(native, name, 'sound', pic['timeline_ms'], linked, duration=pos-pic['timeline_ms'])
            else:
                add(sound, name, 'sound', pic['timeline_ms'], {'align': previous})
    native_ranges = {}
    for cue in board.get('sound_cues', []):
        name = cue['id']
        pick = choices.get(('sound', name))
        anchor = _anchor(cue)
        shot_audio = _native(cue, choices) and not any(c['id'] == anchor for c in board.get('sound_cues', []))
        if not pick and not shot_audio:
            _problem(pending, name, '待选声音版本')
            continue
        pic = pictures.get(anchor)
        if not pic:
            _problem(pending, name, '请明确声音落点及对应画面')
            continue
        pos = pic['timeline_ms'] + round(cue.get('start', {}).get('offset_s', 0) * 1000)
        if pos >= _end(pic):
            _problem(pending, name, '声音落点超出所关联的镜头')
            continue
        if not pick:
            continue
        timing, duration = {'align': pic['id']}, None
        if span := cue.get('span'):
            last = pictures.get(span['through_shot'])
            if anchor != span['from_shot'] or not last or _end(last) <= pos:
                _problem(pending, name, '请核对声音起点、跨度和末镜选条')
                continue
            timing['through'], duration = last['id'], _end(last) - pos
        elif cue.get('owner') == 'video' and _key(pick) == _key(pic):
            if shot_audio:
                _problem(pending, name, '同期声已按镜头和事件重复选中，请在手剪中核对要使用的声段')
                continue
            start = pic['source_in_ms'] + pos - pic['timeline_ms']
            end = min(pic['source_out_ms'], pick.get('source_out_ms', pic['source_out_ms']))
            if start < pick.get('source_in_ms', 0) or start >= end:
                _problem(pending, name, '同期声选段没有覆盖画面中的实际声音落点')
                continue
            ranges = native_ranges.setdefault(pic['id'], [])
            if any(a < end and start < b for a,b in ranges):
                _problem(pending, name, '同镜多个声音事件会重复混入同一段同期声，请划分选段或在手剪中合并')
                continue
            ranges.append((start,end))
            pick = dict(pick, source_in_ms=start)
            duration = end - start
            if end == pic['source_out_ms']:
                timing['through'] = pic['id']
        add(pick, name, 'sound', pos, timing, duration=duration)
    if not placements:
        _problem(pending, '剪辑', '尚无可放置的选段')
    return {'timebase': 'ms', 'placements': placements}


def dependencies(rows):
    links, graph = {}, {}
    for name, row in rows.items():
        link = row.get('timing', {})
        if not link and 'sync_to' in row:
            # 旧手剪只有同步点，两个出点恰好相同也不能证明需一起拉长。
            link = {'align': row['sync_to']}
        links[name] = link
        graph[name] = [link[k] for k in ('after', 'align', 'through') if k in link]
        for ref in graph[name]:
            if ref not in rows:
                raise ValueError(f'{name} 引用的时序锚点 {ref} 不在本版剪辑中')
    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError('时序关联不能循环引用') from exc
    return order, links


def _retime(root, episode, old, placement, duration, warnings):
    before = {p['id']: p for p in old['placements']}
    if placement not in before or type(duration) is not int or duration <= 0:
        raise ValueError('请指定已有剪辑段及正整数毫秒时长')
    edit = deepcopy(old)
    edit.pop('timing_receipt', None)
    rows = {p['id']: p for p in edit['placements']}
    order, links = dependencies(before)
    for name in order:
        row, link = rows[name], links[name]
        if name == placement:
            row['source_out_ms'] = row['source_in_ms'] + duration
            continue
        if ref := link.get('after'):
            shift = _end(rows[ref]) - _end(before[ref])
        elif ref := link.get('align'):
            shift = rows[ref]['timeline_ms'] - before[ref]['timeline_ms']
        else:
            warnings.append(f'{name} 固定时码或未指定跟随关系，保留原值，请核对')
            continue
        row['timeline_ms'] += shift
        if tail := link.get('through'):
            row['source_out_ms'] += _end(rows[tail]) - _end(before[tail]) - shift
            if _end(row) <= row['timeline_ms']:
                raise ValueError(f'{name} 联动后跨度为空')
        elif link.get('align') and _end(rows[ref]) - _end(before[ref]) != shift:
            warnings.append(f'{name} 只关联起点，保留原时长，请核对出点')
        if link.get('align') and row['stream'] == 'audio':
            anchored = before[ref]['timeline_ms'] <= before[name]['timeline_ms'] < _end(before[ref])
            if anchored and row['timeline_ms'] >= _end(rows[ref]):
                raise ValueError(f'{name} 的落点将超出缩短后的关联选段')
    subtitles.retime(root, episode, old, edit, warnings)
    return edit


def _changes(old, edit):
    result = []
    for group, fields in [('placements', ('timeline_ms', 'source_in_ms', 'source_out_ms')),
                          ('subtitles', ('start_ms', 'end_ms'))]:
        before = {p['id']: p for p in old.get(group, [])}
        for row in edit.get(group, []):
            prev = before.get(row['id'], {})
            a = {k: prev[k] for k in fields if k in prev}
            b = {k: row[k] for k in fields}
            if a != b:
                result.append(dict(kind=group, id=row['id'], before=a, after=b))
    return result


def _verify(root, episode, old, edit, assets, choices, pending):
    try:
        stale = media.validate_edit(edit, assets, choices, root=root, episode=episode)
        for name in stale:
            _problem(pending, name, '选条、可用区间、同步或上游审查已变，请核对')
    except ValueError as exc:
        _problem(pending, '剪辑', str(exc))
    before = {p['id']: p for p in old['placements']}
    rows = {p['id']: p for p in edit['placements']}
    for audio in rows.values():
        if 'sync_to' not in audio:
            continue
        pic = rows.get(audio['sync_to'], {})
        pick = choices.get(('picture', pic.get('object')), {})
        if not (sync := pick.get('sync')):
            continue
        # 旧手剪可保留另行确认的外录前后余量，联动不能擅自扩出选段。
        prev = before.get(audio['id'], audio)
        left = min(prev['source_in_ms'], pick['source_in_ms'] + sync['offset_ms'])
        right = max(prev['source_out_ms'], pick['source_out_ms'] + sync['offset_ms'])
        if audio['source_in_ms'] < left or audio['source_out_ms'] > right:
            _problem(pending, audio['id'], '联动超出外录选段，请先核对同步范围')
    for key in sorted({_key(p) for p in edit['placements']}):
        if key not in assets:
            continue  # validate_edit 已报告对应剪辑项的引用错误。
        try:
            asset_review.verify_source(root, episode, assets[key])
        except ValueError as exc:
            _problem(pending, key[0], str(exc))


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _content(edit):
    return media._fingerprint({k: v for k, v in edit.items() if k != 'timing_receipt'})


def _sources(edit, assets, choices, reviews):
    """绑定本次所用原件、上游层和选择，允许无关素材单独交回。"""
    used, slots = set(), set()
    todo = list(edit['placements'])
    while todo:
        row = todo.pop()
        if 'selection' in row:
            slots.add((row['selection'], row['object']))
        key = _key(row)
        if key not in used:
            used.add(key)
            todo.extend(assets.get(key, {}).get('layers', []))
    return [[assets.get(k) for k in sorted(used)], [choices.get(k) for k in sorted(slots)],
            [r for r in reviews if _key(r) in used]]


def _prepare(root, episode, run_id, request, token, actor):
    run = media._run(root, episode, run_id, '06', actor)
    record = project.open_record(root, episode)
    relative = f'分集/{episode}/剪辑.yaml'
    path = media._file(root, relative)
    raw = path.read_bytes() if path.exists() else None
    old = media._edit(root, episode)
    base = _sha(raw) if raw is not None else None
    receipt = dict(request, run_id=run_id, decided_by=actor, preview_sha256=token)
    if token and old.get('timing_receipt') == dict(receipt, content_sha256=_content(old)):
        return {'path': relative, 'sha256': base, 'applied': True, 'preview_sha256': token}
    ledger = media._ledger(root, episode)
    assets, choices = media._indexes(root, episode, ledger)
    board_path = media._file(root, f'分集/{episode}/分镜.yaml')
    board_sha = media._digest(board_path)
    pending, warnings = [], []
    draft = request['operation'] == 'draft'
    if draft:
        board = views.read_storyboard(board_path)
        edit = _draft(board, assets, choices, pending)
        if old['placements'] or old.get('subtitles'):
            _problem(pending, '剪辑', '已有剪辑或字幕，仅展示候选，不能用草稿覆盖。请通过手剪交接逐项核对')
        if issue := stages.review_issue(record, board_sha):
            _problem(pending, '分镜', issue)
    else:
        try:
            edit = _retime(root, episode, old, request['placement'], request['duration_ms'], warnings)
        except ValueError as exc:
            _problem(pending, request['placement'], str(exc))
            edit = deepcopy(old)
            edit.pop('timing_receipt', None)
        if not pending and _content(edit) == _content(old):
            _problem(pending, request['placement'], '时码没有变化，保留原剪辑')
        if base and (issue := stages.review_issue(record, base)):
            warnings.append('旧剪辑' + issue + '。调整后须重新审查新版')
    _verify(root, episode, old, edit, assets, choices, pending)
    result = dict(operation=request['operation'], episode=episode, run_id=run_id,
                  final_decider=run['final_decider'], base_sha256=base, pending=pending, warnings=warnings,
                  can_apply=not pending, edit=edit, changes=_changes(old, edit))
    sources = _sources(edit, assets, choices, ledger.get('reviews', []))
    preview = media._fingerprint([project.open_record(root)['project_id'], request, run['mode'],
                                  len(run.get('revisions', [])), board_sha if draft else None, sources, result])
    if token is None:
        return dict(result, preview_sha256=preview, applied=False)
    if token != preview:
        raise ValueError('预览基础或参数已变化，请重新预览和确认')
    if pending:
        raise ValueError('仍有待办，保留原剪辑：' + '、'.join(p['task'] + ' ' + p['reason'] for p in pending))
    edit['timing_receipt'] = dict(receipt, content_sha256=_content(edit))
    storage.validate_data(edit, 'edit.json')
    if (path.read_bytes() if path.exists() else None) != raw:
        raise ValueError('剪辑原稿在确认期间已变化，请重新预览')
    if raw is not None:
        views._save_sheet(root, f'分集/{episode}/剪辑原稿/{base}.yaml', raw)
    data = project._record_bytes(edit)
    storage.atomic_write(path, data)
    return {'path': relative, 'sha256': _sha(data), 'applied': True, 'preview_sha256': preview}


def plan(root, episode, run, *, placement=None, duration_ms=None, apply=None, decided_by=None):
    """预览无写入。确认时在作品锁内重算方案，避免误用旧基础或重复移动。"""
    episode = project._episode_id(episode)
    request = {'operation': 'draft'}
    if placement is not None or duration_ms is not None:
        if not placement or type(duration_ms) is not int or duration_ms <= 0:
            raise ValueError('调整时须提供剪辑段编号与正整数毫秒时长')
        request = dict(operation='retime', placement=placement, duration_ms=duration_ms)
    if apply is None and decided_by is None:
        return _prepare(root, episode, run, request, None, None)
    if not apply or decided_by not in ('human', 'ai'):
        raise ValueError('确认写入须同时提供预览摘要 --apply 和整表定稿人 --decided-by')
    with project.project_lock(root):
        return _prepare(root, episode, run, request, apply, decided_by)


def add_commands(edit, leaf):
    for name, help_text in [('draft', '按叙事顺序从选条预览草稿，保护已有剪辑'),
                            ('retime', '预览指定段变长或缩短后的声画和字幕时码')]:
        parser = leaf(edit, name, help_text, episodes='required')
        parser.add_argument('--run', required=True, help='进行中的 06 轮次')
        parser.add_argument('--apply', help='核对预览后提供 preview_sha256 才会写入')
        parser.add_argument('--decided-by', choices=('human', 'ai'), help='确认写入时提供整表定稿人')
        if name == 'retime':
            parser.add_argument('--placement', required=True)
            parser.add_argument('--duration-ms', required=True, type=int, help='调整后的总时长，单位毫秒')


def dispatch(args):
    return plan(args.project, args.episode, args.run, placement=getattr(args, 'placement', None),
                duration_ms=getattr(args, 'duration_ms', None), apply=args.apply, decided_by=args.decided_by)
