"""将已导入的旧资料按项转入当前制作。预览只读，确认时重算来源、实物和目标依据。"""
import os
from contextlib import nullcontext
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile

from . import asset_review, delivery, legacy, legacy_materials, media, project, stages, storage, views


def _item_id(episode, item):
    record = {k:v for k,v in item.items() if k not in ('present','was_latest','id')}
    return media._fingerprint({'episode':episode,'record':record})


def _catalog(root, episode):
    base = f'分集/{episode}/'
    items = []
    index_path = media._file(root, base + '旧版素材索引.yaml')
    if index_path.exists():
        index = storage.read_yaml(index_path)
        legacy_materials.validate_index(index, episode)
        for group, kind in [('assets','asset'), ('versions','movie')]:
            for row in index[group]:
                item = {'kind':kind, **row}
                if kind == 'movie':
                    item['was_latest'] = row['version'] == index['latest_version']
                items.append(item)
    path = media._file(root, base + '旧版制作资料.yaml')
    if path.exists():
        archive = storage.read_yaml(path)
        legacy_materials.validate_archive(archive, episode)
        for document in archive['documents']:
            for row in document['items']:
                items.append({'kind':document['category'], 'source':document['source'],
                              'source_sha256':document['source_sha256'], **row})
    for item in items:
        item['id'] = _item_id(episode, item)
    return items


def catalog(root, episode):
    project.open_record(root, episode)
    return {'episode':episode, 'items':_catalog(root, episode)}


def _check_sync_source(audio, evidence, items):
    # 一个录音段落可有多行证据。只在双方均有明确且冲突的录音编号时拒绝。
    def recording(row):
        fields = row.get('fields', {})
        for key in ('录音编号','录音ID','录音 ID'):
            if fields.get(key):
                return fields[key].strip().casefold()
        labels = re.findall(r'(?<![a-z0-9])rec[-_]?\d+(?![a-z0-9])',row.get('section',''),re.I)
        return labels[-1].casefold() if labels else None

    source = items.get(audio.get('legacy',{}).get('item'),{})
    original, selected = recording(source), recording(evidence)
    if original and selected and original != selected:
        raise ValueError('同步偏移与所选音轨属于不同录音，请核对录音编号')


def check(root, episode, record, ledger, edit):
    """核对历史转入时的分工和来源。旧项目增量更新后已撤下的条目保留待核。"""
    items = {row['id']:row for row in _catalog(root, episode)}
    runs = {r['run_id']:r for r in record['stage_runs']}
    assets = {(a['id'],a['version']):a for a in ledger['assets']}
    missing = set()
    groups = [('asset',ledger['assets']), ('selection',ledger['selections']),
              ('selection',ledger.get('selection_history', [])), ('placement',edit['placements'])]
    for group, rows in groups:
        for row in rows:
            link = row.get('legacy')
            if not link:
                continue
            phase, kind, obj = '06', None, None
            if group == 'asset':
                phase = '05'
                kind = 'shot' if row.get('shot') else 'cue'
                obj = row.get(kind)
            else:
                asset = assets.get((row['asset'], row['version']), {})
                if asset.get('legacy', {}).get('item') != link['item']:
                    raise ValueError('旧版选条或剪辑段与登记素材的来源不同')
                if group == 'selection':
                    kind, obj = row['role'], row['object']
                    if 'run_id' in row and (row['run_id'],row['decided_by'],row.get('decision_ref')) != (
                            link['run'],link['decided_by'],link.get('decision_ref')):
                        raise ValueError('旧版选条与选条历史的签核不同')
            run = runs.get(link['run'])
            if (not run or run['stage'] != phase or not run['user_reply'] or
                    not stages.decision_matches(run,kind,obj,link['decided_by'],link.get('decision_ref'))):
                raise ValueError('旧版转入的阶段、对象或定稿人与原约定不同')
            for key in ('item','timing_item','sync_item'):
                if key in link and link[key] not in items:
                    missing.add(link[key])
            original = items.get(link['item'])
            if original:
                fields = ('source','locator','camera','take') if group == 'asset' else ('source','locator')
                if any(original.get(k) != link.get(k) for k in fields):
                    raise ValueError('旧版转入的来源位置或镜次与条目不符')
                if group == 'asset' and original.get('shot') and original['shot'] != row.get('shot'):
                    raise ValueError('旧版转入的镜号与原件不符')
            if group == 'selection':
                timing = items.get(link.get('timing_item'),{}).get('timing',{})
                _interval(row,timing,{})
                if evidence := items.get(link.get('sync_item')):
                    sync = row.get('sync')
                    if not sync or sync['offset_ms'] != evidence.get('timing',{}).get('sync_offset_ms'):
                        raise ValueError('旧版选条与同步记录的偏移不同')
                    _check_sync_source(assets[(sync['asset'],sync['version'])],evidence,items)
    return [{'episode':episode,'task':key,'reason':'旧版转入依据不在当前目录中，请核对原始条目和迁移版本'}
            for key in sorted(missing)]


