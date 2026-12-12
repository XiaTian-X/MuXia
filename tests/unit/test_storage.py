"""项目入口、文件边界、异常恢复和并发的回归。所有作品均在临时目录。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from muxia import project, storage


def files_under(directory):
    return {item.relative_to(directory): item.read_bytes()
            for item in directory.rglob('*') if item.is_file()}


class ProjectStorageTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "旧站 房 O'Brien"

    def test_project_and_real_episode_index(self):
        created = project.init_project(self.root)
        self.assertEqual(created['title'], self.root.name)
        before = files_under(self.root)
        self.assertEqual(project.open_record(self.root), created)
        self.assertEqual(project.check_project(self.root), {
            'valid': True, 'episodes': [], 'project_id': created['project_id'],
        })
        self.assertEqual(files_under(self.root), before)
        self.assertEqual(before[Path('立项稿.yaml')],
                         (storage.ROOT / 'templates/project/立项稿.yaml').read_bytes())

        for eid in ['EP100', 'EP9999', 'EP09', 'EP10', 'EP01']:
            episode = project.add_episode(self.root, eid)
            self.assertEqual(episode, project.open_record(self.root, eid))
            self.assertEqual(episode['stage_runs'], [])
        self.assertEqual(project.check_project(self.root)['episodes'],
                         ['EP01', 'EP09', 'EP10', 'EP100', 'EP9999'])
        self.assertEqual((self.root / '分集/EP10/分镜.yaml').read_bytes(),
                         (storage.ROOT / 'templates/episode/分镜.yaml').read_bytes())
        before = files_under(self.root)
        with self.assertRaises(ValueError):
            project.add_episode(self.root, 'EP100')
        for eid in ('EP00', 'EP1', 'EP001', 'EP10000', '../EP01', r'EP01\其他', 'EP01\n'):
            with self.subTest(eid=eid), self.assertRaises(ValueError):
                project.add_episode(self.root, eid)
        self.assertEqual(files_under(self.root), before)
        (self.root / '分集/EP100/制作记录.yaml').unlink()
        with self.assertRaises((OSError, ValueError)):
            project.check_project(self.root)
        self.assertEqual(project.check_project(self.root, 'EP01')['episodes'], ['EP01'])

    def test_yaml_schema_and_rejected_edits_preserve_original(self):
        project.init_project(self.root)
        path = self.root / '项目.yaml'
        # 已有的 BOM、CRLF、批注在只读查询及无变化的重放中原样保留。
        original = b'\xef\xbb\xbf' + b'# comment\r\n' + path.read_bytes().replace(b'\n', b'\r\n')
        path.write_bytes(original)
        self.assertEqual(project.edit_record(self.root, None, lambda _: '结果'), '结果')
        self.assertEqual(path.read_bytes(), original)
        for changes in ({'schema_version': 3}, {'project_id': 'new-id'},
                        {'stage_runs': [{}]}, {'title': None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                project.edit_record(self.root, None, lambda record: record.update(changes))
            self.assertEqual(path.read_bytes(), original)
        path.write_bytes(original + b'title: second\n')
        with self.assertRaisesRegex(ValueError, 'title.*重复'):
            project.open_record(self.root)
        bad = original.replace(b'schema_version: 2', b'schema_version: 3')
        path.write_bytes(bad)
        with self.assertRaisesRegex(ValueError, 'schema_version=3'):
            project.edit_record(self.root, None, lambda record: record.update(title='改动'))
        self.assertEqual(path.read_bytes(), bad)
        sample = self.base / '重复.yaml'
        sample.write_text('rows:\n  - title: a\n    title: b\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '第 3 行.*title'):
            storage.read_yaml(sample)

    def test_shared_run_schema_scope_and_round(self):
        project.init_project(self.root)
        project.add_episode(self.root, 'EP01')
        run = dict(run_id='R001', stage='02', scope='EP01', round=1, status='待答',
                   question='怎么分工？', deliverable='剧本', mode=None,
                   user_reply=None, final_decider=None)
        def append(record):
            record['stage_runs'].append(run)
            return run['run_id']
        self.assertEqual(project.edit_record(self.root, 'EP01', append), 'R001')
        with self.assertRaisesRegex(ValueError, '重复'):
            project.edit_record(self.root, 'EP01', append)
        with self.assertRaisesRegex(ValueError, 'scope'):
            project.edit_record(self.root, None, append)
        with self.assertRaises(ValueError):
            project.edit_record(self.root, 'EP01', lambda data: data['stage_runs'][0].update(mode='其他'))
        self.assertEqual(project.open_record(self.root, 'EP01')['stage_runs'], [run])

    def test_protects_distributed_source_root_and_aliases(self):
        released = self.base / '无 Git 发行'
        for name in ('rules', 'templates'):
            shutil.copytree(storage.ROOT / name, released / name)
        (released / 'src').mkdir()
        alias = self.base / '发行别名'
        alias.symlink_to(released, target_is_directory=True)
        previous = files_under(released)
        templates_before = files_under(released / 'templates')
        with patch.object(storage, 'ROOT', released):
            for target in (released, released / '制作项目', released / 'src/新片',
                           alias / 'rules/新片', self.base):
                with self.subTest(target=target), self.assertRaises(ValueError):
                    project.init_project(target)
            alternate = self.base / released.name.swapcase()
            if alternate.exists() and alternate.samefile(released):
                with self.assertRaises(ValueError):
                    project.init_project(alternate / 'src/新片')
            self.assertEqual(files_under(released), previous)
            work = released / '制作项目/源内作品'
            project.init_project(work)
            self.assertTrue(project.check_project(work)['valid'])
            linked = released / '制作项目/资源别名'
            linked.symlink_to(released / 'templates', target_is_directory=True)
            with self.assertRaises(ValueError):
                project.init_project(linked / '不应创建')
            self.assertEqual(files_under(released / 'templates'),
                             templates_before)

    def test_external_links_hardlinks_and_portable_paths(self):
        project.init_project(self.root)
        external = self.base / '外部资料'
        external.mkdir()
        (self.root / '索引').symlink_to(external, target_is_directory=True)
        for target in ('', '..', '/文件', '索引/片段', '../外部资料',
                       r'..\外部资料', r'D:\越界', r'\\服务器\共享\文件'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                storage.safe_target(self.root, target)
        self.assertEqual(storage.safe_target(self.root, r'分集\EP01\分镜.yaml'),
                         self.root / '分集/EP01/分镜.yaml')
        record = self.root / '项目.yaml'
        original = external / '原件.yaml'
        os.link(record, original)
        data = original.read_bytes()
        project.edit_record(self.root, None, lambda doc: doc.update(title='一个新名称'))
        self.assertEqual(original.read_bytes(), data)
        self.assertNotEqual(record.read_bytes(), data)
        record.unlink()
        record.symlink_to(original)
        with self.assertRaises(ValueError):
            project.edit_record(self.root, None, lambda doc: doc.update(title='不可写'))
        self.assertEqual(original.read_bytes(), data)

    def test_creation_and_edit_retry_after_write_failure(self):
        real_write = storage.atomic_write

        def fail_on_plan(path, data):
            if path.name in ('立项稿.yaml', '分镜.yaml'):
                raise OSError('模拟空间不足')
            real_write(path, data)

        with patch.object(storage, 'atomic_write', side_effect=fail_on_plan):
            with self.assertRaisesRegex(OSError, '空间不足'):
                project.init_project(self.root)
        self.assertEqual(list(self.base.iterdir()), [])
        project.init_project(self.root)
        with patch.object(storage, 'atomic_write', side_effect=fail_on_plan):
            with self.assertRaisesRegex(OSError, '空间不足'):
                project.add_episode(self.root, 'EP01')
        self.assertEqual(project.check_project(self.root)['episodes'], [])
        self.assertFalse(list(self.root.rglob('.muxia-create-*')))
        project.add_episode(self.root, 'EP01')
        path = self.root / '项目.yaml'
        before = path.read_bytes()
        with patch.object(storage.os, 'replace', side_effect=OSError('模拟替换失败')):
            with self.assertRaisesRegex(OSError, '替换失败'):
                project.edit_record(self.root, None, lambda doc: doc.update(title='新片'))
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(self.root.rglob('.muxia-write-*')))
        project.edit_record(self.root, None, lambda doc: doc.update(title='新片'))
        self.assertEqual(project.open_record(self.root)['title'], '新片')

    def test_parallel_add_and_record_edits(self):
        project.init_project(self.root)
        program = """import sys, time
