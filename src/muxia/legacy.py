"""把 v1 的创作文字和明确的素材指针带入独立的 v2 作品，媒体留在原处。"""
import hashlib
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import tempfile
from uuid import uuid4

import yaml

from . import project, storage
from . import legacy_materials


_LEDGER = '导入清单.yaml'
_INDEX = '旧版素材索引.yaml'
_EP = re.compile(r'(?:第([0-9]{1,4})集|EP([0-9]{1,4}))')
_TARGET = re.compile(r'(?:分集/(EP(?:0[1-9]|[1-9][0-9]{1,3}))/(?:剧本\.fountain|分镜\.yaml|旧版素材索引\.yaml|旧版制作资料\.yaml)'
                     r'|系列设定/(?:系列设定|旧版制作资料)\.yaml|立项稿\.yaml)')
_SHA = re.compile('[a-f0-9]{64}')
_MEDIA_ID = re.compile(r'(?:(?:SC?|V)(?P<scene>\d+)_(?P<shot>\d+)|(?:镜头|S)(?P<short>\d+))'
                       r'(?:_(?:(?P<generation>\d+)_OK|OK|v(?P<version>\d+)|adj))?', re.I)
_EXT = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.mts', '.wav', '.mp3', '.m4a',
        '.flac', '.aac', '.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff'}
_LIMIT = 8 * 1024 * 1024


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _yaml(data):
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False).encode()


def _text(value):
    if not isinstance(value, str):
        return ''
    s = value.strip().strip('`').strip()
    if not s or s.startswith(('（', '(', '<', '{')) or any(t in s for t in ('第XX集', '{集号}')):
        return ''
    return s


def _safe(root, relative):
    path = root / relative
    if path != path.resolve() or not path.is_relative_to(root):
        raise ValueError(f'旧版资料或导入位置含链接或越界：{relative}')
    return path


def _bytes(root, relative):
    path = _safe(root, relative)
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > _LIMIT:
        raise ValueError(f'旧版文字须为常规独立文件并在 8 MiB 以内：{relative}')
    raw = path.read_bytes()
    text = raw.decode('utf-8-sig')
    if any(ord(c) < 32 and c not in '\t\n\r\f' for c in text):
        raise ValueError(f'旧版文档含非文字数据：{relative}')
    return raw


def _episode_id(name):
    match = _EP.fullmatch(name)
    number = int(match[1] or match[2]) if match else 0
    return f'EP{number:02d}' if number else None


def _rows(data, key, filename):
    if not isinstance(data, dict) or not isinstance(data.get(key, []), list):
        raise ValueError(f'{filename} 的 {key} 应为列表')
    rows = data.get(key, [])
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError(f'{filename} 的 {key} 有无法识别的条目')
    return rows


def _md_fields(text):
    return {k: _text(v) for k, v in re.findall(r'^[ \t]*(?:-[ \t]*)?\*\*([^*\n]+)\*\*[ \t]*[：:][ \t]*([^\r\n]*)', text, re.M)}


def _table(text, required):
    header = None
    for line in text.splitlines():
        if not line.lstrip().startswith('|'):
            header = None
            continue
        cells = [part.strip() for part in line.strip().strip('|').split('|')]
        if required.issubset(cells):
            header = cells
        elif header and len(cells) == len(header) and not all(re.fullmatch('[-: ]*', x) for x in cells):
            yield dict(zip(header, cells))


def _shot_id(old):
    text = _text(old)
    local = re.fullmatch(r'(?:镜头|SH|S)?(\d{1,5})', text, re.I)
    if local:
        return f'SH{int(local[1]):02d}'
    return text if re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', text) else None


