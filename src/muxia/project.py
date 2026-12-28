"""项目与分集的公开读写入口。分集目录自身即索引。"""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import re
from uuid import uuid4

import yaml

from . import storage


_EPISODE = re.compile(r'EP(?:0[1-9]|[1-9][0-9]{1,3})')


def _episode_id(value: str) -> str:
    if not isinstance(value, str) or not _EPISODE.fullmatch(value):
        raise storage.RecordError(f'集号应为 EP01 至 EP9999，例如 EP01：{value!r}')
    return value


def episode_ids(root: Path) -> list[str]:
    """只列正式分集，创建中的临时目录不参与身份与作品检查。"""
    directory = storage.safe_target(root, '分集')
    if directory != directory.resolve():
        raise storage.RecordError(f'分集管理目录不可使用链接：{directory}')
    slots = []
    if os.path.lexists(directory):
        for child in directory.iterdir():
            if child.name.startswith('EP'):
                slots.append(_episode_id(child.name))
                if not child.is_dir() or child.is_symlink():
                    raise storage.RecordError(f'分集入口应为实际分集目录，不能使用链接：{child}')
    return sorted(slots, key=lambda eid: int(eid[2:]))


def _record_path(root: Path, episode) -> Path:
    relative = '项目.yaml' if episode is None else f'分集/{_episode_id(episode)}/制作记录.yaml'
    path = storage.safe_target(root, relative)
    # 同一作品中也不允许一个分集的管理目录映射到另一个分集。
    if path != path.resolve():
        raise storage.RecordError(f'作品管理记录或分集目录不可通过链接代写：{path}')
    return path


def _validate_record(data, path, episode):
    from .stages import decision_matches, validate_history

    if not isinstance(data, dict):
        raise storage.RecordError(f'{path} 须为 YAML 映射')
    version = data.get('schema_version')
    if type(version) is not int or version != 2:
        raise storage.RecordError(f'{path} schema_version={version!r} 不受支持；请确认版本或另行导入')
    storage.validate_data(data, 'project.json' if episode is None else 'episode.json', path)
    if episode is not None and data['episode'] != episode:
        raise storage.RecordError(f'{path} 的 episode 应与目录 {episode} 一致')
    seen_ids, seen_rounds = set(), set()
    for run in data['stage_runs']:
        if run['scope'] != (episode or '项目'):
            raise storage.RecordError(f'{path} 的轮次 {run["run_id"]} scope 与所属记录不符')
        key = (run['stage'], run['round'])
        if run['run_id'] in seen_ids or key in seen_rounds:
            raise storage.RecordError(f'{path} 的 run_id 或阶段轮次重复：{run["run_id"]}')
        seen_ids.add(run['run_id'])
        seen_rounds.add(key)
    validate_history(data['stage_runs'], episode)
    adoptions = data.get('voice_adoptions', []) + data.get('creative_adoptions', []) if episode else []
    if adoptions:
        from .prompts import validate_task_id

        runs = {r['run_id']: r for r in data['stage_runs']}
        for adopted in adoptions:
            validate_task_id(adopted['task'])
            run = runs.get(adopted['run_id'])
            if not run or run['stage'] != '04' or not run['user_reply']:
                raise storage.RecordError(f'{path} 的工单采用记录需要已答复的阶段 04 轮次')
            if not decision_matches(run, adopted.get('kind','voice'), adopted['task'], adopted['decided_by'],
                                    adopted.get('decision_ref')):
                raise storage.RecordError(f'{path} 的工单采用记录与本轮定稿人不符')


def _record_bytes(record):
    return yaml.safe_dump(record, allow_unicode=True, sort_keys=False).encode('utf-8')


def _plan_template(group, name, schema):
    path = storage.ROOT / 'templates' / group / name
    storage.validate_data(storage.read_yaml(path), schema, path)
    return path.read_bytes()


