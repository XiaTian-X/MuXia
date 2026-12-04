"""现场新增台词先登记两条关联建议，分别由剧本和分镜轮次确认。"""
import re

from . import field_notes, manuscript, media, project, screenplay, views


def _line_id(value):
    return isinstance(value, str) and re.fullmatch(r'[\w-]+', value)


def _ids(values):
    return (isinstance(values, list) and all(_line_id(v) for v in values)
            and len(set(values)) == len(values))


def validate(note, prior):
    if note['field'] == 'insert':
        base = note['base']
        if (note['target'] != 'line' or not isinstance(base, dict)
                or set(base) not in ({'after_line', 'sha256'}, {'after_row', 'marked_row', 'position', 'sha256'})
                or not field_notes._digest(base['sha256'])
                or 'after_line' in base and not _line_id(base['after_line'])
                or 'after_row' in base and any(type(base[k]) is not int or base[k] < 0
                                               for k in ('after_row','marked_row','position'))
                or not field_notes._text(note['value']) or not field_notes._text(note['speaker'])
                or len(note['speaker'].splitlines()) != 1):
            raise ValueError('新增台词须明确说话人、正文和可核对的插入位置')
        return
    parent = prior.get(note.get('requires')) if isinstance(note.get('requires'), str) else None
    if (note['target'] != 'shot' or not parent or parent['field'] != 'insert'
            or note['sheet'] != parent['sheet'] or note['basis_sha256'] != parent['basis_sha256']
            or not _ids(note['base']) or not _ids(note['value'])
            or note['value'] != _linked(note['base'], parent)
            or note['status'] != 'pending' and parent['status'] != 'applied'):
        raise ValueError('分镜新增台词引用须对应原始现场建议和已确认的剧本版本')


def _linked(ids, parent):
    result = list(ids)
    anchor = parent['base'].get('after_line')
    if anchor is not None and anchor not in ids:
        raise ValueError('指定的锚点台词不在本镜中')
    position = ids.index(anchor) + 1 if anchor else parent['base']['position']
    if position > len(ids):
        raise ValueError('分镜中的台词插入位置无效')
    result.insert(position, parent['object'])
    return result


def _anchor(text, ids, index, *, after_line=None, after_row=None):
    if (after_line is None) == (after_row is None):
        raise ValueError('请指定一处台词编号或剧本行号作为插入位置')
    if after_line is not None:
        parsed = screenplay.dialogue_lines(text)
        if after_line not in parsed:
            raise ValueError('插入位置的原台词已不存在')
        ids = list(parsed)
        following = ids[ids.index(after_line)+1:][:1]
        return {'after_line': after_line,
                'sha256': media._fingerprint([parsed[after_line], following])}
    # 外置编号只在工作稿中占行，现场人员填写的始终是原稿行号。
    offsets = list(index.get('lines',{}).values())
    if type(after_row) is not int or not 0 <= after_row <= len(text.splitlines()) - len(offsets):
        raise ValueError('插入位置超出原稿')
    marked_row = after_row + sum(n <= after_row for n in offsets)
    # 没有稳定编号的作者原话也必须保留完整的说话人块。
    in_dialogue = False
    for number, visible in screenplay._visible_lines(text, numbered=True):
        value = visible.strip()
        new_block = value.startswith('@') or screenplay.LINE_MARK.fullmatch(value)
        if number > marked_row:
            if in_dialogue and value and not new_block:
                raise ValueError('该行位于已有说话人块内，请改在整段对白之后插入')
            break
        if not value or new_block:
            in_dialogue = value.startswith('@')
        elif value.isupper() and not value.startswith(('.', 'INT.', 'EXT.', 'INT./EXT.', 'I/E.', '#', '>')):
            in_dialogue = True
    before = [screenplay.dialogue_end(text,lid) <= marked_row for lid in ids]
    if before != sorted(before,reverse=True):
        raise ValueError('剧本与分镜的台词顺序不同，请改用明确的台词编号定位')
    return {'after_row':after_row,'marked_row':marked_row,'position':sum(before),
            'sha256':field_notes._sha(text.encode())}


def insert(raw, note):
    text = raw.decode('utf-8-sig')
    base = note['base']
    if 'after_line' in base:
        matches = _anchor(text,[],{},after_line=base['after_line']) == base
    else:
        matches = field_notes._sha(text.encode()) == base['sha256']
    if not matches:
        raise ValueError('新增台词的锚点或相邻台词已变化，请核对插入位置')
    original = screenplay.dialogue_lines(text)
    lid = note['object']
    if lid in original:
        raise ValueError(f'台词编号 {lid} 已经使用')
    number = base['marked_row'] if 'after_row' in base else screenplay.dialogue_end(text, base['after_line'])
    rows = text.splitlines(keepends=True)
    left, right = ''.join(rows[:number]), ''.join(rows[number:])
    sep = '\r\n' if '\r\n' in text else '\n'
    body = note['value'].replace('\r\n', '\n').replace('\r', '\n')
    block = sep.join([f'[[line:{lid}]]', '@' + note['speaker'], *body.split('\n')])
    gap = '' if not left else sep if left.endswith(('\r','\n')) else sep*2
    result = left + gap + block + sep*2 + right
    expected = {**original, lid: {'speaker':note['speaker'], 'text':body, 'directions':[]}}
    if screenplay.dialogue_lines(result) != expected:
        raise ValueError('插入会改变其他台词或使正文被解析为指令，请核对位置和原词')
    return result.encode('utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8')


