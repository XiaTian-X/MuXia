"""在作品内登记素材版本、人工选条和可往返的剪辑表。位置以毫秒计。"""
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import subprocess

from . import asset_review, project, stages, storage
from .views import read_storyboard, _save_sheet

# 一份素材版本用一个文件的摘要标识。播放列表与引用其他文件的拼接清单应先导出独立媒体。
LOCAL_INPUT = ('-protocol_whitelist', 'file', '-format_whitelist',
               'mov,matroska,webm,avi,asf,mxf,mpeg,mpegts,m4v,h264,hevc,ivf,flv,'
               'wav,aiff,flac,mp3,ogg,aac,ac3,amr,caf,w64,au,ape,wavpack,'
               'image2,png_pipe,jpeg_pipe,webp_pipe,bmp_pipe,tiff_pipe,gif,apng')


def _file(root, relative):
    path = storage.safe_target(root, relative)
    if path != path.resolve():
        raise ValueError(f'请使用作品内的实际文件位置：{relative}')
    return path


def _plan(root, episode, name, schema, default):
    path = _file(root, f'分集/{project._episode_id(episode)}/{name}')
    value = storage.read_yaml(path) if path.exists() else default
    storage.validate_data(value, schema, path)
    return value


def _fingerprint(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                     separators=(',', ':')).encode()).hexdigest()


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _source(root, episode, relative):
    from . import media_roots
    name = PurePosixPath(relative)
    if (relative != name.as_posix() or '\\' in relative or ':' in relative
            or any(part.startswith('.') or part.rstrip(' .').casefold() in
                   {'local', 'personal', 'private', '私密', '私人资料'} for part in name.parts)
            or not (name.parts[:3] == ('分集', episode, '素材') or name.parts[:1] == ('共享素材',))):
        raise ValueError('素材应位于本集「素材」或作品「共享素材」中的可携带相对路径')
    return media_roots.resolve(root, relative, _file(root, relative))


def _number(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def _frame_duration_ms(path, kind, stream):
    """无流时长的容器逐帧计量。只取渲染器实际读取的该类型第一条流。"""
    selector = 'a:0' if kind == 'audio' else 'V:0'
    args = ['ffprobe', '-v', 'error', *LOCAL_INPUT, '-select_streams', selector, '-show_frames', '-show_entries',
            'frame=best_effort_timestamp_time,duration_time,pkt_duration_time,nb_samples',
            '-of', 'compact=p=0:nk=0', str(path)]
    rate = _number(stream.get('sample_rate'))
    first = end = None
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding='utf-8') as proc:
        for line in proc.stdout:
            fields = dict(cell.split('=', 1) for cell in line.strip().split('|') if '=' in cell)
            if not fields:
                continue
            at = _number(fields.get('best_effort_timestamp_time'))
            duration = _number(fields.get('duration_time')) or _number(fields.get('pkt_duration_time'))
            samples = _number(fields.get('nb_samples'))
            if kind == 'audio' and samples and rate and rate > 0:
                duration = samples / rate
            if at is None and not duration:
                continue
            if at is None:
                at = end if end is not None else 0
            first = at if first is None else min(first, at)
            frame_end = at + max(duration or 0, 0)
            end = frame_end if end is None else max(end, frame_end)
        if proc.wait() or first is None or end <= first:
            raise ValueError(f'无法实测 {path.name} 的 {kind} 流可用时长')
    return max(1, round(1000 * (end - first)))


def _probe(path):
    proc = subprocess.run(['ffprobe', '-v', 'error', *LOCAL_INPUT, '-show_entries',
                           'format=format_name,duration:stream=codec_type,duration,sample_rate:stream_disposition=attached_pic,timed_thumbnails',
                           '-of', 'json', str(path)],
                          capture_output=True, encoding='utf-8')
    if proc.returncode:
        raise ValueError(f'无法读取素材 {path.name} 的媒体信息：{proc.stderr.strip()}')
    info = json.loads(proc.stdout)
    names = set(info.get('format', {}).get('format_name', '').split(','))
    still = any(n == 'image2' or n.endswith('_pipe') for n in names)
    first_streams = {}
    for stream in info.get('streams', []):
        typ = stream.get('codec_type')
        disposition = stream.get('disposition', {})
        if typ == 'video' and (disposition.get('attached_pic') or disposition.get('timed_thumbnails')):
            continue
        if typ in ('audio', 'video'):
            first_streams.setdefault('image' if still and typ == 'video' else typ, stream)
    if not first_streams:
        raise ValueError('文件没有可登记的音频或画面流')
    result = {'streams': sorted(first_streams)}
    durations = {}
    for kind, stream in first_streams.items():
        if kind != 'image':
            seconds = _number(stream.get('duration'))
            durations[kind] = (max(1, round(seconds * 1000)) if seconds and seconds > 0
                               else _frame_duration_ms(path, kind, stream))
    if durations:
        seconds = _number(info.get('format', {}).get('duration'))
        result['duration_ms'] = max(1, round(seconds * 1000)) if seconds and seconds > 0 else max(durations.values())
        result['streams_ms'] = durations
    return result


