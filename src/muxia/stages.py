"""一次阶段轮次只记录本次分工、真实答复和交回的产物。"""
import hashlib
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import project, storage


_MODES = ('human', 'collaborative', 'ai')
_DECIDERS = ('human', 'ai')
_COOP_FIELDS = ('human_work', 'ai_work', 'final_decider', 'handoff')
_OBJECT_KINDS = {'02': ('line',), '03': ('shot',), '04': ('image', 'video', 'music', 'voice'),
                 '05': ('shot', 'cue'), '06': ('picture', 'sound')}


def _agreements(run):
    return [r['previous'] for r in run.get('revisions', [])] + [run]


def decision_fields(run, kind, object_id):
    """历史引用从 1 计。切换出协作后，旧分项约定只用于解释过去的签核。"""
    if run['mode'] != 'collaborative':
        return {}
    first = max((i + 1 for i, terms in enumerate(_agreements(run)) if terms['mode'] != 'collaborative'), default=0)
    decisions = run.get('decisions', [])
    for i in range(len(decisions) - 1, -1, -1):
        row = decisions[i]
        if row['revision'] >= first and (row['kind'], row['object']) == (kind, object_id):
            return {'decision_ref': i + 1}
    return {}


def decider_for(run, kind, object_id):
    ref = decision_fields(run, kind, object_id).get('decision_ref')
    return run['decisions'][ref - 1]['final_decider'] if ref else run['final_decider']


def decision_matches(run, kind, object_id, actor, decision_ref=None):
    """历史凭据按当时的对象约定核对。没有分项引用的旧记录沿用整轮约定。"""
    if not run or actor not in _DECIDERS:
        return False
    if decision_ref is None:
        return any(actor == terms['final_decider'] for terms in _agreements(run))
    rows = run.get('decisions', [])
    if type(decision_ref) is not int or not 1 <= decision_ref <= len(rows):
        return False
    row = rows[decision_ref - 1]
    return (row['kind'], row['object'], row['final_decider']) == (kind, object_id, actor)


def _review_copies(record):
    copies = {}
    for run in record['stage_runs']:
        for row in run.get('assessments', []):
            for copy in row.get('filtered_copies', []):
                copies.setdefault(row['artifact']['sha256'], set()).add(copy['sha256'])
    return copies


def _review_blocks(record):
    # 无全局顺序的旧审查只能在原轮内覆盖。有序复核能明确处理任意轮的同版同项。
    blocks, ordered = {}, {}
    for run in record['stage_runs']:
        legacy = {}
        for row in run.get('assessments', []):
            if row['verdict'] == 'registered':
                continue
            key = (row['artifact']['sha256'], row['object'])
            if 'sequence' in row:
                if key not in ordered or row['sequence'] > ordered[key]['sequence']:
                    ordered[key] = row
            else:
                legacy[key] = row
        blocks.update({key: row for key, row in legacy.items() if row['verdict'] != 'approve'})
    blocks.update(ordered)
    held = {key: row for key, row in blocks.items() if row['verdict'] in ('pending', 'revise')}
    # 筛选只传递未解决的问题。复核副本不能反向批准被省略的原文。
    copies = _review_copies(record)
    for (digest, obj), original in list(held.items()):
        for copy in copies.get(digest, ()):
            latest = ordered.get((copy, obj))
            if latest and latest['verdict'] == 'approve' and latest['sequence'] > original.get('sequence', 0):
                continue
            held.setdefault((copy, obj), original)
    return held


def review_issue(record, sha256):
    objects = [obj for digest, obj in _review_blocks(record) if digest == sha256]
    return '此版本仍有待核或返工的审查项：' + '、'.join(objects) if objects else None


def require_review_clear(record, sha256):
    if issue := review_issue(record, sha256):
        raise ValueError(issue)