def _find(items, key, kinds=None):
    matches = [item for item in items if item['id'] == key]
    if len(matches) != 1 or kinds and matches[0]['kind'] not in kinds:
        raise ValueError('请从本集 migrate catalog 指定唯一且类型相符的旧条目')
    return matches[0]


def _file(root, episode, item, mapping, source_root, movie):
    if (source_root is None) == ('path' not in mapping):
        raise ValueError('请指定已接回原件的 path 或旧作品的 --source-root')
    if source_root is not None:
        if item['kind'] not in ('asset','movie'):
            raise ValueError('此条目没有已登记的旧媒体路径，请明确指定已接回的实际文件')
        original = Path(source_root).resolve(strict=True)
        fmt, base = legacy._format(original)
        legacy._manifest(Path(root).resolve(),legacy._hash(os.fsencode(original)),fmt)
        # 只核对这一集、这一条映射。其他镜头改稿或原件刚补齐不影响转入。
        old = PurePosixPath(item['source']).parts[1]
        current = legacy._Episode(original,f'{base}/{old}',episode)
        if fmt == 'ai':
            current.ai(old)
        else:
            current.live()
        rows = current.versions if movie else current.assets
        if not any(_item_id(episode,dict(row,kind=item['kind'])) == item['id'] for row in rows):
            raise ValueError('旧作品中该条映射已改变，请重新核对迁移和预览')
        path = legacy._safe(original,item['source'])
        folder = '交付' if movie else '素材'
        relative = f'分集/{episode}/{folder}/旧版/{item["id"]}/{PurePosixPath(item["source"]).name}'
    else:
        relative = mapping['path']
        path = media._file(root,relative) if movie else media._source(root,episode,relative)
    if movie:
        delivery._portable_file(episode,relative)
    if not path.is_file() or not path.stat().st_size:
        raise ValueError('旧条目所指原件缺失或为空，请先核对实际媒体')
    sha = media._digest(path)
    if source_root is not None:
        # 已复制但探测或登记中断时，修正后的原件另存，兼容原来没有摘要目录的登记。
        previous = media._file(root,relative)
        if not previous.is_file() or media._digest(previous) != sha:
            relative = str(PurePosixPath(relative).parent / sha / PurePosixPath(relative).name)
    return relative, path, sha


def _copy(path, target, digest, *, write):
    if target.exists():
        if not target.is_file() or media._digest(target) != digest:
            raise ValueError('旧版转入位置已有不同内容，请保留双方版本')
        return
    if write:
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            staged = Path(tmp)/'source'
            shutil.copyfile(path,staged)
            if media._digest(staged) != digest:
                raise ValueError('复制期间原件已改变，请重新预览')
            os.link(staged,target)


def _snapshot(root, episode, name):
    path = media._file(root,f'分集/{episode}/{name}')
    return media._digest(path) if path.exists() else None


def _backup(root, episode, name, expected):
    path = media._file(root,f'分集/{episode}/{name}')
    raw = path.read_bytes() if path.exists() else None
    if (legacy._hash(raw) if raw is not None else None) != expected:
        raise ValueError('预览后目标原稿已改变，请重新核对')
    if raw is not None:
        folder = '剪辑原稿' if name == '剪辑.yaml' else '转入原稿'
        views._save_sheet(root,f'分集/{episode}/{folder}/{expected}.yaml',raw)


