"""携带作品的结构化记录、文字剧本，以及有采用或定稿依据的工单原件。"""
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import zipfile
import zlib

import yaml

from . import identity, project, storage


_MANIFEST = '交接清单.json'
_FILTER_RECEIPT = '交接/.muxia-filtered-sources.json'
_FORMAT = 'muxia.project-records'
_MAX_MEMBER = 4 * 1024 * 1024
_MAX_TOTAL = 32 * 1024 * 1024
_MAX_ARCHIVE = 40 * 1024 * 1024
_MAX_FILES = 2048
_VOICE_CARDS = '系列设定/声音卡.yaml'
_VOICE_TASKS = '提示词/语音任务.yaml'
_CREATIVE_TASKS = '提示词/创作任务.yaml'
_SERIES = '系列设定/系列设定.yaml'
_FIELD_NOTES = '现场批注.yaml'
_MEDIA = '素材索引.yaml'
_EDIT = '剪辑.yaml'
_DELIVERY = '交付登记.yaml'
_JOBS = '生成交接.yaml'
_PUBLISH = '发布委托.yaml'
_OLD_SERIES = '系列设定/旧版制作资料.yaml'
_OLD_EPISODE = '旧版制作资料.yaml'
_OLD_INDEX = '旧版素材索引.yaml'
_SUBTITLE = re.compile(r'分集/(EP[0-9]{2,4})/工作单/字幕/字幕-([a-f0-9]{64})\.(?:srt|vtt)')
_V4_FILES = {_PUBLISH, _OLD_SERIES, _OLD_EPISODE, _OLD_INDEX, '字幕文件'}
_VOICE_SHEET = re.compile(r'分集/(EP[0-9]{2,4})/工作单/语音/([A-Za-z0-9][A-Za-z0-9_-]{0,63})/([a-f0-9]{64})\.md')
_CREATIVE_SHEET = re.compile(r'分集/(EP[0-9]{2,4})/工作单/创作/(image|video|music)/([A-Za-z0-9][A-Za-z0-9_-]{0,63})/([a-f0-9]{64})\.md')
_PROJECT_FILES = ('项目.yaml', '立项稿.yaml', _VOICE_CARDS, _SERIES, _OLD_SERIES, identity.FILE)
_EPISODE_FILES = ('制作记录.yaml', '分镜.yaml', '剧本.fountain', _VOICE_TASKS,
                  _CREATIVE_TASKS, _FIELD_NOTES, _MEDIA, _EDIT, _DELIVERY, _JOBS, _PUBLISH, _OLD_EPISODE, _OLD_INDEX)
_V3_FILES = {_SERIES, _CREATIVE_TASKS, _FIELD_NOTES, _MEDIA, _EDIT, _DELIVERY, _JOBS, '创作工单'}
_STRICT_SCHEMAS = {identity.FILE: 'identity.json', _VOICE_CARDS: 'voice-cards.json', _VOICE_TASKS: 'voice-tasks.json',
                   _SERIES: 'series.json', _MEDIA: 'media.json', _EDIT: 'edit.json',
                   _CREATIVE_TASKS: 'creative-tasks.json'}
_PRIVATE_DIRS = {'private', 'personal', 'local', '私密', '私人资料', '制作项目',
                 '.yunxia', '.ssh', '.aws', '.gnupg', '.kube'}


class _PortableDumper(yaml.SafeDumper):
    def ignore_aliases(self, value):
        return True


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _pick(data, fields):
    return {key: data[key] for key in fields if key in data}


def _member_type(name):
    if name in _PROJECT_FILES:
        return name, None
    parts = name.split('/')
    if len(parts) >= 3 and parts[0] == '分集':
        relative = '/'.join(parts[2:])
        if relative in _EPISODE_FILES:
            return relative, project._episode_id(parts[1])
        if match := _SUBTITLE.fullmatch(name):
            return '字幕文件', project._episode_id(match[1])
        if match := _VOICE_SHEET.fullmatch(name):
            from .prompts import validate_task_id
            validate_task_id(match[2])
            return '语音工单', project._episode_id(match[1])
        if match := _CREATIVE_SHEET.fullmatch(name):
            from .creative import sheet_path
            sheet_path(*match.groups())
            return '创作工单', project._episode_id(match[1])
    raise ValueError(f'记录包含未允许的成员：{name!r}')


