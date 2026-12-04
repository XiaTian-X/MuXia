"""机器上的只读素材挂载。工单、素材索引与记录包仅使用作品内的逻辑路径。"""
from pathlib import Path, PurePosixPath, PureWindowsPath
import re

from . import project, storage


_CONFIG = 'private/媒体根绑定.yaml'
_SCOPE = re.compile(r'^(?:共享素材|分集/(?:EP(?:0[1-9]|[1-9][0-9]{1,3}))/素材)(?:/.*)?$')


def _logical(value):
    p=PurePosixPath(value)
    return (p.as_posix()==value and not PureWindowsPath(value).anchor
            and not any(c in value for c in '\\\0:')
            and not any(part.startswith('.') or part.rstrip(' .').casefold() in
                        {'private','personal','local','私密','私人资料'} for part in p.parts))


def _settings(root):
    file=storage.safe_target(root,_CONFIG)
    if file!=file.resolve():
        raise ValueError('本机媒体绑定文件不允许通过链接读取')
    if not file.exists():
        return file,{}
    if file.stat().st_nlink!=1:
        raise ValueError('本机媒体绑定文件须为独立原件')
    data=storage.read_yaml(file)
    if (not isinstance(data,dict) or set(data)!={'schema_version','project_id','roots'} or data['schema_version']!=1
            or data['project_id']!=project.open_record(root)['project_id'] or not isinstance(data['roots'],dict)):
        raise ValueError('本机媒体绑定不属于当前作品或格式不符')
    for logical,physical in data['roots'].items():
        if (not isinstance(logical,str) or not _SCOPE.fullmatch(logical) or not _logical(logical)
                or not isinstance(physical,str) or not Path(physical).is_absolute()):
            raise ValueError('本机媒体绑定含无效范围或物理目录')
    return file,data['roots']


def _physical(root,directory):
    path=Path(directory)
    if path!=path.resolve():
        raise ValueError('已绑定的媒体根被链接替代，请重新核对外置盘')
    # A raw-media directory cannot overlap source code, the project itself or its private metadata.
    actual=storage.project_location(path)
    if (actual.is_relative_to(root) or root.is_relative_to(actual)
            or any((base/'项目.yaml').is_file() for base in (actual,*actual.parents))):
        raise ValueError('请绑定作品和源码以外的独立媒体目录')
    return actual


def _external(root,directory,suffix):
    try:
        base=_physical(root,directory)
        path=base.joinpath(*suffix.parts)
        if path!=path.resolve() or not path.is_relative_to(base):
            raise ValueError('外部媒体引用通过链接或越出绑定范围')
        if path.exists() and (not path.is_file() or path.stat().st_nlink!=1):
            raise ValueError('外部媒体须为该目录内的独立普通文件')
        return path
    except RuntimeError as e:
        raise ValueError('外部媒体路径无法解析，请检查目录链接') from e


def _matching(roots,logical):
    return max((prefix for prefix in roots if logical.startswith(prefix+'/')),key=len,default=None)


def resolve(root,logical,local):
    """本地原件优先。只有实际存在的外部文件会作为读取来源。"""
    if local.exists():
        return local
    root=storage.project_location(root)
    _,roots=_settings(root)
    scope=_matching(roots,logical)
    if scope:
        path=_external(root,roots[scope],PurePosixPath(logical).relative_to(scope))
        if path.is_file():
            return path
    return local


def _episodes(root):
    directory=storage.safe_target(root,'分集')
    if directory!=directory.resolve():
        raise ValueError('分集目录不能是链接')
    return [project._episode_id(p.name) for p in directory.iterdir() if p.name.startswith('EP')] if directory.exists() else []


def bind_root(root, episode=None, directory=None, *, shared=False, prefix=None, clear=False):
    """核对本机原件后原子替换挂载；失败不会改变旧映射，也不会移动、覆盖或上传原片。"""
    from . import media

    if bool(episode)==bool(shared) or (directory is None)!=bool(clear):
        raise ValueError('请选择一个分集或共享素材，且只指定新目录或明确清除绑定')
    scope='共享素材' if shared else f'分集/{project._episode_id(episode)}/素材'
    if prefix is not None:
        if not prefix or not _logical(prefix) or not PurePosixPath(prefix).parts:
            raise ValueError('素材子目录须为安全的作品内相对路径')
        scope+='/'+prefix
    root=storage.project_location(root)
    with project.project_lock(root):
        project.open_record(root,episode)
        file,old=_settings(root)
        roots=dict(old)
        verified=set()
        if clear:
            roots.pop(scope,None)
        else:
            physical=_physical(root,Path(directory).resolve(strict=True))
            if not physical.is_dir():
                raise ValueError('外部媒体根必须是实际存在的目录')
            # Nested mounts keep their own owner. For the chosen scope, verify every registered source version.
            roots[scope]=str(physical)
            for eid in (_episodes(root) if shared else [episode]):
                for item in media._ledger(root,eid)['assets']:
                    name=item['path']
                    if _matching(roots,name)!=scope:continue
                    local=media._file(root,name)
                    remote=_external(root,physical,PurePosixPath(name).relative_to(scope))
                    candidates=[p for p in (local,remote) if p.is_file()]
                    if not candidates:
                        raise ValueError(f'新媒体根缺少已登记的原件：{name}')
                    for candidate in candidates:
                        key=(candidate,item['sha256'])
                        if key in verified:continue
                        if candidate.stat().st_size!=item['size_bytes'] or media._digest(candidate)!=item['sha256']:
                            raise ValueError(f'新目录或工作区内的媒体与登记的版本摘要不同：{name}')
                        verified.add(key)
        if old!=roots:
            file.parent.mkdir(parents=True,exist_ok=True)
            storage.atomic_write(file,project._record_bytes({'schema_version':1,
                'project_id':project.open_record(root)['project_id'],'roots':roots}))
        return {'scope':scope,'state':'cleared' if clear else 'bound','verified_files':len({p for p,_ in verified})}