def _confirm(preview, apply, *, done=False):
    digest = media._fingerprint(preview)
    if apply is not None and not done and digest != apply:
        raise ValueError('旧来源、原件、约定或目标状态已变化，请重新预览')
    return {**preview,'preview_sha256':digest,'state':'already_applied' if done else 'preview'}


def _import_file(root, episode, run, actor, items, item, mapping, source_root, apply, preview):
    movie = mapping['action'] == 'candidate'
    relative, path, sha = _file(root,episode,item,mapping,source_root,movie)
    target = media._file(root,relative) if source_root is not None else path
    _copy(path,target,sha,write=False)
    preview.update(path=relative,sha256=sha)
    if movie:
        review = _find(items,mapping['review_item'],{'review'}) if 'review_item' in mapping else None
        report = {'episode':episode, 'version':item['version'], 'path':relative, 'sha256':sha,
                  'legacy':preview['legacy'], 'source':item['source'], 'historical_review':review,
                  'status':'待本版终审'}
        data = project._record_bytes(report)
        name = f'分集/{episode}/交付/旧版/候选-{legacy._hash(data)}.yaml'
        output = media._file(root,name)
        if output.exists() and output.read_bytes() != data:
            raise ValueError('已保存的候选来源说明有改动')
        preview.update(candidate=report,record=name)
        result = _confirm(preview,apply,done=output.exists() and target.is_file())
        if apply and result['state'] == 'preview':
            _copy(path,target,sha,write=True)
            views._save_sheet(root,name,data)
            result['state'] = 'applied'
        return result

    shot = mapping.get('shot',item.get('shot'))
    cue = mapping.get('cue')
    if item.get('shot') and shot != item['shot']:
        raise ValueError('旧条目已绑定其他镜号，请先核对原映射')
    if item.get('needs_confirmation') and not shot:
        raise ValueError('旧条目的镜号待确认，请明确填写 shot')
    for key in ('camera','take'):
        if item.get(key):
            preview['legacy'][key] = item[key]
    preview.update(shot=shot,cue=cue)
    versions, choices = media._indexes(root,episode,media._ledger(root,episode))
    shots, cues = media._objects(root,episode)
    if (shot and shot not in shots) or (cue and cue not in cues):
        raise ValueError('请核对当前分镜中的镜号或声音事件')
    layers = None
    if 'layers' in mapping:
        layers = media.resolve_layers(root,episode,mapping['source'],mapping['layers'],versions,choices)
        preview['layers'] = layers
    old = versions.get((mapping['asset'],mapping['version']))
    expected = {'path':relative,'sha256':sha,'shot':shot,'cue':cue,
                'source':mapping['source'],'legacy':preview['legacy'],'layers':layers}
    if old and any(old.get(k) != v for k,v in expected.items()):
        raise ValueError('当前素材编号与版本已有不同内容或来源，请保留原登记')
    result = _confirm(preview,apply,done=bool(old and target.is_file()))
    if apply and result['state'] == 'preview':
        _copy(path,target,sha,write=True)
        _backup(root,episode,'素材索引.yaml',preview['target_sha256'])
        result['asset_record'] = media._register(root,episode,run,mapping['asset'],mapping['version'],
            relative,mapping['source'],shot,cue,layers=layers,
            legacy=preview['legacy'],expected_sha256=sha,expected_index_sha256=preview['target_sha256'])
        result['state'] = 'applied'
    return result


def _interval(mapping, timing, fallback):
    values = []
    for key in ('source_in_ms','source_out_ms'):
        value = mapping.get(key,timing.get(key,fallback.get(key)))
        if type(value) is not int:
            raise ValueError('缺少明确的源入出点，请核对旧记录并补充毫秒位置')
        if key in timing and value != timing[key]:
            raise ValueError('填写的源区间与指定旧选段不同')
        values.append(value)
    return dict(zip(('source_in_ms','source_out_ms'),values))


