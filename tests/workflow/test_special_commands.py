"""专项命令、普通创作与记录包的边界。全部使用临时虚构作品。"""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from muxia import cli, special


class SpecialCommands(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = self.base / '虚构栏目 一'
        self.project = self.call('init', self.root)
        self.episodes = {slot: self.call('episode', 'add', self.root, '--episode', slot)
                         for slot in ('EP01', 'EP02')}
        self.first = [self.root, '--episode', 'EP01']
        self.topic = 'color-check'
        self.scope = [*self.first, '--topic', self.topic]
        self.rules = ['--edition', 'test-1', '--source', hashlib.sha256(b'fictional rules').hexdigest()]

    def call(self, *args, error=False, human=False):
        out, err = io.StringIO(), io.StringIO()
        argv = list(map(str, args))
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv if human else argv + ['--json'])
        self.assertEqual(code, 2 if error else 0, (argv, out.getvalue(), err.getvalue()))
        if human:
            return out.getvalue()
        result = json.loads(out.getvalue())
        self.assertEqual(result['status'], 'error' if error else 'ok')
        return result['error'] if error else result['data']

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes() if p.is_file() else None
                for p in self.root.rglob('*')}

    def configure(self, head, enabled, save, *extra, error=False):
        return self.call('special', 'configure', *self.scope, '--expect', head, '--enabled', enabled,
                         '--allow-save', save, *extra, error=error)

    def test_no_configuration_is_read_only_and_keeps_both_episodes_unchanged(self):
        original = self.snapshot()
        self.assertEqual(self.call('status', self.root), self.project)
        self.assertEqual(self.call('check', self.root),
                         dict(valid=True, episodes=['EP01', 'EP02'], project_id=self.project['project_id']))
        for slot, data in self.episodes.items():
            scope = [self.root, '--episode', slot]
            self.assertEqual(self.call('status', *scope), data)
            self.assertEqual(self.call('special', 'context', *scope)['topics'], [])
            self.assertEqual(self.call('check', *scope),
                             dict(valid=True, episodes=[slot], project_id=self.project['project_id']))
        state = self.call('special', 'context', *self.scope)
        self.assertEqual((state['state'], state['revision'], state['allow_save']), ('unconfigured', 0, False))
        self.assertEqual(self.call('special', 'history', *self.scope)['history'], [])
        self.assertEqual(self.call('special', 'context', *self.scope)['head'], state['head'])
        self.assertEqual(self.snapshot(), original)

    def test_invalid_locator_or_missing_episode_does_not_select_another_scope(self):
        before = self.snapshot()
        missing = self.base / '不存在'
        for root, slot in ((missing, 'EP01'), (self.root, 'EP03')):
            self.call('special', 'context', root, '--episode', slot, error=True)
        for flag in ('--version', '--entry', '--target'):
            self.call('special', 'context', *self.scope, flag, '', error=True)
        self.call('special', 'context', *self.first, '--topic', '', error=True)
        self.call('special', 'context', *self.first, '--version', 'v1', error=True)
        self.assertFalse(missing.exists())
        self.assertEqual(self.snapshot(), before)

    def test_manuscript_extension_cannot_impersonate_local_settings(self):
        path = self.root / '分集/EP01/制作记录.yaml'
        for extension in ('旧作自定义标签', [{'topic': 'not-configured', 'state': 'active'}]):
            data = dict(self.episodes['EP01'], special_reviews=extension)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            original = self.snapshot()
            self.assertTrue(self.call('check', *self.first)['valid'])
            self.assertEqual(self.call('special', 'context', *self.first)['topics'], [])
            self.assertEqual(self.call('status', *self.first), data)
            self.assertNotIn('not-configured', self.call('status', *self.first, human=True))
            self.assertEqual(self.snapshot(), original)
        first = self.call('special', 'context', *self.scope)
        self.configure(first['head'], 'yes', 'no', *self.rules)
        self.assertEqual(self.call('status', *self.first)['special_reviews'], extension)
        shown = self.call('status', *self.first, human=True)
        self.assertIn(self.topic, shown)
        self.assertNotIn('not-configured', shown)

    def test_broken_special_ledger_is_visible_but_does_not_block_ordinary_work(self):
        first = self.call('special', 'context', *self.scope)
        self.configure(first['head'], 'yes', 'yes', *self.rules)
        path = special.Ledger(self.root, 'EP01', self.topic).path
        path.write_bytes(b'{')
        before = self.snapshot()
        self.assertEqual(self.call('status', *self.first)['special_reviews'][0]['state'], 'inconsistent')
        self.call('special', 'context', *self.scope, error=True)
        self.assertTrue(self.call('check', self.root)['valid'])
        self.assertEqual(self.snapshot(), before)
        opened = self.call('stage', 'open', *self.first, '--stage', '02')
        self.assertEqual(opened['status'], '待答')
        self.assertEqual(path.read_bytes(), b'{')

    def test_configuration_requires_both_decisions_and_current_head(self):
        head = self.call('special', 'context', *self.scope)['head']
        original = self.snapshot()
        for flag in ('--enabled', '--allow-save'):
            self.call('special', 'configure', *self.scope, '--expect', head, *self.rules, flag, 'yes', error=True)
        self.configure(head, 'no', 'yes', *self.rules, error=True)
        self.assertEqual(self.snapshot(), original)
        saved = self.configure(head, 'yes', 'no', *self.rules)
        before = self.snapshot()
        self.configure(head, 'yes', 'yes', *self.rules, error=True)
        state = self.call('special', 'context', *self.scope)
        self.assertEqual((state['state'], state['head'], state['allow_save']), ('no_history', saved['head'], False))
        self.assertIn(self.topic, self.call('status', *self.first, human=True))
        self.assertEqual(self.call('status', *self.first)['special_reviews'][0]['allow_save'], False)
        self.assertEqual(self.call('status', self.root, '--episode', 'EP02'), self.episodes['EP02'])
        self.assertEqual(self.snapshot(), before)
        self.configure(saved['head'], 'yes', 'yes')
        self.assertTrue(self.call('special', 'context', *self.scope)['allow_save'])

    def start_review(self):
        run = self.call('stage', 'open', *self.first, '--stage', '02')
        self.assertEqual(run['status'], '待答')
        self.call('stage', 'answer', *self.first, '--run', run['run_id'], '--mode', 'human', '--reply', '我来定稿')
        path = '分集/EP01/色彩依据.txt'
        (self.root / path).write_bytes(b'fictional palette')
        sha = hashlib.sha256((self.root / path).read_bytes()).hexdigest()
        row = dict(branch={'version': 'v1', 'entry': 'wide'}, run=run['run_id'],
                   evidence={'palette': {'path': path, 'sha256': sha}}, facts={},
                   issues={'tone': {'summary': '本地专项待核标记', 'refs': ['palette']}})
        # 用通用提供方接口登记本地依据，配置、查询、实际销项及记录包走命令入口。
        config = dict(enabled=True, allow_save=True, edition=self.rules[1], source=self.rules[3],
                      bundle='a' * 64, local_source=str(self.base / '本机来源位置标记'))
        head = self.call('special', 'context', *self.scope)['head']
        result = special.save(self.root, 'EP01', self.topic, expect=head, config=config,
                              reviews=[row], focus=row['branch'])
        self.resolve = ['special', 'resolve', *self.scope, '--version', 'v1', '--entry', 'wide',
                        '--actor', 'human', '--issue', 'tone', '--proof', path, '--sha256', sha,
                        '--reason', '独立核实本版色彩']
        return result['head']

    def test_disabling_or_revoking_save_does_not_erase_history_or_finish_stage(self):
        head = self.start_review()
        initial = self.call('special', 'history', *self.scope)['history']
        before = self.snapshot()
        self.call(*self.resolve, '--expect', head, '--target', '', error=True)
        self.assertEqual(self.snapshot(), before)
        for enabled, state in (('yes', 'active'), ('no', 'disabled')):
            head = self.configure(head, enabled, 'no')['head']
            before = self.snapshot()
            self.call(*self.resolve, '--expect', head, error=True)
            self.assertEqual(self.call('special', 'context', *self.scope)['state'], state)
            history = self.call('special', 'history', *self.scope)['history']
            self.assertEqual(history[:len(initial)], initial)
            self.assertFalse(any('local_source' in row.get('config', {}) for row in history))
            self.assertEqual('special_reviews' in self.call('status', *self.first), enabled == 'yes')
            self.assertEqual(self.snapshot(), before)
        allowed = self.configure(head, 'yes', 'yes')
        self.assertEqual(self.call('special', 'context', *self.scope)['pending'][0]['id'], 'tone')
        self.call(*self.resolve, '--expect', allowed['head'])
        self.assertEqual(self.call('special', 'context', *self.scope)['pending'], [])
        self.assertEqual(self.call('status', *self.first)['stage_runs'][0]['status'], '进行中')
        self.assertEqual(self.call('status', self.root, '--episode', 'EP02'), self.episodes['EP02'])

    def test_local_source_is_hidden_and_record_pack_does_not_carry_reviews(self):
        self.start_review()
        before = self.snapshot()
        for command in (('status', *self.first), ('special', 'context', *self.scope),
                        ('special', 'history', *self.scope)):
            for human in (False, True):
                self.assertNotIn('本机来源位置标记', str(self.call(*command, human=human)))
        self.assertNotIn('local_source', self.call('special', 'history', *self.scope)['history'][0]['config'])
        checked = self.call('check', self.root)
        self.assertTrue(checked['valid'])
        self.assertNotIn('pending', checked)
        self.assertEqual(self.snapshot(), before)
        result = self.call('record', 'pack', self.root)
        archive = self.root / result['path']
        with ZipFile(archive) as package:
            for member in package.namelist():
                self.assertNotIn('private', member.split('/'))
                payload = package.read(member)
                for marker in ('本地专项待核标记', '本机来源位置标记', self.topic, self.rules[3]):
                    self.assertNotIn(marker.encode(), payload)
        restored = self.base / '仅恢复可携带记录'
        self.call('record', 'restore', restored, '--archive', archive)
        self.assertFalse((restored / 'private/专项核查').exists())
        self.assertEqual(self.call('check', restored), checked)
        self.assertEqual(self.call('special', 'context', restored, '--episode', 'EP01')['topics'], [])
        self.assertNotIn('special_reviews', self.call('status', restored, '--episode', 'EP01'))
        self.assertEqual(self.call('special', 'context', *self.scope)['pending'][0]['id'], 'tone')