def _objects(root, episode):
    board = read_storyboard(_file(root, f'分集/{episode}/分镜.yaml'))
    if board.get('episode', episode) != episode:
        raise ValueError('素材引用的分镜与本集不一致')
    return {s['id'] for s in board['shots']}, {c['id'] for c in board.get('sound_cues', [])}


def _run(root, episode, run_id, stage, decided_by=None):
    run = stages._find_run(project.open_record(root, episode), run_id)
    if run['stage'] != stage or run['status'] != '进行中':
        raise ValueError(f'需要本集已答复、进行中的阶段 {stage} 轮次')
    if decided_by is not None and run['final_decider'] != decided_by:
        raise ValueError('本次定稿人与阶段约定不同')
    return run


def _indexes(root, episode, ledger):
    assets, choices = {}, {}
    shots, cues = _objects(root, episode)
    for asset in ledger['assets']:
        key = (asset['id'], asset['version'])
        _source(root, episode, asset['path'])
        if key in assets:
            raise ValueError(f'素材版本重复：{key}')
        if ('shot' in asset and asset['shot'] not in shots) or ('cue' in asset and asset['cue'] not in cues):
            raise ValueError(f'{key} 引用了不存在的镜头或声音事件')
        assets[key] = asset
    for pick in ledger['selections']:
        key = (pick['role'], pick['object'])
        asset = assets.get((pick['asset'], pick['version']))
        valid_objects = shots if pick['role'] == 'picture' else shots | cues
        streams = {'video', 'image'} if pick['role'] == 'picture' else {'audio'}
        if key in choices or pick['object'] not in valid_objects or not asset or streams.isdisjoint(asset['streams']):
            raise ValueError(f'选条 {key} 的引用、声画类型或条目数量无效')
        validate_selection(assets, pick)
        choices[key] = pick
    if any(a.get('layers') for a in assets.values()):
        source_issues(assets, choices)
    if ledger.get('reviews') or ledger.get('selection_history'):
        runs = {r['run_id']: r for r in project.open_record(root, episode)['stage_runs']}
        asset_review.validate_history(ledger.get('reviews', []), assets, runs)
        _validate_choices(ledger, assets, choices, runs)
    return assets, choices


def _validate_choices(ledger, assets, choices, runs):
    latest = {}
    for entry in ledger.get('selection_history', []):
        selected = {k: v for k, v in entry.items() if k not in ('run_id', 'decided_by', 'decision_ref')}
        run = runs.get(entry['run_id'])
        if (not run or run['stage'] != '06' or not run.get('user_reply')
                or (entry['asset'], entry['version']) not in assets
                or not stages.decision_matches(run, entry['role'], entry['object'], entry['decided_by'],
                                               entry.get('decision_ref'))):
            raise ValueError('选条历史中的素材版本、阶段或定稿人不符')
        validate_selection(assets, selected)
        latest[(entry['role'], entry['object'])] = selected
    if any(choices.get(key) != value for key, value in latest.items()):
        raise ValueError('当前选条与最后一次采用记录不符')


def _origin_issue(root, episode, record, origin, cache):
    from . import creative, prompts
    history = _origin_history(record, origin)
    sha = origin['sha256']
    if not any(h['sha256'] == sha for h in history):
        return '素材来源没有对应的本集采用稿'
    for digest in {sha, history[-1]['sha256']}:
        if issue := stages.review_issue(record, digest):
            return issue
    if origin.get('line_sha256'):
        return prompts.voice_origin_issue(root, episode, origin, history, cache)
    task_id, kind = origin['task'], origin['kind']
    last = history[-1]
    if sha != last['sha256']:
        return '素材依据的提示词已有新的采用版本'
    key = ('origin', kind, task_id, sha)
    if key not in cache:
        try:
            if kind == 'voice':
                from .views import voice_sheet_path, voice_sheet_source
                path = _file(root, voice_sheet_path(episode, task_id, sha))
                raw = path.read_bytes()
                if hashlib.sha256(raw).hexdigest() != sha or voice_sheet_source(raw, episode, task_id) != last['source_sha256']:
                    raise ValueError('采用语音工单与登记版本不同')
                current = prompts.load_voice(root, episode, task_id=task_id).get(task_id)
            else:
                if issue := creative._receipt_problem(root, episode, last):
                    raise ValueError(issue)
                current = creative.load_tasks(root, episode, task_id=task_id, record=record).get(task_id)
            if not current or not current['ready'] or current['source_sha256'] != last['source_sha256']:
                raise ValueError('任务所用原词、事实、设置或上游输入已发生变化')
            cache[key] = None
        except (OSError, ValueError, KeyError) as exc:
            cache[key] = f'{task_id} 的素材依据待复核：{exc}'
    return cache[key]