def _has_private_directory(path):
    # Windows 会忽略目录名末尾的点和空格。两种分隔符均由 PureWindowsPath 识别。
    return any(part.rstrip(' .').casefold() in _PRIVATE_DIRS for part in path.parts)


def _portable_pointer(relative):
    path = PureWindowsPath(relative)
    if (path.anchor or not path.parts or '\\' in relative or '\0' in relative or _has_private_directory(path)
            or any(not part or part.startswith('.') or ':' in part for part in relative.split('/'))):
        raise ValueError('阶段成果的路径须为可交接的作品内相对路径，请核对本机或私密位置')


def _portable_identifier(value):
    path = PureWindowsPath(value)
    if (path.anchor or '://' in value or value.startswith(('~/', '~\\'))
            or '..' in path.parts or _has_private_directory(path)):
        raise ValueError('素材标识、版本和声音来源请使用可交接的名称，请把本机绑定另存')


def _public_evidence(text):
    # 可交接的证据为观察文字、作品内指针或公开出处。文件不随文字引用而展开。
    from .delivery import _public_locator
    from .jobs import _public
    _public_locator(text)
    public_words = re.sub(r'https?://[^\s]+', ' ', text, flags=re.IGNORECASE)
    if public_words.strip():
        _public(public_words)
        _portable_identifier(public_words)


def _storyboard_fields(data):
    board = _pick(data, ('episode',))
    board['shots'] = []
    for original in data['shots']:
        shot = _pick(original, ('id', 'scene', 'shoot_order', 'camera', 'sound', 'check',
                                'line_ids', 'planned_duration_s'))
        picture = original['picture']
        shot['picture'] = _pick(picture, ('method', 'intent'))
        if 'references' in picture:
            refs = []
            for reference in picture['references']:
                _portable_identifier(reference['asset'])
                if 'version' in reference:
                    _portable_identifier(reference['version'])
                refs.append(_pick(reference, ('role', 'asset', 'version')))
            shot['picture']['references'] = refs
        if 'transition_in' in original:
            shot['transition_in'] = _pick(original['transition_in'], ('from', 'kind'))
        board['shots'].append(shot)
    if 'sound_cues' in data:
        cues = []
        for original in data['sound_cues']:
            cue = _pick(original, ('id', 'kind', 'source', 'owner', 'line', 'line_ids', 'intent'))
            _portable_identifier(cue['source'])
            if 'start' in original:
                cue['start'] = _pick(original['start'], ('shot', 'offset_s'))
            if 'span' in original:
                cue['span'] = _pick(original['span'], ('from_shot', 'through_shot'))
            cues.append(cue)
        board['sound_cues'] = cues
    return board


def _has_yaml_annotations(raw):
    """注释、锚点名和标签可能记录本机信息。引号内的 # 属于所选字段的正文。"""
    if not any(mark in raw for mark in (b'#', b'&', b'*', b'!', b'%')):
        return False
    text = raw.decode('utf-8-sig')
    end = 0
    for token in yaml.scan(text):
        start = token.start_mark.index
        if '#' in text[end:start] or isinstance(token, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken,
                                                        yaml.tokens.TagToken, yaml.tokens.DirectiveToken)):
            return True
        if isinstance(token, yaml.tokens.ScalarToken) and token.style in ('|', '>'):
            if '#' in text[start:token.end_mark.index].splitlines()[0]:
                return True
        end = max(end, token.end_mark.index)
    return False


