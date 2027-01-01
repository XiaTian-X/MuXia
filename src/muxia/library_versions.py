"""按内容留存原件。版本清单最后发布，已存在的版本、旧稿路径和交付件不可改写。"""
from pathlib import Path, PurePosixPath
import os
import re
import tempfile

from . import project, storage
from .library_files import (children, context, digest, encode, folded, measure, metadata,
                            physical, place, preview, relative, require, target)
from .library_inspect import scan

_IMAGES = {'.png','.jpg','.jpeg','.webp','.svg'}


def version_name(value):
    require(isinstance(value, str) and re.fullmatch(r'[\w-][\w.-]{0,95}', value) and
            not value.endswith('.'), '请指定独立版号，不要使用路径')
    return 'versions/' + value + '.json'


def _scope(root, slot, selections):
    """只按点名路径展开。未点名的目录、旁边的版本和外接卷都不自动纳入。"""
    folders, names, stamps = set(), set(), {}
    for name in selections:
        path = root / relative(name, slot)
        require(path.resolve() == path and path.exists(), f'输入路径缺失或经过链接：{name}')
        if path.is_dir():
            folders.add(name)
            for child, is_dir in children(root, path, slot, strict=True, warnings=[]):
                (folders if is_dir else names).add(child)
        else:
            names.add(name)
    require(names, '所选范围没有可保存文件')
    require(len({folded(n) for n in names | folders}) == len(names | folders), '存在大小写或规范化路径冲突')
    items = {}
    for name in sorted(names):
        item, stamps[name], _ = measure(root, name)
        items[name] = item
    for name in sorted(folders):
        stamps[name] = place(root/name)
    return dict(files=items, folders=sorted(folders)), stamps


def _seal(body):
    data = encode(body)
    require(len(data) <= 32*1024*1024, '清单过大，请分开选择')
    return data


def _publish_file(path, fill):
    # 临时文件与目标同卷。只有完整写入后才独占建立新名称，不覆盖并发写入。
    with tempfile.TemporaryDirectory(dir=path.parent, prefix='.saving-') as tmp:
        ready = Path(tmp)/'ready'
        fill(ready)
        os.link(ready, path)


def _store_info(folder, scope):
    marker, stamp = metadata(folder, 'library.json')
    require(marker == dict(schema=1, scope=scope), '该目录不是同一作品和分集的资料库')
    lock = folder/'library.lock'
    require(lock.is_file() and not lock.is_symlink() and lock.stat().st_nlink==1, '资料库锁缺失或位置异常')
    return [stamp, place(folder/'objects'), place(folder/'versions')]


def _inventory(folder, body, old):
    name = version_name(body['version'])
    if old:
        info = _store_info(folder, body['scope'])
        require(not os.path.lexists(folder/name), '该版已保存，请另选版号')
    else:
        info = None
    added, stamps = {}, {}
    for path, entry in body['files'].items():
        h = entry['sha256']
        if h in added or h in stamps:
            continue
        if old and os.path.lexists(folder/'objects'/h):
            _, stamps[h], _ = measure(folder, 'objects/'+h, expected=entry)
        else:
            added[h] = path
    return added, [info, stamps]


