"""资料盘点与独立整理共用的路径、原件和预览核对。"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import unicodedata

from . import identity, project, special_evidence, storage


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encode(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, ensure_ascii=False,
                      separators=(',', ':')).encode()


def digest(data):
    return hashlib.sha256(encode(data)).hexdigest()


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), '清单包含重复字段')
    return result


def relative(name, episode):
    special_evidence.validate_evidence(episode, {'file': {'path': name, 'sha256': '0'*64}})
    require(name.startswith((f'分集/{episode}/', '系列设定/', '共享素材/')), '须为本集、系列设定或共享素材内的相对路径')
    return name


def folded(name):
    return unicodedata.normalize('NFC', name).casefold()


def physical(path):
    path = Path(path).absolute()
    # 根、库与输出可从工作目录按 ../ 指定。作品内路径由 relative 独立限定。
    require(path.name and path.name!='..' and not path.is_symlink(), '请选择实际目录，不可使用链接')
    # macOS 的 /tmp 等系统别名由实际父目录定位，用户选中的目录本身不能是链接。
    return storage.project_location(path.parent.resolve(strict=True) / path.name)


def place(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and path.resolve() == path, '目录不是实际位置')
    return [str(path), info.st_dev, info.st_ino, getattr(info, 'st_birthtime_ns', None)]


def target(path, *avoid, exists=False):
    dest = physical(path)
    if not exists:
        require(not os.path.lexists(dest), '输出须为新目录，不能覆盖已有内容')
    require(not any(os.path.lexists(p/'项目.yaml') for p in (dest, *dest.parents)),
            '输出和版本库须放在作品外')
    for root in avoid:
        require(storage._relative_to_existing_root(dest, root) is None, '目标不能位于输入目录内')
    return dest, [place(dest.parent), dest.name, place(dest) if exists else None]


def member_directory(root, directory):
    """逐级检查作品边界，包括直接点名深层文件、未建的缓存目录。"""
    current = root
    for part in directory.relative_to(root).parts:
        current /= part
        require(current.resolve() == current, '作品内路径不能经过链接')
        require(not os.path.lexists(current/'项目.yaml'), '所选范围包含其他作品，请另选其作品根')


def context(root, episode):
    info = project.open_record(root)
    member_directory(root, root/'分集'/project._episode_id(episode))
    project.open_record(root, episode)
    path = storage.safe_target(root, identity.FILE)
    uid = None
    if os.path.lexists(path):
        require(path == path.resolve() and path.is_file(), '请核实永久分集编号表')
        uid = identity.validate(storage.read_yaml(path), info['project_id']).get(episode, {}).get('episode_id')
    slot = root/'分集'/episode
    return dict(project_id=info['project_id'], episode=episode, episode_id=uid), [place(root), place(slot)]


@contextmanager
def opened(root, name):
    member_directory(root, (root/name).parent)
    with special_evidence._open(root, name) as (stream, (before, handle)):
        yield stream, before
        require(storage.file_stamp(os.fstat(stream.fileno())) == handle and
                (root/name).resolve() == root/name and storage.file_stamp((root/name).lstat()) == before,
                f'文件在读取时发生变化：{name}')


def measure(root, name, *, dest=None, expected=None, collect=0):
    with opened(root, name) as (stream, stamp):
        if dest is None:
            if collect and stamp[4] <= collect:
                raw = stream.read()
                h = hashlib.sha256(raw)
            else:
                raw = None
                h = hashlib.file_digest(stream, 'sha256')
        else:
            raw = None
            dest.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with dest.open('xb') as out:
                while chunk := stream.read(1024*1024):
                    out.write(chunk)
                    h.update(chunk)
                out.flush()
                os.fsync(out.fileno())
    item = dict(sha256=h.hexdigest(), size=stamp[4])
    require(expected is None or item == expected, f'文件与原摘要不符：{name}')
    return item, stamp, raw


def metadata(root, name):
    _, stamp, data = measure(root, name, collect=32*1024*1024)
    require(data is not None, '清单过大')
    result = json.loads(data.decode('utf-8-sig'), object_pairs_hook=unique)
    require(isinstance(result, dict), '清单应为对象')
    return result, stamp


def children(root, path, slot, *, strict, warnings):
    """不跟随链接，不横越隐私目录。保存指定子树时遇到不可收录的条目即停止。"""
    try:
        member_directory(root, path)
        entries = sorted(path.iterdir())
    except ValueError as exc:
        if strict:
            raise
        warnings.append(dict(path=path.relative_to(root).as_posix(), reason=str(exc)))
        return
    except OSError:
        if strict:
            raise
        warnings.append(dict(path=path.relative_to(root).as_posix(), reason='目录无法读取'))
        return
    for p in entries:
        name = p.relative_to(root).as_posix()
        if p.name == '.DS_Store' and not p.is_symlink() and p.is_file():
            continue
        try:
            special_evidence.validate_evidence(slot, {'entry': dict(path=name, sha256='0'*64)})
            s = p.lstat()
            require(p.resolve() == p and (stat.S_ISDIR(s.st_mode) or
                    (stat.S_ISREG(s.st_mode) and s.st_nlink == 1)), '不支持链接、联接或特殊文件')
        except (OSError, RuntimeError, ValueError):
            if strict:
                raise ValueError(f'所选目录包含私有项、链接或无法核实的路径：{name}') from None
            warnings.append(dict(path=name, reason='私有项、链接或无法核实，已跳过'))
            continue
        if stat.S_ISDIR(s.st_mode):
            yield name, True
            yield from children(root, p, slot, strict=strict, warnings=warnings)
        else:
            yield name, False


def preview(action, evidence, apply, **summary):
    token = digest([action, evidence])
    if apply is not None:
        require(apply == token, '预览已失效，目录、对象、用途、原件或引用有变化，请重新预览')
    return dict(action=action, preview_sha256=token, applied=apply is not None, **summary)