def pending_reviews(record, root):
    copies = _review_copies(record)
    result = []
    for (digest, obj), row in _review_blocks(record).items():
        artifact = row['artifact']
        original = artifact['sha256']
        visible = original
        if original in copies:
            path = storage.safe_target(root, artifact['path'])
            if path == path.resolve() and path.is_file():
                with path.open('rb') as stream:
                    actual = hashlib.file_digest(stream, 'sha256').hexdigest()
                if actual in copies[original]:
                    visible = actual
        if visible == digest:
            result.append({'episode': record.get('episode'), 'task': obj, 'path': artifact['path'],
                           'sha256': digest, 'reason': '该版本待核或返工：' + row['evidence']})
    return result


def _check_artifact_path(name, episode):
    path = PurePosixPath(name)
    if (not path.parts or PureWindowsPath(name).anchor or '..' in path.parts
            or '\\' in name or '\0' in name or name != path.as_posix()):
        raise ValueError(f'成果须登记为作品内的相对路径：{name!r}')
    if path.parts[:1] == ('分集',) and path.parts[1:2] != (episode,):
        raise ValueError('产物属于其他分集，请核对集号和文件路径')
    if (name in ('项目.yaml', '.muxia.lock')
            or (episode and name == f'分集/{episode}/制作记录.yaml')):
        raise ValueError('项目管理文件不能作为本轮产物，请提供实际交回的作品文件')


def validate_history(runs, episode):
    """结构校验后核对字段间与轮次间的关系。历史签核不要求本机仍保存原片。"""
    by_stage, sequences = {}, set()
    for run in runs:
        terms = _agreements(run)
        previous_revision = 0
        for decision in run.get('decisions', []):
            revision = decision['revision']
            if (not previous_revision <= revision < len(terms) or terms[revision]['mode'] != 'collaborative'
                    or not all(terms[revision].get(k) for k in _COOP_FIELDS)):
                raise ValueError('分项定稿须对应已答复的协作约定及其修订次序')
            previous_revision = revision
            if decision['kind'] == 'work':
                if not any(w['id'] == decision['object'] for w in run.get('work_items', [])):
                    raise ValueError('普通分项尚未在本轮登记')
            elif decision['kind'] not in _OBJECT_KINDS.get(run['stage'], ()):
                raise ValueError('该对象类型不属于本轮阶段')
        if run.get('work_items'):
            from . import work_items
            work_items.validate(run, episode)
        if 'missing_fields' in run:
            missing = {key for key in _COOP_FIELDS if not run.get(key)}
            if set(run['missing_fields']) != missing:
                raise ValueError(f'{run["run_id"]} 的 missing_fields 与实际尚缺的分工不一致')
        previous_sequence = 0
        for assessment in run.get('assessments', []):
            seq = assessment.get('sequence', 0)
            if seq in sequences or (previous_sequence and seq <= previous_sequence):
                raise ValueError('审查顺序重复或与实际登记次序不符')
            if seq:
                sequences.add(seq)
                previous_sequence = seq
            _check_artifact_path(assessment['artifact']['path'],episode)
            allowed_modes = {run['mode'], *(r['previous']['mode'] for r in run.get('revisions',[]))}
            if not run['user_reply'] or not allowed_modes.intersection(('collaborative',assessment['reviewer'])):
                raise ValueError('阶段审查缺少实际答复或对应的审查分工')
        if 'artifact' in run:
            _check_artifact_path(run['artifact']['path'], episode)
        # 每条修订中的新答复，应当就是下次变更前（或当前）的答复。
        current_reply = run['user_reply']
        for revision in reversed(run.get('revisions', [])):
            if revision['user_reply'] != current_reply:
                raise ValueError(f'{run["run_id"]} 的分工修订与答复记录不一致')
            current_reply = revision['previous']['user_reply']
        by_stage.setdefault(run['stage'], []).append(run)
    for stage, history in by_stage.items():
        ordered = sorted(history, key=lambda item: item['round'])
        for number, run in enumerate(ordered, 1):
            continued = run.get('continued_as')
            if continued and (run['status'] != '暂缓' or number == len(ordered)
                              or ordered[number]['run_id'] != continued):
                raise ValueError('范围变更须指向本阶段的下一轮')
            if run['round'] != number or (number < len(history) and run['status'] != '已完成' and not continued):
                raise ValueError(f'阶段 {stage} 的轮次必须连续，先交付上一轮或记录实际范围变更')