def _layer_stream(layer, source):
    stream = layer.get('stream')
    if 'selection' in layer:
        chosen_stream = asset_review.stream_for(source, layer['selection'])
        if stream is not None and stream != chosen_stream:
            raise ValueError('层所用的流与指定的声画选条不一致')
        stream = chosen_stream
    if stream is None and len(source['streams']) == 1:
        stream = source['streams'][0]
    if stream not in source['streams']:
        raise ValueError('多流输入须指定本层实际使用的 stream 或采用的声画选条')
    return stream


def input_graph(assets, jobs):
    """合成层与回收时实际上传的参考都指向固定版本，一并检查循环和登记摘要。"""
    graph = {}
    for key, item in assets.items():
        layers = item.get('layers', [])
        if layers and item['source'] != 'composite':
            raise ValueError('输入层仅用于合成素材')
        if len({r['name'] for r in layers}) != len(layers):
            raise ValueError('合成的输入层名称重复')
        graph[key] = []
        for layer in layers:
            ref = (layer['asset'], layer['version'])
            if ref not in assets or assets[ref]['sha256'] != layer['sha256']:
                raise ValueError('合成输入层的版本或登记摘要不符')
            stream = _layer_stream(layer, assets[ref])
            if 'source_in_ms' in layer:
                asset_review.bounds(assets[ref], stream, layer['source_in_ms'], layer['source_out_ms'], still_display=True)
            graph[key].append(ref)
    uploads = {}
    for job in jobs:
        if job['status'] != 'recovered' or not job.get('inputs'):
            continue
        result = job['events'][-1]['result']
        key = (result['asset'], result['version'])
        if key not in assets or assets[key]['sha256'] != result['sha256']:
            raise ValueError('回收素材与实际登记的版本不符')
        for item in job['inputs']:
            ref = (item['asset'], item['version'])
            if ref not in assets or assets[ref]['sha256'] != item['sha256']:
                raise ValueError('生成时上传的参考版本或登记摘要不符')
            graph[key].append(ref)
            uploads.setdefault(key, []).append(ref)
    try:
        ordered = list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError('合成层和生成参考不能循环引用') from exc
    return graph, uploads, ordered


def source_issues(assets, choices, *, root=None, episode=None, targets=None):
    """固定输入指向原件版本；跟随镜头选条的层另外核对其当前采用关系。"""
    recovered = []
    if root is not None and any(item['source'] == 'generated' for item in assets.values()):
        from . import jobs
        recovered = jobs.list_jobs(root,episode)['jobs']
    graph, uploads, ordered = input_graph(assets, recovered)
    if targets is not None:
        needed = set(targets)
        for key in reversed(ordered):
            if key in needed:
                needed.update(graph[key])
        ordered = [key for key in ordered if key in needed]
    issues, original_bytes, origins = {}, {}, {}
    record = project.open_record(root, episode) if root is not None and ordered else None
    reviews = _ledger(root, episode).get('reviews', []) if root is not None and any(graph[k] for k in ordered) else []
    for key in ordered:
        origin = assets[key].get('origin')
        if record and (issue := stages.review_issue(record, assets[key]['sha256'])):
            issues.setdefault(key, []).append(issue)
        if record and origin:
            if issue := _origin_issue(root, episode, record, origin, origins):
                issues.setdefault(key, []).append(issue)
        for ref in uploads.get(key, []):
            uploaded = assets[ref]
            if ref in issues or any(asset_review.coverage(reviews, uploaded, stream) for stream in uploaded['streams']):
                issues.setdefault(key, []).append(f'生成时上传的参考 {ref[0]} {ref[1]} 待复核')
        for layer in assets[key].get('layers', []):
            ref = (layer['asset'], layer['version'])
            stream = _layer_stream(layer, assets[ref])
            start, end = layer.get('source_in_ms'), layer.get('source_out_ms')
            reason = None
            if asset_review.coverage(reviews, assets[ref], stream, start, end):
                reason = '所用流或源区间的素材审查待核'
            if ref in issues:
                reason = '上游合成输入已待核'
            if 'selection' in layer:
                pick = choices.get((layer['selection'], layer['object']))
                if not pick or (pick['asset'], pick['version']) != ref:
                    reason = '输入层所依的选条已换版'
                elif 'source_in_ms' in pick and (start is None or not pick['source_in_ms'] <= start < end <= pick['source_out_ms']):
                    reason = '输入层的源区间超出新采用范围'
            if root is not None and ref not in original_bytes:
                path = _source(root, episode, assets[ref]['path'])
                original_bytes[ref] = path.is_file() and _digest(path) == layer['sha256']
            if original_bytes.get(ref) is False:
                reason = '输入层原件待放回或摘要不同'
            if reason:
                issues.setdefault(key, []).append(f"{layer['name']}：{reason}")
    return issues