def _portable_data(name, raw, *, from_archive=False, preserve_bytes=True):
    kind, episode = _member_type(name)
    if kind in ('剧本.fountain', '语音工单', '创作工单', '字幕文件'):
        text = raw.decode('utf-8-sig')
        if any(ord(char) < 32 and char not in '\t\n\r\f' for char in text):
            raise ValueError(f'{name} 须为 UTF-8 纯文字')
        return raw

    if from_archive:
        # 发行格式生成完全展开的字段。限制结构化输入，避免小型别名图膨胀成大记录。
        try:
            if any(isinstance(event, yaml.events.AliasEvent) for event in yaml.parse(raw)):
                raise ValueError(f'{name} 记录包中的 YAML 不支持别名引用')
        except yaml.YAMLError as exc:
            raise ValueError(f'{name} 不是有效 YAML') from exc
    data = storage.parse_yaml(raw, name)
    if kind == '立项稿.yaml':
        storage.validate_data(data, 'brief.json', name)
        portable = _pick(data, ('premise', 'audience', 'constraints', 'target_duration_s'))
    elif kind == '分镜.yaml':
        storage.validate_data(data, 'storyboard.json', name)
        portable = _storyboard_fields(data)
    elif kind == _FIELD_NOTES:
        from . import field_notes
        field_notes.validate_notes(data, episode)
        for take in data.get('takes', []):
            _public_evidence(take['comment'])
        if any(note['status'] == 'applying' for note in [*data['notes'], *data.get('takes', [])]):
            raise ValueError('现场批注正在写入源稿，请先在原作品重试合并，再交接')
        portable = data
    elif kind in (_OLD_SERIES, _OLD_EPISODE, _OLD_INDEX):
        from . import legacy_materials
        if kind == _OLD_INDEX:
            legacy_materials.validate_index(data, episode)
        else:
            legacy_materials.validate_archive(data, episode)
        portable = data
    elif kind == _PUBLISH:
        from . import publish
        publish.validate_ledger(data, episode)
        portable = data
    elif kind == _DELIVERY:
        from . import delivery
        delivery.validate_ledger(data, episode)
        portable = data
    elif kind == _JOBS:
        from . import jobs
        jobs.validate_ledger(data, episode)
        portable = data
    elif kind in _STRICT_SCHEMAS:
        storage.validate_data(data, _STRICT_SCHEMAS[kind], name)
        if kind in (_VOICE_TASKS, _CREATIVE_TASKS):
            for task in data['tasks']:
                references = [task.get('reference', {})] if kind == _VOICE_TASKS else task.get('references', [])
                for reference in references:
                    for field in ('asset', 'version'):
                        if field in reference:
                            _portable_identifier(reference[field])
        if kind in (_MEDIA, _EDIT):
            for group in ('assets','selections','selection_history','placements'):
                for row in data.get(group,[]):
                    if 'legacy' in row:
                        origin = row['legacy']
                        _portable_pointer(origin['source'])
                        for field in ('camera','take','locator'):
                            if field in origin:
                                _portable_identifier(origin[field])
        if kind == _MEDIA:
            for row in data.get('reviews', []):
                _public_evidence(row['evidence'])
                if 'follow_up' in row:
                    _public_evidence(row['follow_up'])
            for asset in data['assets']:
                for layer in asset.get('layers', []):
                    _public_evidence(layer['name'])
                _portable_pointer(asset['path'])
                if not asset['path'].startswith((f'分集/{episode}/素材/', '共享素材/')):
                    raise ValueError('媒体账本须引用本集素材或共享素材中的作品内路径')
        # 这些 schema 的各层均拒绝未允许的字段。媒体只交接索引。
        portable = data
    else:
        project._validate_record(data, name, episode)
        identity = ('episode',) if episode else ('project_id', 'title')
        fields = ('schema_version', *identity, 'stage_runs')
        portable = _pick(data, (*fields, 'voice_adoptions', 'creative_adoptions', 'dialogue_index', 'line_facts') if episode else fields)
        # 轮次 schema 拒绝未知字段，包括修订和成果的嵌套字段。
        for run in portable['stage_runs']:
            for item in [run, *run.get('work_items', []), *run.get('assessments', [])]:
                if 'artifact' in item:
                    _portable_pointer(item['artifact']['path'])
    if from_archive and data != portable:
        raise ValueError(f'{name} 包含未允许交接的字段')
    if preserve_bytes and data == portable and not _has_yaml_annotations(raw):
        return raw
    # 只在需要剔除本机字段或注释时生成可交接副本。
    return yaml.dump(portable, Dumper=_PortableDumper, allow_unicode=True,
                     sort_keys=False).encode('utf-8')


def _read_source(root, name):
    path = storage.safe_target(root, name)
    if not os.path.lexists(path):
        return None
    if path != path.resolve() or not path.is_file() or path.stat().st_nlink > 1:
        raise ValueError(f'交接文件须是作品中的普通原件：{name}')
    with path.open('rb') as stream:
        data = stream.read(_MAX_MEMBER + 1)
    if len(data) > _MAX_MEMBER:
        raise ValueError(f'单份交接记录不能超过 {_MAX_MEMBER} 字节：{name}')
    return data


