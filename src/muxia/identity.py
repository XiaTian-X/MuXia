"""显式登记永久分集编号，按历史重建展示号。本机目录依据单独保存。"""
import hashlib
import json
import os
from pathlib import PureWindowsPath
import unicodedata
from uuid import UUID, uuid4

from . import project, storage


# 旧作品可以把“分集身份.yaml”等普通文件签为人稿。管理表使用程序专用文件名。
FILE = '.muxia-episodes.yaml'
LOCAL = 'private/.muxia-episode-locations.yaml'


def _digest(value):
    try:
        data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError('分集身份或预览含无法核对的值') from exc
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def _path(root, name):
    path = storage.safe_target(root, name)
    if path != path.resolve() or path.is_symlink():
        raise ValueError('请使用作品内的实际分集和身份文件，不能通过链接关联')
    return path


def _check_rows(rows):
    names, ids = set(), set()
    for slot, item in rows.items():
        project._episode_id(slot)
        uid = item['episode_id']
        if not isinstance(uid, str) or str(UUID(uid)) != uid or UUID(uid).int == 0 or uid in ids:
            raise ValueError('永久分集编号须为互不重复的有效 UUID')
        ids.add(uid)
        label = item['label']
        if (not isinstance(label, str) or not 1 <= len(label) <= 120 or label != label.strip()
                or not label.isprintable() or PureWindowsPath(label).anchor or label.startswith('~/')):
            raise ValueError('展示号须为非空的可读文字，最多 120 字，请勿使用本机路径')
        name = unicodedata.normalize('NFKC', label).casefold()
        if name in names:
            raise ValueError(f'展示号重复：{label}。请提供全部分集的独立展示号')
        names.add(name)


def _replay(history):
    rows = {}
    for number, event in enumerate(history, 1):
        if type(event['revision']) is not int or event['revision'] != number:
            raise ValueError('分集身份历史的修订号须从 1 连续递增')
        for slot, item in event['changes'].items():
            if slot in rows and rows[slot]['episode_id'] != item['episode_id']:
                raise ValueError(f'{slot} 已绑定另一永久编号，不能复用原位置')
            if rows.get(slot) == item:
                raise ValueError('分集身份历史含重复登记，请核对原件')
        # 同一次调序可交换多个展示号，全部应用后再查重。
        rows.update(event['changes'])
        _check_rows(rows)
    return rows


def validate(data, project_id):
    storage.validate_data(data, 'identity.json', FILE)
    if data['project_id'] != project_id:
        raise ValueError('分集身份表属于另一部作品')
    return _replay(data['history'])


def _load(root):
    pid = project.open_record(root)['project_id']
    path, private = _path(root, FILE), _path(root, LOCAL)
    book = {'schema_version':1, 'project_id':pid, 'history':[]}
    rows = {}
    if path.exists():
        book = storage.read_yaml(path)
        rows = validate(book, pid)
    local = None
    if private.exists():
        local = storage.read_yaml(private)
        storage.validate_data(local, 'identity-local.json', LOCAL)
        revision = local['revision']
        if type(revision) is not int:
            raise ValueError('本机分集位置记录的修订号须为整数')
        prefix = book['history'][:revision]
        previous = rows if revision == len(book['history']) else _replay(prefix)
        if (local['project_id'] != pid or len(prefix) != revision or local['history_sha256'] != _digest(prefix)
                or local['locations'].keys() != previous.keys()):
            raise ValueError('本机记录与分集身份历史不一致，请恢复并核对原有身份表')
    return book, rows, local


def _host():
    host = os.uname().nodename if hasattr(os, 'uname') else os.environ.get('COMPUTERNAME')
    if not host:
        raise ValueError('无法识别本机，请先核对主机名')
    return host