def _ledger(root, episode):
    return _plan(root, episode, '素材索引.yaml', 'media.json', {'assets': [], 'selections': []})


def _edit(root, episode):
    return _plan(root, episode, '剪辑.yaml', 'edit.json', {'timebase': 'ms', 'placements': []})


def require_edit_clear(root, episode):
    path = _file(root, f'分集/{episode}/剪辑.yaml')
    if path.is_file():
        stages.require_review_clear(project.open_record(root, episode), _digest(path))


def signed_copy(episode, name, digest):
    return f'分集/{episode}/定稿原件/{Path(name).stem}-{digest}.yaml'


def _save(root, episode, name, data):
    path = _file(root, f'分集/{episode}/{name}')
    storage.atomic_write(path, project._record_bytes(data))


def _origin_history(record, origin):
    voice = origin['kind'] == 'voice'
    return [item for item in record.get('voice_adoptions' if voice else 'creative_adoptions', [])
            if item['task'] == origin['task'] and (voice or item['kind'] == origin['kind'])]


def register(root, episode, run, asset, version, relative, source, shot=None, cue=None, origin=None, *, layers=None):
    with project.project_lock(root):
        return _register(root, episode, run, asset, version, relative, source, shot, cue, origin, layers=layers)


def resolve_layers(root, episode, source, layers, assets, choices):
    if source != 'composite' or not isinstance(layers, list) or not layers:
        raise ValueError('合成素材须以非空列表指定层名、素材和版本')
    resolved = []
    for value in layers:
        if not isinstance(value, dict) or not isinstance(value.get('asset'), str) or not isinstance(value.get('version'), str):
            raise ValueError('输入层须写明素材和版本')
        layer = dict(value)
        ref = assets.get((layer['asset'], layer['version']))
        if not ref or layer.get('sha256', ref['sha256']) != ref['sha256']:
            raise ValueError('输入层素材版本或摘要未登记')
        asset_review.verify_source(root, episode, ref)
        layer['sha256'] = ref['sha256']
        pick = choices.get((layer.get('selection'), layer.get('object')))
        if pick and 'source_in_ms' in pick and 'source_in_ms' not in layer and 'source_out_ms' not in layer:
            layer.update(source_in_ms=pick['source_in_ms'], source_out_ms=pick['source_out_ms'])
        resolved.append(layer)
    return resolved


