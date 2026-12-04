"""把现场批注登记为建议，按本集分工逐项合入原件。"""
import base64
from copy import deepcopy
import difflib
import hashlib
import json
import re

import yaml

from . import project, storage
from .screenplay import LINE_MARK, dialogue_lines, _visible_rows
from .views import source_file


FIELDS = ('scene', 'intent', 'camera', 'sound', 'check', 'shoot_order')
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
_SHA = re.compile(r'[0-9a-f]{64}')
_SHEET = re.compile(r'分集/(EP[0-9]+)/工作单/(拍摄单|分镜表)-(R[0-9]{3,})-([0-9a-f]{12})\.md')
_MARK = re.compile(rb'^<!-- muxia-field-basis ([0-9a-f]{64}) ([A-Za-z0-9+/=]+) -->\r?$', re.MULTILINE)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _shot_value(shot, field):
    return shot['picture']['intent'] if field == 'intent' else shot.get(field)


def sheet_targets(shots, dialogue, *, root=None, episode=None):
    targets = {
        'shot': {s['id']: {f: _shot_value(s, f) for f in FIELDS} for s in shots},
        'shot_lines': {s['id']:list(s.get('line_ids', [])) for s in shots},
        'line': {lid: {k: row[k] for k in ('speaker', 'text')} for lid, row in dialogue.items()},
    }
    if root is not None:
        from . import media, takes
        ledger = media._ledger(root, episode)
        targets['take_basis'] = {s['id']: {role: takes.selection_basis(ledger, role, s['id'])
                                           for role in ('picture', 'sound')} for s in shots}
    return targets


def basis_marker(project_id, episode, run_id, kind, targets):
    # 可见正文允许手写批注。仅按导出时冻结的表内对象取得原值。
    payload = dict(project_id=project_id, episode=episode, run_id=run_id, kind=kind, targets=targets)
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return b'\n<!-- muxia-field-basis ' + _sha(raw).encode() + b' ' + base64.b64encode(raw) + b' -->\n'


def _digest(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and '\x00' not in value


def _value(field, value, *, base=False):
    if base and value is None and field in ('camera', 'sound', 'check', 'shoot_order'):
        return True
    if field == 'shoot_order':
        return type(value) is int and value > 0
    return _text(value) or (base and value == '' and field in ('camera', 'sound', 'check'))


def validate_notes(data, episode):
    """验证可携带的文字账本；不读取早先的工作单或本机备份。"""
    project._episode_id(episode)
    if (not isinstance(data, dict) or set(data) not in ({'episode', 'notes'}, {'episode', 'notes', 'takes'}) or data['episode'] != episode
            or not isinstance(data['notes'], list)):
        raise ValueError(f'{episode} 的现场批注账本格式或所属分集有误')
    if 'takes' in data:
        from . import takes
        takes.validate(data['takes'], episode)
    seen = {}
    common = {'id', 'sheet', 'basis_sha256', 'target', 'object', 'field', 'base', 'value', 'comment', 'status'}
    for n in data['notes']:
        if not isinstance(n, dict):
            raise ValueError('批注应为有编号的记录')
        target, field = n.get('target'), n.get('field')
        expected = common | ({'speaker'} if target == 'line' else set())
        if field == 'line_ids':
            expected.add('requires')
        status = n.get('status')
        if status in ('applying', 'applied'):
            expected |= {'merge'}
        if set(n) != expected or status not in ('pending', 'applying', 'applied'):
            raise ValueError('现场批注缺少必要字段或含有未知字段、状态')
        if not _text(n['id']) or not _ID.fullmatch(n['id']) or n['id'] in seen:
            raise ValueError(f"现场批注编号无效或重复：{n['id']!r}")
        if field in ('insert','line_ids'):
            from . import new_lines
            new_lines.validate(n,seen)
        seen[n['id']] = n
        sheet = _SHEET.fullmatch(n['sheet']) if isinstance(n['sheet'], str) else None
        valid_field = field in FIELDS if target == 'shot' else target == 'line' and field == 'text'
        if field in ('insert','line_ids'):
            valid_field = True
        else:
            valid_field = valid_field and _value(field,n['base'],base=True) and _value(field,n['value'])
        if (not sheet or sheet[1] != episode or not _digest(n['basis_sha256']) or not valid_field
                or not _text(n['object']) or not re.fullmatch(r'[\w-]+', n['object'])
                or not _text(n['comment']) or (target == 'line' and not _text(n['speaker']))):
            raise ValueError(f"批注 {n['id']} 的对象、值、来源或原文无效")
        if 'merge' in n:
            m = n['merge']
            if (not isinstance(m, dict) or set(m) - {'decision_ref'} != {'run_id', 'decided_by', 'before_sha256', 'after_sha256'}
                    or 'decision_ref' in m and (type(m['decision_ref']) is not int or m['decision_ref'] < 1)
                    or not _text(m['run_id']) or not re.fullmatch(r'R[0-9]{3,}', m['run_id'])
                    or m['decided_by'] not in ('human', 'ai')
                    or not all(_digest(m[k]) for k in ('before_sha256', 'after_sha256'))):
                raise ValueError(f"批注 {n['id']} 的合并凭据无效")
    return data


def list_notes(root, episode):
    from . import stages
    record = project.open_record(root, episode)
    path = source_file(root, f'分集/{episode}/现场批注.yaml')
    data = storage.read_yaml(path) if path.exists() else {'episode': episode, 'notes': []}
    validate_notes(data, episode)
    for note in data['notes']:
        if 'merge' in note:
            merge = note['merge']
            run = stages._find_run(record,merge['run_id'])
            expected_stage = '02' if note['target'] == 'line' else '03'
            if (run['stage'] != expected_stage or not stages.decision_matches(
                    run,note['target'],note['object'],merge['decided_by'],merge.get('decision_ref'))):
                raise ValueError('批注的合并凭据与当时的分工不同')
    if data.get('takes'):
        from . import takes
        takes.check(root, episode, data['takes'])
    return data


def _save(root, episode, data):
    validate_notes(data, episode)
    path = source_file(root, f'分集/{episode}/现场批注.yaml')
    storage.atomic_write(path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False).encode())