def _sheet_member(name):
    if match := _VOICE_SHEET.fullmatch(name):
        return match, 2
    if match := _CREATIVE_SHEET.fullmatch(name):
        return match, 3
    if match := _SUBTITLE.fullmatch(name):
        return match, 4
    return None, 0


def _v4_fields(kind, data):
    if kind in (_VOICE_TASKS, _CREATIVE_TASKS):
        # 早期格式要求所有平台稿都给出型号。仅凭语音入口定位的工单需使用新版。
        return any('parameters' in task or
                   (task['target']['mode'] == 'platform' and 'model' not in task['target'])
                   for task in data['tasks'])
    if kind == _SERIES:
        return 'lessons' in data or any('date' in fact or 'verification' in fact for fact in data['facts'].values())
    if kind == _DELIVERY:
        return any(bool({'basis_run', 'costs', 'hypothesis', 'lesson', 'method', 'disclosure'} & event.keys())
                   or (event['type'] == 'retrospective' and 'review_id' in event) for event in data['events'])
    if kind == _JOBS:
        return any('executor' in job for job in data['jobs'])
    if kind == _FIELD_NOTES:
        return 'takes' in data
    if kind == _EDIT:
        return 'subtitles' in data or any('sync_to' in row for row in data['placements'])
    if kind == _MEDIA:
        return ('reviews' in data or any('layers' in a or 'line_sha256' in a.get('origin', {}) for a in data['assets'])
                or any('source_in_ms' in row or 'take_id' in row for row in
                       [*data['selections'], *data.get('selection_history', [])]))
    return False


def _v5_fields(kind, data):
    if kind in ('项目.yaml','制作记录.yaml'):
        for run in data['stage_runs']:
            if ('decisions' in run or any('approval' in w for w in run.get('work_items',[]))
                    or any('sequence' in a or 'filtered_copies' in a for a in run.get('assessments',[]))):
                return True
    if kind == _JOBS:
        return any('grant' in j or j['status'] == 'cancelled' for j in data['jobs'])
    if kind == _FIELD_NOTES:
        return any(n.get('field') in ('insert','line_ids') or 'decision_ref' in n.get('merge',{})
                   for n in [*data['notes'],*data.get('takes',[])])
    if kind == _EDIT:
        return 'timing_receipt' in data or any('timing' in p or 'legacy' in p for p in data['placements'])
    if kind == _MEDIA:
        return any('legacy' in row or 'decision_ref' in row
                   for group in ('assets','selections','selection_history','reviews') for row in data.get(group,[]))
    return False


def _run_artifacts(run):
    if 'artifact' in run:
        yield run['artifact'], {}, run['status'] == '已完成'
    for work in run.get('work_items', []):
        if 'artifact' in work:
            yield work['artifact'], {'work_item': work['id']}, work['status'] == 'done'
    for assessment in run.get('assessments', []):
        detail = {'assessment': assessment['object'], 'verdict': assessment['verdict']}
        yield assessment['artifact'], detail, assessment['verdict'] == 'approve'