class _Episode:
    def __init__(self, source, relative, eid):
        self.source, self.relative, self.eid = source, relative, eid
        self.files, self.inputs, self.issues = {}, {}, []
        self.shots, self.assets, self.versions = [], [], []
        self.ids = {}
        self.latest = None

    def issue(self, message):
        if message not in self.issues:
            self.issues.append(message)

    def read(self, relative):
        raw = _bytes(self.source, relative)
        if raw is not None:
            self.inputs[relative] = _hash(raw)
        return raw

    def doc(self, name):
        rel = self.relative + '/' + name
        raw = self.read(rel)
        data = storage.parse_yaml(raw, rel) if raw is not None else {}
        if not isinstance(data, dict):
            raise ValueError(f'{rel} 应为 YAML 映射')
        return data

    def addfile(self, name, raw, sources):
        dest = f'分集/{self.eid}/{name}'
        self.files[dest] = (raw, {s: self.inputs[s] for s in sources if s in self.inputs})

    def media(self, value, default_folder, *, report_missing=True):
        value = _text(value).replace('\\', '/')
        if not value:
            return None
        path = PurePosixPath(value)
        if (PureWindowsPath(value).anchor or '..' in path.parts or path.suffix.lower() not in _EXT
                or any(not p or p.startswith('.') or ':' in p or p.casefold() in ('private','personal','local','私密')
                       for p in value.split('/'))):
            self.issue('有媒体指针超出允许范围或格式不明，需在旧项目本地重新核对。')
            return None
        if len(path.parts) == 1 or (path.parts[0] not in ('资产','成片','素材','音频','AI生成素材')
                                    and default_folder == '素材/实拍'):
            path = PurePosixPath(default_folder) / path
        if path.parts[0] not in ('资产','成片','素材','音频','AI生成素材'):
            self.issue('有媒体指针未指向本集的素材或成片目录，需手动关联。')
            return None
        rel = f'{self.relative}/{path.as_posix()}'
        try:
            legacy_materials.validate_media_source(rel,self.eid)
        except ValueError:
            self.issue('有媒体位置不符合旧版索引的公开范围，已略过，需在旧项目本地核对。')
            return None
        try:
            actual = _safe(self.source, rel)
        except ValueError:
            self.issue('有媒体指针经链接离开本集原件，需手动关联。')
            return None
        # 只查文件是否存在，不读媒体内容、不采用按文件名猜测的替代品。
        available = actual.is_file()
        if not available and report_missing:
            self.issue(f'旧项目缺少已指明的媒体：{rel}')
        return {'source': rel, 'present': available}

    def ai(self, old):
        story_src = f'{self.relative}/分镜.yaml'
        story = self.doc('分镜.yaml')
        for row in _rows(story, 'shots', story_src):
            sid, scene = _shot_id(row.get('id')), _text(row.get('scene'))
            intent = _text(row.get('description_zh')) or _text(row.get('description_en'))
            if not sid or not scene or not intent:
                self.issue('有分镜仍为母本占位或缺镜号、场景、画面描述，未当作正式镜头。')
                continue
            if sid in self.ids.values():
                raise ValueError(f'{self.relative} 的旧镜号映射重复：{sid}')
            generation = row.get('generation') or {}
            method = _text(generation.get('method')) if isinstance(generation, dict) else ''
            methods = {'实拍':'capture','合成':'composite','引用':'existing','已有素材':'existing',
                       '图生视频':'generate','文生视频':'generate','文生图':'generate','图生图':'generate'}
            if method and method not in methods:
                self.issue(f'{sid} 的原生成方式需核对，未自动生成这个分镜。')
                continue
            self.ids[row['id']] = sid
            shot = {'id':sid,'scene':scene,'picture':{'method':methods.get(method,'generate'),'intent':intent}}
            camera = ' · '.join(k for k in (_text(row.get('shot_size')),_text(row.get('camera'))) if k)
            if camera:
                shot['camera'] = camera
            if type(row.get('duration_s')) in (int,float) and row['duration_s'] > 0:
                shot['planned_duration_s'] = row['duration_s']
            self.shots.append(shot)
        self.addfile('分镜.yaml', _yaml({'episode':self.eid,'shots':self.shots}), [story_src])
        state = self.doc('状态.yaml')
        identity = state.get('episode')
        if isinstance(identity, dict) and _text(identity.get('id')) and identity['id'] != old:
            raise ValueError(f'{self.relative} 状态.yaml 的集号与目录不同')
        for row in _rows(state, 'shots', '状态.yaml'):
            old_id = _text(row.get('id'))
            for role, item, folder in [('picture',row.get('video'),'资产/镜头视频'),
                                       ('keyframe',row.get('keyframe'),'资产/关键帧')]:
                file = _text(item.get('file')) if isinstance(item, dict) else ''
                adopted = _text(row.get('adopt')) if role == 'picture' else ''
                if not file and not adopted:
                    continue
                if not old_id:
                    self.issue('旧状态中有素材缺少镜号，未自动关联。')
                    continue
                for val in dict.fromkeys(v for v in (adopted, file) if v):
                    pointer = self.media(val,folder)
                    if pointer:
                        entry = {'old_shot':old_id,'role':role,**pointer,
                                 'relation':'adopt' if val == adopted else 'registered'}
                        if old_id in self.ids:
                            entry['shot'] = self.ids[old_id]
                        else:
                            self.issue(f'{old_id} 的素材有登记，但分镜未能建立明确对应。')
                        label = _MEDIA_ID.fullmatch(PurePosixPath(pointer['source']).stem)
                        if label:
                            number = re.fullmatch(r'(?:镜头|SH|S)?(\d+)',old_id,re.I)
                            scene = re.fullmatch(r'(?:SC?|场景)(\d+)',_text(row.get('scene')),re.I)
                            if ((number and int(number[1]) != int(label['shot'] or label['short']))
                                    or (scene and label['scene'] and int(scene[1]) != int(label['scene']))):
                                entry.pop('shot',None)
                                entry['needs_confirmation'] = True
                                self.issue(f'{old_id} 的登记文件名明确指向不同的镜头或场景，保留原指针待核。')
                            if label['generation']:
                                entry['generation'] = int(label['generation'])
                            if label['version']:
                                entry['media_version'] = 'v' + label['version']
                        self.assets.append(entry)
        tasks = self.doc('任务.yaml')
        seen = {a['source'] for a in self.assets}
        for batch in _rows(tasks, 'batches', '任务.yaml'):
            for task in _rows(batch, 'tasks', '任务.yaml'):
                path = _text(task.get('target'))
                if not path or path.startswith(('（','(')):
                    continue
                planned = self.media(path,'资产', report_missing=False)
                if not planned or not planned['present'] or planned['source'] in seen:
                    continue
                old_id = _text(task.get('shot'))
                self.assets.append({'old_shot':old_id,'role':_text(task.get('type')) or 'asset',
                                    'relation':'candidate',**planned,
                                    **({'shot':self.ids[old_id]} if old_id in self.ids else {})})
                seen.add(planned['source'])
        fin = self.doc('成片/成片记录.yaml')
        if _text(fin.get('episode')) and fin['episode'] != old:
            raise ValueError(f'{self.relative} 成片记录标记了另一集')
        self.latest = _text(fin.get('latest_version')) or None
        for v in _rows(fin, 'versions', '成片记录.yaml'):
            version = _text(v.get('version'))
            pointer = self.media(v.get('file'), '成片')
            if version and pointer:
                self.versions.append({'version':version,**pointer})
        if self.latest and sum(v['version'] == self.latest for v in self.versions) != 1:
            self.issue('成片 latest_version 无法对应唯一文件，保留原值待核。')
        self.script(f'01_内容/剧本/{old}.fountain')

    def live(self):
        prefix = self.relative
        folder = _safe(self.source, prefix+'/分镜')
        files = sorted(p for p in folder.iterdir() if re.fullmatch(r'场景[-_]?[0-9]+\.md',p.name)) if folder.is_dir() else []
        srcs = []
        for path in files:
            loc = path.relative_to(self.source).as_posix()
            srcs.append(loc)
            text = self.read(loc).decode('utf-8-sig')
            match = re.search(r'\*\*场景编号\*\*\s*[：:]\s*(SC[0-9]+)',text)
            scene = match[1] if match else f'SC{int(re.search(r"[0-9]+",path.name)[0]):02d}'
            sections = re.split(r'^###\s*镜头\s*([0-9]{1,4})\s*$',text,flags=re.M)
            for number, body in zip(sections[1::2],sections[2::2]):
                desc = re.search(r'\*\*画面描述\*\*[：:]\s*([^\r\n]+)',body)
                intent = _text(desc[1]) if desc else ''
                if not intent or intent.startswith(('**','---','#')):
                    self.issue('场景分镜有空白镜头，未导入占位画面。')
                    continue
                sid = f'{scene}_SH{int(number):02d}'
                if sid in self.ids:
                    raise ValueError(f'现场分镜重复：{sid}')
                self.ids[sid] = sid
                fields = _md_fields(body)
                camera = ' · '.join(fields[k] for k in ('景别','机位','角度','运动') if fields.get(k))
                shot = {'id':sid,'scene':scene,'picture':{'method':'capture','intent':intent}}
                if camera:
                    shot['camera'] = camera
                self.shots.append(shot)
        self.addfile('分镜.yaml',_yaml({'episode':self.eid,'shots':self.shots}),srcs)
        loc = prefix+'/素材/实拍/素材归档说明.md'
        raw = self.read(loc) or b''
        for row in _table(raw.decode('utf-8-sig'),{'文件名','对应分镜','机位','镜次'}):
            pointer = self.media(row['文件名'],'素材/实拍')
            if not pointer:
                continue
            selected = any(_text(row.get(k)) in ('采用','已采用','是','√') for k in ('采用','是否采用','备注','状态'))
            old_shot = _text(row['对应分镜'])
            known = re.fullmatch(r'(?:SC|场景)\s*([0-9]+)[\s/_-]+(?:SH|镜头)?\s*([0-9]+)',old_shot,re.I)
            sid = f'SC{int(known[1]):02d}_SH{int(known[2]):02d}' if known else old_shot
            entry = {**pointer,'old_shot':old_shot,'camera':_text(row['机位']),
                     'take':_text(row['镜次']),'relation':'adopt' if selected else 'registered'}
            if sid in self.ids:
                entry['shot'] = sid
            else:
                self.issue('实拍素材表中有镜次未能对应到唯一分镜，保留原对应分镜说明。')
            self.assets.append(entry)
        loc = prefix+'/成片/成片记录.md'
        text = (self.read(loc) or b'').decode('utf-8-sig')
        current = []
        for row in _table(text,{'文件名','版本','状态'}):
            pointer = self.media(row['文件名'],'成片')
            if pointer and _text(row['版本']):
                self.versions.append({'version':_text(row['版本']),**pointer})
                if _text(row['状态']) in ('当前版本','当前','已采用'):
                    current.append(_text(row['版本']))
        fields = _md_fields(text)
        stated = fields.get('版本号')
        if fields.get('成片文件名') and stated:
            pointer = self.media(fields['成片文件名'],'成片')
            if pointer and not any(v['version']==stated and v['source']==pointer['source'] for v in self.versions):
                self.versions.append({'version':stated,**pointer})
            if pointer:
                current.append(stated)
        if len(set(current)) == 1 and sum(v['version'] == current[0] for v in self.versions) == 1:
            self.latest = current[0]
        elif self.versions:
            self.issue('成片表未唯一指出当前版本，保留候选，不按文件名或顺序选择。')
        self.script(prefix+'/剧本.fountain')

    def script(self, name):
        raw = self.read(name)
        if raw is None:
            self.issue('尚无对应的 Fountain 原件。')
        else:
            self.addfile('剧本.fountain',raw,[name])
            if '[[line:' not in raw.decode('utf-8-sig'):
                self.issue('Fountain 原字节已保留，跨镜引用台词前需在工作副本确认逐句编号。')

    def finish(self):
        if self.assets:
            self.issue('素材只登记旧项目相对位置；选段、入出点与旧审查的版本关系需另核。')
        index = {'episode':self.eid,'shot_ids':self.ids,'assets':self.assets,
                 'latest_version':self.latest,'versions':self.versions}
        self.addfile(_INDEX,_yaml(index),self.inputs)