def _select(root,episode,run,actor,items,mapping,timing,preview,apply):
    ledger = media._ledger(root,episode)
    assets,picks = media._indexes(root,episode,ledger)
    key = (mapping['role'],mapping['object'])
    asset = assets.get((mapping['asset'],mapping['version']))
    if not asset or asset.get('legacy',{}).get('item') != mapping['item']:
        raise ValueError('请先按这条旧来源登记实际素材版本')
    if asset.get('shot') and key[0] == 'picture' and key[1] != asset['shot']:
        raise ValueError('选条镜号与转入原件的镜号不同')
    entry = {'role':key[0],'object':key[1],'asset':asset['id'],'version':asset['version'],
             'legacy':preview['legacy'],**_interval(mapping,timing,{})}
    if any(k in mapping for k in ('sync_item','sync_asset','sync_version')):
        audio = assets.get((mapping.get('sync_asset'),mapping.get('sync_version')))
        evidence = _find(items,mapping.get('sync_item'))
        offset = evidence.get('timing',{}).get('sync_offset_ms')
        if key[0] != 'picture' or not audio or type(offset) is not int:
            raise ValueError('外录同步须有对应的旧偏移、画面及已登记的音轨版本')
        _check_sync_source(audio,evidence,{r['id']:r for r in items})
        entry['sync'] = {'asset':audio['id'],'version':audio['version'],'sha256':audio['sha256'],'offset_ms':offset}
    previous = picks.get(key)
    changed = media.apply_selection(root,episode,ledger,entry,run,actor)
    preview.update(selection=entry,previous=previous,sha256=asset['sha256'])
    result = _confirm(preview,apply,done=not changed)
    if apply and changed:
        _backup(root,episode,'素材索引.yaml',preview['target_sha256'])
        media._save(root,episode,'素材索引.yaml',ledger)
        result['state'] = 'applied'
    return result


def _place(root,episode,mapping,timing,preview,apply):
    ledger = media._ledger(root,episode)
    assets,picks = media._indexes(root,episode,ledger)
    role, obj = mapping['role'],mapping['object']
    pick = picks.get((role,obj))
    if not pick or pick.get('legacy',{}).get('item') != mapping['item']:
        raise ValueError('请先确认此旧素材的选条')
    asset = assets[(pick['asset'],pick['version'])]
    asset_review.verify_source(root,episode,asset)
    start = mapping.get('timeline_ms',timing.get('timeline_ms'))
    if type(start) is not int or timing.get('timeline_ms',start) != start:
        raise ValueError('需明确与旧记录一致的成片落点，单位毫秒')
    slot = {'id':mapping['id'],'asset':pick['asset'],'version':pick['version'],'selection':role,
            'object':obj,'stream':asset_review.stream_for(asset,role),'track':mapping['track'],
            'timeline_ms':start,'legacy':preview['legacy'],**_interval(mapping,timing,pick)}
    end = start + slot['source_out_ms'] - slot['source_in_ms']
    if timing.get('timeline_out_ms',end) != end:
        raise ValueError('旧成片区间与源区间长度不同，请单独处理变速')
    if 'sync_to' in mapping:
        slot['sync_to'] = mapping['sync_to']
    edit = media._edit(root,episode)
    preview.update(placement=slot,selection=pick,base_sha256=media._fingerprint(edit),sha256=asset['sha256'])
    old = next((p for p in edit['placements'] if p['id'] == slot['id']),None)
    if old and old != slot:
        raise ValueError('同号剪辑段已有手工改动，请保留原版并另选编号')
    if not old:
        edit['placements'].append(slot)
    stale = media.validate_edit(edit,assets,picks,root=root,episode=episode)
    if slot['id'] in stale:
        raise ValueError('待转入区间的选条、同步或素材依据需要复核')
    result = _confirm(preview,apply,done=bool(old))
    if apply and not old:
        _backup(root,episode,'剪辑.yaml',preview['target_sha256'])
        media._save(root,episode,'剪辑.yaml',edit)
        result['state'] = 'applied'
    return result


