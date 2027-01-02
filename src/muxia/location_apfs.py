"""在 macOS 启动数据卷上验证目录连续性。调用者另核地址、作品和授权。"""
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import struct
import sys

from . import storage


_DATA = Path("/System/Volumes/Data")
_ERROR = "无法验证本机 APFS 数据卷或目录已变化，请保留原位置依据"


def _check(ok):
    if not ok:
        raise storage.RecordError(_ERROR)


def _attributes(api, fd, *, common=0, volume=0):
    import ctypes
    # Darwin sys/attr.h：返回位图前置，卷请求需带 ATTR_VOL_INFO。
    common |= 0x80000000
    request = struct.pack("=HH5I", 5, 0, common, volume | (0x80000000 if volume else 0), 0, 0, 0)
    buf = ctypes.create_string_buffer(2048)
    _check(api.fgetattrlist(fd, ctypes.create_string_buffer(request), buf,
                            ctypes.c_size_t(len(buf)), ctypes.c_ulong(0)) == 0)
    size, *mask = struct.unpack_from("=6I", buf)
    _check(24 <= size <= len(buf) and mask == [common, volume, 0, 0, 0])
    return buf.raw[24:size]


def _volume(data):
    # MOUNTPOINT、MOUNTFLAGS、UUID、FSTYPENAME；两个变长字段的偏移相对于自身。
    _check(len(data) >= 36)
    flags, uuid = struct.unpack_from("=I16s", data, 8)
    # 卷属性中的挂载点始终使用 Darwin 的路径分隔符。
    for offset, expected in ((0, _DATA.as_posix().encode("ascii")), (28, b"apfs")):
        relative, length = struct.unpack_from("=iI", data, offset)
        start = offset + relative
        _check(start >= 36 and start % 4 == 0 and length == len(expected) + 1
               and data[start:start+length] == expected + b"\0")
    # 必须是本机卷，拒绝只读、联合、可移除和快照挂载。
    _check(flags & 0x1000 and not flags & (1 | 0x20 | 0x200 | 0x40000000))
    return uuid


def _seal(host, volume, directory, info, salt):
    _check(all(len(u) == 16 and u not in (bytes(16), b"\xff"*16) for u in (host, volume)))
    # DEVID、CRTIME、FILEID；目录号和内核 timespec 取自同一个已打开的目录。
    _check(len(directory) == 28)
    device, seconds, nanos, inode = struct.unpack("=IqqQ", directory)
    _check(device == info.st_dev and inode == info.st_ino > 0 and seconds > 0 and 0 <= nanos < 10**9)
    if hasattr(info, "st_birthtime_ns"):
        _check(info.st_birthtime_ns == seconds * 10**9 + nanos)
    else:
        _check(seconds + nanos / 10**9 == info.st_birthtime)
    # 设备号只用于本次查验。主机与卷的原始标识不单独返回或持久化。
    return sha256(b"muxia-apfs-v1\0" + bytes.fromhex(salt) + host + volume + directory[4:]).hexdigest()


def fingerprint(path: Path, info: os.stat_result, salt: str) -> str:
    """仅接受实际目录及本轮 lstat；不支持或缺证时拒绝降级。"""
    try:
        _check(sys.platform == "darwin" and isinstance(salt, str) and re.fullmatch("[0-9a-f]{32}", salt))
        _check(path.is_absolute() and path.resolve(strict=True) == path and stat.S_ISDIR(info.st_mode))
        import ctypes
        api = ctypes.CDLL(None)
        root = _DATA.lstat()
        _check(stat.S_ISDIR(root.st_mode) and info.st_dev == root.st_dev)
        # 旧版 Python 可能没有导出 Darwin sys/fcntl.h 的 O_NOFOLLOW_ANY。
        fd = os.open(path, os.O_DIRECTORY | getattr(os, "O_NOFOLLOW_ANY", 0x20000000))
        try:
            stamp = storage.file_stamp(info)
            _check(storage.file_stamp(os.fstat(fd)) == stamp)
            volume = _volume(_attributes(api, fd, volume=0x00145000))
            directory = _attributes(api, fd, common=0x02000202)
            host = ctypes.create_string_buffer(16)
            _check(api.gethostuuid(host, (ctypes.c_long * 2)(1, 0)) == 0)
            _check(storage.file_stamp(os.fstat(fd)) == stamp and os.path.samestat(root, _DATA.lstat())
                   and path.resolve(strict=True) == path and storage.file_stamp(path.lstat()) == stamp)
            return _seal(host.raw, volume, directory, info, salt)
        finally:
            os.close(fd)
    except (OSError, AttributeError, ImportError, TypeError, RuntimeError, struct.error, ValueError):
        raise storage.RecordError(_ERROR) from None