def open_stage(root: Path, stage: str, episode=None, new_round=False):
    definitions = storage.read_yaml(storage.ROOT / 'rules' / 'stages.yaml')
    if not isinstance(stage, str) or stage not in definitions:
        raise ValueError('阶段号须为 01 至 09 的两位字符串')
    if type(new_round) is not bool:
        raise ValueError('new_round 须为布尔值')
    definition = definitions[stage]
    if definition['scope'] == 'project' and episode is not None:
        raise ValueError('01 立项属于项目，请省略集号')
    if definition['scope'] == 'episode' and episode is None:
        raise ValueError(f'{stage} {definition["name"]} 属于分集，请指定集号')
    scope = episode if episode is not None else '项目'

    def open_round(record):
        runs = record['stage_runs']
        previous = max((r for r in runs if r['stage'] == stage), key=lambda r: r['round'], default=None)
        if previous and previous['status'] != '已完成':
            return previous
        if previous and not new_round:
            raise ValueError(f'{scope} 的阶段 {stage} 已完成，重新开工请显式指定 new_round')
        reviews = storage.read_yaml(storage.ROOT / 'rules' / 'reviews.yaml')
        if not isinstance(reviews, dict) or stage not in reviews:
            raise ValueError(f'rules/reviews.yaml 缺少阶段 {stage} 的交接核对重点')
        number = max((int(r['run_id'][1:]) for r in runs), default=0) + 1
        run = {
            'run_id': f'R{number:03d}',
            'stage': stage,
            'scope': scope,
            'round': previous['round'] + 1 if previous else 1,
            'status': '待答',
            'question': definition['question'],
            'deliverable': definition['deliverable'],
            'review_focus': reviews[stage],
            'mode': None,
            'user_reply': None,
            'final_decider': None,
        }
        runs.append(run)
        return run

    return project.edit_record(root, episode, open_round)


def rescope(root,run_id,episode,deliverable,reply):
    """同阶段扩大或收窄范围时保存旧进度、实际变更请求，按新范围重新开场。"""
    if not deliverable.strip() or not reply.strip():
        raise ValueError('请提供新交付范围及创作者的实际要求')
    def change(record):
        old = _find_run(record,run_id)
        if old.get('continued_as'):
            nxt = _find_run(record,old['continued_as'])
            if (nxt['deliverable'],old['scope_change']) == (deliverable,reply):
                return nxt
            raise ValueError('原轮次已转入新范围，请核对最新开场')
        if old['status'] == '已完成':
            raise ValueError('原轮次已交付，使用 stage open --new-round 重新开场')
        number = max(int(r['run_id'][1:]) for r in record['stage_runs']) + 1
        nxt = {'run_id':f'R{number:03d}','stage':old['stage'],'scope':old['scope'],'round':old['round']+1,
               'status':'待答','mode':None,'user_reply':None,'final_decider':None,'deliverable':deliverable,
               'question':f'这轮要交付「{deliverable}」。你想自己做、一起分工，还是交给 AI 完成并定稿？'}
        if old.get('review_focus'):
            nxt['review_focus'] = old['review_focus']
        if old['status'] != '暂缓':
            old['paused_from'] = old['status']
        old.update(status='暂缓',continued_as=nxt['run_id'],scope_change=reply)
        record['stage_runs'].append(nxt)
        return nxt
    return project.edit_record(root,episode,change)


def _find_run(record, run_id):
    if not isinstance(run_id, str) or re.fullmatch(r'R[0-9]{3,}', run_id) is None:
        raise ValueError('请提供阶段开场返回的轮次 ID，例如 R001')
    for run in record['stage_runs']:
        if run['run_id'] == run_id:
            return run
    raise ValueError(f'当前范围没有轮次 {run_id}，请核对项目或集号')