def _format(source):
    formats = [('ai','02_执行'),('live','03_分集')]
    active = [(kind, base) for kind, base in formats if (source/base).is_dir()]
    if len(active) != 1:
        raise ValueError('请选择只含一个 v1 执行目录的作品根（02_执行 或 03_分集）')
    return active[0]


def _scan(source):
    kind, base = _format(source)
    folder = _safe(source,base)
    members = {}
    issues = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith(('_','.')) or path.name in ('示例','private','归档'):
            continue
        eid = _episode_id(path.name)
        if not eid:
            if path.is_dir():
                issues.append('发现不能确定集号的旧目录，未导入；请先明确其集号。')
            continue
        if eid in members:
            raise ValueError(f'不止一个旧目录映射为 {eid}，请先核对集号')
        if not _safe(source,f'{base}/{path.name}').is_dir():
            raise ValueError(f'{path.name} 不是分集目录')
        members[eid] = path.name
    title = source.name
    if kind == 'live':
        raw = _bytes(source,'00_项目说明/项目说明.md')
        if raw:
            authored = _md_fields(raw.decode('utf-8-sig')).get('项目名称')
            if authored and legacy_materials._public(authored):
                title = authored
    if kind == 'ai':
        name = '01_内容/剧集总览/剧集总览.yaml'
        raw = _bytes(source,name)
        if raw is not None:
            overview = storage.parse_yaml(raw,name)
            for entry in _rows(overview,'episodes',name):
                old = _text(entry.get('episode'))
                eid = _episode_id(old)
                if not eid:
                    if old:
                        issues.append('剧集总览含未能识别的集号，未猜测对应目录。')
                    continue
                if eid not in members:
                    members[eid] = old
                    issues.append(f'{eid} 已列在旧总览，尚无正式执行目录。')
                elif members[eid] != old:
                    raise ValueError(f'{eid} 的旧总览与执行目录名称不一致，请先核对')
            info = overview.get('project')
            if isinstance(info,dict):
                title = _text(info.get('name')) or title
    if not members:
        raise ValueError('未发现可映射的正式分集。_集模板、示例和归档不会当作作品导入')
    files, summary = legacy_materials.collect(source,kind,None), []
    for eid, old in sorted(members.items(),key=lambda item:int(item[0][2:])):
        item = _Episode(source,f'{base}/{old}',eid)
        if kind == 'ai':
            item.ai(old)
        else:
            item.live()
        item.finish()
        files.update(item.files)
        files.update(legacy_materials.collect(source,kind,eid,item.relative))
        summary.append({'episode':eid,'legacy_episode':old,'shots':len(item.shots),'assets':len(item.assets),
                        'adopted':sum(a['relation']=='adopt' for a in item.assets),'latest_version':item.latest})
        issues += [f'{eid}：{message}' for message in item.issues]
    return kind, title, summary, issues, files


