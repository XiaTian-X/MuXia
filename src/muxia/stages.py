"""一次阶段轮次只记录本次分工、真实答复和交回的产物。"""
import hashlib
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import project, storage


_MODES = ('human', 'collaborative', 'ai')
_DECIDERS = ('human', 'ai')
_COOP_FIELDS = ('human_work', 'ai_work', 'final_decider', 'handoff')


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
    by_stage = {}
    for run in runs:
        if 'missing_fields' in run:
            missing = {key for key in _COOP_FIELDS if not run.get(key)}
            if set(run['missing_fields']) != missing:
                raise ValueError(f'{run["run_id"]} 的 missing_fields 与实际尚缺的分工不一致')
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
        for number, run in enumerate(sorted(history, key=lambda item: item['round']), 1):
            if run['round'] != number or (number < len(history) and run['status'] != '已完成'):
                raise ValueError(f'阶段 {stage} 的轮次必须连续，上一轮完成后才能另开一轮')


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

    return project.edit_record(root, episode, answer)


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
        if run['status'] == '暂缓':
            run['status'] = run.pop('paused_from')
        return run

    return project.edit_record(root, episode, resume)


def _artifact_record(root, artifact, episode, stage):
    if not isinstance(artifact, (str, Path)):
        raise ValueError('产物须为作品目录内的相对路径')
    target = storage.safe_target(root, os.fspath(artifact)).resolve()
    relative = target.relative_to(Path(root).resolve())
    _check_artifact_path(relative.as_posix(), episode)
    if not target.is_file():
        raise ValueError(f'产物不是已存在的普通文件：{relative}')
    management_files = [Path(root) / '项目.yaml', Path(root) / '.muxia.lock']
    if episode:
        management_files.append(Path(root) / '分集' / episode / '制作记录.yaml')
    if any(target.samefile(path) for path in management_files):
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


def _record_voice_adoption(root, record, run, task_id, digest, decided_by):
    """由调用方持有作品锁，只登记可核对的现存工单，不写工单或触发音频制作。"""
    from .views import prepare_voice_sheet, voice_sheet_path

    if run["stage"] != "04" or run["status"] != "进行中" or decided_by != run["final_decider"]:
        raise ValueError("语音采用需要进行中的阶段 04 和本轮约定的定稿人")
    episode = record["episode"]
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
                "source_sha256": sheet["source_sha256"], "decided_by": decided_by}
    history = record.setdefault("voice_adoptions", [])
    previous = next((item for item in reversed(history) if item["task"] == task_id), None)
    if previous != adoption:
        history.append(adoption)
    return {**adoption, "path": relative}


def adopt_voice(root, episode, run_id, task_id, digest, decided_by):
    def adopt(record):
        return _record_voice_adoption(root, record, _find_run(record, run_id), task_id, digest, decided_by)

    return project.edit_record(root, project._episode_id(episode), adopt)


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
        receipt = _artifact_record(root, artifact, episode, run['stage'])
        if run['status'] == '已完成':
            if receipt == run['artifact']:
                return run
            raise ValueError('本轮已完成且产物与原签核版本不同，请另开新轮')
        if episode and run['stage'] in ('07', '08', '09'):
            from . import delivery
            delivery.verify_finish(root, record, run, receipt, decided_by)
        if episode and receipt['path'].startswith(f'分集/{episode}/工作单/创作/'):
            from . import creative
            creative.finish_sheet(root, record, run, receipt, decided_by)
        if episode and receipt['path'].startswith(f'分集/{episode}/工作单/语音/'):
            parts = PurePosixPath(receipt['path']).parts
            if len(parts) != 6 or parts[-1] != receipt['sha256'] + '.md':
                raise ValueError('语音定稿须指向导出的原始工单及其完整摘要')
            if run['stage'] == '04':
                _record_voice_adoption(root, record, run, parts[-2], receipt['sha256'], decided_by)
            else:
                from .views import voice_sheet_path, voice_sheet_source

                relative = voice_sheet_path(episode, parts[-2], receipt['sha256'])
                raw = storage.safe_target(root, relative).read_bytes()
                if hashlib.sha256(raw).hexdigest() != receipt['sha256']:
                    raise ValueError('审查期间语音工单已变动，请核对实际版本')
                voice_sheet_source(raw, episode, parts[-2])
        run.update(status='已完成', decided_by=decided_by, artifact=receipt)
        return run

    return project.edit_record(root, episode, finish)