def _agreement_fields(mode, reply, human_work, ai_work, final_decider, handoff):
    if mode not in _MODES:
        raise ValueError('分工方式须为 human、collaborative 或 ai')
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError('请记录用户针对本轮的实际答复')
    fields = {'human_work': human_work, 'ai_work': ai_work, 'handoff': handoff}
    for key, value in fields.items():
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f'{key} 须为非空文字')
    if final_decider is not None and final_decider not in _DECIDERS:
        raise ValueError('定稿人须为 human 或 ai')
    if mode != 'collaborative' and final_decider is not None and final_decider != mode:
        raise ValueError('单方完成时由该方定稿；分开制作和定稿请选 collaborative')
    if (mode == 'human' and ai_work is not None) or (mode == 'ai' and human_work is not None):
        raise ValueError('单方完成时不能同时指定另一方的创作分工，请核对方式或选择 collaborative')
    fields['final_decider'] = final_decider if mode == 'collaborative' else mode
    return {k: v for k, v in fields.items() if v is not None}


def answer_stage(root: Path, run_id, mode, reply, episode=None, human_work=None,
                 ai_work=None, final_decider=None, handoff=None):
    supplied = _agreement_fields(mode, reply, human_work, ai_work, final_decider, handoff)

    def answer(record):
        run = _find_run(record, run_id)
        if run['status'] == '暂缓':
            raise ValueError('本轮已暂缓，请先恢复原轮次再答复')
        if run['mode'] is not None and run['mode'] != mode:
            raise ValueError('本轮已记录另一种分工，本次答复与已有约定冲突')
        for key, value in supplied.items():
            if run.get(key) is not None and run[key] != value:
                raise ValueError(f'本轮已有不同的 {key} 约定，请核对后再提交')
        known_reply = reply == run['user_reply'] or reply in run.get('additional_replies', [])
        if run['status'] != '待答':
            if known_reply and all(run.get(k) == v for k, v in supplied.items()):
                return run
            raise ValueError('本轮已经开工或结束，请勿用新的答复覆盖原约定')
        if run['user_reply'] is None:
            run['user_reply'] = reply
        elif not known_reply:
            run.setdefault('additional_replies', []).append(reply)
        run['mode'] = mode
        run.update(supplied)
        missing = [k for k in _COOP_FIELDS if not run.get(k)] if mode == 'collaborative' else []
        if missing:
            run['missing_fields'] = missing
        else:
            run.pop('missing_fields', None)
            run['status'] = '进行中'
        return run

    return project.edit_record(root, episode, answer, on_start=True)


def revise_stage(root: Path, run_id, mode, reply, episode=None, human_work=None,
                 ai_work=None, final_decider=None, handoff=None):
    """交接本轮尚在进行的工作，保留每次变更前的分工和真实答复。"""
    supplied = _agreement_fields(mode, reply, human_work, ai_work, final_decider, handoff)

    def revise(record):
        run = _find_run(record, run_id)
        if run['status'] != '进行中':
            raise ValueError('只有进行中的轮次可以交接；待答请先答复，已完成请另开新轮')
        old_terms = {k: run[k] for k in _COOP_FIELDS if k in run}
        # 同种分工可以只修订一个对象；换工作方式时不沿用旧方式下的职责。
        terms = {**old_terms, **supplied} if run['mode'] == mode else supplied
        if mode == 'collaborative':
            missing = [key for key in _COOP_FIELDS if not terms.get(key)]
            if missing:
                raise ValueError('变更为协作仍缺少分工：' + '、'.join(missing))
        if mode == run['mode'] and reply == run['user_reply'] and old_terms == terms:
            return run

        previous = {'mode': run['mode'], 'user_reply': run['user_reply'], **old_terms}
        if 'additional_replies' in run:
            previous['additional_replies'] = run.pop('additional_replies')
        run.setdefault('revisions', []).append({'previous': previous, 'user_reply': reply})
        for key in _COOP_FIELDS:
            run.pop(key, None)
        run.update(terms, mode=mode, user_reply=reply)
        return run

    return project.edit_record(root, episode, revise)


