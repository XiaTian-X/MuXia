"""现场镜次原话及其采用记录。采用在阶段 06 合并，只改所指镜头的选条。"""
from . import asset_review, field_notes, media, project, stages, storage
from .views import source_file


def _entry(note):
    entry = {key: note[key] for key in ('role', 'object', 'asset', 'version', 'take', 'source_in_ms', 'source_out_ms')}
    entry['take_id'] = note['id']
    if 'sync' in note:
        entry['sync'] = note['sync']
    return entry


def _signed_choices(ledger, note):
    expected = {**_entry(note), 'run_id': note['merge']['run_id'], 'decided_by': note['merge']['decided_by']}
    return [row for row in ledger.get('selection_history', [])
            if {k:v for k,v in row.items() if k != 'decision_ref'} == expected]


def selection_basis(ledger, role, shot):
    def matches(p):
        return (p['role'], p['object']) == (role, shot)
    selected = next((p for p in ledger['selections'] if matches(p)), None)
    history = [p for p in ledger.get('selection_history', []) if matches(p)]
    return media._fingerprint({'selected': selected, 'history': history})


def validate(notes, episode):
    storage.validate_data(notes, 'take-notes.json', f'{episode} 现场镜次')
    seen = set()
    for note in notes:
        sheet = field_notes._SHEET.fullmatch(note['sheet'])
        if not sheet or sheet[1] != episode or note['id'] in seen or note['source_in_ms'] >= note['source_out_ms']:
            raise ValueError('现场镜次的来源工单、编号或源区间不符')
        seen.add(note['id'])


def check(root, episode, notes):
    if not notes:
        return
    ledger = media._ledger(root, episode)
    assets, _ = media._indexes(root, episode, ledger)
    runs = {r['run_id']: r for r in project.open_record(root, episode)['stage_runs']}
    for note in notes:
        run = runs.get(note['run_id'])
        if (not run or run['stage'] != '05' or not run.get('user_reply') or not any(
                asset_review.actor_allowed(a, note['recorded_by']) for a in
                [run, *(r['previous'] for r in run.get('revisions', []))])):
            raise ValueError('镜次记录者不在本集现场制作轮次的分工内')
        asset = assets.get((note['asset'], note['version']))
        if not asset or asset['sha256'] != note['sha256']:
            raise ValueError('镜次记录引用的实际素材版本不符')
        media.validate_selection(assets, _entry(note))
        if 'merge' in note:
            merged = runs.get(note['merge']['run_id'])
            signed = _signed_choices(ledger, note)
            if not merged or merged['stage'] != '06' or not merged.get('user_reply'):
                raise ValueError('镜次合并与本集剪辑阶段分工不符')
            if any(not stages.decision_matches(merged, row['role'], row['object'], row['decided_by'],
                                               row.get('decision_ref')) for row in signed):
                raise ValueError('镜次合并与当时选条定稿人不符')
            if note['status'] == 'applied' and not signed:
                raise ValueError('已合并的镜次与素材选条历史不符')


def add(root, episode, run, actor, sheet, note_id, shot, take, role, asset, version, sha256,
        start, end, comment, *, sync=None):
    with project.project_lock(root):
        agreement = media._run(root, episode, run, '05')
        if not asset_review.actor_allowed(agreement, actor):
            raise ValueError('记录者不在本轮现场工作分工内')
        data = field_notes.list_notes(root, episode)
        entries = data.setdefault('takes', [])
        proposed = dict(id=note_id, run_id=run, recorded_by=actor, sheet=sheet, object=shot, take=take,
                        role=role, asset=asset, version=version, sha256=sha256, source_in_ms=start,
                        source_out_ms=end, comment=comment)
        if sync is not None:
            proposed['sync'] = sync
        old = next((n for n in entries if n['id'] == note_id), None)
        if old:
            keys = old.keys() - {'merge', 'base_sha256', 'basis_sha256', 'status'}
            if {k: old[k] for k in keys} != proposed:
                raise ValueError('这个镜次记录编号已登记其他原话或源区间')
            return old
        basis, targets = field_notes._sheet_basis(root, episode, sheet)
        if shot not in targets.get('shot', {}):
            raise ValueError('现场单中没有这个镜头')
        ledger = media._ledger(root, episode)
        assets, _ = media._indexes(root, episode, ledger)
        actual = assets.get((asset, version))
        if not actual or actual['sha256'] != sha256 or (actual.get('shot') and actual['shot'] != shot):
            raise ValueError('请核对本镜的原片版本与原件摘要')
        note = dict(**proposed, basis_sha256=basis, base_sha256=targets.get('take_basis', {}).get(shot, {}).get(
            role, selection_basis({'selections': []}, role, shot)), status='pending')
        validate([note], episode)
        media.validate_selection(assets, _entry(note))
        asset_review.verify_source(root, episode, actual)
        if sync:
            asset_review.verify_source(root, episode, assets[(sync['asset'], sync['version'])])
        entries.append(note)
        field_notes._save(root, episode, data)
        return note


def apply(root, episode, note_id, run, decided_by):
    with project.project_lock(root):
        data = field_notes.list_notes(root, episode)
        note = next((n for n in data.get('takes', []) if n['id'] == note_id), None)
        if not note:
            raise ValueError('本集没有该镜次记录')
        previous = note.get('merge')
        same = previous and (previous['run_id'],previous['decided_by']) == (run,decided_by)
        if note['status'] == 'applied':
            if not same:
                raise ValueError('这个镜次已由另一轮或定稿人办理')
            return note
        path = source_file(root, f'分集/{episode}/素材索引.yaml')
        before = path.read_bytes()
        ledger = storage.parse_yaml(before, path)
        storage.validate_data(ledger, 'media.json', path)
        entry = _entry(note)
        if note['status'] == 'applying' and _signed_choices(ledger, note):
            if not same:
                raise ValueError('选条已写入，请沿用当时的轮次和定稿人补齐镜次记录')
            note['status'] = 'applied'
            field_notes._save(root, episode, data)
            return note
        # 写入前中断且该对象的选条历史仍一致时，当前轮次可重新核对并接手。
        if selection_basis(ledger, note['role'], note['object']) != note['base_sha256']:
            raise ValueError('本镜的选条已经另行改动，请保留原镜次记录并核对新版本')
        media.apply_selection(root, episode, ledger, entry, run, decided_by)
        after = project._record_bytes(ledger)
        before_sha = field_notes._sha(before)
        merge = {'run_id': run, 'decided_by': decided_by, 'before_sha256': before_sha,
                 'after_sha256': field_notes._sha(after)}
        backup = source_file(root, f'分集/{episode}/现场批注原稿/素材索引-{before_sha}.yaml')
        if backup.exists() and backup.read_bytes() != before:
            raise ValueError('同名素材索引备份已被改动')
        if not backup.exists():
            backup.parent.mkdir(parents=True, exist_ok=True)
            storage.atomic_write(backup, before)
        note.update(status='applying', merge=merge)
        field_notes._save(root, episode, data)
        if path.read_bytes() != before:
            raise ValueError('写入前素材索引已变化，请重新核对')
        storage.atomic_write(path, after)
        note['status'] = 'applied'
        field_notes._save(root, episode, data)
        return note