def _sheet_scope(files, project_id, *, archive_version=None):
    """读取采用和签核依据。早期格式只为它当时支持的工单种类携带原件。"""
    claims = {}
    version = 1
    for name, raw in files.items():
        kind, episode = _member_type(name)
        if kind == identity.FILE:
            registered = identity.validate(storage.parse_yaml(raw,name),project_id)
            if any(f'分集/{slot}/制作记录.yaml' not in files for slot in registered):
                raise ValueError('身份表中已有永久编号的分集缺少制作记录')
            version = 6
        if (kind in ('项目.yaml','制作记录.yaml',_JOBS,_FIELD_NOTES,_EDIT,_MEDIA)
                and _v5_fields(kind,storage.parse_yaml(raw,name))):
            version = max(version,5)
        if kind in _V4_FILES:
            version = max(version, 4)
            if kind == _PUBLISH and storage.parse_yaml(raw, name)['project_id'] != project_id:
                raise ValueError(f'{name} 属于另一个作品')
        elif kind in _V3_FILES:
            version = max(3, version)
            if kind != '创作工单' and _v4_fields(kind, storage.parse_yaml(raw, name)):
                version = max(version, 4)
            if kind in (_DELIVERY, _JOBS) and storage.parse_yaml(raw, name)['project_id'] != project_id:
                raise ValueError(f'{name} 属于另一个作品')
        elif kind in (_VOICE_CARDS, _VOICE_TASKS, '语音工单'):
            version = max(2, version)
            if kind == _VOICE_TASKS and _v4_fields(kind, storage.parse_yaml(raw, name)):
                version = max(version, 4)
        elif kind == '分镜.yaml':
            cues = storage.parse_yaml(raw, name).get('sound_cues', ())
            if any('owner' in cue or 'line_ids' in cue for cue in cues):
                version = max(2, version)
        elif kind in ('项目.yaml', '制作记录.yaml'):
            record = storage.parse_yaml(raw, name)
            if any({'work_items', 'assessments', 'continued_as'} & run.keys() for run in record['stage_runs']):
                version = max(version, 4)
            if kind == '项目.yaml':
                continue
            if 'dialogue_index' in record or 'line_facts' in record:
                version = max(version, 4)
            for key, required in [('voice_adoptions', 2), ('creative_adoptions', 3)]:
                if key not in record:
                    continue
                version = max(version, required)
                for adopted in record[key]:
                    if key == 'voice_adoptions':
                        from .views import voice_sheet_path
                        sheet = voice_sheet_path(episode, adopted['task'], adopted['sha256'])
                    else:
                        from .creative import sheet_path
                        sheet = sheet_path(episode, adopted['kind'], adopted['task'], adopted['sha256'])
                    claim = claims.setdefault(sheet, {})
                    source = adopted['source_sha256']
                    if claim.setdefault('source_sha256', source) != source:
                        raise ValueError(f'同一工单的采用来源不一致：{sheet}')
            for run in record['stage_runs']:
                for artifact, _, carry in _run_artifacts(run):
                    if not carry:
                        continue
                    match, required = _sheet_member(artifact['path'])
                    if not match or (archive_version is not None and archive_version < required):
                        continue
                    version = max(version, required)
                    _member_type(artifact['path'])
                    if match[1] != episode or match.groups()[-1] != artifact['sha256']:
                        raise ValueError(f'{episode} 的工单与签核回执不符')
                    claim = claims.setdefault(artifact['path'], {})
                    if claim.setdefault('size_bytes', artifact['size_bytes']) != artifact['size_bytes']:
                        raise ValueError(f'{episode} 的同一工单有冲突的签核长度')
    return claims, version


def _verify_sheets(files, claims):
    actual = {name for name in files if _sheet_member(name)[0]}
    if actual != claims.keys():
        raise ValueError('工单成员与本集采用或阶段签核范围不符')
    for name, claim in claims.items():
        match, version = _sheet_member(name)
        raw = files[name]
        if version == 2:
            from .views import voice_sheet_source
            episode, task, digest = match.groups()
            source = voice_sheet_source(raw, episode, task)
        elif version == 3:
            from .creative import sheet_source
            episode, kind, task, digest = match.groups()
            source = sheet_source(raw, episode, kind, task)
        else:
            _, digest = match.groups()
            source = None
            first = raw.decode('utf-8-sig').splitlines()
            if (not first or (name.endswith('.vtt') and first[0] != 'WEBVTT')
                    or (name.endswith('.srt') and not first[0].isdigit()) or b' --> ' not in raw):
                raise ValueError(f'已签核的字幕文件格式不符：{name}')
        if (digest != _digest(raw) or ('size_bytes' in claim and claim['size_bytes'] != len(raw))
                or ('source_sha256' in claim and claim['source_sha256'] != source)):
            raise ValueError(f'工单内容或来源与登记版本不符：{name}')


def _make_zip(files, project_id, version, filtered):
    manifest = {'format': _FORMAT, 'version': version, 'project_id': project_id,
                'files': {name: _digest(raw) for name, raw in files.items()}}
    if filtered:
        manifest['filtered_sources'] = filtered
    index = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode('utf-8')
    entries = {**files, _MANIFEST: index}
    if (len(entries) > _MAX_FILES or sum(map(len, entries.values())) > _MAX_TOTAL
            or any(len(value) > _MAX_MEMBER for value in entries.values())):
        raise ValueError('交接文件的数量或字节数超过记录包限额')
    result = io.BytesIO()
    with zipfile.ZipFile(result, 'w') as archive:
        for name in sorted(entries):
            # 固定成员时间、类型与顺序。纯文字包使用 store，摘要与 zlib 版本无关。
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100600 << 16
            archive.writestr(info, entries[name])
    return result.getvalue()