def pause_stage(root: Path, run_id, episode=None):
    """暂停当前轮次；未形成的答复和已经约定的分工均保持原样。"""
    def pause(record):
        run = _find_run(record, run_id)
        if run['status'] == '已完成':
            raise ValueError('已完成的轮次不能暂缓')
        if run['status'] != '暂缓':
            run['paused_from'] = run['status']
            run['status'] = '暂缓'
        return run

    return project.edit_record(root, episode, pause)


def resume_stage(root: Path, run_id, episode=None):
    """恢复同一轮；重试不会另行开场或改变分工。"""
    def resume(record):
        run = _find_run(record, run_id)
        if run['status'] == '已完成':
            raise ValueError('已完成的轮次不能恢复，重新开工请另开新轮')
        if run.get('continued_as'):
            raise ValueError('本轮已经换范围，请续作 ' + run['continued_as'])
        if run['status'] == '暂缓':
            run['status'] = run.pop('paused_from')
        return run

    return project.edit_record(root, episode, resume)


def _artifact_record(root, artifact, episode, stage, *, existing=False):
    if not isinstance(artifact, (str, Path)):
        raise ValueError('产物须为作品目录内的相对路径')
    target = storage.safe_target(root, os.fspath(artifact)).resolve()
    relative = target.relative_to(Path(root).resolve())
    _check_artifact_path(relative.as_posix(), episode)
    if not target.is_file():
        raise ValueError(f'产物不是已存在的普通文件：{relative}')
    management_files = [Path(root) / '项目.yaml', Path(root) / '.muxia.lock']
    if not existing:
        from . import identity
        management_files.extend(Path(root) / name for name in (identity.FILE, identity.LOCAL))
    if episode:
        management_files.append(Path(root) / '分集' / episode / '制作记录.yaml')
    if any(path.is_file() and target.samefile(path) for path in management_files):
        raise ValueError('项目管理文件不能作为本轮产物，请提供实际交回的作品文件')
    with target.open('rb') as stream:
        before = os.fstat(stream.fileno())
        if before.st_size == 0:
            raise ValueError(f'产物为空：{relative}')
        if relative == Path('立项稿.yaml'):
            from .views import read_brief
            if not (read_brief(target).get('premise') or '').strip():
                raise ValueError('立项稿尚未填写 premise，不能登记为空白成果')
        elif stage == '02' and target.suffix.lower() == '.fountain':
            template = (storage.ROOT / 'templates/episode/剧本.fountain').read_bytes().removeprefix(b'\xef\xbb\xbf')
            # 相同母本即使换行或 BOM 改变也仍是空稿。纯动作场和没有台词编号的人稿可以交接。
            if before.st_size <= 3 + len(template) + template.count(b'\n'):
                draft = stream.read().removeprefix(b'\xef\xbb\xbf')
                stream.seek(0)
                if draft.splitlines() == template.splitlines():
                    raise ValueError('剧本仍是未填写的 Fountain 母本，请登记实际交回的稿件')
        elif episode and relative == Path('分集') / episode / '分镜.yaml':
            from .views import read_storyboard
            if not read_storyboard(target).get('shots'):
                raise ValueError('分镜表尚未填写镜头，不能登记为空白成果')
        digest = hashlib.sha256()
        has_content = target.suffix.lower() not in {'.md', '.txt', '.fountain', '.yaml', '.yml', '.json'}
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
            if not has_content:
                has_content = bool(chunk.removeprefix(b'\xef\xbb\xbf').strip())
        if not has_content:
            raise ValueError(f'产物没有正文：{relative}')
    after = target.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError(f'登记期间产物发生变化，请重新核对后定稿：{relative}')
    return {'path': relative.as_posix(), 'sha256': digest.hexdigest(), 'size_bytes': before.st_size}