def _location(root, slot):
    from .special_locations import episode_coordinates
    if not _path(root, f'分集/{slot}/制作记录.yaml').is_file():
        raise ValueError(f'{slot} 缺少分集制作记录，请先恢复原集')
    project.open_record(root, slot)
    folder = _path(root, f'分集/{slot}')
    stat = folder.stat()
    name, device = episode_coordinates(root, slot, folder, stat)
    return _digest([_host(), os.path.normcase(name), device, stat.st_ino,
                    getattr(stat, 'st_birthtime', None)])


def _bound(local, revision, slot, location):
    return bool(local and local['revision'] == revision and local['locations'].get(slot) == location)


def current(root, slot):
    """只读核对本机的当前分集。调用方需要跨操作一致性时在作品锁内读取。"""
    slot = project._episode_id(slot)
    book, rows, local = _load(root)
    if slot not in rows:
        raise ValueError(f'{slot} 尚未登记永久身份，请由指定主副本预览并确认登记')
    revision = len(book['history'])
    if not _bound(local, revision, slot, _location(root, slot)):
        raise ValueError(f'{slot} 尚未核对本机位置或目录已更换，请用 --rebind 预览重绑')
    return {'project_id':book['project_id'], 'slot':slot, **rows[slot], 'revision':revision,
            'binding_sha256':local['ticket_sha256']}


def reserved(root):
    """历史中已有的位置即使暂时缺目录也不能直接用于另一集。"""
    return set(_load(root)[1])


def overview(root, episode=None):
    """展示登记对应关系。还原后可先辨认各集，再决定是否重绑。"""
    book, rows, local = _load(root)
    if not rows:
        return None
    revision = len(book['history'])
    slots = [episode] if episode else sorted(set(project.episode_ids(root)) | rows.keys(),
                                           key=lambda key: int(key[2:]))
    result = {}
    for slot in slots:
        if slot not in rows:
            result[slot] = {'status': 'unregistered'}
            continue
        path = _path(root, f'分集/{slot}/制作记录.yaml')
        if not path.is_file():
            status = 'missing'
        else:
            status = 'bound' if _bound(local, revision, slot, _location(root, slot)) else 'needs_rebind'
        result[slot] = {**rows[slot], 'status': status}
    return {'revision': revision, 'episodes': result}


def check(root, slots, *, episode=None, packing=False):
    """尚未启用时保留普通项目的原行为。换机后的记录仍可阅读。"""
    book, rows, local = _load(root)
    if not rows:
        return []
    pending = []
    for slot in ([episode] if episode is not None else sorted(set(slots) | rows.keys())):
        if slot not in rows:
            reason = '尚未登记永久身份，可继续制作，需要时在主副本增补'
        elif not _path(root, f'分集/{slot}/制作记录.yaml').is_file():
            raise ValueError(f'已登记的 {slot} 缺少原分集，请恢复后再核对')
        elif not _bound(local, len(book['history']), slot, _location(root, slot)):
            reason = '请核对原分集，使用 episode identity-plan --rebind 预览本机位置'
            if packing and local:
                raise ValueError(f'{slot} 的本机位置或身份历史已改变。{reason}')
        else:
            continue
        pending.append({'episode':slot, 'field':'identity', 'reason':reason})
    return pending


def _locations(root, rows):
    slots = project.episode_ids(root)
    if missing := rows.keys() - set(slots):
        raise ValueError('已登记的分集目录缺失，请先恢复原集：' + '、'.join(sorted(missing)))
    if not slots:
        raise ValueError('请先创建至少一个分集')
    return {slot:_location(root, slot) for slot in slots}