def save(root, args):
    slot = args.episode
    scope, origin = context(root, slot)
    ver = version_name(args.version)
    old = os.path.lexists(args.store)
    folder, location = target(args.store, root, exists=old)
    selected = [args.source, *args.include]
    require(len(set(selected))==len(selected), '请勿重复指定路径')
    collection, stamps = _scope(root, slot, selected)
    body = dict(schema=1, kind='version', scope=scope, version=args.version, **collection)
    raw = _seal(body)
    added, prior = _inventory(folder, body, old)
    result = preview('save', [origin, body, selected, stamps, location, prior], args.apply,
                     file_count=len(body['files']), source=args.source, include=args.include, output=str(folder),
                     version=args.version, added_objects=len(added), manifest_sha256=digest(body),
                     added_bytes=sum(body['files'][n]['size'] for n in added.values()),
                     notice='仅保存选定的文件字节与相对目录。未选的跨版依赖请用 --include 指明。')
    if args.apply is None:
        return result

    def commit(dest):
        if old:
            require(target(folder, root, exists=True)[1] == location and
                    _inventory(dest, body, True) == (added, prior), '资料库已变，请重新预览')
        else:
            (dest/'versions').mkdir()
            (dest/'objects').mkdir()
        for h, source in added.items():
            def fill(path):
                measure(root, source, dest=path, expected=body['files'][source])
            _publish_file(dest/'objects'/h, fill)
        # 某份源文件已被同内容原件覆盖时也须复核它自己的路径和身份。
        require(context(root, slot) == (scope, origin) and _scope(root, slot, selected) == (collection, stamps),
                '保存期间来源已变，未发布版本')
        for h in set(added) | set(prior[1]):
            require(measure(dest, 'objects/'+h)[0]['sha256'] == h, '库内原件已改变')
        require(target(folder, root, exists=old)[1] == location, '资料库位置变化')
        if old:
            require(_store_info(dest, scope) == prior[0], '资料库已替换')
        _publish_file(dest/ver, lambda p: storage.atomic_write(p, raw))

    if old:
        with storage.file_lock(folder/'library.lock'):
            commit(folder)
    else:
        storage.publish_directory(folder, {'library.json':encode(dict(schema=1, scope=scope)),
                                            'library.lock':b''}, verify=commit)
    return result


def _check_body(body):
    kind = body.get('kind')
    scope = body.get('scope')
    require(type(body.get('schema')) is int and body['schema'] == 1 and
            kind in ('version','organized') and isinstance(scope, dict)
            and isinstance(scope.get('episode'), str), '清单种类、格式或分集不符')
    slot = project._episode_id(scope['episode'])
    files, folders = body.get('files'), body.get('folders')
    require(isinstance(files, dict) and files and isinstance(folders, list)
            and all(isinstance(p, str) for p in folders), '缺少文件或目录表')
    if kind == 'version':
        version_name(body.get('version'))
    else:
        _groups(body)
    keys = set()
    for name in [*files, *folders]:
        relative(name, slot)
        k = folded(name)
        require(k not in keys, '目录或文件重名')
        keys.add(k)
    for item in files.values():
        require(isinstance(item, dict) and set(item) == {'size','sha256'} and
                type(item['size']) is int and item['size'] >= 0 and isinstance(item['sha256'], str)
                and re.fullmatch('[0-9a-f]{64}', item['sha256']), '清单文件摘要或大小不合法')


def _groups(body):
    selected = {}
    parent = None
    for group, label in [('current','现用'), ('archive','历史归档')]:
        names = body.get(group)
        require(isinstance(names, list) and names, '须指定现用与历史原件两组对象')
        for name in names:
            relative(name, body['scope']['episode'])
            path = PurePosixPath(name)
            parent = parent or path.parent
            require(path.parent == parent and name not in selected, '仅整理同一上级目录的不同直接成员')
            require(name in body['files'] or name in body['folders'], '整理清单缺少指定对象')
            selected[name] = label
    return selected


def _layout(body, name):
    if body['kind']=='version':
        return 'files/'+name
    for prefix, group in _groups(body).items():
        if name == prefix or name.startswith(prefix+'/'):
            return group+'/'+str(PurePosixPath(name).relative_to(PurePosixPath(prefix).parent))
    raise ValueError('整理清单包含范围外文件')


def _materialize(body, staged, root, paths, *, bundle):
    def output(name):
        return staged / (_layout(body, name) if bundle else name)
    for name in body['folders']:
        output(name).mkdir(parents=True,exist_ok=True)
    for name, item in body['files'].items():
        dest = output(name)
        measure(root, paths[name], dest=dest, expected=item)
        measure(staged, dest.relative_to(staged).as_posix(), expected=item)
    if bundle:
        storage.atomic_write(staged/'manifest.json', _seal(body))