def adoption_decision(record, run, kind, task_id, digest, actor, *, finishing=False):
    """整轮签核可引用其他人已经采用的同版工单。"""
    require_review_clear(record, digest)
    expected = decider_for(run, kind, task_id)
    fields = decision_fields(run, kind, task_id)
    if actor == expected:
        return {'decided_by': actor, **fields}
    if finishing:
        history = record.get('voice_adoptions' if kind == 'voice' else 'creative_adoptions', [])
        latest = next((row for row in reversed(history) if row['task'] == task_id
                       and row.get('kind', 'voice') == kind), None)
        if (latest and latest['sha256'] == digest and latest['run_id'] == run['run_id']
                and latest['decided_by'] == expected and latest.get('decision_ref') == fields.get('decision_ref')):
            return {'decided_by': expected, **fields}
    raise ValueError(f'请由本轮 {kind} {task_id} 约定的定稿人 {expected} 采用该版本')


def _record_voice_adoption(root, record, run, task_id, digest, decided_by, *, finishing=False):
    """由调用方持有作品锁，只登记可核对的现存工单，不写工单或触发音频制作。"""
    from .views import prepare_voice_sheet, voice_sheet_path

    if run["stage"] != "04" or run["status"] != "进行中":
        raise ValueError("语音采用需要进行中的阶段 04 和本轮约定的定稿人")
    episode = record["episode"]
    decision = adoption_decision(record, run, "voice", task_id, digest, decided_by, finishing=finishing)
    relative = voice_sheet_path(episode, task_id, digest)
    content, sheet = prepare_voice_sheet(root, episode, task_id, run)
    if not sheet["ready"]:
        raise ValueError("平台文字稿仍待适配或核对，请先补齐当前版本的适配记录")
    if sheet["path"] != relative:
        raise ValueError("语音工单与当前任务、输入或轮次不同，请重新导出并核对")
    path = storage.safe_target(root, relative)
    if path != path.resolve() or not path.is_file() or path.read_bytes() != content:
        raise ValueError("请先导出并核对该版本的原始语音工单")
    adoption = {"task": task_id, "run_id": run["run_id"], "sha256": digest,
                "source_sha256": sheet["source_sha256"], **decision}
    history = record.setdefault("voice_adoptions", [])
    previous = next((item for item in reversed(history) if item["task"] == task_id), None)
    if previous != adoption:
        history.append(adoption)
    return {**adoption, "path": relative}


def adopt_voice(root, episode, run_id, task_id, digest, decided_by):
    def adopt(record):
        return _record_voice_adoption(root, record, _find_run(record, run_id), task_id, digest, decided_by)

    return project.edit_record(root, project._episode_id(episode), adopt)


def review_artifact(root,episode,run_id,artifact,object_id,reviewer,verdict,evidence):
    """对本轮的具体文件、对象和实际依据留痕；同一对象的新结论可继续追溯。"""
    def save(record):
        run = _find_run(record,run_id)
        if run['status'] != '进行中' or run['mode'] not in ('collaborative',reviewer):
            raise ValueError('请在已经答复的阶段内按分工登记实际审查者')
        ref = _artifact_record(root,artifact,episode,run['stage'])
        row = {'artifact':ref,'object':object_id,'reviewer':reviewer,'verdict':verdict,'evidence':evidence}
        history = run.setdefault('assessments',[])
        all_rows = [r for other in record['stage_runs'] for r in other.get('assessments', [])]
        latest = max((r for r in all_rows if r['object'] == object_id and r['artifact']['sha256'] == ref['sha256']),
                     key=lambda r: r.get('sequence', 0), default=None)
        if latest and latest in history and 'sequence' in latest and all(latest[k] == v for k,v in row.items()):
            return latest
        row['sequence'] = 1 + max((r.get('sequence', 0) for r in all_rows), default=0)
        history.append(row)
        return row
    return project.edit_record(root,episode,save)


