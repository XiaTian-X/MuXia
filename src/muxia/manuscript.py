"""为只读剧本按行登记台词身份和核对依据；工作副本与原稿分开。"""
from datetime import date
import hashlib
from pathlib import Path
import re

from . import project, screenplay, storage


def _source(root, episode):
    path = storage.safe_target(root, f'分集/{project._episode_id(episode)}/剧本.fountain')
    if path != path.resolve():
        raise ValueError('请使用本集的剧本原件，不能通过链接代读')
    return path.read_bytes()


def _annotate(raw, index):
    text = raw.decode('utf-8-sig')
    if not index:
        return text
    if hashlib.sha256(raw).hexdigest() != index['sha256']:
        raise ValueError('剧本原件已变化，请重新核对外置台词编号和行号')
    lines = text.splitlines(keepends=True)
    existing = screenplay.dialogue_lines(text)
    assigned = set()
    for lid, number in sorted(index['lines'].items(), key=lambda pair: pair[1], reverse=True):
        if lid in existing or number in assigned or not 1 <= number <= len(lines):
            raise ValueError(f'外置编号 {lid} 与已有编号、行号冲突或超出剧本')
        cue = lines[number-1].strip()
        if not (cue.startswith('@') and cue[1:].strip() or cue.isupper()):
            raise ValueError(f'{lid} 所在的第 {number} 行须为 Fountain 说话人行')
        sep = '\r\n' if lines[number-1].endswith('\r\n') else '\n'
        lines.insert(number-1, f'[[line:{lid}]]' + sep)
        assigned.add(number)
    marked = ''.join(lines)
    parsed = screenplay.dialogue_lines(marked)
    if not (set(index['lines']) <= parsed.keys() and all(parsed.get(k) == v for k, v in existing.items())):
        raise ValueError('台词编号未准确对应独立的说话人块，请核对原稿行号')
    return marked


def annotated_bytes(raw, index):
    text = _annotate(raw, index).encode('utf-8')
    return (b'\xef\xbb\xbf' + text) if raw.startswith(b'\xef\xbb\xbf') else text


def read_dialogue(root, episode, *, ids=None):
    index = project.open_record(root, episode).get('dialogue_index')
    return screenplay.dialogue_lines(_annotate(_source(root, episode), index), ids=ids)


def _facts(root, ids=None):
    path = storage.safe_target(root, '系列设定/系列设定.yaml')
    if path != path.resolve():
        raise ValueError('请使用作品内的系列设定原件')
    series = storage.read_yaml(path)
    if ids is not None and isinstance(series,dict) and isinstance(series.get('facts'),dict):
        series = {'characters':{},'world':{},'facts':{k:series['facts'][k] for k in ids if k in series['facts']}}
    storage.validate_data(series, 'series.json', path)
    for fid, fact in series['facts'].items():
        if 'date' in fact:
            try:
                date.fromisoformat(fact['date'])
            except ValueError:
                raise ValueError(f'事实 {fid} 的日期不是有效日历日期') from None
    return series['facts']


def fact_inputs(root, episode, ids):
    record = project.open_record(root, episode)
    bindings = {lid: record.get('line_facts', {})[lid] for lid in ids if lid in record.get('line_facts', {})}
    if not bindings:
        return {}
    needed = {key for refs in bindings.values() for key in refs}
    facts = _facts(root,needed)
    missing = needed - facts.keys()
    if missing:
        raise ValueError('找不到台词引用的事实编号：' + '、'.join(sorted(missing)))
    return {lid: {key: facts[key] for key in refs} for lid, refs in bindings.items()}


def _owner(record, run_id, decider, lid=None):
    from . import stages
    run = stages._find_run(record, run_id)
    expected = stages.decider_for(run,'line',lid) if lid else run['final_decider']
    if run['stage'] != '02' or run['status'] != '进行中' or expected != decider:
        raise ValueError('台词登记须在本集剧本阶段答复后由本轮定稿人确认')


def bind(root, episode, run_id, decider, sha, bindings):
    def update(record):
        _owner(record, run_id, decider)
        if not isinstance(bindings, dict) or any(not isinstance(k, str) or not re.fullmatch(r'[\w-]+', k)
                or type(v) is not int or v < 1 for k, v in bindings.items()):
            raise ValueError('台词索引须为编号到原稿说话人行号的映射')
        index = {'sha256': sha, 'lines': bindings}
        raw = _source(root, episode)
        _annotate(raw, index)
        if bindings:
            record['dialogue_index'] = index
        else:
            record.pop('dialogue_index', None)
        return index
    return project.edit_record(root, project._episode_id(episode), update)


def link_facts(root, episode, run_id, decider, lid, refs):
    def update(record):
        _owner(record, run_id, decider, lid)
        if lid not in read_dialogue(root, episode, ids={lid}):
            raise ValueError('找不到需要核对事实的台词')
        if refs and not set(refs) <= _facts(root,refs).keys():
            raise ValueError('请先在系列设定中登记每条事实的出处')
        grouped = record.setdefault('line_facts', {})
        if refs:
            grouped[lid] = list(dict.fromkeys(refs))
        else:
            grouped.pop(lid, None)
        return {'line': lid, 'facts': grouped.get(lid, [])}
    return project.edit_record(root, project._episode_id(episode), update)


def working_copy(root, episode, run_id):
    from . import stages, views
    with project.project_lock(root):
        record = project.open_record(root, episode)
        run = stages._find_run(record, run_id)
        if run['stage'] != '02' or run['status'] != '进行中':
            raise ValueError('请在进行中的剧本轮次导出工作副本')
        raw = _source(root, episode)
        text = annotated_bytes(raw, record.get('dialogue_index'))
        digest = hashlib.sha256(text).hexdigest()
        path = f'分集/{episode}/工作单/带编号剧本-{digest}.fountain'
        views._save_sheet(root, path, text)
        return {'path': path, 'sha256': digest}


def add_commands(top, leaf):
    group = top.add_parser('script', help='保留原稿并登记台词编号与事实来源').add_subparsers(dest='action', required=True)
    bind_cmd = leaf(group, 'bind', '根据原稿摘要登记编号与说话人行号', episodes='required')
    bind_cmd.add_argument('--file', type=Path, required=True, help='YAML 映射，如 {L017: 12}')
    bind_cmd.add_argument('--sha256', required=True)
    facts = leaf(group, 'facts', '设置一句台词引用的系列事实编号', episodes='required')
    facts.add_argument('--line', required=True)
    facts.add_argument('--fact', action='append', default=[])
    copy = leaf(group, 'working-copy', '导出带显式编号的工作副本', episodes='required')
    for cmd in (bind_cmd, facts, copy):
        cmd.add_argument('--run', required=True)
    for cmd in (bind_cmd, facts):
        cmd.add_argument('--decided-by', choices=('human', 'ai'), required=True)


def dispatch(args):
    if args.action == 'working-copy':
        return working_copy(args.project, args.episode, args.run)
    if args.action == 'facts':
        return link_facts(args.project, args.episode, args.run, args.decided_by, args.line, args.fact)
    return bind(args.project, args.episode, args.run, args.decided_by, args.sha256, storage.read_yaml(args.file))