def init_project(root: Path, *, kind=None) -> dict:
    """创建新作品；已有目录（含空目录及失效链接）不覆盖。"""
    root = Path(root)
    if os.path.lexists(root):
        raise storage.RecordError(f'目标已存在，请续作或选择新名称：{root}')
    root = storage.project_location(root)
    record = storage.read_yaml(storage.ROOT / 'templates/project/项目.yaml')
    record.update(project_id=str(uuid4()), title=root.name)
    _validate_record(record, root / '项目.yaml', None)
    from . import notice_policy
    storage.publish_directory(root, {
        '项目.yaml': _record_bytes(record),
        '立项稿.yaml': _plan_template('project', '立项稿.yaml', 'brief.json'),
    }, verify=notice_policy.new_work(root, record['project_id'], kind))
    return record


def _load_record(root, episode):
    path = _record_path(root, episode)
    data = storage.read_yaml(path)
    _validate_record(data, path, episode)
    return data


def open_record(root: Path, episode=None) -> dict:
    """只读，从已验证的项目根取项目级或分集级记录。"""
    root = storage.project_location(root)
    project = _load_record(root, None)
    if episode is None:
        return project
    return _load_record(root, episode)


@contextmanager
def project_lock(root: Path, *, existing_only=False):
    """序列化参与同一作品更新的命令。持锁期间可调用只读的 open_record。"""
    root = storage.project_location(root)
    open_record(root)
    path = storage.safe_target(root, '.muxia.lock')
    with storage.file_lock(path, existing_only=existing_only):
        yield


def add_episode(root: Path, episode: str) -> dict:
    from . import identity
    root = storage.project_location(root)
    eid = _episode_id(episode)
    with project_lock(root):
        path = _record_path(root, eid)
        if not path.parent.exists() and eid in identity.reserved(root):
            raise storage.RecordError(f'{eid} 已登记永久身份，请恢复原集或另选集号')
        record = storage.read_yaml(storage.ROOT / 'templates/episode/制作记录.yaml')
        record['episode'] = eid
        _validate_record(record, path, eid)
        storage.publish_directory(path.parent, {
            '制作记录.yaml': _record_bytes(record),
            '分镜.yaml': _plan_template('episode', '分镜.yaml', 'storyboard.json'),
        })
    return record


def edit_record(root: Path, episode, mutate, *, on_start=False):
    """在最新记录的内存副本上调用 mutate，校验后原子保存，并返回回调结果。"""
    root = storage.project_location(root)
    with project_lock(root):
        path = _record_path(root, episode)
        before = path.read_bytes()
        original = _load_record(root, episode)
        record = deepcopy(original)
        result = mutate(record)
        _validate_record(record, path, episode)
        if episode is None and original['project_id'] != record['project_id']:
            raise storage.RecordError('不能更改已有作品的 project_id')
        if original != record:
            if path.read_bytes() != before:
                raise storage.RecordError(f'记录在编辑期间被改动，请重新读取：{path}')
            if on_start and episode and result['status'] == '进行中':
                from . import notice_policy
                with notice_policy.starting(root, episode, original, result):
                    storage.atomic_write(path, _record_bytes(record))
            else:
                storage.atomic_write(path, _record_bytes(record))
        return result