def _sheet_basis(root, episode, sheet):
    match = _SHEET.fullmatch(sheet) if isinstance(sheet, str) else None
    if not match or match[1] != episode:
        raise ValueError('请指定本集导出的拍摄单或分镜表相对路径')
    chunks = _MARK.findall(source_file(root, sheet).read_bytes())
    if len(chunks) != 1:
        raise ValueError('工单缺少唯一的批注依据，请用带版本依据的新工单登记')
    digest, encoded = chunks[0]
    raw = base64.b64decode(encoded, validate=True)
    if _sha(raw) != digest.decode():
        raise ValueError('工单的批注依据已发生变化，请核对原件')
    obj = json.loads(raw)
    info = project.open_record(root)
    required_kind = 'shooting' if match[2] == '拍摄单' else 'storyboard'
    if (not isinstance(obj, dict) or obj.get('project_id') != info['project_id']
            or obj.get('episode') != episode or obj.get('run_id') != match[3]
            or obj.get('kind') != required_kind or not isinstance(obj.get('targets'), dict)):
        raise ValueError('工单与作品、分集、轮次或表种不一致')
    return digest.decode(), obj['targets']


def add_note(root, episode, sheet, note_id, target, object_id, field, value, comment):
    """登记纸面或电子工单上的原批注，保留原工单与权威源文稿。"""
    project._episode_id(episode)
    if target == 'shot' and field == 'shoot_order' and isinstance(value, str) and value.isdecimal():
        value = int(value)
    with project.project_lock(root):
        data = list_notes(root, episode)
        digest, targets = _sheet_basis(root, episode, sheet)
        row = targets.get(target, {}).get(object_id)
        if not isinstance(row, dict) or field not in row or (target == 'line' and field != 'text'):
            raise ValueError('这张工单中没有该对象或可修改字段，请核对镜号、台词 ID 及字段')
        note = dict(id=note_id, sheet=sheet, basis_sha256=digest, target=target, object=object_id,
                    field=field, base=row[field], value=value, comment=comment, status='pending')
        if target == 'line':
            note['speaker'] = row['speaker']
        previous = next((n for n in data['notes'] if n['id'] == note_id), None)
        if previous:
            if any(previous.get(k) != v for k, v in note.items() if k != 'status'):
                raise ValueError(f'批注编号 {note_id} 已用于另一条建议')
            return previous
        data['notes'].append(note)
        _save(root, episode, data)
        return note


def _mapping(node):
    return {key.value: value for key, value in node.value}