def _register(root, episode, run, asset, version, relative, source, shot=None, cue=None, origin=None, *,
              layers=None, legacy=None, expected_sha256=None, expected_index_sha256=None, required_stream=None):
    _run(root, episode, run, '05')
    path = _source(root, episode, relative)
    if not path.is_file():
        raise ValueError('请先将实际素材放回登记位置')
    stat = path.stat()
    entry = {'id': asset, 'version': version, 'source': source, 'path': relative,
             'sha256': _digest(path), 'size_bytes': stat.st_size, **_probe(path)}
    if required_stream and required_stream not in entry['streams']:
        raise ValueError(f'下载素材缺少本次生成委托要求的 {required_stream} 流')
    if expected_sha256 is not None and entry['sha256'] != expected_sha256:
        raise ValueError('待转入的实际原件与预览摘要不符')
    if legacy is not None:
        entry['legacy'] = legacy
    if stat.st_ino != path.stat().st_ino or stat.st_mtime_ns != path.stat().st_mtime_ns:
        raise ValueError('读取期间素材已改动，请重新登记')
    for field, value in [('shot', shot), ('cue', cue)]:
        if value is not None:
            entry[field] = value
    if origin is not None:
        storage.validate_data({'assets': [{**entry, 'origin': origin}], 'selections': []}, 'media.json')
        if not any(item['sha256'] == origin['sha256'] for item in _origin_history(project.open_record(root, episode), origin)):
            raise ValueError('素材所依的提示词版本没有本集的采用记录')
        entry['origin'] = origin
    ledger = _ledger(root, episode)
    assets, choices = _indexes(root, episode, ledger)
    old = assets.get((asset, version))
    if layers is not None:
        entry['layers'] = resolve_layers(root, episode, source, layers, assets, choices)
        candidate = {**assets, (asset, version): entry}
        storage.validate_data({'assets': [entry], 'selections': []}, 'media.json')
        if issue := source_issues(candidate, choices, root=root, episode=episode, targets=[(asset, version)]).get((asset, version)):
            raise ValueError('合成登记需先核对输入：' + '、'.join(issue))
    elif old and old.get('layers'):
        entry['layers'] = old['layers']
    elif source == 'composite' and not old:
        raise ValueError('新合成版本须登记实际输入层来源')
    if old == entry or (old and 'streams_ms' not in old and old == {k: v for k, v in entry.items() if k != 'streams_ms'}):
        return old
    if old:
        raise ValueError('这个素材版本已有不同内容，请为新版本另设编号')
    ledger['assets'].append(entry)
    storage.validate_data(ledger, 'media.json')
    _indexes(root, episode, ledger)
    if legacy is not None:
        index = _file(root, f'分集/{episode}/素材索引.yaml')
        if (_digest(index) if index.exists() else None) != expected_index_sha256:
            raise ValueError('登记期间目标素材索引已变，请重新预览')
    _save(root, episode, '素材索引.yaml', ledger)
    return entry


def validate_selection(assets, entry):
    source = assets[(entry['asset'], entry['version'])]
    role = entry['role']
    stream = asset_review.stream_for(source, role)
    start, end = entry.get('source_in_ms'), entry.get('source_out_ms')
    if start is not None or end is not None:
        asset_review.bounds(source, stream, start, end, still_display=True)
    if sync := entry.get('sync'):
        audio = assets.get((sync['asset'], sync['version']))
        if role != 'picture' or not audio or audio['sha256'] != sync['sha256']:
            raise ValueError('同步外录须与已登记的声音版本一致，并关联画面选段')
        asset_review.bounds(audio, 'audio', start + sync['offset_ms'], end + sync['offset_ms'])


def apply_selection(root, episode, ledger, entry, run, decided_by):
    """持锁调用，仅修改内存中的账本，由调用方与现场合并凭据一起提交。"""
    agreement = _run(root, episode, run, '06')
    role, obj = entry['role'], entry['object']
    if decided_by != stages.decider_for(agreement, role, obj):
        raise ValueError('请由本轮该选条约定的定稿人确认')
    signed = {**entry, 'run_id': run, 'decided_by': decided_by, **stages.decision_fields(agreement, role, obj)}
    picks = ledger['selections']
    assets, choices = _indexes(root, episode, ledger)
    key = (entry['asset'], entry['version'])
    targets = [key]
    if sync := entry.get('sync'):
        targets.append((sync['asset'], sync['version']))
    issues = source_issues(assets, choices, root=root, episode=episode, targets=targets)
    for target in targets:
        if issue := issues.get(target):
            raise ValueError('所选素材的来源待核：' + '、'.join(issue))
    source = assets.get(key)
    if source is None:
        raise ValueError('所选素材版本尚未登记')
    validate_selection(assets, entry)
    asset_review.verify_source(root, episode, source)
    reviews = ledger.get('reviews', [])
    stream = asset_review.stream_for(source, entry['role'])
    start, end = entry.get('source_in_ms'), entry.get('source_out_ms')
    asset_review.require_usable(reviews, source, stream, start, end)
    if sync := entry.get('sync'):
        audio = assets[(sync['asset'], sync['version'])]
        asset_review.verify_source(root, episode, audio)
        asset_review.require_usable(reviews, audio, 'audio', start + sync['offset_ms'], end + sync['offset_ms'])
    history = ledger.setdefault('selection_history', [])
    previous = next((p for p in reversed(history) if (p['role'], p['object']) == (role, obj)), None)
    if entry in picks and previous == signed:
        return False
    ledger['selections'] = [p for p in picks if (p['role'], p['object']) != (role, obj)] + [entry]
    history.append(signed)
    storage.validate_data(ledger, 'media.json')
    _indexes(root, episode, ledger)
    return True