def _locations(source, dest):
    source, dest = Path(source).absolute(), Path(dest).absolute()
    if source.is_symlink() or dest.is_symlink():
        raise ValueError('请选择源作品和目标本身，不能经目录链接导入')
    source, dest = source.resolve(), storage.project_location(dest)
    if not source.is_dir() or dest.is_relative_to(source) or source.is_relative_to(dest):
        raise ValueError('旧作品必须存在，且新旧目录不能重叠或互相包含')
    return source, dest


def _manifest(dest, source_id, kind):
    if not dest.exists():
        return {}
    project.open_record(dest)
    doc = storage.parse_yaml(_bytes(dest,_LEDGER) or b'',_LEDGER)
    if (not isinstance(doc,dict) or doc.get('version') != 1 or doc.get('source_id') != source_id
            or doc.get('format') != kind or not isinstance(doc.get('files'),dict)):
        raise ValueError('目标已存在且不含与此旧作品相符的导入清单，请选新目录或核对来源')
    for name, meta in doc['files'].items():
        if (not isinstance(name,str) or not _TARGET.fullmatch(name) or not isinstance(meta,dict)
                or not isinstance(meta.get('sources'),dict)
                or not all(isinstance(meta.get(k),str) and _SHA.fullmatch(meta[k])
                           for k in ('projection_sha256','target_sha256'))):
            raise ValueError('旧导入清单的目标路径或摘要不合法')
    return doc