def _shot_patch(raw, note):
    doc = storage.parse_yaml(raw, '分镜.yaml')
    storage.validate_data(doc, 'storyboard.json', '分镜.yaml')
    ids = [s['id'] for s in doc['shots']]
    if ids.count(note['object']) != 1:
        raise ValueError('批注对应的镜号缺失或不唯一')
    index = ids.index(note['object'])
    shot = doc['shots'][index]
    field = note['field']
    current = shot.get('line_ids',[]) if field == 'line_ids' else _shot_value(shot,field)
    if current != note['base']:
        raise ValueError(f"镜头 {note['object']} 的 {field} 已改版，请核对基础版本")
    text = raw.decode('utf-8')
    graph = yaml.compose(text, Loader=yaml.SafeLoader)
    owner = _mapping(graph)['shots'].value[index]
    key = field
    if field == 'intent':
        owner = _mapping(owner)['picture']
    nodes = _mapping(owner)
    new = json.dumps(note['value'], ensure_ascii=False)
    newline = '\r\n' if '\r\n' in text else '\n'
    if key == 'line_ids' and key in nodes and note['base']:
        # 在已有 YAML 序列中仅插入一个编号，保留其他项旁的场记和原有缩进。
        node = nodes[key]
        inserted = next(lid for lid in note['value'] if lid not in note['base'])
        pos = note['value'].index(inserted)
        new = json.dumps(inserted,ensure_ascii=False)
        if node.flow_style:
            if pos < len(node.value):
                begin = end = node.value[pos].start_mark.index
                new += ', '
            else:
                begin = end = node.value[-1].end_mark.index
                new = ', ' + new
        else:
            lines = text.splitlines(keepends=True)
            if pos < len(node.value):
                line = node.value[pos].start_mark.line
            else:
                line = node.value[-1].end_mark.line + 1
            begin = end = sum(len(part) for part in lines[:line])
            prefix = newline if begin and not text[:begin].endswith(('\n','\r')) else ''
            new = prefix + ' ' * node.start_mark.column + '- ' + new + newline
    elif key in nodes:
        node = nodes[key]
        begin, end = node.start_mark.index, node.end_mark.index
        # + 或 - 的块标量可以包含末尾换行；保留到下一个键的分隔。
        old = text[begin:end]
        if old.endswith(('\n', '\r')):
            new += newline
    elif owner.flow_style:
        begin = end = owner.start_mark.index + 1
        new = f'{key}: {new}, '
    else:
        begin = end = owner.start_mark.index
        new = f'{key}: {new}{newline}{" " * owner.start_mark.column}'
    result = (text[:begin] + new + text[end:]).encode()
    # 不允许 YAML 别名、合并键或特殊布局间接改变别的镜头或字段。
    expected = deepcopy(doc)
    updated = deepcopy(expected['shots'][index])
    expected['shots'][index] = updated
    if field == 'intent':
        updated['picture'] = {**updated['picture'], key: note['value']}
    else:
        updated[key] = note['value']
    if storage.parse_yaml(result, '合并后的分镜.yaml') != expected:
        raise ValueError('此 YAML 写法会连带修改其他字段，请先把目标镜头整理为独立记录')
    return result


def _visible_offsets(text, lid):
    """只映射目标台词块的可见字符，回写时跨过隐藏批注和删除段。"""
    active = False
    visible, spans = [], []
    for _, line, fragments, newline in _visible_rows(text):
        marker = LINE_MARK.fullmatch(line.strip())
        if marker:
            if active:
                break
            active = marker[1] == lid
        elif active:
            visible.append(line)
            spans.extend((i,i+1) for left,right in fragments for i in range(left,right))
            if newline[0] != newline[1]:
                visible.append('\n')
                spans.append(newline)
    return ''.join(visible), spans


def _replace_visible(block, spans, old, new):
    """只替换实际变动的可见字符，保留嵌在旧正文中的批注、空行和原换行格式。"""
    newline = '\r\n' if '\r\n' in block else '\n'
    edits = []
    for op, start, end, fresh, stop in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == 'equal':
            continue
        insert = new[fresh:stop].replace('\n', newline)
        if start == end:
            pos = spans[start][0] if start < len(spans) else spans[-1][1]
            edits.append((pos, pos, insert))
            continue
        for left, right in spans[start:end]:
            if edits and not insert and edits[-1][1] == left:
                first, _, previous = edits.pop()
                edits.append((first, right, previous))
            else:
                edits.append((left, right, insert))
            insert = ''
    for left, right, replacement in reversed(edits):
        block = block[:left] + replacement + block[right:]
    return block


def _line_patch(raw, note):
    text = raw.decode('utf-8')
    original = dialogue_lines(text)
    lid, old, new = note['object'], note['base'], note['value']
    row = original.get(lid)
    if not row or row['speaker'] != note['speaker'] or row['text'] != old:
        raise ValueError(f'台词 {lid} 的说话人或正文已改版，请核对基础版本')
    expected = {**original, lid: {**row, 'text': new}}
    clean, spans = _visible_offsets(text,lid)
    candidates = set()
    cursor = clean.find(old)
    while cursor != -1:
        result = _replace_visible(text, spans[cursor:cursor + len(old)], old, new)
        try:
            parsed = dialogue_lines(result)
        except ValueError:
            parsed = None
        if parsed == expected:
            candidates.add(result)
        cursor = clean.find(old, cursor + 1)
    if len(candidates) != 1:
        raise ValueError('这条台词的排版或演出指示无法无歧义地合并，已保留原稿和批注')
    return candidates.pop().encode()