def select(root, episode, run, role, object_id, asset, version, decided_by, *, start=None, end=None):
    with project.project_lock(root):
        ledger = _ledger(root, episode)
        entry = {'role': role, 'object': object_id, 'asset': asset, 'version': version}
        if start is not None or end is not None:
            if start is None or end is None:
                raise ValueError('源入点与出点须同时填写')
            entry.update(source_in_ms=start, source_out_ms=end)
        else:
            entry = next((p for p in ledger['selections'] if all(p[k] == v for k, v in entry.items())), entry)
        if apply_selection(root, episode, ledger, entry, run, decided_by):
            _save(root, episode, '素材索引.yaml', ledger)
        return entry


def validate_edit(edit, assets, choices, *, root=None, episode=None, verify_streams=False):
    if (root is None) != (episode is None) or (verify_streams and root is None):
        raise ValueError('实测剪辑流时须同时提供作品路径和集号')
    storage.validate_data(edit, 'edit.json')
    seen, intervals, pending = set(), {}, []
    measured = {}
    used = {(p['asset'], p['version']) for p in edit['placements']}
    layers_pending = source_issues(assets, choices, root=root, episode=episode, targets=used)
    reviews = _ledger(root, episode).get('reviews', []) if root is not None else []
    for p in edit['placements']:
        name = p['id']
        asset = assets.get((p['asset'], p['version']))
        if name in seen or not asset or p['stream'] not in asset['streams']:
            raise ValueError(f'剪辑项 {name} 的编号、素材版本或声画类型无效')
        seen.add(name)
        start, end = p['source_in_ms'], p['source_out_ms']
        if end <= start:
            raise ValueError(f'{name} 的入出点超出素材范围')
        stream = p['stream']
        limit = asset.get('streams_ms', {}).get(stream)
        if stream != 'image' and root is not None and (verify_streams or limit is None):
            path = _source(root, episode, asset['path'])
            if path.is_file():
                key = (path, asset['sha256'])
                if key not in measured:
                    measured[key] = _probe(path) if verify_streams or _digest(path) == asset['sha256'] else None
                if measured[key] is not None:
                    actual = measured[key].get('streams_ms', {}).get(stream)
                    if actual is None:
                        raise ValueError(f'{name} 的素材缺少可验证的 {stream} 流')
                    limit = actual if limit is None else min(limit, actual)
            elif verify_streams:
                raise ValueError(f'{name} 的素材待放回，无法核对 {stream} 流')
        if limit is not None and end > limit:
            raise ValueError(f'{name} 的源出点 {end} ms 超出 {stream} 流的可用时长 {limit} ms')
        if stream != 'image' and limit is None and 'duration_ms' in asset and end > asset['duration_ms']:
            raise ValueError(f'{name} 的入出点超出素材范围')
        if p['stream'] == 'image' and start != 0:
            raise ValueError('静态画面的源入点应为零，出点用于设置播放时长')
        if ('object' in p) != ('selection' in p):
            raise ValueError('引用选条时请同时指定 object 和 selection')
        if 'selection' in p:
            if p['selection'] != ('sound' if p['stream'] == 'audio' else 'picture'):
                raise ValueError(f'{name} 采用的声画类型不同')
            selected = choices.get((p['selection'], p['object']))
            if (not selected or (selected['asset'], selected['version']) != (p['asset'], p['version'])
                    or ('source_in_ms' in selected and not selected['source_in_ms'] <= start < end <= selected['source_out_ms'])):
                pending.append(name)
        if name not in pending and ((asset['id'], asset['version']) in layers_pending
                                    or asset_review.coverage(reviews, asset, stream, start, end)):
            pending.append(name)
        key = (p['track'], 'sound' if p['stream'] == 'audio' else 'picture')
        intervals.setdefault(key, []).append((p['timeline_ms'], p['timeline_ms'] + end - start))
    rows = {p['id']: p for p in edit['placements']}
    if any('timing' in p for p in rows.values()):
        from . import timeline
        timeline.dependencies(rows)
    for audio in (p for p in rows.values() if 'sync_to' in p):
        pic = rows.get(audio['sync_to'])
        if (audio['stream'] != 'audio' or not pic or pic['stream'] not in ('video', 'image')
                or pic.get('selection') != 'picture'):
            raise ValueError('外录同步须从声音项指向同版剪辑中绑定画面选条的一项')
        chosen = choices.get(('picture', pic['object']), {})
        sync = chosen.get('sync')
        if (not sync or (sync['asset'], sync['version']) != (audio['asset'], audio['version'])
                or (audio['source_in_ms'] - audio['timeline_ms']
                    != pic['source_in_ms'] - pic['timeline_ms'] + sync['offset_ms'])):
            if audio['id'] not in pending:
                pending.append(audio['id'])
    for (track, _), ranges in intervals.items():
        ordered = sorted(ranges)
        if any(a[1] > b[0] for a, b in zip(ordered, ordered[1:])):
            raise ValueError(f'轨道 {track} 内区间重叠；叠放请使用不同轨道')
    return pending


