"""携带作品的结构化记录、文字剧本，以及有采用或定稿依据的工单原件。"""
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import zipfile
import zlib

import yaml

from . import project, storage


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
_VOICE_SHEET = re.compile(r'分集/(EP[0-9]{2,4})/工作单/语音/([A-Za-z0-9][A-Za-z0-9_-]{0,63})/([a-f0-9]{64})\.md')
_CREATIVE_SHEET = re.compile(r'分集/(EP[0-9]{2,4})/工作单/创作/(image|video|music)/([A-Za-z0-9][A-Za-z0-9_-]{0,63})/([a-f0-9]{64})\.md')
_PROJECT_FILES = ('项目.yaml', '立项稿.yaml', _VOICE_CARDS, _SERIES)
_EPISODE_FILES = ('制作记录.yaml', '分镜.yaml', '剧本.fountain', _VOICE_TASKS,
                  _CREATIVE_TASKS, _FIELD_NOTES, _MEDIA, _EDIT, _DELIVERY, _JOBS)
_V3_FILES = {_SERIES, _CREATIVE_TASKS, _FIELD_NOTES, _MEDIA, _EDIT, _DELIVERY, _JOBS, '创作工单'}
_STRICT_SCHEMAS = {_VOICE_CARDS: 'voice-cards.json', _VOICE_TASKS: 'voice-tasks.json',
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
    if kind in ('剧本.fountain', '语音工单', '创作工单'):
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
        if any(note['status'] == 'applying' for note in data['notes']):
            raise ValueError('现场批注正在写入源稿，请先在原作品重试合并，再交接')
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
        if kind == _MEDIA:
            for asset in data['assets']:
                _portable_pointer(asset['path'])
                if not asset['path'].startswith((f'分集/{episode}/素材/', '共享素材/')):
                    raise ValueError('媒体账本须引用本集素材或共享素材中的作品内路径')
        # 这些 schema 的各层均拒绝未允许的字段。媒体只交接索引。
        portable = data
    else:
        project._validate_record(data, name, episode)
        identity = ('episode',) if episode else ('project_id', 'title')
        fields = ('schema_version', *identity, 'stage_runs')
        portable = _pick(data, (*fields, 'voice_adoptions', 'creative_adoptions') if episode else fields)
        # 轮次 schema 拒绝未知字段，包括修订和成果的嵌套字段。
        for run in portable['stage_runs']:
            if 'artifact' in run:
                _portable_pointer(run['artifact']['path'])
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
    return None, 0


def _sheet_scope(files, project_id, *, archive_version=None):
    """读取采用和签核依据。早期格式只为它当时支持的工单种类携带原件。"""
    claims = {}
    version = 1
    for name, raw in files.items():
        kind, episode = _member_type(name)
        if kind in _V3_FILES:
            version = 3
            if kind in (_DELIVERY, _JOBS) and storage.parse_yaml(raw, name)['project_id'] != project_id:
                raise ValueError(f'{name} 属于另一个作品')
        elif kind in (_VOICE_CARDS, _VOICE_TASKS, '语音工单'):
            version = max(2, version)
        elif kind == '分镜.yaml':
            cues = storage.parse_yaml(raw, name).get('sound_cues', ())
            if any('owner' in cue or 'line_ids' in cue for cue in cues):
                version = max(2, version)
        elif kind == '制作记录.yaml':
            record = storage.parse_yaml(raw, name)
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
                if run['status'] != '已完成':
                    continue
                artifact = run['artifact']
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
        else:
            from .creative import sheet_source
            episode, kind, task, digest = match.groups()
            source = sheet_source(raw, episode, kind, task)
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


def _contents_summary(files, filtered):
    checks = []
    for name, contents in sorted(files.items()):
        if _member_type(name)[0] not in ('项目.yaml', '制作记录.yaml'):
            continue
        for run in storage.parse_yaml(contents, name)['stage_runs']:
            if artifact := run.get('artifact'):
                raw = files.get(artifact['path'])
                status = 'not_in_pack'
                if raw is not None:
                    status = ('matched' if len(raw) == artifact['size_bytes']
                              and _digest(raw) == artifact['sha256'] else 'changed')
                    if status == 'changed' and filtered.get(artifact['path']) == {
                            'sha256': artifact['sha256'], 'size_bytes': artifact['size_bytes']}:
                        status = 'filtered_copy'
                checks.append({'scope': run['scope'], 'run_id': run['run_id'],
                               'path': artifact['path'], 'status': status})
    notice = '交接所列制作记录和已登记的工单原稿。媒体只交接索引。'
    if any(row['status'] == 'filtered_copy' for row in checks):
        notice += 'filtered_copy 表示已签核源稿经过字段或注释筛选。'
    return {'notice': notice, 'included_files': sorted(files), 'artifact_checks': checks}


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


def pack_project(root: Path) -> dict:
    root = storage.project_location(root)
    with project.project_lock(root):
        checked = project.check_project(root)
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
            or manifest['version'] not in (1, 2, 3)
            or manifest.keys() - required - ({'filtered_sources'} if manifest['version'] == 3 else set())):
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
    _verify_sheets(portable, claims)
    filtered = manifest.get('filtered_sources', {})
    if not isinstance(filtered, dict) or any(
            name not in files or not name.endswith('.yaml') or not isinstance(value, dict)
            or type(value.get('size_bytes')) is not int for name, value in filtered.items()):
        raise ValueError('筛选依据须指向包内已登记的结构化定稿')
    summary = _contents_summary(portable, filtered)
    if set(filtered) != {row['path'] for row in summary['artifact_checks'] if row['status'] == 'filtered_copy'}:
        raise ValueError('筛选依据与源稿已登记的摘要或文件长度不符')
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