def expand(args):
    direct = getattr(args, 'bundle', None) is not None
    require((direct and not args.store and args.version is None) or
            (not direct and args.store and args.version), '请选 --store 和 --version，或单独使用 --bundle')
    root = physical(args.bundle if direct else args.store)
    out, destination = target(args.out, root)
    name = 'manifest.json' if direct else version_name(args.version)
    body, stamp = metadata(root, name)
    _check_body(body)
    actual = measure(root,name)[0]['sha256']
    require(args.expect is None or actual==args.expect, '与保留的清单摘要不符')
    require(actual == digest(body), '清单字节已变，请核对原件')
    if not direct:
        require(body.get('version') == args.version and body['kind']=='version', '清单版号不符')
        _store_info(root, body['scope'])
    paths, stamps = {}, {}
    for n, row in body['files'].items():
        key = _layout(body, n) if direct else 'objects/'+row['sha256']
        paths[n] = key
        if key not in stamps:
            _, stamps[key], _ = measure(root, key, expected=row)
    if direct:
        for folder in body['folders']:
            place(root/_layout(body,folder))
    result = preview(args.action, [place(root), name, stamp, stamps, body, destination], args.apply,
                     scope=body['scope'], file_count=len(paths), manifest_sha256=digest(body),
                     output=str(out), notice='还原选定版本的作品相对路径，不改原作品或制作记录。')
    if args.apply is not None:
        def build(staged):
            _materialize(body, staged, root, paths, bundle=args.action=='export')
            require(metadata(root, name)==(body, stamp) and target(out,root)[1]==destination,
                    '还原期间清单或输出位置发生变化')
        storage.publish_directory(out, {}, verify=build)
    return result


def organize(root, args):
    scope, origin = context(root, args.episode)
    out, destination = target(args.out, root)
    members = args.current + args.archive
    for name in members:
        relative(name, args.episode)
        require((root/name).resolve()==root/name and
                ((root/name).is_dir() or PurePosixPath(name).suffix.lower() in _IMAGES),
                '仅接受实际角色图片或完整版本目录')
    selection, stamps = _scope(root, args.episode, members)
    body = dict(schema=1, kind='organized', scope=scope, current=args.current, archive=args.archive,
                **selection)
    _check_body(body)
    for member in members:
        require(any((n==member or n.startswith(member+'/')) and PurePosixPath(n).suffix.lower() in _IMAGES
                    for n in selection['files']), f'所选对象不含角色图片：{member}')
    archived = {n for n in selection['files'] if _layout(body, n).startswith('历史归档/')}
    require(archived and archived!=set(selection['files']), '现用和归档范围都需有实际文件')
    report, proof = scan(root,args.episode)
    history = []
    for name in selection['files']:
        require(name in report['files'], f'所选文件未能核验：{name}')
    for row in report['references']:
        path = row['path']
        if path in selection['files'] or row['source'] in selection['files']:
            require(row['status'] not in ('changed','ambiguous'), f'选中原件校验冲突：{path}')
            if row['kind']=='manifest':
                require(row['status']=='matched', f'所选校验清单有未核文件：{path}')
        if path not in archived or row['source'] in archived:
            continue
        if row['kind'] in ('history','snapshot','manifest'):
            history.append(row)
        else:
            raise ValueError(f"仍有现行或未核引用：{row['source']} → {path}")
    core = {'项目.yaml','系列设定/系列设定.yaml'} | {
        f'分集/{args.episode}/{file}' for file in ('分镜.yaml','制作记录.yaml','素材索引.yaml','剪辑.yaml','交付登记.yaml')
    }
    for warning in report['warnings']:
        name = warning['path']
        if name in core or (name in selection['files'] and not warning.get('inline')):
            raise ValueError(f'制作或引用依据无法核实，请先复核：{name}')
    body['history'] = history
    result = preview('organize', [origin, body, stamps, proof, destination], args.apply,
                     file_count=len(selection['files']), archived_files=len(archived),
                     current_files=len(selection['files'])-len(archived), history=history,
                     current=args.current, archive=args.archive,
                     manifest_sha256=digest(body), warnings=report['warnings'], output=str(out),
                     notice='仅在独立副本分设现用与历史归档。原作不动，不能替代原工作目录。')
    if args.apply is not None:
        def build(staged):
            _materialize(body, staged, root, {p:p for p in selection['files']}, bundle=True)
            require(_scope(root,args.episode,members)==(selection,stamps) and
                    scan(root,args.episode)[1]==proof and target(out,root)[1]==destination,
                    '整理期间来源、引用或位置变化')
        storage.publish_directory(out, {}, verify=build)
    return result