def _check_projection(dest, updates, episodes):
    """在临时目录核对重导后的文字引用。媒体、私有配置和交付副本可离线。"""
    from . import identity
    from .record_pack import _PROJECT_FILES, _EPISODE_FILES

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        names = [*_PROJECT_FILES, *(f'分集/{eid}/{name}' for eid in episodes for name in _EPISODE_FILES)]
        for name in names:
            if name == identity.FILE:
                # 预检可能只展开一集，原作品的全部身份在外层核对。
                continue
            if name in updates:
                raw = updates[name]
            elif (path := _safe(dest,name)).is_file():
                raw = path.read_bytes()
            elif name.endswith('/制作记录.yaml') and not path.parent.exists():
                raw = _record_data('episode','制作记录.yaml',episode=name.split('/')[1])
            else:
                continue
            target = root/name
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(raw)
        project.check_project(root)


def _projection_conflicts(dest, updates, issues):
    groups = {}
    for name in updates:
        groups.setdefault(_TARGET.fullmatch(name)[1], []).append(name)
    if None in groups:
        # 系列设定可能被任意一集引用，与同批分集改动一起核对。
        directory = _safe(dest,'分集')
        ids = set(groups) - {None}
        if directory.exists():
            ids.update(project._episode_id(p.name) for p in directory.iterdir() if p.name.startswith('EP'))
        batches = [(sorted(ids),list(updates))]
    else:
        batches = [([eid],names) for eid,names in groups.items()]
    conflicts = set()
    for ids, names in batches:
        try:
            _check_projection(dest,updates,ids)
        except ValueError:
            # 不把临时机路径写入可长期保存的迁移清单。
            issues.append(f'重导后文字引用无法通过检查，保留本组现稿，请核对{"、".join(ids) or "项目"}的台词、分镜和制作依据。')
            conflicts.update(names)
    return conflicts