def _companions(files):
    """从登记推导另带清单。只列位置和已有摘要，不打开或收录包外文件。"""
    from . import delivery

    rows = {}

    def add(path, purpose, digest=None):
        row = {'path':path, 'purpose':purpose}
        if digest:
            row['sha256'] = digest
        rows[path, digest or ''] = row

    for name, raw in files.items():
        kind, episode = _member_type(name)
        if kind == _MEDIA:
            for asset in storage.parse_yaml(raw, name)['assets']:
                add(asset['path'], '素材原件', asset['sha256'])
        elif kind == _FIELD_NOTES:
            notes = {n['id']:n for n in storage.parse_yaml(raw, name)['notes']}
            for note in notes.values():
                if note['field'] != 'line_ids' or note['status'] == 'applied':
                    continue
                parent = notes[note['requires']]
                if parent['status'] == 'applied' and parent['base'].get('after_row'):
                    digest = parent['merge']['before_sha256']
                    add(f'分集/{episode}/现场批注原稿/{digest}.fountain', '补词行号核对原稿', digest)
        elif kind == _DELIVERY:
            ledger = storage.parse_yaml(raw, name)
            for event in ledger['events']:
                report = delivery._artifact_name(episode, event)
                add(report, '渠道资料' if event['type'] == 'package' else '交付登记原件',
                    _digest(delivery._artifact_bytes(ledger, event)))
                if event['type'] == 'review':
                    movie = event['candidate']
                    add(movie['path'], '终审成片', movie['sha256'])
                    if handoff := event.get('handoff'):
                        add(handoff['path'], '手剪交接原件', handoff['sha256'])
                    if PurePosixPath(movie['path']).parts[3:4] == ('粗剪',):
                        add(str(PurePosixPath(movie['path']).with_name('导出记录.yaml')), '粗剪导出依据')
                elif event['type'] == 'package':
                    folder = PurePosixPath(report).parent
                    add(str(folder / event['movie_file']), '渠道成片', event['movie_sha256'])
                    if cover := event.get('cover'):
                        add(cover['path'], '封面原件', cover['sha256'])
                        add(str(folder / ('封面'+PurePosixPath(cover['path']).suffix.lower())), '渠道封面', cover['sha256'])
    return [rows[key] for key in sorted(rows)]


def _contents_summary(files, filtered):
    from . import media
    checks = []
    companions = _companions(files)
    for name, contents in sorted(files.items()):
        if _member_type(name)[0] not in ('项目.yaml', '制作记录.yaml'):
            continue
        for run in storage.parse_yaml(contents, name)['stage_runs']:
            for artifact, detail, _ in _run_artifacts(run):
                raw = files.get(artifact['path'])
                status = 'not_in_pack'
                if raw is not None:
                    status = ('matched' if len(raw) == artifact['size_bytes']
                              and _digest(raw) == artifact['sha256'] else 'changed')
                    if status == 'changed' and filtered.get(artifact['path']) == {
                            'sha256': artifact['sha256'], 'size_bytes': artifact['size_bytes']}:
                        status = 'filtered_copy'
                checks.append({'scope': run['scope'], 'run_id': run['run_id'],
                               'path': artifact['path'], 'sha256':artifact['sha256'], 'status': status, **detail})
                episode = run['scope']
                if (not detail and status != 'matched' and episode != '项目'
                        and artifact['path'] in (f'分集/{episode}/{_MEDIA}', f'分集/{episode}/{_EDIT}')):
                    copy = media.signed_copy(episode, PurePosixPath(artifact['path']).name, artifact['sha256'])
                    companions.append({'path':copy, 'purpose':'历史签核原件（如有）', 'sha256':artifact['sha256']})
    notice = '交接所列制作记录和已登记的工单原稿。媒体只交接索引。'
    if any(row['status'] == 'filtered_copy' for row in checks):
        notice += 'filtered_copy 表示已签核源稿经过字段或注释筛选。'
    if companions:
        notice += ' 按需另带对应版本，清单依据登记生成。请在原机核对文件是否还在，同路径不同版本须分开保管。'
    return {'notice': notice, 'included_files': sorted(files), 'artifact_checks': checks, 'companions':companions}