def _proposal(pid, history, rows, local, locations, labels, rebind, proposed=None, *, epoch=None):
    if type(rebind) is not bool:
        raise ValueError('rebind 须为布尔值')
    if rebind and not rows:
        raise ValueError('没有已登记的永久身份可重绑，请先核对原作品或恢复身份表')
    if not rebind and any(not _bound(local, len(history), slot, locations[slot]) for slot in rows):
        raise ValueError('本机位置或记录已变化，请先核对原集并用 --rebind 预览重绑')
    if rebind and labels is not None:
        raise ValueError('重绑只核对已有分集的位置，请在主副本另行预览补号或调序')
    if labels is not None and (not isinstance(labels, dict) or labels.keys() != locations.keys()):
        raise ValueError('调序需提供本作品全部实际集号到展示号的映射')
    after = {}
    # 预览仍锁定全部实际目录，换机时只重绑原有身份，未编号的新集留给主副本。
    for slot in (rows if rebind else locations):
        if slot in rows:
            uid = rows[slot]['episode_id']
        elif proposed is not None:
            uid = proposed[slot]['episode_id']
        else:
            uid = str(uuid4())
        label = labels[slot] if labels is not None else rows.get(slot, {}).get('label', slot)
        after[slot] = {'episode_id':uid, 'label':label}
    _check_rows(after)
    ticket = {
        'project_id':pid, 'base_revision':len(history), 'history_sha256':_digest(history),
        'local_sha256':_digest(local), 'locations':locations, 'rebind':rebind,
        'previous':rows, 'episodes':after, 'revision':len(history) + int(after != rows),
    }
    if epoch:
        ticket['location_epoch'] = epoch
    return {**ticket, 'sha256':_digest(ticket)}


def plan(root, labels=None, *, rebind=False):
    """只读预览。拟新增的 UUID 随本次预览交给确认操作，不另行生成。"""
    from .special_locations import epoch
    book, rows, local = _load(root)
    locations = _locations(root, rows)
    return _proposal(book['project_id'], book['history'], rows, local, locations, labels, rebind,
                     epoch=epoch(storage.project_location(root), identity_only=True))


def apply(root, ticket):
    """核对完整预览。先写可携历史，再绑定本机；中途退出可用同一预览继续。"""
    from .special_locations import epoch
    error = '身份、目录或预览已改变，请重新核对分集身份预览'
    if not isinstance(ticket, dict) or ticket.get('sha256') != _digest({k:v for k,v in ticket.items() if k != 'sha256'}):
        raise ValueError(error)
    with project.project_lock(root):
        actual_epoch = epoch(storage.project_location(root), identity_only=True)
        if ticket.get('location_epoch') != actual_epoch:
            raise ValueError(error)
        book, rows, local = _load(root)
        pid, history = book['project_id'], book['history']
        locations = _locations(root, rows)
        result = {'project_id':pid, 'revision':len(history), 'episodes':rows}
        if (local and local['ticket_sha256'] == ticket['sha256'] and ticket.get('locations') == locations
                and local['locations'] == {slot: locations[slot] for slot in rows}
                and local['revision'] == len(history) and rows == ticket.get('episodes')):
            return result
        base = ticket.get('base_revision')
        if type(base) is not int or base < 0 or len(history) not in (base, base + 1):
            raise ValueError(error)
        previous = _replay(history[:base])
        try:
            proposed = ticket['episodes']
            labels = None if ticket['rebind'] else {slot:item['label'] for slot,item in proposed.items()}
            expected = _proposal(pid, history[:base], previous, local, locations, labels, ticket['rebind'], proposed,
                                 epoch=actual_epoch)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(error) from exc
        if ticket != expected:
            raise ValueError(error)
        changes = {slot:item for slot,item in proposed.items() if item != previous.get(slot)}
        updated = history[:base]
        if changes:
            updated.append({'revision':base+1, 'changes':changes})
        if history != updated:
            if len(history) != base:
                raise ValueError(error)
            book['history'] = updated
            validate(book, pid)
            storage.atomic_write(_path(root, FILE), project._record_bytes(book))
        if changes or ticket['rebind']:
            binding = {'schema_version':1, 'project_id':pid, 'revision':len(updated),
                       'history_sha256':_digest(updated), 'locations':{slot:locations[slot] for slot in proposed},
                       'ticket_sha256':ticket['sha256']}
            storage.validate_data(binding, 'identity-local.json', LOCAL)
            path = _path(root, LOCAL)
            path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            storage.atomic_write(path, project._record_bytes(binding))
        return {'project_id':pid, 'revision':len(updated), 'episodes':proposed}