def _registered_versions(dest):
    """任何轮次都可能引用系列文件。暂缓、已交回和已审查的原件同样需要保留。"""
    from .record_pack import _run_artifacts

    directory = _safe(dest,'分集')
    scopes = [None]
    if directory.exists():
        scopes.extend(project._episode_id(p.name) for p in directory.iterdir() if p.name.startswith('EP'))
    return {(artifact['path'],artifact['sha256'])
            for scope in scopes for run in project.open_record(dest,scope)['stage_runs']
            for artifact, _, _ in _run_artifacts(run)}


def _prepare(source, dest, *, show_diff=False):
    kind, title, episodes, issues, incoming = _scan(source)
    source_id = _hash(os.fsencode(source))
    previous = _manifest(dest,source_id,kind)
    entries = dict(previous.get('files',{}))
    changes, updates = [], {}
    registered = None
    owned_episodes = {_TARGET.fullmatch(name)[1] for name in entries}
    collisions = set()
    if previous:
        from . import identity
        reserved = identity.reserved(dest)
        for item in episodes:
            eid = item['episode']
            if eid in reserved:
                try:
                    identity.current(dest,eid)
                except (ValueError, OSError):
                    collisions.add(eid)
                    issues.append(f'{eid} 已登记永久身份，请先恢复原集并核对本机位置再重导。')
                    continue
            if eid not in owned_episodes and _safe(dest,f'分集/{eid}').exists():
                # 上次在创建分集目录后中断时，所有迁移对象已经一起原子发布。
                belongs = all(_bytes(dest,name) == raw for name,(raw,_) in incoming.items()
                              if name.startswith(f'分集/{eid}/'))
                if not belongs:
                    collisions.add(eid)
                    issues.append(f'{eid} 已被目标作品独立使用，未向该集加入旧项目内容。')
    for name in sorted(entries.keys() | incoming.keys()):
        prior = entries.get(name)
        exists = _safe(dest,name).exists() if dest.exists() else False
        local = _hash(_bytes(dest,name)) if exists else None
        if name not in incoming:
            changes.append({'target':name,'action':'source_removed','base_sha256':prior['target_sha256'],
                            'source_sha256':None,'target_sha256':local})
            continue
        raw, sources = incoming[name]
        remote = _hash(raw)
        meta = {'projection_sha256':remote,'target_sha256':remote,'sources':sources}
        if _TARGET.fullmatch(name)[1] in collisions:
            action = 'conflict'
        elif not prior and not exists:
            action = 'add'
        elif not prior and name == '立项稿.yaml' and local == _hash((storage.ROOT/'templates/project/立项稿.yaml').read_bytes()):
            action = 'update'
        elif local == remote:
            action = 'unchanged' if prior else 'converged'
        elif prior and remote == prior['projection_sha256']:
            action = 'target_only'
            meta['target_sha256'] = prior['target_sha256']
        elif prior and local == prior['target_sha256']:
            action = 'update'
        else:
            action = 'conflict'
        if action == 'update':
            if registered is None:
                registered = _registered_versions(dest)
            if (name,local) in registered:
                action = 'conflict'
                issues.append(f'{name} 是已登记的交回或审查原件。保留现稿，请另存新稿并核对版本。')
        changes.append({'target':name,'action':action,'base_sha256':prior['target_sha256'] if prior else None,
                        'source_sha256':remote,'target_sha256':local})
        if action != 'conflict':
            entries[name] = meta
        if action in ('add','update'):
            updates[name] = raw
    conflicts = _projection_conflicts(dest,updates,issues) if previous and updates else set()
    for change in changes:
        name = change['target']
        if name in conflicts:
            change['action'] = 'conflict'
            updates.pop(name)
            if name in previous['files']:
                entries[name] = previous['files'][name]
            else:
                entries.pop(name)
        if show_diff and change['action'] == 'conflict':
            from . import changes as comparison
            current = (_bytes(dest,name) or b'').decode('utf-8-sig')
            change['diff'] = comparison.lines(current,incoming[name][0].decode('utf-8-sig'),
                                               '目标现稿/'+name,'旧版新映射/'+name)
    ledger = {'version':1,'source_id':source_id,'source_title':title,'format':kind,'episodes':episodes,
              'files':entries,'issues':issues}
    state = ('new' if not previous else 'conflicts' if any(c['action'] in ('conflict','source_removed') for c in changes)
             else 'updates' if updates or previous != ledger else 'unchanged')
    result = {'state':state,'format':kind,'episodes':episodes,'issues':issues,'changes':changes,'manifest':_LEDGER}
    return result, ledger, updates, previous


