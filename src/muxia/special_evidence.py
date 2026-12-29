"""只读复核专项记录指向的本地原件。摘要仅证明字节一致。"""
from contextlib import contextmanager, ExitStack, nullcontext
import hashlib
import os
from pathlib import Path
import re
import stat

from . import project, record_pack, storage


_OPEN_AT = (os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd
            and os.stat in os.supports_follow_symlinks and hasattr(os, 'O_NOFOLLOW')
            and hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NONBLOCK'))
_DEVICE = re.compile(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:LPT|COM)[1-9¹²³])', re.I)
_PRIVATE = re.compile(
    r'(?:^|\.)(?:private|local|env|secrets?|credentials|tokens?|access_token|refresh_token|'
    r'api_keys?|passwords?|密钥|令牌|密码)(?:\.|$)|\.(?:pem|key|p8|p12|pfx|ppk|pkcs12|keystore|jks|kdbx)$|'
    r'^(?:id_rsa|id_dsa|id_ecdsa(?:_sk)?|id_ed25519(?:_sk)?|cookies\.(?:txt|json)|auth\.json)$|'
    r'^client_secret|^service[-_]account.*\.json$|credentials\.json$', re.I)


def validate_evidence(episode, evidence):
    """先检查整批引用的结构和范围。历史记录也可单独调用，不访问磁盘。"""
    project._episode_id(episode)
    if not isinstance(evidence, dict):
        raise storage.RecordError('专项依据须按标识提供')
    for name, item in evidence.items():
        if (not isinstance(name, str) or not 1 <= len(name) <= 160 or name.strip() != name
                or not name.isprintable() or not isinstance(item, dict) or item.keys() != {'path', 'sha256'}):
            raise storage.RecordError('每项依据须有简短标识、作品内相对路径和文件摘要')
        path = item['path']
        if not isinstance(item['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', item['sha256']):
            raise storage.RecordError('依据须有完整的小写 SHA-256')
        if not isinstance(path, str) or not path.isprintable() or re.match(r'^~[^/]*/', path):
            raise storage.RecordError('请提供可携带的作品内相对路径')
        try:
            record_pack._portable_pointer(path)
        except ValueError as exc:
            raise storage.RecordError('请提供可携带的作品内相对路径') from exc
        parts = path.split('/')
        if parts[0] == '分集' and (len(parts) < 3 or parts[1] != episode):
            raise storage.RecordError('专项依据须属于当前分集或作品共用资料')
        for part in parts:
            if (part.endswith((' ', '.')) or re.search(r'[<>|"?*]', part)
                    or _DEVICE.fullmatch(part.split('.', 1)[0].rstrip())
                    or _PRIVATE.search(part)):
                raise storage.RecordError('依据路径包含私有名称或不可携带的文件名')


def _regular(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError('依据须为单独的普通文件')


class _Unstable(Exception):
    pass


@contextmanager
def _open(root, relative):
    path = storage.safe_target(root, relative)
    parts = relative.split('/')
    if path != root.joinpath(*parts) or path.resolve() != path:
        raise OSError('依据路径有变或使用了链接')
    if _OPEN_AT:
        # 逐级按目录句柄打开，避免先检查路径、再打开时父目录被换成链接。
        flags = os.O_RDONLY | os.O_NOFOLLOW
        parent = os.open(root, flags | os.O_DIRECTORY)
        try:
            for part in parts[:-1]:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
                os.close(parent)
                parent = child
            before = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
            _regular(before)
            stream = os.fdopen(os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=parent), 'rb')
        finally:
            os.close(parent)
    else:
        # 不支持目录句柄的平台需同时排除目录联接和其他重解析点。
        current = root
        for part in parts:
            current /= part
            before = current.lstat()
            if (stat.S_ISLNK(before.st_mode)
                    or getattr(before, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise OSError('依据不能通过链接读取')
        _regular(before)
        stream = path.open('rb')
    with stream:
        path_stamp = storage.file_stamp(before)
        handle_stamp = storage.file_stamp(os.fstat(stream.fileno()))
        if not storage.matches_open_file(path_stamp, handle_stamp):
            raise _Unstable
        yield stream, (path_stamp, handle_stamp)


class AccessChanged(storage.RecordError):
    """核查权限变化须立即停止，不能按单份依据缺失继续。"""


@contextmanager
def open_evidence(root, path, guard):
    # 核准与打开在同一保护范围内。读取和计算摘要时释放这次的锁。
    with ExitStack() as opened:
        with guard():
            source = opened.enter_context(_open(root, path))
        yield source


def _inspect(root, item, cache, guard):
    path = item['path']
    opened = False
    try:
        with open_evidence(root, path, guard) as (stream, before):
            opened = True
            key = (root, path, before)
            actual = cache.get(key)
            if actual is None:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            _, handle_stamp = before
            if storage.file_stamp(os.fstat(stream.fileno())) != handle_stamp:
                return 'unstable'
            # 句柄本身可能仍指向旧原件。再次从作品根核对路径的实际指向。
            with open_evidence(root, path, guard) as (_, after):
                if before != after:
                    return 'unstable'
            cache[key] = actual
            return 'matched' if actual == item['sha256'] else 'changed'
    except AccessChanged:
        raise
    except _Unstable:
        return 'unstable'
    except FileNotFoundError:
        return 'unstable' if opened else 'missing'
    except (OSError, storage.RecordError, RuntimeError):
        return 'unstable' if opened else 'unreadable'


def inspect_files(root, episode, evidence, *, cache=None, guard=nullcontext) -> dict[str, str]:
    """按项返回核对状态。多分支共用的 cache 由调用者在每次核查开始时新建。"""
    validate_evidence(episode, evidence)
    root = Path(root)
    if root.is_symlink() or getattr(root, 'is_junction', lambda: False)():
        raise storage.RecordError('请使用实际作品目录')
    root = storage.project_location(root)
    if cache is None:
        cache = {}
    return {name: _inspect(root, item, cache, guard) for name, item in evidence.items()}