def _inherited_filters(root, project_id, files, projected):
    raw = _read_source(root, _FILTER_RECEIPT)
    if raw is None:
        return {}
    receipt = json.loads(raw, object_pairs_hook=_json_object)
    if (not isinstance(receipt, dict) or receipt.get('project_id') != project_id
            or not isinstance(receipt.get('files'), dict)):
        raise ValueError('字段筛选依据的作品或格式不符')
    result = {}
    for name, entry in receipt['files'].items():
        # 仅复用当前字节仍等于上次接收副本的依据。下方另对照已签原件摘要。
        if (name in files and name.endswith('.yaml') and name not in projected and isinstance(entry, dict)
                and entry.get('portable_sha256') == _digest(files[name])):
            result[name] = _pick(entry, ('sha256', 'size_bytes'))
    return result


def _carry_review_copies(files, filtered, *, legacy=False):
    """只在交接副本记下摘要关系。旧包缺来源时，同路径异版的未决项须在接收端核对。"""
    projections = {}
    for name, source in filtered.items():
        projections.setdefault(source['sha256'], set()).add(_digest(files[name]))
    changed = False
    for name, raw in list(files.items()):
        if _member_type(name)[0] not in ('项目.yaml', '制作记录.yaml'):
            continue
        data = storage.parse_yaml(raw, name)
        updated = False
        for run in data['stage_runs']:
            for row in run.get('assessments', []):
                source = row['artifact']
                digest = source['sha256']
                path = source['path']
                known = {item['sha256']: item['relation'] for item in row.get('filtered_copies', [])}
                links = dict(known)
                for parent in [digest, *known]:
                    for copy in projections.get(parent, ()):
                        if copy != digest:
                            links[copy] = known.get(parent, 'filtered')
                if (legacy and row['verdict'] in ('pending','revise') and path.endswith('.yaml')
                        and path in files and path not in filtered and _digest(files[path]) != digest):
                    links.setdefault(_digest(files[path]), 'uncertain')
                if links != known:
                    row['filtered_copies'] = [{'sha256':key,'relation':links[key]} for key in sorted(links)]
                    updated = True
        if updated:
            files[name] = project._record_bytes(data)
            changed = True
    return changed


def pack_project(root: Path) -> dict:
    root = storage.project_location(root)
    with project.project_lock(root):
        checked = project.check_project(root, packing=True)
        names = [*_PROJECT_FILES, *(f'分集/{eid}/{name}' for eid in checked['episodes']
                                  for name in _EPISODE_FILES)]
        files = {}
        projected = {}
        size = 0
        def include(name, *, required=False):
            nonlocal size
            raw = _read_source(root, name)
            if raw is None:
                if required:
                    raise ValueError(f'缺少已登记的工单：{name}')
                return
            files[name] = _portable_data(name, raw)
            if files[name] != raw:
                projected[name] = {'sha256': _digest(raw), 'size_bytes': len(raw)}
            size += len(files[name])
            if len(files) >= _MAX_FILES or size > _MAX_TOTAL:
                raise ValueError('作品超过文字记录包限额')

        for name in names:
            include(name)
        claims, version = _sheet_scope(files, checked['project_id'])
        for name in claims:
            include(name, required=True)
        _verify_sheets(files, claims)
        projected.update(_inherited_filters(root, checked['project_id'], files, projected))
        if _carry_review_copies(files, projected):
            version = max(version, 5)
        summary = _contents_summary(files, projected)
        filtered = {row['path']: projected[row['path']] for row in summary['artifact_checks']
                    if row['status'] == 'filtered_copy'}
        # 老读取器会重排 YAML。不能把依赖原排版字节的签核冒充成旧格式兼容包。
        if version < 3:
            signed_yaml = {row['path'] for row in summary['artifact_checks']
                           if row['status'] == 'matched' and row['path'].endswith('.yaml')}
            if filtered or any(_portable_data(n, files[n], preserve_bytes=False) != files[n] for n in signed_yaml):
                version = 3
        archive = _make_zip(files, checked['project_id'], version, filtered)
        digest = _digest(archive)
        relative = f'交接/作品记录-{digest}.zip'
        dest = storage.safe_target(root, relative)
        if dest != dest.resolve():
            raise ValueError('交接目录或归档不能为链接')
        if dest.exists():
            if dest.stat().st_size != len(archive) or _digest(dest.read_bytes()) != digest:
                raise ValueError(f'同名记录包内容已变动，请先保留并核对：{relative}')
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            storage.atomic_write(dest, archive)
        return {'path': relative, 'sha256': digest, **summary}


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'交接清单含重复字段：{key}')
        result[key] = value
    return result