def plan_migration(source, dest, *, show_diff=False):
    """只读预览。剧本、分镜、系列设定和旧版制作资料等分别与已导入版本比较。"""
    source, dest = _locations(source,dest)
    result, _, _, _ = _prepare(source,dest,show_diff=show_diff)
    return result


def relink_migration(source, dest):
    """在旧作品搬家后，凭已登记的制作资料重新关联，不改动目标作品正文。"""
    source, dest = _locations(source, dest)
    kind, _, _, _, incoming = _scan(source)
    with project.project_lock(dest):
        raw = _bytes(dest, _LEDGER)
        stored = storage.parse_yaml(raw or b'', _LEDGER)
        if not isinstance(stored, dict) or not isinstance(stored.get('source_id'), str):
            raise ValueError('此作品没有可用于重新关联的导入清单')
        ledger = _manifest(dest, stored['source_id'], kind)
        matches = ledger['files']
        if (set(matches) != set(incoming) or
                any(_hash(data) != matches[name]['projection_sha256'] or sources != matches[name]['sources']
                    for name, (data, sources) in incoming.items())):
            raise ValueError('新位置的旧项目与登记的迁移基础不同，请先核对来源差异')
        source_id = _hash(os.fsencode(source))
        if ledger['source_id'] != source_id:
            ledger['source_id'] = source_id
            storage.atomic_write(_safe(dest, _LEDGER), _yaml(ledger))
        return {'state': 'linked', 'format': kind, 'episodes': ledger['episodes'], 'manifest': _LEDGER}


