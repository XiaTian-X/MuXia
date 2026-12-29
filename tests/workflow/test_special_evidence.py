"""在临时作品上验证专项依据的引用边界、读取一致性及只读行为。"""
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from muxia import special_evidence as files, storage


def reference(path, data=b'original'):
    return {'path': path, 'sha256': hashlib.sha256(data).hexdigest()}


def handle_metadata(*changes):
    """保留实际文件的其他字段，按次模拟句柄返回的时间或身份差异。"""
    fstat = os.fstat
    offsets = iter(changes)

    def read(fd):
        info = fstat(fd)
        values = {k: getattr(info, k) for k in dir(info) if k.startswith('st_')}
        for key, delta in next(offsets, changes[-1]).items():
            values[key] = values.get(key, 0) + delta
        return SimpleNamespace(**values)

    return patch.object(os, 'fstat', read)


class SpecialEvidence(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = self.home / '虚构作品'
        self.name = '分集/EP01/片尾 样稿.txt'
        self.draft = self.root / self.name
        self.draft.parent.mkdir(parents=True)
        self.draft.write_bytes(b'original')

    def test_scoped_files_and_missing_without_creating_records(self):
        expected = '本集原稿\r\n'.encode('utf-8-sig')
        for name in ['项目.yaml', '系列设定/声音卡.yaml', '共享素材/示例.bin', '分集/EP01/制作记录.yaml']:
            target = self.root / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(expected)
        before = {p.relative_to(self.root).as_posix(): p.read_bytes()
                  for p in self.root.rglob('*') if p.is_file()}
        rows = {f'证据{i}': reference(name, raw) for i, (name, raw) in enumerate(before.items())}
        summary = {name: 'matched' for name in rows}
        rows.update(earlier=reference(self.name, b'old'), missing=reference('分集/EP01/待补/对白.txt'))
        self.assertEqual(files.inspect_files(self.root, 'EP01', rows),
                         dict(summary, earlier='changed', missing='missing'))
        self.assertEqual({p.relative_to(self.root).as_posix(): p.read_bytes()
                          for p in self.root.rglob('*') if p.is_file()}, before)
        self.assertFalse((self.root / '分集/EP01/待补').exists())
        self.assertEqual(files.inspect_files(self.root, 'EP01', {}), {})

    def test_invalid_rows_reject_batch_before_any_read(self):
        valid = reference(self.name)
        invalid = [
            None, [], {'': valid}, {' a': valid}, {'a\n': valid}, {1: valid}, {'a': None},
            {'a': dict(valid, sha256='a' * 63)}, {'a': dict(valid, sha256='A' * 64)},
            {'a': dict(valid, sha256='a' * 64 + '\n')}, {'a': {'path': self.name}},
            {'a': dict(valid, body='多余内容')}, {'a': dict(valid, path=None)},
        ]
        for bad in ('', '.', '分集/EP02/剧本.fountain', '分集/ep01/片尾稿', '分集/EP01',
                    '../原件', '/原件', 'C:/原件', 'D:原件', r'\\外部\原件', '分集//EP01/剧本',
                    '资料/.本机/备忘', '原件/./稿', '资料/私人资料/脚本', 'PrIvAtE/备忘',
                    '分集/EP01/private /索引', '资料/个人.local.yaml', '稿.private.md',
                    '分集/EP01/CON.txt', '原件:保留', '文件\x00', '稿\n件', '草稿.', '~/片尾', '~user/稿',
                    '专用.KEY', 'settings.env.yaml', '资料/Tokens.json', 'credentials.json', '目录/密钥.txt'):
            invalid.append({'valid': valid, 'bad': reference(bad)})
        with patch.object(files, '_open', side_effect=AssertionError('不应读取任何条目')):
            for row in invalid:
                with self.subTest(row=row), self.assertRaises(storage.RecordError):
                    files.inspect_files(self.root, 'EP01', row)
            with self.assertRaises(ValueError):
                files.inspect_files(self.root, '../EP01', {'a': valid})

    def test_only_regular_originals_are_read(self):
        other = self.home / '外部'
        other.mkdir()
        (other / '稿').write_bytes(b'original')
        (self.root / '目录链接').symlink_to(other, target_is_directory=True)
        (self.root / '内部链接').symlink_to(self.draft)
        (self.root / '失效链接').symlink_to(self.home / '缺失')
        os.link(other / '稿', self.root / '同一原件')
        names = ['目录链接/稿', '内部链接', '失效链接', '同一原件', '分集/EP01/空目录']
        (self.root / names[-1]).mkdir()
        if hasattr(os, 'mkfifo'):
            os.mkfifo(self.root / '管道')
            names.append('管道')
        with patch.object(hashlib, 'file_digest', side_effect=AssertionError('读取了非原件')):
            for supported in (files._OPEN_AT, False):
                with patch.object(files, '_OPEN_AT', supported):
                    self.assertEqual(files.inspect_files(self.root, 'EP01', {n: reference(n) for n in names}),
                                     {n: 'unreadable' for n in names})

    def test_digest_reuse_is_scoped_to_current_files(self):
        evidence = {'a': reference(self.name)}
        cache = {}
        with patch.object(hashlib, 'file_digest', wraps=hashlib.file_digest) as digest:
            self.assertEqual(files.inspect_files(self.root, 'EP01', evidence, cache=cache), {'a': 'matched'})
            self.assertEqual(files.inspect_files(self.root, 'EP01', {'v2': reference(self.name, b'changed')},
                                                 cache=cache), {'v2': 'changed'})
            self.assertEqual(digest.call_count, 1)
            files.inspect_files(self.root, 'EP01', evidence)
            self.assertEqual(digest.call_count, 2)
            self.draft.write_bytes(b'changed bytes')
            self.assertEqual(files.inspect_files(self.root, 'EP01', evidence, cache=cache), {'a': 'changed'})
            self.assertEqual(digest.call_count, 3)
            self.draft.unlink()
            self.assertEqual(files.inspect_files(self.root, 'EP01', evidence, cache=cache), {'a': 'missing'})

    def test_windows_path_and_handle_times_are_checked_separately(self):
        evidence = {'a': reference(self.name)}
        cache = {}
        initial = dict(st_ctime_ns=100)
        updated = dict(st_ctime_ns=200)
        with patch.object(files, '_OPEN_AT', False), patch.object(storage, '_WINDOWS_SPLIT_CTIME', True):
            with handle_metadata(initial, updated):
                self.assertEqual(files.inspect_files(self.root, 'EP01', evidence, cache=cache), {'a': 'unstable'})
            self.assertEqual(cache, {})
            with patch.object(hashlib, 'file_digest', wraps=hashlib.file_digest) as digest:
                for offset in (initial, initial, updated):
                    with handle_metadata(offset):
                        self.assertEqual(files.inspect_files(self.root, 'EP01', evidence, cache=cache), {'a': 'matched'})
                self.assertEqual(digest.call_count, 2)

    def test_open_rejects_mismatched_file_before_hashing(self):
        evidence = {'a': reference(self.name)}
        for split, key in [(False, 'st_ctime_ns'), (True, 'st_birthtime_ns'), (True, 'st_ino'),
                           (True, 'st_nlink'), (True, 'st_mtime_ns')]:
            with self.subTest(key=key), patch.object(storage, '_WINDOWS_SPLIT_CTIME', split), \
                    handle_metadata({key: 100}), patch.object(hashlib, 'file_digest') as digest:
                self.assertEqual(files.inspect_files(self.root, 'EP01', evidence), {'a': 'unstable'})
                digest.assert_not_called()

    def test_read_interrupted_and_file_modified_during_read(self):
        evidence = {'a': reference(self.name)}
        cache = {}
        real_digest = hashlib.file_digest

        def change(stream, algorithm):
            result = real_digest(stream, algorithm)
            self.draft.write_bytes(b'new contents')
            return result

        with patch.object(hashlib, 'file_digest', side_effect=change):
            self.assertEqual(files.inspect_files(self.root, 'EP01', evidence, cache=cache), {'a': 'unstable'})
        self.assertEqual(cache, {})
        with patch.object(files, '_open', side_effect=PermissionError):
            self.assertEqual(files.inspect_files(self.root, 'EP01', evidence), {'a': 'unreadable'})

    def test_same_bytes_replaced_at_same_path_are_not_a_stable_read(self):
        real_digest = hashlib.file_digest

        def replace(stream, algorithm):
            result = real_digest(stream, algorithm)
            self.draft.replace(self.home / '旧稿')
            self.draft.write_bytes(b'original')
            return result

        # Windows 可禁止重命名打开的文件，拒绝访问同样不能判为匹配。
        with patch.object(hashlib, 'file_digest', side_effect=replace):
            state = files.inspect_files(self.root, 'EP01', {'draft': reference(self.name)})
        self.assertEqual(state, {'draft': 'unstable'})

    def test_parent_directory_swapped_for_link_to_the_same_file(self):
        original = self.draft.parent
        replacement = self.home / '暂存'
        real_digest = hashlib.file_digest

        def swap(stream, algorithm):
            result = real_digest(stream, algorithm)
            original.rename(replacement)
            original.symlink_to(replacement, target_is_directory=True)
            return result

        with patch.object(hashlib, 'file_digest', side_effect=swap):
            state = files.inspect_files(self.root, 'EP01', {'draft': reference(self.name)})
        self.assertEqual(state, {'draft': 'unstable'})
