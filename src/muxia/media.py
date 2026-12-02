"""在作品内登记素材版本、人工选条和可往返的剪辑表。位置以毫秒计。"""
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import subprocess

from . import project, stages, storage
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
    name = PurePosixPath(relative)
    if (relative != name.as_posix() or '\\' in relative or ':' in relative
            or any(part.startswith('.') or part.rstrip(' .').casefold() in
                   {'local', 'personal', 'private', '私密', '私人资料'} for part in name.parts)
            or not (name.parts[:3] == ('分集', episode, '素材') or name.parts[:1] == ('共享素材',))):
        raise ValueError('素材应位于本集「素材」或作品「共享素材」中的可携带相对路径')
    return _file(root, relative)


def _number(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def _frame_duration_ms(path, kind, stream):
    """无流时长的容器逐帧计量。只取渲染器实际读取的该类型第一条流。"""
    selector = 'a:0' if kind == 'audio' else 'v:0'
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
                           'format=format_name,duration:stream=codec_type,duration,sample_rate', '-of', 'json', str(path)],
                          capture_output=True, encoding='utf-8')
    if proc.returncode:
        raise ValueError(f'无法读取素材 {path.name} 的媒体信息：{proc.stderr.strip()}')
    info = json.loads(proc.stdout)
    names = set(info.get('format', {}).get('format_name', '').split(','))
    still = any(n == 'image2' or n.endswith('_pipe') for n in names)
    first_streams = {}
    for stream in info.get('streams', []):
        typ = stream.get('codec_type')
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
        choices[key] = pick
    return assets, choices


def _ledger(root, episode):
    return _plan(root, episode, '素材索引.yaml', 'media.json', {'assets': [], 'selections': []})


def _edit(root, episode):
    return _plan(root, episode, '剪辑.yaml', 'edit.json', {'timebase': 'ms', 'placements': []})


def _save(root, episode, name, data):
    path = _file(root, f'分集/{episode}/{name}')
    storage.atomic_write(path, project._record_bytes(data))


def _origin_history(record, origin):
    voice = origin['kind'] == 'voice'
    return [item for item in record.get('voice_adoptions' if voice else 'creative_adoptions', [])
            if item['task'] == origin['task'] and (voice or item['kind'] == origin['kind'])]


def register(root, episode, run, asset, version, relative, source, shot=None, cue=None, origin=None):
    with project.project_lock(root):
        return _register(root, episode, run, asset, version, relative, source, shot, cue, origin)


def _register(root, episode, run, asset, version, relative, source, shot=None, cue=None, origin=None):
    _run(root, episode, run, '05')
    path = _source(root, episode, relative)
    if not path.is_file():
        raise ValueError('请先将实际素材放回登记位置')
    stat = path.stat()
    entry = {'id': asset, 'version': version, 'source': source, 'path': relative,
             'sha256': _digest(path), 'size_bytes': stat.st_size, **_probe(path)}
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
    assets, _ = _indexes(root, episode, ledger)
    old = assets.get((asset, version))
    if old == entry or (old and 'streams_ms' not in old and old == {k: v for k, v in entry.items() if k != 'streams_ms'}):
        return old
    if old:
        raise ValueError('这个素材版本已有不同内容，请为新版本另设编号')
    ledger['assets'].append(entry)
    storage.validate_data(ledger, 'media.json')
    _indexes(root, episode, ledger)
    _save(root, episode, '素材索引.yaml', ledger)
    return entry


def select(root, episode, run, role, object_id, asset, version, decided_by):
    with project.project_lock(root):
        _run(root, episode, run, '06', decided_by)
        ledger = _ledger(root, episode)
        picks = ledger['selections']
        entry = {'role': role, 'object': object_id, 'asset': asset, 'version': version}
        ledger['selections'] = [p for p in picks if (p['role'], p['object']) != (role, object_id)] + [entry]
        storage.validate_data(ledger, 'media.json')
        assets, _ = _indexes(root, episode, ledger)
        item = assets[(asset, version)]
        path = _source(root, episode, item['path'])
        if not path.is_file() or _digest(path) != item['sha256']:
            raise ValueError('拟采用的素材缺失或与登记版本不同')
        if entry not in picks:
            ledger.setdefault('selection_history', []).append({**entry, 'run_id': run, 'decided_by': decided_by})
            _save(root, episode, '素材索引.yaml', ledger)
        return entry