def _record_data(group, name, **values):
    data = storage.read_yaml(storage.ROOT/'templates'/group/name)
    data.update(values)
    return _yaml(data)


def apply_migration(source, dest):
    """创建独立新作品；重导时仅合入无冲突的源变化，保留目标侧的自行改稿。"""
    source,dest = _locations(source,dest)
    if not dest.exists():
        result, ledger, files, _ = _prepare(source,dest)
        files['项目.yaml'] = _record_data('project','项目.yaml',project_id=str(uuid4()),title=ledger['source_title'])
        files.setdefault('立项稿.yaml',(storage.ROOT/'templates/project/立项稿.yaml').read_bytes())
        for item in result['episodes']:
            eid = item['episode']
            files[f'分集/{eid}/制作记录.yaml'] = _record_data('episode','制作记录.yaml',episode=eid)
        files[_LEDGER] = _yaml(ledger)
        storage.publish_directory(dest,files,project.check_project)
        return {**result,'state':'imported'}
    # 向无关联的现有作品报错之前，连锁文件也不在它的目录中创建。
    _manifest(dest,_hash(os.fsencode(source)),_format(source)[0])
    with project.project_lock(dest):
        result, ledger, updates, previous = _prepare(source,dest)
        # 新集使用独立的目录发布。已有目标逐文件原子写，最后更新清单；
        # 若中断，下次按已趋同的内容继续，未完成的项仍与原基础版本比较。
        for item in result['episodes']:
            eid = item['episode']
            directory = _safe(dest,f'分集/{eid}')
            if not directory.exists() and not any(n.startswith(f'分集/{eid}/') for n in previous['files']):
                prefix = f'分集/{eid}/'
                subset = {n[len(prefix):]:updates.pop(n) for n in list(updates) if n.startswith(prefix)}
                if not subset:
                    continue
                subset['制作记录.yaml'] = _record_data('episode','制作记录.yaml',episode=eid)
                storage.publish_directory(directory,subset)
            elif directory.exists():
                project.open_record(dest,eid)
        expected = {c['target']:c['target_sha256'] for c in result['changes']}
        for name, raw in updates.items():
            target = _safe(dest,name)
            data = _bytes(dest,name)
            if (_hash(data) if data is not None else None) != expected[name]:
                raise ValueError(f'准备导入时目标又有改动，请重新预览：{name}')
            target.parent.mkdir(parents=True,exist_ok=True)
            storage.atomic_write(target,raw)
        if ledger != previous:
            storage.atomic_write(_safe(dest,_LEDGER),_yaml(ledger))
        return {**result,'state':'updated' if result['state']=='updates' else result['state']}