def add(root, episode, sheet, note_id, shot, lid, speaker, text, comment, *, after_line=None, after_row=None):
    with project.project_lock(root):
        data = field_notes.list_notes(root, episode)
        link_id = note_id + '-shot'
        if not field_notes._ID.fullmatch(link_id) or not _line_id(lid):
            raise ValueError('请使用有效台词编号和最多 59 个字符的批注编号')
        previous = {n['id']:n for n in data['notes']}
        existing = previous.get(note_id)
        linked = previous.get(link_id)
        if existing or linked:
            if (existing and linked and existing['field'] == 'insert' and linked.get('requires') == note_id
                    and (existing['sheet'], linked['object'], existing['object'], existing['speaker'],
                         existing['value'], existing['comment'], existing['base'].get('after_line'),
                         existing['base'].get('after_row')) == (sheet, shot, lid, speaker, text, comment, after_line, after_row)):
                return {'script': existing, 'storyboard': linked}
            raise ValueError('该批注编号已用于其他建议')
        digest, targets = field_notes._sheet_basis(root, episode, sheet)
        if shot not in targets.get('shot', {}):
            raise ValueError('该现场单没有这个镜头')
        if shot in targets.get('shot_lines', {}):
            ids = targets['shot_lines'][shot]
        else:
            # 早期工作单未保存台词顺序，须能逐句核实当前本镜仍引用单上原词。
            board = views.read_storyboard(views.source_file(root, f'分集/{episode}/分镜.yaml'))
            current = next((s for s in board['shots'] if s['id'] == shot), None)
            if current is None:
                raise ValueError('本镜已移除，请核对现场单')
            ids = current.get('line_ids', [])
        record = project.open_record(root, episode)
        path = views.source_file(root, f'分集/{episode}/剧本.fountain')
        raw = path.read_bytes() if path.exists() else b''
        marked = manuscript.annotated_bytes(raw, record.get('dialogue_index'))
        script = marked.decode('utf-8-sig')
        parsed = screenplay.dialogue_lines(script)
        verify = ids if shot not in targets.get('shot_lines', {}) else ([after_line] if after_line else [])
        for old in verify:
            row = parsed.get(old)
            if not row or targets.get('line', {}).get(old) != {k:row[k] for k in ('speaker', 'text')}:
                raise ValueError('现场单中的原台词或说话人已经变化，请核对锚点')
        if any(n['field'] == 'insert' and n['object'] == lid and n['status'] != 'applied' for n in data['notes']):
            raise ValueError('该台词编号已有待处理的新增建议')
        anchor = _anchor(script,ids,record.get('dialogue_index',{}),after_line=after_line,after_row=after_row)
        common = dict(sheet=sheet, basis_sha256=digest, comment=comment, status='pending')
        proposal = dict(**common, id=note_id, target='line', object=lid, speaker=speaker,
                        field='insert', base=anchor, value=text)
        link = dict(**common, id=link_id, target='shot', object=shot, field='line_ids',
                    base=ids, value=_linked(ids, proposal), requires=note_id)
        data['notes'].extend([proposal,link])
        field_notes.validate_notes(data,episode)
        insert(marked,proposal)
        field_notes._save(root,episode,data)
        return {'script':proposal,'storyboard':link}


def _check_row_anchor(root, episode, parent):
    raw = views.source_file(root,f'分集/{episode}/剧本.fountain').read_bytes()
    if field_notes._sha(raw) == parent['merge']['after_sha256']:
        return
    # 后续独立改稿可以继续。物理行锚点必须仍在原处，并保留当时的行文。
    text = raw.decode('utf-8-sig')
    marker = f"[[line:{parent['object']}]]"
    actual = next((n for n,line in screenplay._visible_lines(text,numbered=True) if line.strip() == marker),None)
    row = parent['base']['marked_row']
    if actual != (row + 2 if row else 1):
        raise ValueError('新增台词已离开登记的剧本行号，请核对插入位置')
    if not row:
        return
    digest = parent['merge']['before_sha256']
    backup = views.source_file(root,f'分集/{episode}/现场批注原稿/{digest}.fountain')
    original = backup.read_bytes() if backup.is_file() else b''
    if field_notes._sha(original) != digest:
        raise ValueError('剧本已变，需放回插入前的剧本备份以核对行号锚点')
    lines = original.decode('utf-8-sig').splitlines()
    number = parent['base']['after_row']
    if not 1 <= number <= len(lines) or lines[number-1] != text.splitlines()[row-1]:
        raise ValueError('原插入行的内容已有变化，请核对锚点')


def require_script(root, episode, data, note):
    parent = next(n for n in data['notes'] if n['id'] == note['requires'])
    if parent['status'] != 'applied':
        raise ValueError('先在剧本轮次确认新增台词，再单独合入分镜')
    lines = manuscript.read_dialogue(root,episode)
    actual = lines.get(parent['object'])
    if (not actual or actual['speaker'] != parent['speaker']
            or actual['text'].splitlines() != parent['value'].splitlines()):
        raise ValueError('已合并的新台词与当前剧本不符，请重新核对')
    ids = list(lines)
    anchor = parent['base'].get('after_line')
    if anchor:
        if anchor not in lines or ids.index(parent['object']) != ids.index(anchor)+1:
            raise ValueError('新增台词已离开原插入位置，请核对剧本与分镜顺序')
        following = ids[ids.index(parent['object'])+1:][:1]
        if media._fingerprint([lines[anchor],following]) != parent['base']['sha256']:
            raise ValueError('新增台词的锚点或相邻台词已变化，请核对分镜引用')
    else:
        _check_row_anchor(root,episode,parent)
        if [lid for lid in ids if lid in note['value']] != note['value']:
            raise ValueError('剧本与待写入分镜的台词顺序不同，请核对原插入位置')