def validate_edit(edit, assets, choices, *, root=None, episode=None, verify_streams=False):
    if (root is None) != (episode is None) or (verify_streams and root is None):
        raise ValueError('实测剪辑流时须同时提供作品路径和集号')
    storage.validate_data(edit, 'edit.json')
    seen, intervals, pending = set(), {}, []
    measured = {}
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
            if not selected or (selected['asset'], selected['version']) != (p['asset'], p['version']):
                pending.append(name)
        key = (p['track'], 'sound' if p['stream'] == 'audio' else 'picture')
        intervals.setdefault(key, []).append((p['timeline_ms'], p['timeline_ms'] + end - start))
    for (track, _), ranges in intervals.items():
        ordered = sorted(ranges)
        if any(a[1] > b[0] for a, b in zip(ordered, ordered[1:])):
            raise ValueError(f'轨道 {track} 内区间重叠；叠放请使用不同轨道')
    return pending


def check(root, episode):
    paths = [f'分集/{episode}/{name}' for name in ('素材索引.yaml', '剪辑.yaml')]
    if not any(os.path.lexists(_file(root, rel)) for rel in paths):
        return []
    ledger = _ledger(root, episode)
    assets, choices = _indexes(root, episode, ledger)
    record = project.open_record(root, episode)
    runs = {r['run_id']: r for r in record['stage_runs']}
    latest = {}
    for entry in ledger.get('selection_history', []):
        selected = {key: entry[key] for key in ('object', 'role', 'asset', 'version')}
        run = runs.get(entry['run_id'])
        if (not run or run['stage'] != '06' or not run.get('user_reply')
                or (entry['asset'], entry['version']) not in assets
                or entry['decided_by'] not in {run['final_decider'],
                                               *(r['previous']['final_decider'] for r in run.get('revisions', []))}):
            raise ValueError('选条历史中的素材版本、阶段或定稿人不符')
        latest[(entry['role'], entry['object'])] = selected
    if any(choices.get(key) != value for key, value in latest.items()):
        raise ValueError('当前选条与最后一次采用记录不符')
    pending = []
    for asset in assets.values():
        if origin := asset.get('origin'):
            history = _origin_history(record, origin)
            if not any(h['sha256'] == origin['sha256'] for h in history):
                raise ValueError('回收素材的起草依据缺少本集采用版本')
            if history[-1]['sha256'] != origin['sha256']:
                pending.append({'episode': episode, 'task': asset['id'], 'reason': '素材依据的提示词已有新采用版'})
        path = _source(root, episode, asset['path'])
        if not path.is_file() or path.stat().st_size != asset['size_bytes'] or _digest(path) != asset['sha256']:
            pending.append({'episode': episode, 'task': asset['id'], 'path': asset['path'],
                            'reason': '素材待放回或与登记版本不同'})
    for item in validate_edit(_edit(root, episode), assets, choices, root=root, episode=episode):
        pending.append({'episode': episode, 'task': item, 'reason': '本剪辑段依赖的选条已经变更'})
    return pending


def handoff(root, episode, run):
    with project.project_lock(root):
        _run(root, episode, run, '06')
        ledger = _ledger(root, episode)
        assets, choices = _indexes(root, episode, ledger)
        edit = _edit(root, episode)
        validate_edit(edit, assets, choices, root=root, episode=episode)
        envelope = {'project_id': project.open_record(root)['project_id'], 'episode': episode,
                    'base_sha256': _fingerprint(edit), 'selections': ledger['selections'],
                    'assets': ledger['assets'], 'edit': edit}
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
        validate_edit(edit, assets, choices, root=root, episode=episode)
        base_rows = {p['id']: p for p in old['placements']}
        # 一些剪辑器往返时会丢失非标准列。已绑定的同一选段继承其镜头或声音的选条。
        for p in edit['placements']:
            prev = base_rows.get(p['id'])
            if ('selection' not in p and prev and 'selection' in prev
                    and (p['asset'], p['version'], p['stream']) == (prev['asset'], prev['version'], prev['stream'])):
                p.update(selection=prev['selection'], object=prev['object'])
        stale = validate_edit(edit, assets, choices, root=root, episode=episode)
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
