"""位置核验采用虚构属性和临时目录，不依赖本机登记。"""
from pathlib import Path, PureWindowsPath
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from muxia import location_apfs as apfs, storage


class LocalFingerprint(unittest.TestCase):
    def test_device_changes_but_exact_creation_time_remains_required(self):
        def token(dev=10, inode=77, ns=0, host=b"h"*16, volume=b"v"*16, salt="12"*16):
            data = struct.pack("=IqqQ", dev, 1_800_000_000, ns, inode)
            info = SimpleNamespace(st_dev=dev, st_ino=inode, st_birthtime=1_800_000_000.0)
            return apfs._seal(host, volume, data, info, salt)

        self.assertEqual(token(), token(dev=11))
        for different in (token(inode=78), token(ns=21), token(host=b"x"*16),
                          token(volume=b"x"*16), token(salt="ab"*16)):
            self.assertNotEqual(token(), different)
        for bad in (dict(inode=0), dict(ns=-1), dict(ns=10**9),
                    dict(host=bytes(16)), dict(volume=b"\xff"*16)):
            with self.assertRaises(storage.RecordError):
                token(**bad)

    def test_reject_unsupported_mounts_and_partial_evidence(self):
        def volume(flags=0x1000, offset=36, name=b"apfs\0"):
            mount = b"/System/Volumes/Data\0"
            return (struct.pack("=iII16siI", offset, len(mount), flags, b"v"*16, 32, len(name))
                    + mount.ljust(24, b"\0") + name)

        self.assertEqual(apfs._volume(volume()), b"v"*16)
        with patch.object(apfs, "_DATA", PureWindowsPath("/System/Volumes/Data")):
            self.assertEqual(apfs._volume(volume()), b"v"*16)
            with self.assertRaises(storage.RecordError):
                apfs._volume(volume().replace(b"/", b"\\"))
        for packet in (volume(flags=0), volume(0x1001), volume(0x1200), volume(0x40001000),
                       volume(offset=8), volume(name=b"hfs\0"), volume()[:-1]):
            with self.assertRaises(storage.RecordError):
                apfs._volume(packet)

        def incomplete(fd, request, output, *args):
            struct.pack_into("=6I", output, 0, 52, 0x80000200, 0, 0, 0, 0)
            return 0

        with self.assertRaises(storage.RecordError):
            apfs._attributes(SimpleNamespace(fgetattrlist=incomplete), 1, common=0x02000202)

    def test_supported_local_directory_or_refuse(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        path = root / "演练"
        path.mkdir()

        def read(p=path, salt="bc"*16):
            return apfs.fingerprint(p, p.lstat(), salt)

        if sys.platform != "darwin" or root.stat().st_dev != apfs._DATA.stat().st_dev:
            with self.assertRaises(storage.RecordError):
                read()
            return
        before = read()
        self.assertRegex(before, "^[a-f0-9]{64}$")
        moved = path.rename(root / "新址")
        self.assertEqual(read(moved), before)
        path.mkdir()
        self.assertNotEqual(read(), before)
        with self.assertRaises(storage.RecordError):
            read(salt="BC"*16)
        link = root / "别名"
        link.symlink_to(moved, target_is_directory=True)
        with self.assertRaises(storage.RecordError):
            read(link)
        (moved / "下级").mkdir()
        with self.assertRaises(storage.RecordError):
            read(link / "下级")
        with self.assertRaises(storage.RecordError):
            apfs.fingerprint(path, moved.lstat(), "bc"*16)

        def swap(data):
            path.rename(root / "备份")
            path.mkdir()
            return b"v"*16

        with patch.object(apfs, "_volume", side_effect=swap), self.assertRaises(storage.RecordError):
            read()