def transfer(root,episode,run,actor,mapping,*,source_root=None,apply=None):
    storage.validate_data(mapping,'legacy-transfer.json','旧资料映射')
    action = mapping['action']
    if source_root is not None and action not in ('register','candidate'):
        raise ValueError('仅转入实际文件时使用 --source-root')
    with project.project_lock(root) if apply is not None else nullcontext():
        phase = {'register':'05','select':'06','place':'06','candidate':'07'}[action]
        agreement = media._run(root,episode,run,phase)
        kind = mapping['role'] if action == 'select' else None
        obj = mapping.get('object')
        items = catalog(root,episode)['items']
        item = _find(items,mapping['item'],{'movie'} if action == 'candidate' else
                     {'asset','recording','log','voice','narration','assets'})
        if action == 'register':
            if 'layers' in mapping and mapping['source'] != 'composite':
                raise ValueError('仅合成素材可登记实际输入层')
            if mapping['source'] == 'composite' and not mapping.get('layers'):
                raise ValueError('合成版本须在 layers 明确实际输入层')
            obj = mapping.get('shot',item.get('shot')) or mapping.get('cue')
            kind = 'shot' if mapping.get('shot',item.get('shot')) else 'cue'
        if stages.decider_for(agreement,kind,obj) != actor:
            raise ValueError('转入须由本轮对应对象的定稿人确认')
        provenance = {'item':item['id'],'source':item['source'],'run':run,'decided_by':actor}
        if 'locator' in item:
            provenance['locator'] = item['locator']
        provenance.update(stages.decision_fields(agreement,kind,obj))
        preview = {'project_id':project.open_record(root)['project_id'],'episode':episode,
                   'mapping':mapping,'legacy':provenance,'source_record':item,
                   'agreement_sha256':media._fingerprint(agreement)}
        if action != 'candidate':
            preview['target_sha256'] = _snapshot(root,episode,'剪辑.yaml' if action == 'place' else '素材索引.yaml')
            preview['board_sha256'] = _snapshot(root,episode,'分镜.yaml')
        if action in ('register','candidate'):
            return _import_file(root,episode,run,actor,items,item,mapping,source_root,apply,preview)
        timing = {}
        for key in ('timing_item','sync_item'):
            if key in mapping:
                evidence = _find(items,mapping[key])
                provenance[key] = evidence['id']
                preview[key] = evidence
                if key == 'timing_item':
                    timing = evidence.get('timing',{})
                    fields = {'source_in_ms','source_out_ms'}
                    if action == 'place':
                        fields.update(('timeline_ms','timeline_out_ms'))
                    if not fields.intersection(timing):
                        raise ValueError('指定的旧时码条目没有可用于本次转入的区间')
                    if mapping['role'] == 'picture':
                        labels = evidence.get('fields',{})
                        known = {item.get('shot'),item.get('old_shot'),mapping['object']}
                        if any(labels.get(k) and labels[k] not in known for k in ('镜头编号','镜号','对应场景/镜头','对应分镜')):
                            raise ValueError('指定的旧时码属于不同镜号，请核对选段')
        if action == 'select':
            return _select(root,episode,run,actor,items,mapping,timing,preview,apply)
        return _place(root,episode,mapping,timing,preview,apply)


def add_commands(group):
    for name,help_text in [('catalog','查看可转入的旧条目、位置和来源编号'),
                           ('transfer','逐项预览或确认旧资料转入')]:
        cmd = group.add_parser(name,help=help_text,description=help_text)
        cmd.add_argument('project',type=Path)
        cmd.add_argument('--episode',required=True)
        cmd.add_argument('--json',action='store_true')
        if name == 'transfer':
            cmd.add_argument('--file',required=True,type=Path,help='本次选择及映射的 YAML')
            cmd.add_argument('--run',required=True)
            cmd.add_argument('--decided-by',required=True,choices=('human','ai'))
            cmd.add_argument('--source-root',type=Path,help='已关联的旧作品根，确认后仅复制指定原件')
            cmd.add_argument('--apply',help='确认这一次预览返回的完整 preview_sha256')


def dispatch(args):
    if args.action == 'catalog':
        return catalog(args.project,args.episode)
    return transfer(args.project,args.episode,args.run,args.decided_by,storage.read_yaml(args.file),
                    source_root=args.source_root,apply=args.apply)