def check(root, episode):
    from . import legacy_transfer, timeline
    paths = [f'分集/{episode}/{name}' for name in ('素材索引.yaml', '剪辑.yaml', '旧版素材索引.yaml', '旧版制作资料.yaml')]
    record = project.open_record(root, episode)
    production = timeline.production_run(record)
    if not production and not any(os.path.lexists(_file(root, rel)) for rel in paths):
        return []
    ledger = _ledger(root, episode)
    assets, choices = _indexes(root, episode, ledger)
    reviews = ledger.get('reviews', [])
    pending = []
    offline = set()
    issues = source_issues(assets, choices, root=root, episode=episode)
    for (aid, ver), reasons in issues.items():
        pending.append({'episode': episode, 'task': aid, 'version': ver, 'reason': '、'.join(reasons)})
    reviewed = {r['id']: r for r in reviews}
    resolved = {row['resolves'] for row in reviews if 'resolves' in row and not asset_review.coverage(
        reviews, assets[(row['asset'], row['version'])], row['stream'], row.get('source_in_ms'), row.get('source_out_ms'))}
    for asset in assets.values():
        for stream in asset['streams']:
            for left, right, verdict, rid in asset_review.coverage(reviews, asset, stream):
                if rid in resolved:
                    continue
                pending.append({'episode': episode, 'task': asset['id'], 'version': asset['version'], 'stream': stream,
                                'source_in_ms': left, 'source_out_ms': right, 'verdict': verdict, 'review_id': rid,
                                'reason': reviewed.get(rid, {}).get('follow_up') or f'{stream} 素材区间待核：{verdict}'})
        if origin := asset.get('origin'):
            history = _origin_history(record, origin)
            if not any(h['sha256'] == origin['sha256'] for h in history):
                raise ValueError('回收素材的起草依据缺少本集采用版本')
        path = _source(root, episode, asset['path'])
        if not path.is_file() or path.stat().st_size != asset['size_bytes'] or _digest(path) != asset['sha256']:
            offline.add((asset['id'], asset['version']))
            pending.append({'episode': episode, 'task': asset['id'], 'path': asset['path'],
                            'reason': '素材待放回或与登记版本不同'})
    if production:
        board = read_storyboard(_file(root, f'分集/{episode}/分镜.yaml'))
        pending.extend(timeline.missing(episode, production, board, assets, choices, reviews, offline, issues))
    edit = _edit(root, episode)
    pending.extend(legacy_transfer.check(root, episode, record, ledger, edit))
    for item in validate_edit(edit, assets, choices, root=root, episode=episode):
        pending.append({'episode': episode, 'task': item, 'reason': '本剪辑段的选条、范围或素材审查需复核'})
    if 'subtitles' in edit:
        from . import subtitles
        pending.extend(subtitles.check(root, episode, edit))
    return pending


def timecode(milliseconds, fps):
    frames = milliseconds * fps // 1000
    seconds, frame = divmod(frames, fps)
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f'{hours:02}:{minute:02}:{sec:02}:{frame:02}'


def handoff(root, episode, run, *, fps=None):
    with project.project_lock(root):
        _run(root, episode, run, '06')
        ledger = _ledger(root, episode)
        assets, choices = _indexes(root, episode, ledger)
        edit = _edit(root, episode)
        validate_edit(edit, assets, choices, root=root, episode=episode)
        envelope = {'project_id': project.open_record(root)['project_id'], 'episode': episode,
                    'base_sha256': _fingerprint(edit), 'selections': ledger['selections'],
                    'assets': ledger['assets'], 'edit': edit}
        if fps is not None:
            if type(fps) is not int or fps < 1:
                raise ValueError('非丢帧时间码须使用正整数帧率')
            envelope['timecodes'] = {'fps': fps, 'drop_frame': False, 'basis': 'edit 中的毫秒值；起点取所在帧',
                                     'placements': [{'id': p['id'], 'source_in': timecode(p['source_in_ms'], fps),
                                                     'source_out': timecode(p['source_out_ms'], fps),
                                                     'timeline_start': timecode(p['timeline_ms'], fps)}
                                                    for p in edit['placements']]}
        from . import subtitles
        envelope.update(subtitles.handoff(root, episode, edit))
        if ledger.get('reviews'):
            envelope['reviews'] = ledger['reviews']
        data = project._record_bytes(envelope)
        digest = hashlib.sha256(data).hexdigest()
        relative = f'分集/{episode}/工作单/手剪交接-{digest[:16]}.yaml'
        _save_sheet(root, relative, data)
        return {'path': relative, 'sha256': digest}