def _read_package(path):
    if path.stat().st_size > _MAX_ARCHIVE:
        raise ValueError('作品记录包过大')
    with zipfile.ZipFile(path) as archive:
        items = archive.infolist()
        if len(items) > _MAX_FILES or sum(item.file_size for item in items) > _MAX_TOTAL:
            raise ValueError('交接文件的数量或字节数超过限额')
        files = {}
        for item in items:
            name = item.filename
            if name in files or item.orig_filename != name:
                raise ValueError(f'记录包成员重复或名称无效：{name!r}')
            if name != _MANIFEST:
                _member_type(name)
            filetype = stat.S_IFMT(item.external_attr >> 16)
            if (item.file_size > _MAX_MEMBER or item.flag_bits & 1 or filetype not in (0, stat.S_IFREG)
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError(f'成员类型、压缩方式或大小不受支持：{name}')
            files[name] = archive.read(item)
    if _MANIFEST not in files or '项目.yaml' not in files:
        raise ValueError('记录包缺少交接清单或项目记录')
    manifest = json.loads(files.pop(_MANIFEST).decode('utf-8'), object_pairs_hook=_json_object)
    required = {'format', 'version', 'project_id', 'files'}
    if (not isinstance(manifest, dict) or not required <= manifest.keys()
            or manifest['format'] != _FORMAT or type(manifest['version']) is not int
            or manifest['version'] not in (1, 2, 3, 4, 5, 6)
            or manifest.keys() - required - ({'filtered_sources'} if manifest['version'] >= 3 else set())):
        raise ValueError('不支持的作品记录包格式或版本')
    if not isinstance(manifest['files'], dict) or set(manifest['files']) != set(files):
        raise ValueError('交接清单与实际成员不一致')
    for name, raw in files.items():
        expected = manifest['files'][name]
        if not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected) or _digest(raw) != expected:
            raise ValueError(f'记录包成员摘要不符：{name}')
    portable = {name: _portable_data(name, raw, from_archive=True) for name, raw in files.items()}
    claims, minimum = _sheet_scope(portable, manifest['project_id'], archive_version=manifest['version'])
    if minimum > manifest['version']:
        raise ValueError(f'记录包成员或字段要求格式版本 {minimum}')
    if manifest['version'] == 6 and identity.FILE not in portable:
        raise ValueError('第 6 版记录包缺少分集身份表')
    _verify_sheets(portable, claims)
    filtered = manifest.get('filtered_sources', {})
    if not isinstance(filtered, dict) or any(
            name not in files or not name.endswith('.yaml') or not isinstance(value, dict)
            or type(value.get('size_bytes')) is not int for name, value in filtered.items()):
        raise ValueError('筛选依据须指向包内已登记的结构化定稿')
    summary = _contents_summary(portable, filtered)
    if set(filtered) != {row['path'] for row in summary['artifact_checks'] if row['status'] == 'filtered_copy'}:
        raise ValueError('筛选依据与源稿已登记的摘要或文件长度不符')
    upgraded = _carry_review_copies(portable, filtered, legacy=manifest['version'] < 5)
    if upgraded and manifest['version'] >= 5:
        raise ValueError('审查记录缺少交接清单所声明的筛选副本依据')
    if filtered:
        # 此本地回执只保存两端摘要；在下次交接时继续辨认未改的筛选副本。
        evidence = {name: {**source, 'portable_sha256': _digest(portable[name])} for name, source in filtered.items()}
        portable[_FILTER_RECEIPT] = json.dumps({'project_id': manifest['project_id'], 'files': evidence},
                                               ensure_ascii=False, sort_keys=True).encode()
    return manifest['project_id'], portable, summary


def restore_project(root: Path, archive: Path) -> dict:
    root = Path(root)
    if os.path.lexists(root):
        raise ValueError(f'还原目标已存在，请选择新作品目录：{root}')
    root = storage.project_location(root)
    try:
        project_id, files, summary = _read_package(Path(archive))
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RecursionError) as exc:
        raise ValueError(f'作品记录包损坏或格式不受支持：{exc}') from exc

    def verify(staged):
        checked = project.check_project(staged)
        if checked['project_id'] != project_id:
            raise ValueError('交接清单与项目记录的 project_id 不同')
        return {**checked, **summary}

    return storage.publish_directory(root, files, verify)
