#!/usr/bin/env python3
"""制作项目的 YAML 字符串、并发增集、失败恢复与 S0 阶段回归。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import init_project
import new_episode
from _common import project_aspect


def cli(script, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)],
                          capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))


class ProjectYamlTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name) / '制作项目'
        self.overview = self.project / '01_内容/剧集总览/剧集总览.yaml'

    def init(self, *args):
        result = cli('init_project.py', self.project, *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_safe_strings_and_legacy_yaml(self):
        name = '项目: yes # 第一季\nmetadata: false'
        title = 'A: B # part 2\nline two'
        self.init('--name', name)
        data = yaml.safe_load(self.overview.read_text(encoding='utf-8'))
        self.assertEqual(data['project']['name'], name)
        self.assertEqual(data['project']['main_aspect'], '16:9')
        for layout in ('episodes: []', 'episodes: [{episode: 第01集}]',
                       'episodes:\n- episode: 第01集', 'episodes:\n    - episode: 第01集'):
            raw = '# 总览备注\n' + layout + '\n# 元数据备注\ncustom: [1, 2]\n'
            saved, _ = new_episode.updated_overview(raw, '第02集', title, yaml)
            data = yaml.safe_load(saved)
            self.assertEqual(data['episodes'][-1]['title'], title)
            self.assertEqual(data['custom'], [1, 2])
            self.assertIn('# 总览备注', saved)
            self.assertIn('# 元数据备注', saved)
        for number, value in enumerate(('null', 'yes', '001', '2026-12-02', title), start=2):
            eid = f'第{number:02}集'
            self.assertEqual(cli('new_episode.py', self.project, eid, '--title', value).returncode, 0)
            row = yaml.safe_load(self.overview.read_bytes())['episodes'][-1]
            self.assertEqual(row['title'], value)
            state = self.project / '02_执行' / eid / '状态.yaml'
            self.assertEqual(yaml.safe_load(state.read_bytes())['episode']['title'], value)

    def test_aspect_types(self):
        for field, number in (('16:9', 969), ('9:16', 556), ('4:3', 243), ('3:4', 184), ('1:1', 61)):
            self.assertEqual(project_aspect({'main_aspect': number}), field)
            self.assertEqual(project_aspect({'main_aspect': field}), field)
        for value in (0, True, 123, '宽屏', None, []):
            with self.assertRaises(ValueError):
                project_aspect({'main_aspect': value})
        self.init()
        self.overview.write_bytes(self.overview.read_bytes().replace(b'"16:9"', b'unknown'))
        self.assertNotEqual(cli('validate.py', self.project, '--stage', 'S0').returncode, 0)

    def test_independent_s0_real_evidence_and_later_stages(self):
        self.init('--standalone')
        self.assertEqual(cli('validate.py', self.project, '--stage', 'S0', '--strict').returncode, 0)
        later = cli('validate.py', self.project, '--stage', 'S2')
        self.assertNotEqual(later.returncode, 0)
        self.assertIn('状态.yaml 仍为模板占位', later.stdout)
        story = self.project / '02_执行/第01集/分镜.yaml'
        story.write_text('shots: [{id: 镜头01, description_zh: 阳台夜雨}]\n', encoding='utf-8')
        check = cli('validate.py', self.project, '--stage', 'S0')
        self.assertNotEqual(check.returncode, 0)
        self.assertIn('分镜确认 缺 第01集', check.stdout)

    def test_failed_initialization_and_retry(self):
        with mock.patch.object(sys, 'argv', ['init_project.py', str(self.project)]):
            with mock.patch.object(init_project, '_write_confirmations',
                                   side_effect=OSError('模拟写入失败')):
                self.assertEqual(init_project.main(), 1)
        self.assertFalse(self.project.exists())
        self.assertEqual(list(self.project.parent.iterdir()), [])
        self.init()
        self.assertEqual(cli('validate.py', self.project, '--stage', 'S0', '--strict').returncode, 0)

    def test_failed_registration_can_retry(self):
        self.init()
        eid = '第02集'
        episode_dir = self.project / '02_执行' / eid
        original = self.overview.read_bytes()
        self.overview.write_bytes(b'episodes: [')
        self.assertNotEqual(cli('new_episode.py', self.project, eid).returncode, 0)
        self.assertFalse(episode_dir.exists())
        self.assertEqual(self.overview.read_bytes(), b'episodes: [')
        self.overview.write_bytes(original)
        with mock.patch.object(new_episode.os, 'rename', side_effect=OSError('模拟目录写入失败')):
            with self.assertRaises(OSError):
                new_episode.create_episode(self.project, eid, 'test', yaml)
        self.assertEqual(original, self.overview.read_bytes())
        self.assertFalse(episode_dir.exists())
        self.assertEqual(cli('new_episode.py', self.project, eid).returncode, 0)

    def test_simultaneous_registration(self):
        self.init()
        ids = ['第02集', '第03集', '第02集', '第04集']
        with ThreadPoolExecutor(max_workers=len(ids)) as pool:
            results = list(pool.map(lambda eid: cli('new_episode.py', self.project, eid), ids))
        self.assertEqual(sum(result.returncode == 0 for result in results), len(set(ids)))
        rows = yaml.safe_load(self.overview.read_bytes())['episodes']
        self.assertCountEqual([row['episode'] for row in rows], ['第01集', *set(ids)])
        self.assertTrue(all((self.project / '02_执行' / eid / '状态.yaml').is_file() for eid in ids))


if __name__ == '__main__':
    unittest.main()