from pathlib import Path
from muxia import project
root = Path(sys.argv[1])
if sys.argv[2] == 'add':
    try:
        project.add_episode(root, 'EP01')
    except ValueError:
        sys.exit(2)
else:
    def append(doc):
        time.sleep(0.08)
        doc['title'] += '甲'
    project.edit_record(root, None, append)
"""
        env = dict(os.environ, PYTHONPATH=str(storage.ROOT / 'src'), PYTHONDONTWRITEBYTECODE='1')
        for operation, expected in [('add', [0, 2]), ('edit', [0, 0])]:
            with self.subTest(operation=operation):
                processes = [subprocess.Popen([sys.executable, '-c', program, str(self.root), operation],
                                              cwd=self.base, env=env, stderr=subprocess.PIPE)
                             for _ in range(2)]
                errors = [process.communicate(timeout=25)[1].decode() for process in processes]
                self.assertEqual(sorted(p.returncode for p in processes), expected, errors)
        self.assertEqual(project.open_record(self.root)['title'], self.root.name + '甲甲')
        self.assertEqual(project.check_project(self.root)['episodes'], ['EP01'])

    def test_existing_and_invalid_plans(self):
        for name in ('空的', '有原作'):
            folder = self.base / name
            folder.mkdir()
            if name == '有原作':
                (folder / '原作.md').write_bytes(b'unchanged')
            before = files_under(folder)
            with self.assertRaisesRegex(ValueError, '已存在'):
                project.init_project(folder)
            self.assertEqual(files_under(folder), before)
        project.init_project(self.root)
        project.add_episode(self.root, 'EP01')
        form = self.root / '分集/EP01/分镜.yaml'
        for raw in (b'[]\n', b'[]\r\n'):
            with self.subTest(raw=raw):
                form.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, '分镜.yaml'):
                    project.check_project(self.root)
                self.assertEqual(form.read_bytes(), raw)

    def test_storyboard_identity_and_provisional_audio_lines(self):
        project.init_project(self.root)
        project.add_episode(self.root, 'EP01')
        board = self.root / '分集/EP01/分镜.yaml'
        plan = "shots: []\nsound_cues:\n- {id: VO01, kind: narration, source: recorded, line: L017}\n"
        board.write_text('episode: EP02\n' + plan, encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '所属分集 EP01'):
            project.check_project(self.root)
        board.write_text('episode: EP01\n' + plan, encoding='utf-8')
        pending = project.check_project(self.root)['pending']
        self.assertEqual(pending[0]['line_ids'], ['L017'])
        script = board.with_name('剧本.fountain')
        script.write_text('无此台词。', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'L017'):
            project.check_project(self.root)
        script.write_text('[[line:L017]]\n@旁白\n等一班车。\n', encoding='utf-8')
        self.assertNotIn('pending', project.check_project(self.root))


if __name__ == '__main__':
    unittest.main()
