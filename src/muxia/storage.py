"""作品文件读写与离线 schema 校验。资源始终从当前源码或发行包定位。"""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path, PureWindowsPath
import tempfile
import time

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012
import yaml


ROOT = Path(__file__).resolve().parents[2]
_WINDOWS_SPLIT_CTIME = os.name == 'nt' and hasattr(os.stat_result, 'st_birthtime_ns')


class RecordError(ValueError):
    """作品路径或持久化记录无效。"""


def file_stamp(info):
    """读取会改变访问时间。其余字段用于同一来源的前后复核。"""
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, getattr(info, 'st_birthtime_ns', None), info.st_ctime_ns)


def matches_open_file(path_stamp, handle_stamp):
    # 有独立创建时间的 Windows Python 上，lstat 的 ctime 可能仍是创建时间，
    # fstat 的却是变更时间。旧版 Windows Python 和 POSIX 保留完整比较。
    # 仅跨接口时排除最后一项。此后路径和句柄各自比较完整快照。
    if _WINDOWS_SPLIT_CTIME:
        return path_stamp[:-1] == handle_stamp[:-1]
    return path_stamp == handle_stamp


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        merge_key = object()
        for key_node, _ in node.value:
            is_merge = key_node.tag == 'tag:yaml.org,2002:merge'
            key = merge_key if is_merge else self.construct_object(key_node, deep=False)
            try:
                duplicate = key in seen
                seen.add(key)
            except TypeError as exc:
                raise RecordError(f'第 {key_node.start_mark.line + 1} 行使用了无效的映射键') from exc
            if duplicate:
                name = '<<' if is_merge else key
                raise RecordError(f'第 {key_node.start_mark.line + 1} 行字段 {name!r} 重复')
        return super().construct_mapping(node, deep=deep)


def parse_yaml(data: bytes, source):
    try:
        return yaml.load(data.decode('utf-8-sig'), Loader=_UniqueKeyLoader)
    except (UnicodeError, yaml.YAMLError, RecordError, RecursionError) as exc:
        raise RecordError(f'{source}: {exc}') from exc


def read_yaml(path: Path):
    path = Path(path)
    return parse_yaml(path.read_bytes(), path)


def validate_data(data, schema_name: str, source='记录') -> None:
    """只使用随包 schema。未知引用不会触发网络读取。"""
    directory = ROOT / 'rules' / 'schemas'
    resources = []
    schemas = {}
    for path in sorted(directory.glob('*.json')):
        schema = json.loads(path.read_text(encoding='utf-8-sig'))
        # 用本地绝对 URI 给相邻的 $ref 一个与进程 cwd 无关的解析基准。
        uri = path.resolve().as_uri()
        schema_id = schema.get('$id')
        schema = {**schema, '$id': uri}
        resource = Resource.from_contents(schema, default_specification=DRAFT202012)
        resources.append((uri, resource))
        if schema_id:
            resources.append((schema_id, resource))
        schemas[path.name] = schema
    if schema_name not in schemas:
        raise RecordError(f'没有找到本地 schema {schema_name}')
    validator = Draft202012Validator(schemas[schema_name], registry=Registry().with_resources(resources))
    try:
        failure = next(validator.iter_errors(data), None)
    except Unresolvable as exc:
        raise RecordError(f'{source} 的 schema {schema_name} 含未收录的引用：{exc}') from exc
    if failure:
        raise RecordError(f'{source} {failure.json_path}: {failure.message}')


def _relative_to_existing_root(path: Path, root: Path):
    if path.is_relative_to(root):
        return path.relative_to(root)
    # 大小写不敏感的卷可用另一种拼写访问同一目录，resolve() 不纠正拼写。
    identity = root.stat()
    for ancestor in (path, *path.parents):
        try:
            if os.path.samestat(identity, ancestor.stat()):
                return path.relative_to(ancestor)
        except (FileNotFoundError, NotADirectoryError):
            continue
    return None


def _protect_source(path: Path) -> Path:
    """允许源码或无 Git 解压根的 制作项目 子树，以及源码之外的作品。"""
    source = ROOT.resolve()
    lexical = Path(os.path.abspath(path))
    actual = path.resolve()
    given = _relative_to_existing_root(lexical, source)
    located = given if lexical == actual else _relative_to_existing_root(actual, source)
    if given is not None or located is not None:
        if located is None or len(located.parts) < 2 or located.parts[0] != '制作项目':
            raise RecordError(f'制作命令不能写入幕夏源码目录：{path}')
        if given is not None and given.parts[:1] != ('制作项目',):
            raise RecordError(f'不能通过源码目录中的链接制作作品：{path}')
    elif actual.is_dir() and _relative_to_existing_root(source, actual) is not None:
        raise RecordError(f'作品目录不能包含幕夏源码：{path}')
    return actual


def project_location(root: Path) -> Path:
    return _protect_source(Path(root))


def safe_target(root: Path, relative: str) -> Path:
    """返回作品内路径；同时识别两种路径分隔符，拒绝越界及外部链接。"""
    base = project_location(root)
    parts = PureWindowsPath(relative)
    if (not relative or parts.anchor or '..' in parts.parts or not parts.parts
            or '\0' in relative):
        raise RecordError(f'须使用作品内相对路径：{relative!r}')
    target = base.joinpath(*parts.parts)
    actual = _protect_source(target)
    if actual == base or not actual.is_relative_to(base):
        raise RecordError(f'路径越出作品目录：{relative}')
    return target


def atomic_write(path: Path, data: bytes) -> None:
    """整文件替换。若目标是硬链接，其他路径的原始字节不受影响。"""
    path = Path(path)
    _protect_source(path)
    if path.is_symlink():
        raise RecordError(f'不能通过文件链接写入：{path}')
    # 由调用方在核定作品范围后建立父目录。
    fd, tmp = tempfile.mkstemp(prefix='.muxia-write-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def publish_directory(target: Path, files: dict[str, bytes], verify=None):
    """在同一文件系统内完成写入及可选校验，然后将整棵新目录发布。"""
    if os.path.lexists(target):
        raise RecordError(f'目标已存在，请续作或选择新名称：{target}')
    target = project_location(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.muxia-create-', dir=target.parent) as tmp:
        staged = Path(tmp) / 'ready'
        staged.mkdir()
        for relative, contents in files.items():
            path = safe_target(staged, relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, contents)
        result = verify(staged) if verify else None
        if os.path.lexists(target):
            raise RecordError(f'目标已存在：{target}')
        os.rename(staged, target)
        return result


@contextmanager
def file_lock(path: Path, *, existing_only=False):
    """预览只借用已有锁，不建立文件。锁随文件关闭或进程退出而释放。"""
    if path.is_symlink():
        raise RecordError(f'锁文件不能是链接：{path}')
    if existing_only and not path.is_file():
        raise RecordError('找不到已授权的协作锁，请核实原工作区和采用设置')
    with path.open('rb' if existing_only else 'a+b') as handle:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            while True:
                try:
                    mode = msvcrt.LK_NBRLCK if existing_only else msvcrt.LK_NBLCK
                    msvcrt.locking(handle.fileno(), mode, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_SH if existing_only else fcntl.LOCK_EX)
        if existing_only and (path.is_symlink() or not os.path.samestat(path.stat(),os.fstat(handle.fileno()))):
            raise RecordError('等待期间协作锁发生变化，请重新核对')
        yield