def receive(root, episode, run, workfile, decided_by):
    """复用原交接单核对来源。逐项比较已用选条，其他任务可独立变化。"""
    with project.project_lock(root):
        _run(root, episode, run, '06', decided_by)
        envelope = storage.read_yaml(Path(workfile))
        if not isinstance(envelope, dict) or envelope.get('project_id') != project.open_record(root)['project_id'] or envelope.get('episode') != episode:
            raise ValueError('手剪交接单的作品或集号不符')
        for key in ('base_sha256', 'assets', 'selections', 'edit'):
            if key not in envelope:
                raise ValueError(f'手剪交接单缺少 {key}')
        old = _edit(root, episode)
        ledger = _ledger(root, episode)
        assets, choices = _indexes(root, episode, ledger)
        edit = envelope['edit']
        # 先检查字段，待补回编辑器丢失的选条关联后再核对外录同步和时序。
        storage.validate_data(edit, 'edit.json', workfile)
        base_rows = {p['id']: p for p in old['placements']}
        # 一些剪辑器往返时会丢失非标准列。已绑定的同一选段继承其镜头或声音的选条。
        for p in edit['placements']:
            prev = base_rows.get(p['id'])
            if (prev and 'selection' in prev and ('selection' not in p or 'object' not in p)
                    and (p['asset'], p['version'], p['stream']) == (prev['asset'], prev['version'], prev['stream'])):
                if any(k in p and p[k] != prev[k] for k in ('selection', 'object')):
                    raise ValueError('手剪回传的部分选条字段与原关联不符，请明确填写对象和声画类型')
                p.update(selection=prev['selection'], object=prev['object'])
            if ('sync_to' not in p and prev and 'sync_to' in prev
                    and (p['asset'], p['version']) == (prev['asset'], prev['version'])):
                p['sync_to'] = prev['sync_to']
            if prev and 'timing' in prev and 'timing' not in p:
                p['timing'] = prev['timing']
        # 外部编辑器不能签发时序确认。保留本机最后一次凭据，仅当内容摘要仍相同才用于重试。
        edit.pop('timing_receipt', None)
        if 'timing_receipt' in old:
            edit['timing_receipt'] = old['timing_receipt']
        stale = validate_edit(edit, assets, choices, root=root, episode=episode)
        from . import subtitles
        subtitles.receive(root, episode, old, edit, envelope)
        storage.validate_data(edit, 'edit.json', workfile)
        if _fingerprint(old) != envelope['base_sha256'] and edit != old:
            raise ValueError('作品中的剪辑已有新版，请保留手剪副本并核对差异')
        old_ledger = {'assets': envelope['assets'], 'selections': envelope['selections']}
        storage.validate_data(old_ledger, 'media.json', workfile)
        old_assets, old_choices = _indexes(root, episode, old_ledger)
        used = {(p['asset'], p['version']) for p in edit['placements']}
        if any(assets.get(key) != old_assets.get(key) for key in used):
            raise ValueError('所用素材版本与交接时不同，请重新核对')
        previous = {(p['selection'], p['object']) for p in edit['placements'] if 'selection' in p}
        for p in edit['placements']:
            if 'selection' not in p:
                role = 'sound' if p['stream'] == 'audio' else 'picture'
                previous.update(key for key, pick in old_choices.items()
                                if key[0] == role and (pick['asset'], pick['version']) == (p['asset'], p['version']))
        if stale or any(old_choices.get(key) != choices.get(key) for key in previous):
            raise ValueError('手剪使用的选条已换版，请核对对应的镜头或声音')
        if old != edit or not _file(root, f'分集/{episode}/剪辑.yaml').exists():
            _save(root, episode, '剪辑.yaml', edit)
        return {'path': f'分集/{episode}/剪辑.yaml', 'sha256': _fingerprint(edit), 'placements': len(edit['placements'])}