def _finish_note(root, episode, data, note, record):
    # 新稿已持久化。若上次中断在此处，凭本条合并记录重试同一操作。
    index = record.get('dialogue_index')
    if note['target'] == 'line' and index and index['sha256'] == note['merge']['before_sha256']:
        record.pop('dialogue_index')
        path = project._record_path(root,episode)
        project._validate_record(record,path,episode)
        storage.atomic_write(path,project._record_bytes(record))
    note['status'] = 'applied'
    _save(root, episode, data)
    return note


def apply_note(root, episode, note_id, run_id, decided_by):
    """由目标阶段当前定稿人采纳一条批注，原件写入前保存完整备份与可恢复凭据。"""
    project._episode_id(episode)
    with project.project_lock(root):
        data = list_notes(root, episode)
        note = next((n for n in data['notes'] if n['id'] == note_id), None)
        if note is None:
            raise ValueError(f'{episode} 没有批注 {note_id}')
        unfinished = next((n for n in data['notes'] if n is not note and n['status'] == 'applying'
                           and n['target'] == note['target']), None)
        if unfinished and note['status'] == 'pending':
            raise ValueError(f"同一源文件尚有中断的批注 {unfinished['id']}，请先重试该条")
        previous = note.get('merge')
        same_actor = previous and (previous['run_id'], previous['decided_by']) == (run_id,decided_by)
        if note['status'] == 'applied':
            if not same_actor:
                raise ValueError('本条批注已由另一轮或定稿人办理，请核对原记录')
            return note
        record = project.open_record(root, episode)
        run = next((r for r in record['stage_runs'] if r['run_id'] == run_id), None)
        stage = '02' if note['target'] == 'line' else '03'
        from . import stages
        base = f'分集/{episode}'
        name = '剧本.fountain' if note['target'] == 'line' else '分镜.yaml'
        path = source_file(root, f'{base}/{name}')
        creating = note['field'] == 'insert' and not path.exists()
        before = b'' if creating else path.read_bytes()
        initial_hash = _sha(before)
        if previous and initial_hash == previous['after_sha256']:
            # list_notes 已核实当时的分工，且原件已经写完。即使随后收轮，也可补齐落盘凭据。
            if not same_actor:
                raise ValueError('原件已写入，请沿用当时的轮次和定稿人补齐合并记录')
            return _finish_note(root, episode, data, note, record)
        if (not run or run['stage'] != stage or run['status'] != '进行中'
                or stages.decider_for(run,note['target'],note['object']) != decided_by):
            raise ValueError(f'须由本集进行中的阶段 {stage} 轮次及其约定定稿人合并')
        if previous and initial_hash != previous['before_sha256']:
            raise ValueError('合并中断后源文件另有修改，请先核对原稿备份和现场批注')
        if note['target'] == 'shot':
            from .views import read_storyboard
            board = read_storyboard(path)
            if board.get('episode', episode) != episode:
                raise ValueError('分镜所属集不一致')
            if note['field'] == 'line_ids':
                from . import new_lines
                new_lines.require_script(root, episode, data, note)
            after = _shot_patch(before, note)
        else:
            from . import manuscript
            working = manuscript.annotated_bytes(before,record['dialogue_index']) if record.get('dialogue_index') else before
            if note['field'] == 'insert':
                from . import new_lines
                after = new_lines.insert(working,note)
            else:
                after = _line_patch(working, note)
        merge = {'run_id': run_id, 'decided_by': decided_by, 'before_sha256': initial_hash,
                 'after_sha256': _sha(after), **stages.decision_fields(run,note['target'],note['object'])}
        if previous and merge['after_sha256'] != previous['after_sha256']:
            raise ValueError('现有批注与中断前预计的合入版本不同')
        backup = source_file(root, f'{base}/现场批注原稿/{initial_hash}{path.suffix}')
        if backup.exists():
            if backup.read_bytes() != before:
                raise ValueError('同名原稿备份内容已变化，请核对')
        else:
            backup.parent.mkdir(parents=True, exist_ok=True)
            storage.atomic_write(backup, before)
        # 原件尚未写入且两侧摘要仍一致时，允许当前定稿人明确接手未完成的写入。
        if merge != previous:
            note.update(status='applying', merge=merge)
            _save(root, episode, data)
        if (creating and path.exists()) or (not creating and path.read_bytes() != before):
            raise ValueError('写入前源文件又有修改，请核对版本')
        if before != after:
            storage.atomic_write(path, after)
        return _finish_note(root, episode, data, note, record)