def finish_stage(root: Path, run_id, artifact, episode=None, decided_by=None):
    """登记已交回的版本与实际定稿人。此操作不代行制作、签名或对外发布。"""
    if decided_by not in _DECIDERS:
        raise ValueError('须明确记录实际定稿人 decided_by（human 或 ai）')

    def finish(record):
        run = _find_run(record, run_id)
        if run['status'] == '暂缓':
            raise ValueError('本轮已暂缓，请先恢复原轮次')
        if run['status'] == '待答':
            raise ValueError('本轮仍在等待答复或协作分工，不能完成')
        if decided_by != run['final_decider']:
            raise ValueError(f'实际定稿人与本轮约定不符，约定为 {run["final_decider"]}')
        if any(item['status'] != 'done' for item in run.get('work_items', [])):
            raise ValueError('本轮还有尚未交回的分项，请先核对交接')
        receipt = _artifact_record(root, artifact, episode, run['stage'], existing=run['status'] == '已完成')
        if run['status'] == '已完成':
            if receipt == run['artifact']:
                return run
            raise ValueError('本轮已完成且产物与原签核版本不同，请另开新轮')
        from .work_items import require_handoffs
        require_review_clear(record, receipt['sha256'])
        items = {item['id']:item for item in run.get('work_items', [])}
        require_handoffs(root,record,run,items,items.keys())
        if episode and run['stage'] in ('07', '08', '09'):
            from . import delivery
            delivery.verify_finish(root, record, run, receipt, decided_by)
        if episode and run['stage'] == '04':
            # 原件中的身份标记随复制保留。别名不得把应由分项人确认的工单改成普通文字交付。
            with storage.safe_target(root, receipt['path']).open('rb') as stream:
                marker = stream.read(32)
            for prefix, folder in ((b'<!-- muxia-voice ', '语音'), (b'<!-- muxia-creative ', '创作')):
                if marker.startswith(prefix) and not receipt['path'].startswith(f'分集/{episode}/工作单/{folder}/'):
                    raise ValueError('请用本集实际导出的工单原件签核并核对分项定稿人')
        if episode and receipt['path'].startswith(f'分集/{episode}/工作单/创作/'):
            from . import creative
            creative.finish_sheet(root, record, run, receipt, decided_by)
        if episode and receipt['path'].startswith(f'分集/{episode}/工作单/语音/'):
            parts = PurePosixPath(receipt['path']).parts
            if len(parts) != 6 or parts[-1] != receipt['sha256'] + '.md':
                raise ValueError('语音定稿须指向导出的原始工单及其完整摘要')
            if run['stage'] == '04':
                _record_voice_adoption(root, record, run, parts[-2], receipt['sha256'], decided_by, finishing=True)
            else:
                from .views import voice_sheet_path, voice_sheet_source

                relative = voice_sheet_path(episode, parts[-2], receipt['sha256'])
                raw = storage.safe_target(root, relative).read_bytes()
                if hashlib.sha256(raw).hexdigest() != receipt['sha256']:
                    raise ValueError('审查期间语音工单已变动，请核对实际版本')
                voice_sheet_source(raw, episode, parts[-2])
        # 后续选条和调时会正常改写这两张表。按签核摘要留存原字节，供日后核对。
        if episode and receipt['path'] in (f'分集/{episode}/素材索引.yaml', f'分集/{episode}/剪辑.yaml'):
            from . import media, views
            original = media._file(root, receipt['path']).read_bytes()
            if hashlib.sha256(original).hexdigest() != receipt['sha256']:
                raise ValueError('签核期间制作表已改变，请重新核对')
            copy = media.signed_copy(episode, Path(receipt['path']).name, receipt['sha256'])
            views._save_sheet(root, copy, original)
        run.update(status='已完成', decided_by=decided_by, artifact=receipt)
        return run

    return project.edit_record(root, episode, finish)