def check_project(root: Path, episode=None, *, packing=False) -> dict:
    """逐一验证实际管理目录及已存在的计划文件；不建立或修补文件。"""
    from . import creative, delivery, field_notes, identity, jobs, legacy_materials, manuscript, media, prompts, publish
    from .stages import pending_reviews
    from .work_items import pending_handoffs
    from .views import read_brief, read_storyboard, shot_lines, source_file, voice_sheet_path, voice_sheet_source

    root = storage.project_location(root)
    project = open_record(root)
    old_series = media._file(root, '系列设定/旧版制作资料.yaml')
    if old_series.exists():
        legacy_materials.validate_archive(storage.read_yaml(old_series))
    series = storage.safe_target(root, '系列设定/系列设定.yaml')
    if os.path.lexists(series):
        if series != series.resolve():
            raise storage.RecordError('系列设定须使用作品内的原件')
        manuscript._facts(root)
    brief = source_file(root, '立项稿.yaml')
    if os.path.lexists(brief):
        read_brief(brief)
    ids = [_episode_id(episode)] if episode is not None else episode_ids(root)
    if not ids:
        prompts.read_voice_cards(root)
    generation_jobs = []
    pending = pending_reviews(project, root)
    pending.extend(identity.check(root, ids, episode=episode, packing=packing))
    pending.extend(pending_handoffs(root,project))
    for eid in ids:
        record = _load_record(root, eid)
        pending.extend(pending_reviews(record, root))
        pending.extend(pending_handoffs(root,record))
        notes = field_notes.list_notes(root, eid)
        for take in notes.get('takes', []):
            if take['status'] == 'applying':
                pending.append({'episode':eid, 'task':take['id'], 'reason':'镜次选条合并中断，请核对素材索引后重试'})
        for note in notes['notes']:
            if note['status'] == 'applied':
                continue
            phase = '02 剧本' if note['target'] == 'line' else '03 分镜'
            if note['status'] == 'applying':
                reason = f"现场批注合并中断，请核对{phase}中 {note['object']} 的实际版本后重试"
            else:
                subject = '现场新增对白' if note['field'] in ('insert','line_ids') else '现场批注'
                reason = f"{subject}待{phase}确认，目标 {note['object']}"
            pending.append({'episode':eid,'task':note['id'],'reason':reason})
        generation_jobs.extend(jobs.list_jobs(root, eid)['jobs'])
        publish.list_requests(root, eid)
        if record.get('dialogue_index') or record.get('line_facts'):
            lines = manuscript.read_dialogue(root, eid)
            bindings = record.get('line_facts', {})
            if bindings.keys() - lines.keys():
                raise ValueError('事实依据引用了剧本中不存在的台词')
            manuscript.fact_inputs(root, eid, bindings)
        pending.extend(creative.check(root, eid, record))
        pending.extend(media.check(root, eid))
        pending.extend(delivery.check(root, eid))
        storyboard = source_file(root, f'分集/{eid}/分镜.yaml')
        if os.path.lexists(storyboard):
            board = read_storyboard(storyboard)
            if 'episode' in board and board['episode'] != eid:
                raise storage.RecordError(f'{storyboard} 的 episode 应与所属分集 {eid} 一致')
            cue_lines = sorted({lid for cue in board.get('sound_cues', [])
                                for lid in ([cue['line']] if 'line' in cue else cue.get('line_ids', []))})
            if cue_lines and not os.path.lexists(storage.safe_target(root, f'分集/{eid}/剧本.fountain')):
                pending.append({'episode': eid, 'field': 'sound_cues.line', 'line_ids': cue_lines,
                                'reason': '剧本尚未落盘，待核音轨引用的台词'})
                cue_lines = []
            shot_lines(root, eid, board['shots'], additional_line_ids=cue_lines)
        voice_tasks = prompts.load_voice(root, eid)
        selected = {entry['task']: entry for entry in record.get('voice_adoptions', [])}
        verified_sources = {}
        for entry in record.get('voice_adoptions', []):
            relative = voice_sheet_path(eid, entry['task'], entry['sha256'])
            sheet = storage.safe_target(root, relative)
            reason = None
            if sheet != sheet.resolve() or not sheet.is_file():
                reason = '已登记的语音工单原件缺失或被链接替代'
            else:
                if relative not in verified_sources:
                    raw = sheet.read_bytes()
                    if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                        reason = '已登记的语音工单有批注或内容变动，请核对原版'
                    else:
                        verified_sources[relative] = voice_sheet_source(raw, eid, entry['task'])
                if not reason and verified_sources[relative] != entry['source_sha256']:
                    reason = '语音工单的输入依据与采用记录不一致，请核对原版'
            if reason:
                pending.append({'episode': eid, 'task': entry['task'], 'path': relative, 'reason': reason})
        for task_id, entry in selected.items():
            current = voice_tasks.get(task_id)
            if not current or current['source_sha256'] != entry['source_sha256']:
                pending.append({'episode': eid, 'task': task_id, 'adopted_sha256': entry['sha256'],
                                'reason': '已采用语音稿的输入已变化，请复核该任务'})
    jobs.validate_project_jobs(generation_jobs)
    result = {'project_id': project['project_id'], 'episodes': ids, 'valid': True}
    if pending:
        result['pending'] = pending
    return result
